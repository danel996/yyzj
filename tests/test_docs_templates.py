# -*- coding: utf-8 -*-
"""文档模板校验：审计字段与 issue 命令不得和脚本漂移。"""
import re
from pathlib import Path

DOCS = Path(__file__).resolve().parent.parent / "docs"
ROLE_DOC = DOCS / "开发维护人员.md"


def _fields(line: str) -> list[str]:
    return [part.strip() for part in line.strip().strip("|").split("|") if part.strip()]


def test_audit_table_matches_copyable_template():
    text = ROLE_DOC.read_text(encoding="utf-8")
    table = next(line for line in text.splitlines()
                 if line.startswith("| 时间(+08:00) | 操作 |"))
    template = next(line for line in text.splitlines()
                    if line.startswith("时间(+08:00) | 操作 |"))
    assert _fields(table) == _fields(template)


def test_audit_template_rows_have_same_field_count():
    rows = [line for line in ROLE_DOC.read_text(encoding="utf-8").splitlines()
            if line.startswith("YYYY-MM-DD HH:MM +08:00 |")]
    assert len(rows) == 6
    expected = len(_fields(rows[0]))
    assert expected == 10
    assert all(len(_fields(row)) == expected for row in rows)


def test_issue_command_matches_named_args():
    text = ROLE_DOC.read_text(encoding="utf-8")
    assert r"issuer\license-tool.bat issue --machine <机器码> --out serial.txt" in text
    assert not re.search(r"license-tool\.bat\s+issue\s+YYZJ-MC-", text)


def test_internal_doc_links_exist():
    for doc in DOCS.glob("*.md"):
        text = doc.read_text(encoding="utf-8")
        for link in re.findall(r"\]\(([^)]+)\)", text):
            if link.startswith("http") or "#" in link:
                continue
            assert (doc.parent / link).exists(), f"{doc.name}: {link}"
