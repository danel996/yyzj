"""每面业务库：结构不一致时明确报错，不做自动迁移。"""
import sqlite3

import pytest

from yyzj.storage.db import Db


def test_structure_mismatch_raises_clear_error(tmp_path):
    path = tmp_path / "f.db"
    with sqlite3.connect(path) as c:
        c.execute("CREATE TABLE cuts (face_id TEXT)")
    with pytest.raises(RuntimeError, match="业务库结构与程序不一致"):
        Db(path)


def test_new_db_is_created_with_current_schema(tmp_path):
    path = tmp_path / "f.db"
    db = Db(path)
    db.put_settings({"a": 1})
    assert db.get_settings({"a": 0}) == {"a": 1}
    Db(path)                       # 再次打开：结构一致，正常使用
