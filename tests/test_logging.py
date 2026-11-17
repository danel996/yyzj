"""日志配置：落盘到 var/logs/、UTF-8 BOM、重复调用不重复添加 handler。"""
import logging

from yyzj.logs import _HANDLER_MARK, setup_logging

_BOM = b"\xef\xbb\xbf"


def _clear_handlers(root):
    for h in list(root.handlers):
        if getattr(h, _HANDLER_MARK, False):
            root.removeHandler(h)
            h.close()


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
        data = (tmp_path / "logs" / "serve.log").read_bytes()
        # Windows 记事本/VS Code 依赖 BOM 才能稳定按 UTF-8 打开
        assert data.startswith(_BOM)
        text = data.decode("utf-8-sig")
        assert "日志落盘测试" in text and "yyzj.test" in text
    finally:
        _clear_handlers(root)
        root.setLevel(old_level)


def test_log_file_bom_only_at_start_after_restart(tmp_path):
    root = logging.getLogger()
    old_level = root.level
    try:
        setup_logging(tmp_path, "serve", level="INFO")
        logging.getLogger("yyzj.test").info("第一批")
        # 模拟进程重启：关掉旧 handler 后重新配置，追加到已有文件
        _clear_handlers(root)
        setup_logging(tmp_path, "serve", level="INFO")
        logging.getLogger("yyzj.test").info("第二批")
        for h in root.handlers:
            h.flush()
        data = (tmp_path / "logs" / "serve.log").read_bytes()
        assert data.startswith(_BOM)
        assert data.count(_BOM) == 1, "追加时不应在文件中间重复写 BOM"
        text = data.decode("utf-8-sig")
        assert "第一批" in text and "第二批" in text
    finally:
        _clear_handlers(root)
        root.setLevel(old_level)
