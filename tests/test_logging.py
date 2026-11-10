"""日志配置：落盘到 var/logs/、重复调用不重复添加 handler。"""
import logging

from yyzj.logs import _HANDLER_MARK, setup_logging


def test_setup_logging_writes_file_and_is_idempotent(tmp_path):
    root = logging.getLogger()
    old_level = root.level
    try:
        setup_logging(tmp_path, "serve", level="INFO")
        setup_logging(tmp_path, "serve", level="INFO")
        handlers = [h for h in root.handlers if getattr(h, _HANDLER_MARK, False)]
        assert len(handlers) == 2, "只应有一个文件 handler 和一个控制台 handler"

        logging.getLogger("yyzj.test").info("日志落盘测试")
        for h in handlers:
            h.flush()
        text = (tmp_path / "logs" / "serve.log").read_text(encoding="utf-8")
        assert "日志落盘测试" in text and "yyzj.test" in text
    finally:
        for h in list(root.handlers):
            if getattr(h, _HANDLER_MARK, False):
                root.removeHandler(h)
                h.close()
        root.setLevel(old_level)
