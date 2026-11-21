"""日志配置：落盘到 var/logs/、UTF-8 BOM、重复调用不重复添加 handler、不写项目绝对路径。"""
import logging

from yyzj.logs import (_HANDLER_MARK, PROJECT_ROOT, RelativePathFormatter,
                       setup_logging, strip_project_path)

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


def test_strip_project_path_makes_paths_relative():
    """日志里不写项目绝对路径：消息、堆栈、正/反斜杠、大小写都要截断。"""
    logs = PROJECT_ROOT / "var" / "logs" / "serve.log"
    assert strip_project_path(str(logs)) == r"var\logs\serve.log"
    assert strip_project_path(logs.as_posix()) == "var/logs/serve.log"
    # 本地库/模型这类 Path 塞进 f-string 的形式
    assert strip_project_path(f"本地库 {PROJECT_ROOT / 'var' / 'faces' / 'f1' / 'yyzj.db'}") \
        == r"本地库 var\faces\f1\yyzj.db"
    # 堆栈里的 File "…"，引号和行号保持原样
    tb = (f'  File "{PROJECT_ROOT / "yyzj" / "ingest" / "opcua" / "loop.py"}", '
          f'line 750, in opcua_face_loop')
    assert strip_project_path(tb) == r'  File "yyzj\ingest\opcua\loop.py", line 750, in opcua_face_loop'
    # 大小写不敏感（Windows 路径）
    assert strip_project_path(str(logs).upper()) == r"VAR\LOGS\SERVE.LOG"
    # 项目根目录本身写成 “.”
    assert strip_project_path(f"根目录 {PROJECT_ROOT}") == "根目录 ."
    # 别的机器的绝对路径原样保留：不是这个项目就不该乱改
    assert strip_project_path(r"D:\other\yyzj\x.py") == r"D:\other\yyzj\x.py"
    assert strip_project_path("") == ""


def test_log_formatter_rewrites_message_and_traceback():
    """真实格式化路径：消息里的路径与异常堆栈里的文件名都不留项目根目录。"""
    formatter = RelativePathFormatter("%(levelname)s %(message)s")
    env_file = PROJECT_ROOT / "var" / "faces" / "f1" / "yyzj.db"
    record = logging.LogRecord("yyzj.test", logging.INFO, __file__, 1,
                               "本地库 %s", (env_file,), None)
    assert str(PROJECT_ROOT) not in formatter.format(record)
    assert r"var\faces\f1\yyzj.db" in formatter.format(record)

    try:
        raise ValueError("boom")
    except ValueError:
        import sys
        record = logging.LogRecord("yyzj.test", logging.ERROR, __file__, 1,
                                   f"读取失败 {env_file}", None, sys.exc_info())
    text = formatter.format(record)
    assert str(PROJECT_ROOT) not in text
    assert "ValueError: boom" in text
    assert r"tests\test_logging.py" in text


def test_file_log_does_not_contain_project_root(tmp_path):
    """落盘日志同样不含项目根目录（现场日志会被截图、贴工单）。"""
    root = logging.getLogger()
    old_level = root.level
    try:
        setup_logging(tmp_path, "serve", level="INFO")
        logging.getLogger("yyzj.test").info("本地库 %s", PROJECT_ROOT / "var" / "faces" / "yyzj.db")
        for h in root.handlers:
            h.flush()
        text = (tmp_path / "logs" / "serve.log").read_text(encoding="utf-8-sig")
        assert str(PROJECT_ROOT) not in text
        assert "var\\faces\\yyzj.db" in text
    finally:
        _clear_handlers(root)
        root.setLevel(old_level)
