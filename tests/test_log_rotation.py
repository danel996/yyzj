"""日志轮转与 trainer 控制台输出开关。"""
import logging

from yyzj import logs
from yyzj.server.processes import rotate_log


def test_rotate_log_shifts_backups_only_when_large(tmp_path):
    path = tmp_path / "trainer-child.log"
    path.write_bytes(b"a" * 10)
    assert rotate_log(path, max_bytes=100) is False and path.read_bytes() == b"a" * 10
    for tag in (b"1", b"2", b"3", b"4"):          # 连续四次超限：最多保留 3 份备份
        path.write_bytes(tag * 200)
        assert rotate_log(path, max_bytes=100, backups=3) is True
        assert not path.exists()
    assert (tmp_path / "trainer-child.log.1").read_bytes() == b"4" * 200
    assert (tmp_path / "trainer-child.log.3").read_bytes() == b"2" * 200
    assert not (tmp_path / "trainer-child.log.4").exists()


def _fresh_logging(tmp_path, monkeypatch, *, file, no_console):
    root = logging.getLogger()
    saved = list(root.handlers)
    root.handlers = [h for h in root.handlers if not getattr(h, logs._HANDLER_MARK, False)]
    if no_console:
        monkeypatch.setenv(logs.NO_CONSOLE_ENV, "1")
    else:
        monkeypatch.delenv(logs.NO_CONSOLE_ENV, raising=False)
    try:
        logs.setup_logging(tmp_path, "t", file=file)
        added = [h for h in root.handlers if getattr(h, logs._HANDLER_MARK, False)]
        return [type(h).__name__ for h in added]
    finally:
        for h in root.handlers:
            if h not in saved:
                h.close()
        root.handlers = saved


def test_console_handler_skipped_only_for_redirected_trainer(tmp_path, monkeypatch):
    # trainer 守护（有自己的轮转文件、控制台被重定向）：不再写控制台
    assert "StreamHandler" not in _fresh_logging(tmp_path, monkeypatch, file=True, no_console=True)
    # 并行训练 worker（file=False）继承了环境变量，也必须保留控制台输出
    assert "StreamHandler" in _fresh_logging(tmp_path, monkeypatch, file=False, no_console=True)
    # 普通 serve：照常有控制台
    assert "StreamHandler" in _fresh_logging(tmp_path, monkeypatch, file=True, no_console=False)
