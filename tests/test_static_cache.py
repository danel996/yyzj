"""静态资源交付：带 hash 的资源长缓存、入口 HTML 复用校验、响应压缩。"""
from fastapi.testclient import TestClient

from tests._util import load_test_config
from yyzj.server.app import create_app


def _client(tmp_path):
    cfg = load_test_config(tmp_path, overrides={"base_dir": tmp_path})
    dist = tmp_path / "web" / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html><body>" + "x" * 4096 + "</body></html>", encoding="utf-8")
    (dist / "assets" / "app-abc123.js").write_text("console.log('x');\n" * 200, encoding="utf-8")
    return TestClient(create_app(cfg, background=False, store=cfg.store))


def test_static_asset_is_cached_and_gzipped(tmp_path):
    with _client(tmp_path) as client:
        r = client.get("/assets/app-abc123.js", headers={"Accept-Encoding": "gzip"})
        assert r.status_code == 200
        assert "immutable" in r.headers["cache-control"]
        assert r.headers.get("content-encoding") == "gzip"
        assert "accept-encoding" in r.headers.get("vary", "").lower()


def test_spa_entry_revalidates_every_time(tmp_path):
    with _client(tmp_path) as client:
        r = client.get("/faces/40109")
        assert r.status_code == 200
        assert r.headers["cache-control"] == "no-cache"
        assert r.headers["content-type"].startswith("text/html")


def test_api_responses_are_not_marked_cacheable(tmp_path):
    with _client(tmp_path) as client:
        r = client.get("/api/v1/healthz")
        assert r.status_code == 200
        assert "cache-control" not in r.headers
