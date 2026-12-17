# -*- coding: utf-8 -*-
"""无远程仓库协作：把已提交源码和 .git 打成一个可直接开发的 zip。"""
import subprocess
import zipfile
from datetime import datetime

import pytest

from scripts import git_package


def _git(repo, *args):
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def _make_repo(tmp_path):
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-b", "main", str(repo)], check=True,
                   capture_output=True)
    _git(repo, "config", "user.email", "dev@example.com")
    _git(repo, "config", "user.name", "Dev")
    (repo / ".gitignore").write_text(
        ".pixi/\nissuer/private.pem\npackages/\n", encoding="utf-8")
    (repo / "README.md").write_text("hello\n", encoding="utf-8")
    (repo / "issuer").mkdir()
    (repo / "issuer" / "public.pem").write_text("PUBLIC\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")
    return repo


def _extract(out, dest):
    dest.mkdir()
    with zipfile.ZipFile(out) as zf:
        zf.extractall(dest)
    return dest


def test_package_contains_clean_repo_with_history(tmp_path):
    repo = _make_repo(tmp_path)
    (repo / ".pixi").mkdir()
    (repo / ".pixi" / "local.txt").write_text("local", encoding="utf-8")
    (repo / "issuer" / "private.pem").write_text("SECRET", encoding="utf-8")

    out = git_package.package_repo(
        repo_root=repo, out_dir=tmp_path / "out",
        now=datetime(2026, 12, 17, 12, 0, 0),
    )
    assert out.name == "git-yyzj-20261217-120000.zip"
    with zipfile.ZipFile(out) as zf:
        names = set(zf.namelist())
    assert "README.md" in names and "issuer/public.pem" in names
    assert "issuer/private.pem" in names
    assert ".git/HEAD" in names and ".git/config" in names
    assert ".pixi/local.txt" not in names

    extracted = _extract(out, tmp_path / "unzipped")
    assert (extracted / "issuer" / "private.pem").read_text(encoding="utf-8") == "SECRET"
    assert _git(extracted, "status", "--porcelain") == ""
    assert _git(extracted, "rev-parse", "HEAD") == _git(repo, "rev-parse", "HEAD")
    assert _git(extracted, "branch", "--show-current") == "main"
    assert _git(extracted, "remote") == ""
    assert "D:/" not in (extracted / ".git" / "config").read_text(encoding="utf-8")


def test_package_rejects_dirty_worktree(tmp_path):
    repo = _make_repo(tmp_path)
    (repo / "README.md").write_text("changed\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="未提交"):
        git_package.package_repo(repo_root=repo, out_dir=tmp_path / "out")


def test_package_from_linked_worktree(tmp_path):
    repo = _make_repo(tmp_path)
    worktree = tmp_path / "wt"
    subprocess.run(["git", "-C", str(repo), "worktree", "add",
                    str(worktree), "-b", "feature"], check=True,
                   capture_output=True)
    (worktree / "issuer" / "private.pem").write_text("SECRET", encoding="utf-8")
    (worktree / "feature.txt").write_text("feature\n", encoding="utf-8")
    _git(worktree, "add", "feature.txt")
    _git(worktree, "commit", "-m", "feature")

    out = git_package.package_repo(repo_root=worktree, out_dir=tmp_path / "out")
    extracted = _extract(out, tmp_path / "unzipped")
    assert _git(extracted, "branch", "--show-current") == "feature"
    assert (extracted / "feature.txt").read_text(encoding="utf-8") == "feature\n"
    assert (extracted / "issuer" / "private.pem").read_text(encoding="utf-8") == "SECRET"
    assert _git(extracted, "status", "--porcelain") == ""
