"""python -m yyzj.server [--host 0.0.0.0] [--port 8000] [--no-ingest]"""
from __future__ import annotations

import argparse
import logging
import socket

import uvicorn

from yyzj.config import load_config
from yyzj.config_store import ConfigStore
from yyzj.logs import setup_logging
from yyzj.server.app import create_app


def _port_available(host: str, port: int) -> bool:
    """启动前探测端口；避免 app 完成初始化、拉起 trainer 后才在 bind 阶段报错。

    用 connect 而不是 bind 探测：Windows 上 SO_REUSEADDR 允许两个监听套接字
    同时 bind 同一端口，而重启瞬间旧连接可能处于 TIME_WAIT；直接 bind 会把
    “旧进程刚退出、端口正在释放”误判为端口被占用。connect 只判断是否有进程
    真正在接受连接。
    """
    probe_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    family = socket.AF_INET6 if ":" in probe_host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        try:
            sock.connect((probe_host, int(port)))
        except OSError:
            return True
    return False


def main(argv=None):
    ap = argparse.ArgumentParser(description="矿压预测 API + WebSocket 服务")
    ap.add_argument("--config-db", default=None, help="中心配置库路径")
    ap.add_argument("--host", default=None)
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--opc-mode", choices=["all", "active"], default=None,
                    help="all=启动时连接所有工作面；active=只连接当前工作面，切换时自动换连")
    ap.add_argument("--no-ingest", action="store_true", help="不启动任何数据接入")
    args = ap.parse_args(argv)
    store = ConfigStore(args.config_db)
    cfg = load_config(store=store)
    host = args.host or cfg.server.host
    port = args.port or cfg.server.port
    if args.opc_mode:
        cfg.app.opc_mode = args.opc_mode
    if not _port_available(host, port):
        display_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
        print(f"[ERROR] 端口 {port} 已被占用，serve 未启动。", flush=True)
        print(f"        如果页面 http://{display_host}:{port}/ 还能打开，请直接使用现有服务；", flush=True)
        print("        需要重启请在页面右上角点“重启 serve”，不要重复运行 serve.bat。", flush=True)
        print(f"        查看占用进程：netstat -ano | findstr :{port}", flush=True)
        print(f"        或改用其他端口：serve.bat --port {int(port) + 1}", flush=True)
        return 1
    setup_logging(cfg.var_dir, "serve")
    log = logging.getLogger("yyzj.server")
    if host not in ("127.0.0.1", "localhost"):
        print("注意：服务监听非本机地址，审核与设置接口无需登录，请仅在内网部署", flush=True)
    log.info("启动服务：%s:%s，默认工作面 %s，工作面 %s，OPC 模式 %s，日志目录 %s",
             host, port, cfg.app.default_face, ", ".join(cfg.face_ids),
             cfg.app.opc_mode, cfg.var_dir / "logs")
    app = create_app(cfg, background=True, no_ingest=args.no_ingest, store=store)
    print(f"大屏 http://{host}:{port}/  接口文档 http://{host}:{port}/docs", flush=True)
    server = uvicorn.Server(uvicorn.Config(
        app, host=host, port=port, log_level="info",
        ws_ping_interval=20, timeout_graceful_shutdown=10,
    ))
    app.state.uvicorn_server = server
    server.run()
    if getattr(app.state, "restart_requested", False):
        print("收到重启请求，退出码 75；由 serve.bat 守护重启。", flush=True)
        return 75
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
