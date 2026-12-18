# -*- coding: utf-8 -*-
"""Build field deployment / standalone issuer zip packages.

    python scripts/package.py deploy|issuer [--dry-run]

deploy : 现场交付包。排除 .pixi/、.git*、根 README/元文档、tests/、
         docs/ 中除现场人员.md、现场与Mock运行.md外的全部文档、所有
         node_modules/、web/ 下除 dist/ 外的全部与 dist 下 *.gz、scripts/accept_*.py /
         split_*.py / package.py / build_packages.py / git_package.py / machine_code.py、根 build-packages.bat / git-package.bat 与
         requirements.txt、datas 中的原始总表（仅保留历史表与 mock 回放表）、
         根 tools/ 与 issuer/、整个 algorithms/；recognizers/ 裁到最小文件集。
         Nuitka 单 pyd 从 build/nuitka-yyzj/ 复制到包根，yyzj/ 整个丢弃，pyd 与
         integrity_manifest.json 同级放在包根；独立机器码 exe 从 build/machine-code-exe/
         复制到包根（不依赖 Python/pixi）；其余 .py 编成 sourceless .pyc 并改写 .bat
         入口，托盘入口改为包根的 yyzj-tray.exe（不依赖 pythonw 路径）。打 deploy 前须先运行
         tools\build-yyzj-nuitka.bat 与 tools\build-machine-code-exe.bat；
         授权闸门保持启用。
issuer : 独立授权包。只打 build/issuer-exe/yyzj-issuer.exe（Nuitka 单文件，
         私钥编译时内嵌；zip 内无 bat、无脚本、无 pem、无业务代码、无 .pyd），
         按密件交付。

deploy 打包前会运行 `npm run build` 重建 web/dist；issuer 模式不构建前端。
输出：packages/{mode}-yyzj-YYYYMMDD-HHMMSS.zip
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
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
# `.codex` / `.dsh` / `.omp` / `.workbuddy` 是本机工作流数据（.workbuddy 含工作日志与记忆），
# `.codegraph` 是本机代码索引（约 300 MB）；`openspec` 是需求/变更文档，
# `skills-lock.json` 是技能锁文件，均不随包发布。
ALWAYS_EXCLUDE = {"var", "config", ".venv", "packages", "build", ".pytest_cache", ".reasonix", ".git",
                  "__pycache__", ".code-review-graph", ".claude", ".opencode", ".agents",
                  ".comet", ".codegraph", ".codex", ".worktrees", ".dsh", ".omp", "openspec",
                  ".superpowers", ".workbuddy"}
ALWAYS_EXCLUDE_FILES = {"skills-lock.json"}
# deploy 额外排除：测试、元文档、scripts 下的现场无关脚本。
DEPLOY_ROOT_EXCLUDE_FILES = {"todo.md", "claude.md", "changelog.md", "agents.md",
                             "agents.local.md", "readme.md", "requirements.txt",
                             ".gitattributes", ".gitignore", "build-packages.bat",
                             "git-package.bat"}
DEPLOY_SCRIPT_PREFIXES = ("accept_", "split_")
# 开发/打包专用脚本不进 deploy（launch.py 现场运行必需，保留；machine_code.py 已编进独立 exe）。
DEPLOY_SCRIPT_EXCLUDE = {"package.py", "build_packages.py", "git_package.py", "machine_code.py"}
TRAY_EXE = "yyzj-tray.exe"
# datas 里仅作拆分生成源的原始总表不进现场包；历史表与 mock 回放表保留。
DEPLOY_DATAS_EXCLUDE = {"40108工作面矿压数据_左前立柱.xlsx",
                        "40109总推进距离矿压数据.xlsx"}
# deploy 只带现场与 mock 运行需要看的两份文档（放 docs/ 目录）。
DEPLOY_DOCS_KEEP = {"现场人员.md", "现场与Mock运行.md"}
# deploy 时 recognizers/<id>/ 只需这些物理文件：
#   - plugin.py / train.py：发现靠扫描物理 plugin.py、trainable 靠物理 train.py；
#     真正的实现已编进 Nuitka pyd（见 build-yyzj-nuitka.bat）。
#   - model.joblib / meta.json：内置识别模型，运行时按物理路径读取。
# 其余 .py/.pyc/README 等一律不打进 deploy 包。
DEPLOY_RECOGNIZER_KEEP = {"plugin.py", "train.py", "model.joblib", "meta.json"}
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


def _deploy_ignore(dir_path: str, names: list[str]) -> set[str]:
    """deploy 打包排除规则（仅 deploy 使用；issuer 模式只打包单个 exe）。"""
    base = Path(dir_path)
    ignored: set[str] = set()
    for name in names:
        # 外部参考目录通常是符号链接；打包时一律不跟随、不复制。
        if (Path(dir_path) / name).is_symlink():
            ignored.add(name)
        elif name in ALWAYS_EXCLUDE or name in ALWAYS_EXCLUDE_FILES:
            ignored.add(name)
        elif name == "node_modules":
            ignored.add(name)
        elif base == ROOT / "docs" and name not in DEPLOY_DOCS_KEEP:
            ignored.add(name)
        elif base == ROOT / "web" and name != "dist":
            ignored.add(name)  # web 只保留 dist
        elif base == ROOT and name == "tests":
            ignored.add(name)
        elif base == ROOT and name.lower() in DEPLOY_ROOT_EXCLUDE_FILES:
            ignored.add(name)
        elif (base == ROOT / "scripts" and name.endswith(".py")
              and (name.startswith(DEPLOY_SCRIPT_PREFIXES)
                   or name in DEPLOY_SCRIPT_EXCLUDE)):
            ignored.add(name)
        elif base == ROOT / "datas" and name in DEPLOY_DATAS_EXCLUDE:
            ignored.add(name)
        elif (base.is_relative_to(ROOT / "web" / "dist")
              and name.endswith(".gz")):
            # serve 用动态 gzip，不读取 vite 生成的 .gz 预压缩副本。
            ignored.add(name)
        elif base == ROOT and name == "algorithms":
            # yyzj + recognizers + algorithms 三者都已编进 Nuitka pyd；
            # 运行期模型在 var/，algorithms/ 源码目录整包丢弃。
            ignored.add(name)
        elif (base.parent == ROOT / "recognizers"
              and name not in DEPLOY_RECOGNIZER_KEEP):
            # 识别器目录只留发现标记与内置模型；其余源码已在 pyd。
            ignored.add(name)
        elif name in ("tools", "issuer") and base == ROOT:
            # 只排除根 tools/ 与 issuer/；site-packages 里的 tools/ 是依赖目录，必须保留。
            ignored.add(name)
        elif _excluded_by_algorithm(base, name):
            ignored.add(name)
        elif name == ".pixi":
            # .pixi 体积约 2 GB，不打包；现场与测试人员自行 pixi install。
            # 子目录（如 algorithms/lightgbm/.pixi）也是各算法的开发环境，同样排除。
            ignored.add(name)
    return ignored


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


def install_nuitka_pyd(stage: Path) -> None:
    """deploy：用 build/nuitka-yyzj/ 的单个 Nuitka pyd 替换整个 yyzj/ 源码目录。

    pyd 与校验清单位于包根同级；yyzj/ 目录整个删除（代码已在 pyd 内）。
    """
    built = ROOT / "build" / "nuitka-yyzj"
    pyds = sorted(built.glob("yyzj*.pyd"))
    if not pyds:
        raise RuntimeError(
            f"缺少 Nuitka 产物 {built}\\yyzj*.pyd，请先运行 tools\\build-yyzj-nuitka.bat"
        )
    if len(pyds) != 1:
        raise RuntimeError(f"{built} 下发现多个 yyzj*.pyd：{', '.join(p.name for p in pyds)}")

    target = stage / "yyzj"
    if target.is_dir():
        shutil.rmtree(target)
    dest = stage / pyds[0].name
    shutil.copy(pyds[0], dest)
    manifest = {dest.name: hashlib.sha256(dest.read_bytes()).hexdigest()}
    (stage / "integrity_manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8"
    )


def install_machine_code_exe(stage: Path) -> None:
    """deploy：把独立机器码 exe 放到包根；现场双击即可取机器码，无需 Python/pixi。"""
    exe = ROOT / "build" / "machine-code-exe" / "yyzj-machine-code.exe"
    if not exe.is_file():
        raise RuntimeError(
            f"缺少独立机器码程序 exe {exe}；请先运行 tools\\build-machine-code-exe.bat"
            "（直接双击 build-packages.bat 会自动编译并打包）"
        )
    shutil.copy2(exe, stage / exe.name)


def install_tray_exe(stage: Path) -> None:
    """deploy：把托盘启动器 exe 放到包根，现场双击即可启动，不依赖 bat/pythonw 路径。"""
    exe = ROOT / "build" / "tray-exe" / TRAY_EXE
    if not exe.is_file():
        raise RuntimeError(
            f"缺少托盘启动器 exe {exe}；请先运行 tools\\build-yyzj-tray.bat"
            "（直接双击 build-packages.bat 会自动编译并打包）"
        )
    shutil.copy2(exe, stage / exe.name)


def _is_recognizer_marker(src: Path, stage: Path) -> bool:
    """识别器目录里的 plugin.py/train.py 必须留物理文件：发现/可训练判定靠 is_file()。

    实现已在 Nuitka pyd 内，这里保留的 .py 只是"存在性开关"，不参与执行。
    """
    return (src.parent.parent == stage / "recognizers" and
            src.name in ("plugin.py", "train.py"))


def compile_sources_to_pyc(stage: Path) -> None:
    """deploy：把 staging 里所有 .py 编成同目录 sourceless .pyc，再删掉 .py。

    识别器标记文件（plugin.py / train.py）例外，保持物理存在。
    """
    for src in sorted(stage.rglob("*.py")):
        if src.is_symlink() or _is_recognizer_marker(src, stage):
            continue
        py_compile.compile(
            str(src), cfile=str(src.with_suffix(".pyc")),
            dfile=src.relative_to(stage).as_posix(), doraise=True,
        )
        src.unlink()


def rewrite_bat_entries(stage: Path) -> None:
    """deploy：bat/vbs 的 .py 入口改成 .pyc；托盘入口改用包根 yyzj-tray.exe。"""
    entries = ("scripts\\launch.py", "scripts\\serve_tray.py", "run.py")
    for bat in sorted([*stage.rglob("*.bat"), *stage.rglob("*.vbs")]):
        text = bat.read_text(encoding="utf-8", errors="replace")
        new = text
        for entry in entries:
            new = new.replace(entry, entry + "c")
        if bat.name.lower() == "serve.bat":
            new = new.replace(
                'start "" "%PYW%" scripts\\serve_tray.pyc %*',
                'start "" "%~dp0' + TRAY_EXE + '" %*',
            )
        elif bat.name.lower() == "serve.vbs":
            new = new.replace(
                'cmd = Q(pyw) & " " & Q(entry)',
                'cmd = Q(root & "\\' + TRAY_EXE + '")',
            )
        if new != text:
            bat.write_text(new, encoding="utf-8")


def _issuer_exe_path() -> Path:
    return ROOT / "build" / "issuer-exe" / "yyzj-issuer.exe"


def _build_issuer(out: Path, dry_run: bool = False) -> Path:
    exe = _issuer_exe_path()
    if dry_run:
        print("mode: issuer")
        print(f"output: {out}")
        print(f"issuer entries kept (1): {exe.name}")
        print(f"issuer exe: {exe} ({'present' if exe.is_file() else 'MISSING'})")
        return out
    if not exe.is_file():
        raise RuntimeError(
            f"缺少独立授权程序 exe {exe}；请先运行 tools\\build-issuer-exe.bat"
            "（直接双击 build-packages.bat 会自动编译并打包）"
        )

    stage_root = Path(tempfile.mkdtemp(prefix="yyzj-package-issuer-"))
    stage = stage_root / "stage"
    stage.mkdir(parents=True)
    try:
        print("Staging issuer exe...")
        shutil.copy2(exe, stage / exe.name)
        out.parent.mkdir(parents=True, exist_ok=True)
        print("Compressing...")
        _write_zip(stage, out)
        print(f"Package created: {out} ({out.stat().st_size} bytes)")
    finally:
        shutil.rmtree(stage_root, ignore_errors=True)
    return out


def build(mode: str, dry_run: bool = False) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = ROOT / "packages"
    out = out_dir / f"{mode}-yyzj-{stamp}.zip"

    if mode == "issuer":
        return _build_issuer(out, dry_run)

    if dry_run:
        ignore = _deploy_ignore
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
        shutil.copytree(ROOT, stage, ignore=_deploy_ignore, symlinks=True)
        if mode == "deploy":
            install_nuitka_pyd(stage)
            install_machine_code_exe(stage)
            install_tray_exe(stage)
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
    parser = argparse.ArgumentParser(description="Build yyzj deploy/issuer package")
    parser.add_argument("mode", choices=("deploy", "issuer"))
    parser.add_argument("--dry-run", action="store_true", help="print kept root entries, write nothing")
    args = parser.parse_args(argv)
    build(args.mode, dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
