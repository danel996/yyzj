"""POST /opc/minutes：xlsx 只补热力图证据，不改刀表。"""
from io import BytesIO
from pathlib import Path

import pandas as pd
from fastapi.testclient import TestClient

from tests._util import load_test_config
from yyzj.server.app import create_app
from yyzj.server.opc_import import _columns


def _xlsx(rows: list[list[object]], n: int = 4) -> bytes:
    frame = pd.DataFrame(rows, columns=_columns(n))
    buf = BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        frame.to_excel(writer, index=False, sheet_name="minutes")
        writer.close()
    return buf.getvalue()


def test_opc_minutes_backfill_api(tmp_path: Path):
    cfg = load_test_config(tmp_path, n_supports=4)
    face = cfg.face.id
    with TestClient(create_app(cfg, background=False, store=cfg.store)) as client:
        before = client.app.state.svc.db.max_cut(face)
        payload = _xlsx([
            ["2026-12-10T03:25:45", 30, 31, 32, 33, 34, 35, 36, 37],
            ["2026-12-10 03:26:00", 30.1, 31.1, 32.1, 33.1, 34.1, 35.1, 36.1, 37.1],
        ])
        res = client.post(
            "/api/v1/opc/minutes", params={"face": face},
            files={"file": ("backfill.xlsx", payload,
                            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
        assert res.status_code == 200
        assert res.json() == {"face": face, "imported": 2,
                              "first": "2026-12-10 03:25:00",
                              "last": "2026-12-10 03:26:00"}

        got = client.get("/api/v1/opc/minutes", params={
            "face": face, "start": "2026-12-10 03:25:00", "end": "2026-12-10 03:26:00",
        }).json()["items"]
        assert [r["minute"] for r in got] == ["2026-12-10 03:25:00", "2026-12-10 03:26:00"]
        assert got[0]["left"] == [30.0, 31.0, 32.0, 33.0]
        assert client.app.state.svc.db.max_cut(face) == before  # 不写 cuts

        template = client.get("/api/v1/opc/minutes/template", params={"face": face})
        assert template.status_code == 200
        assert len(pd.read_excel(BytesIO(template.content))) == 1

        bad = _xlsx([["2026-12-10 03:27:00", 1, 2, None, None, 1, 2, 3, 4]])
        res = client.post(
            "/api/v1/opc/minutes", params={"face": face},
            files={"file": ("bad.xlsx", bad,
                            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
        assert res.status_code == 200  # 空单元格是合法的 null

        frame = pd.DataFrame([["2026-12-10 03:28:00", 1, 2]])
        bad_buf = BytesIO()
        with pd.ExcelWriter(bad_buf, engine="openpyxl") as writer:
            frame.to_excel(writer, index=False, sheet_name="minutes")
            writer.close()
        res = client.post(
            "/api/v1/opc/minutes", params={"face": face},
            files={"file": ("bad.xlsx", bad_buf.getvalue(),
                            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
        assert res.status_code == 422
