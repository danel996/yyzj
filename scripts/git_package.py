# -*- coding: utf-8 -*-
"""把当前分支的已提交源码和完整 git 历史打成协同开发包。

    python scripts/git_package.py

没有远程仓库时，把 packages/git-yyzj-*.zip 发给其他开发人员；对方解压后
直接得到带 .git 的独立仓库，可照常提交、建分支，再把 git bundle / patch
或改好的仓库传回。只打当前分支已提交内容（要求工作区干净），不含 .pixi
等忽略文件与未跟踪文件；issuer/private.pem 例外，会一并打入（git 忽略它，
对方仓库状态仍干净），按密件保管和传递。
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.package import _write_zip


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or f"exit {result.returncode}"
        raise RuntimeError(f"git {' '.join(args)} 失败：{detail}")
    return result.stdout.strip()


def _require_clean(repo: Path) -> None:
    if _git(repo, "status", "--porcelain", "--untracked-files=normal"):
        raise RuntimeError("工作区有未提交改动或未跟踪文件，请先提交或清理后再打包")


def package_repo(repo_root: Path | None = None, out_dir: Path | None = None,
                 now: datetime | None = None) -> Path:
    repo = (repo_root or ROOT).resolve()
    _require_clean(repo)
    branch = _git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    if branch == "HEAD":
        raise RuntimeError("当前处于分离 HEAD，请切换到分支后再打包")
    commit = _git(repo, "rev-parse", "--short", "HEAD")
    common_raw = _git(repo, "rev-parse", "--git-common-dir")
    common = Path(common_raw)
    if not common.is_absolute():
        common = (repo / common).resolve()
    private_key = repo / "issuer" / "private.pem"
    if not private_key.is_file():
        raise RuntimeError("缺少 issuer\\private.pem，无法打入协同源码包")

    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    out = (out_dir or repo / "packages") / f"git-yyzj-{stamp}.zip"
    out.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="yyzj-git-package-") as td:
        stage = Path(td) / "repo"
        result = subprocess.run(
            ["git", "clone", "--no-local", "--single-branch", "--branch", branch,
             str(common), str(stage)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        if result.returncode != 0:
            detail = result.stderr.strip() or result.stdout.strip()
            raise RuntimeError(f"git clone 失败：{detail}")
        _git(stage, "remote", "remove", "origin")
        # 清掉 clone 写入的源仓库路径等信息，避免把本机目录带进分发包。
        _git(stage, "reflog", "expire", "--expire=now", "--all")
        for name in ("FETCH_HEAD", "ORIG_HEAD"):
            extra = stage / ".git" / name
            if extra.exists():
                extra.unlink()
        shutil.copy2(private_key, stage / "issuer" / "private.pem")
        _write_zip(stage, out)

    print(f"Git package created: {out} ({out.stat().st_size} bytes)")
    print(f"branch: {branch}  commit: {commit}")
    print(f"sha256: {hashlib.sha256(out.read_bytes()).hexdigest()}")
    return out


def main() -> int:
    try:
        package_repo()
    except RuntimeError as exc:
        print(f"打包失败：{exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
