"""python -m yyzj.server [--host 0.0.0.0] [--port 8000] [--no-ingest]"""
from __future__ import annotations

import argparse

import uvicorn

from yyzj.config import load_config
from yyzj.ingest.sources import SqlPollingSource
from yyzj.server.app import create_app


def main(argv=None):
    cfg = load_config()
    ap = argparse.ArgumentParser(description="矿压预测 API + WebSocket 服务")
    ap.add_argument("--host", default=cfg.server.host)
    ap.add_argument("--port", type=int, default=cfg.server.port)
    ap.add_argument("--no-ingest", action="store_true", help="不轮询对方数据库")
    args = ap.parse_args(argv)
    if args.host not in ("127.0.0.1", "localhost"):
        print("注意：服务监听非本机地址，审核与设置接口无需登录，请仅在内网部署", flush=True)
    source = None if args.no_ingest else SqlPollingSource(cfg)
    app = create_app(cfg, source)
    print(f"大屏 http://{args.host}:{args.port}/  接口文档 http://{args.host}:{args.port}/docs", flush=True)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info", ws_ping_interval=20)


if __name__ == "__main__":
    main()
