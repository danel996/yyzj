# -*- coding: utf-8 -*-
"""Build field deployment / maintainer zip packages (used by package-*.bat).

    python scripts/package.py deploy|maintainer [--dry-run]

deploy : field package, excludes .pixi/, .git*, root README/meta docs, tests/, docs/,
         all node_modules/, all of web/ except dist/, and scripts/accept_*.py + split_*.py;
         compiles all remaining
         .py to sourceless .pyc and removes .py, rewriting bat entry points accordingly.
         Keeps the prebuilt license .pyd and requires a license through the run.py gate.
maintainer : source package for the second maintainer who issues serials; keeps root
         tools/ (license_tool.py, public.pem, private.pem, build scripts, prebuilt .pyd).
         Treat the archive as a secret: anyone holding it can sign serials. serial.txt
         is never packaged. Keeps plain license.py and excludes *.pyc.

Both modes run `npm run build` in web/ before staging so web/dist is always current.

Both modes exclude workflow artifacts: openspec/ and skills-lock.json.

Both modes keep algorithm source only: per-algorithm exclusions are declared in
``algorithms/registry.py`` (``package_exclude``). The built-in recognizer plugins
under recognizers/ (code + built-in models) are always kept whole; copy a new
recognizer directory into recognizers/ to add or replace one.

Output: packages/{mode}-yyzj-YYYYMMDD-HHMMSS.zip
"""
from __future__ import annotations

import argparse
import fnmatch
import py_compile
import shutil
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from algorithms.registry import ALGORITHM_SPECS

# Directories excluded in both modes (root-level or web/node_modules).
# Agent 工具配置与本地索引不属于交付内容：`.claude` / `.opencode` / `.agents` / `.comet` /
# `.codex` / `.dsh` / `.omp` 是本机工作流数据，`.codegraph` 是本机代码索引（约 300 MB）；
# `openspec` 是需求/变更文档，`skills-lock.json` 是技能锁文件，均不随包发布。
ALWAYS_EXCLUDE = {"var", "config", ".venv", "packages", ".pytest_cache", ".reasonix", ".git",
                  "__pycache__", ".code-review-graph", ".claude", ".opencode", ".agents",
                  ".comet", ".codegraph", ".codex", ".worktrees", ".dsh", ".omp", "openspec",
                  ".superpowers"}
ALWAYS_EXCLUDE_FILES = {"skills-lock.json"}
# deploy 额外排除：测试、元文档、scripts 下的现场无关脚本。
DEPLOY_ROOT_EXCLUDE_FILES = {"todo.md", "claude.md", "changelog.md", "agents.md",
                             "agents.local.md", "readme.md", ".gitattributes", ".gitignore"}
DEPLOY_SCRIPT_PREFIXES = ("accept_", "split_")
# 维护者包随 tools/ 带上私钥；已签发的序列号不进包。
MAINTAINER_TOOLS_EXCLUDE = {"serial.txt"}

# (算法包目录, 相对排除通配符) —— 由 registry 声明，避免打包脚本写死算法名。
_ALGORITHM_EXCLUDES = [
    (ROOT / spec.package.replace(".", "/"), spec.package_exclude)
    for spec in ALGORITHM_SPECS.values() if spec.package_exclude
]


def _excluded_by_algorithm(base: Path, name: str) -> bool:
    for package_dir, patterns in _ALGORITHM_EXCLUDES:
        try:
            relative = (base / name).relative_to(package_dir).as_posix()
        except ValueError:
            continue
        if any(fnmatch.fnmatch(relative, pattern) or fnmatch.fnmatch(name, pattern)
               for pattern in patterns):
            return True
    return False


def _ignore_factory(mode: str):
    def ignore(dir_path: str, names: list[str]) -> set[str]:
        base = Path(dir_path)
        ignored: set[str] = set()
        for name in names:
            # 外部参考目录通常是符号链接；打包时一律不跟随、不复制。
            if (Path(dir_path) / name).is_symlink():
                ignored.add(name)
            elif name in ALWAYS_EXCLUDE or name in ALWAYS_EXCLUDE_FILES:
                ignored.add(name)
            elif name == "node_modules" and (mode == "deploy" or base == ROOT / "web"):
                ignored.add(name)
            elif name == "docs" and base == ROOT and mode == "deploy":
                ignored.add(name)
            elif mode == "deploy" and base == ROOT / "web" and name != "dist":
                ignored.add(name)  # web 只保留 dist
            elif mode == "deploy" and base == ROOT and name == "tests":
                ignored.add(name)
            elif (mode == "deploy" and base == ROOT and
                  name.lower() in DEPLOY_ROOT_EXCLUDE_FILES):
                ignored.add(name)
            elif (mode == "deploy" and base == ROOT / "scripts" and
                  name.endswith(".py") and name.startswith(DEPLOY_SCRIPT_PREFIXES)):
                ignored.add(name)
            elif name == "tools" and base == ROOT:
                # 只排除根 tools/；site-packages 里的 tools/ 是依赖目录，必须保留。
                # maintainer 模式保留根 tools/（含私钥），供第二位维护者签发序列号。
                if mode != "maintainer":
                    ignored.add(name)
            elif mode == "maintainer" and base == ROOT / "tools" and name in MAINTAINER_TOOLS_EXCLUDE:
                ignored.add(name)
            elif _excluded_by_algorithm(base, name):
                ignored.add(name)
            elif name == ".pixi":
                # .pixi 体积约 2 GB，两种包都不打包；现场与测试人员自行 pixi install。
                # 子目录（如 algorithms/lightgbm/.pixi）也是各算法的开发环境，同样排除。
                ignored.add(name)
            elif mode == "maintainer" and name.endswith(".pyc"):
                ignored.add(name)
        return ignored

    return ignore


def _write_zip(source: Path, target: Path) -> None:
    """Zip the staged tree, keeping empty directories."""
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(source.rglob("*")):
            if path.is_symlink():
                continue
            arc = path.relative_to(source).as_posix()
            if path.is_dir():
                zf.writestr(arc + "/", "")
            elif path.is_file():
                zf.write(path, arc)



def _build_web() -> None:
    """在打包前重建前端产物；失败立即中止，避免打进过期 dist。"""
    npm = shutil.which("npm.cmd") or shutil.which("npm")
    if not npm:
        raise RuntimeError("未找到 npm，请先安装 Node/npm 或确保 npm 在 PATH 中")
    print("Building web dist (npm run build)...", flush=True)
    subprocess.run([npm, "run", "build"], cwd=ROOT / "web", check=True)
    if not (ROOT / "web" / "dist" / "index.html").is_file():
        raise RuntimeError("npm run build 成功但未生成 web/dist/index.html")


def _install_license_pyd(stage: Path) -> None:
    """复制维护者预编译的 .pyd；普通构建机无需 Cython/MSVC。"""
    pyds = sorted((ROOT / "tools").glob("license*.pyd"))
    if not pyds:
        raise RuntimeError(
            f"缺少预编译产物 {ROOT / 'tools' / 'license*.pyd'}，"
            "请让维护者运行 tools\\build-license-pyd.bat --save"
        )
    if len(pyds) > 1:
        raise RuntimeError(f"发现多个预编译产物：{', '.join(p.name for p in pyds)}；只保留一个")
    shutil.copy(pyds[0], stage / "yyzj" / pyds[0].name)


def protect_authorization(stage: Path) -> None:
    """deploy 包带预编译授权 .pyd、删明文 license.py；maintainer 包不走这里。

    包内不再有 .pixi，无法注入 sitecustomize；授权闸门统一由 run.py 内建的
    check_license 调用承担。现场/测试人员自建 Python 3.10（匹配 cp310 ABI）即可，
    无需 Cython/MSVC。
    """
    _install_license_pyd(stage)
    source = stage / "yyzj" / "license.py"
    if source.exists():
        source.unlink()


def compile_sources_to_pyc(stage: Path) -> None:
    """deploy：把 staging 里所有 .py 编成同目录 sourceless .pyc，再删掉 .py。"""
    for src in sorted(stage.rglob("*.py")):
        if src.is_symlink():
            continue
        py_compile.compile(
            str(src), cfile=str(src.with_suffix(".pyc")),
            dfile=src.relative_to(stage).as_posix(), doraise=True,
        )
        src.unlink()


def rewrite_bat_entries(stage: Path) -> None:
    """deploy：bat 调用的 .py 入口改成 .pyc，配合源码删除。"""
    entries = ("scripts\\launch.py", "scripts\\machine_code.py", "scripts\\package.py", "run.py")
    for bat in sorted(stage.rglob("*.bat")):
        text = bat.read_text(encoding="utf-8", errors="replace")
        new = text
        for entry in entries:
            new = new.replace(entry, entry + "c")
        if new != text:
            bat.write_text(new, encoding="utf-8")


def build(mode: str, dry_run: bool = False) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = ROOT / "packages"
    out = out_dir / f"{mode}-yyzj-{stamp}.zip"

    if dry_run:
        ignore = _ignore_factory(mode)
        names = ignore(str(ROOT), [p.name for p in ROOT.iterdir()])
        kept = sorted(p.name for p in ROOT.iterdir() if p.name not in names)
        print(f"mode: {mode}")
        print(f"output: {out}")
        print(f"root entries kept ({len(kept)}): {', '.join(kept)}")
        return out

    _build_web()

    stage_root = Path(tempfile.mkdtemp(prefix=f"yyzj-package-{mode}-"))
    stage = stage_root / "stage"
    try:
        print("Staging files...")
        shutil.copytree(ROOT, stage, ignore=_ignore_factory(mode), symlinks=True)
        if mode != "maintainer":
            protect_authorization(stage)
        if mode == "deploy":
            compile_sources_to_pyc(stage)
            rewrite_bat_entries(stage)
        out_dir.mkdir(parents=True, exist_ok=True)
        print("Compressing...")
        _write_zip(stage, out)
        print(f"Package created: {out} ({out.stat().st_size} bytes)")
    finally:
        shutil.rmtree(stage_root, ignore_errors=True)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build yyzj deploy/maintainer package")
    parser.add_argument("mode", choices=("deploy", "maintainer"))
    parser.add_argument("--dry-run", action="store_true", help="print kept root entries, write nothing")
    args = parser.parse_args(argv)
    build(args.mode, dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
