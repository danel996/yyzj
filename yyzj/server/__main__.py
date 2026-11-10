"""python -m yyzj.server [--host 0.0.0.0] [--port 8000] [--no-ingest]"""
from __future__ import annotations

import argparse
import logging

import uvicorn

from yyzj.config import load_config
from yyzj.ingest.sources import SqlPollingSource
from yyzj.logs import setup_logging
from yyzj.server.app import create_app


def main(argv=None):
    cfg = load_config()
    setup_logging(cfg.var_dir, "serve")
    log = logging.getLogger("yyzj.server")
    ap = argparse.ArgumentParser(description="矿压预测 API + WebSocket 服务")
    ap.add_argument("--host", default=cfg.server.host)
    ap.add_argument("--port", type=int, default=cfg.server.port)
    ap.add_argument("--no-ingest", action="store_true", help="不轮询对方数据库")
    args = ap.parse_args(argv)
    if args.host not in ("127.0.0.1", "localhost"):
        print("注意：服务监听非本机地址，审核与设置接口无需登录，请仅在内网部署", flush=True)
    source = None if args.no_ingest else SqlPollingSource(cfg)
    log.info("启动服务：%s:%s，工作面 %s，数据源 %s，轮询间隔 %.1f s，日志目录 %s",
             args.host, args.port, cfg.face.id,
             f"{cfg.source.tag}（{cfg.source.url}）" if source is not None else "未接入",
             cfg.source.poll_seconds, cfg.var_dir / "logs")
    app = create_app(cfg, source)
    print(f"大屏 http://{args.host}:{args.port}/  接口文档 http://{args.host}:{args.port}/docs", flush=True)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info", ws_ping_interval=20)


if __name__ == "__main__":
    main()
