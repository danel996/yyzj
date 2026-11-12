"""python -m yyzj.server [--host 0.0.0.0] [--port 8000] [--no-ingest]"""
from __future__ import annotations

import argparse
import logging

import uvicorn

from yyzj.config import load_config
from yyzj.logs import setup_logging
from yyzj.server.app import create_app


def main(argv=None):
    # 先用不要求 profile 的全局配置取 host/port 默认值；解析参数后再加载 profile。
    base = load_config(require_profiles=False)
    ap = argparse.ArgumentParser(description="矿压预测 API + WebSocket 服务")
    ap.add_argument("--host", default=base.server.host)
    ap.add_argument("--port", type=int, default=base.server.port)
    ap.add_argument("--faces-dir", default=None, help="工作面 profile 目录")
    ap.add_argument("--opc-mode", choices=["all", "active"], default=None,
                    help="all=启动时连接所有工作面；active=只连接当前工作面，切换时自动换连")
    ap.add_argument("--no-ingest", action="store_true", help="不启动任何数据接入")
    args = ap.parse_args(argv)
    cfg = load_config(faces_dir=args.faces_dir)
    if args.opc_mode:
        cfg.app.opc_mode = args.opc_mode
    setup_logging(cfg.var_dir, "serve")
    log = logging.getLogger("yyzj.server")
    if args.host not in ("127.0.0.1", "localhost"):
        print("注意：服务监听非本机地址，审核与设置接口无需登录，请仅在内网部署", flush=True)
    log.info("启动服务：%s:%s，默认工作面 %s，工作面 %s，OPC 模式 %s，日志目录 %s",
             args.host, args.port, cfg.app.default_face, ", ".join(cfg.face_ids),
             cfg.app.opc_mode, cfg.var_dir / "logs")
    app = create_app(cfg, background=True, no_ingest=args.no_ingest)
    print(f"大屏 http://{args.host}:{args.port}/  接口文档 http://{args.host}:{args.port}/docs", flush=True)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info", ws_ping_interval=20)


if __name__ == "__main__":
    main()
