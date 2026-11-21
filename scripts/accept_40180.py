"""40180 标定验收：真实启动 serve 与 mock，跑完暂停、标定、恢复和停机段。

默认流程（总时限 30 分钟）：
1. 启动 serve，创建 40180 演示面；
2. 重启 serve 加载工作面，导入 800 刀历史，bootstrap 只训练 LightGBM；
3. 停止 serve，启动 mock 从 801 回放到 900 后暂停；
4. 启动 serve，确认库内末刀仍为 800，标定第 900 刀；
5. 写 demo/resume，回放 901-950，再写 50 个 2.5 MPa 停机间隔；
6. 校验数据库、热力图和日志，写 report.json / report.md。

    .pixi\\envs\\default\\python.exe scripts\\accept_40180.py
    .pixi\\envs\\default\\python.exe scripts\\accept_40180.py --dry-run
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import socket
import sqlite3
import subprocess
import sys
import time
import traceback
from datetime import datetime, timedelta
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
PY = ROOT / ".pixi" / "envs" / "default" / "python.exe"
HISTORY = ROOT / "datas" / "40180历史_1-800刀.xlsx"
FACE_NAME = "40180 验收"
RECOGNIZER = "40180-20261121"
MOCK_ENDPOINT = "opc.tcp://127.0.0.1:40180"
MOCK_PORT = 40180
HISTORY_CUTS = 800
ANCHOR_CUT = 900
STOP_CUT = 950
FAULT_END = 1000
DEFAULT_TIMEOUT = 30 * 60
DEFAULT_HOLD = 5.0
TOTAL_REPLAY = 200  # 801-1000

ERROR_RE = re.compile(r"\b(ERROR|CRITICAL)\b|mock 当前回放|进度不一致")
MOCK_ERROR_RE = re.compile(r"Traceback|启动失败|\[ERROR\]")


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _log(message: str) -> None:
    print(f"[{_now()}] {message}", flush=True)


def port_in_use(port: int, host: str = "127.0.0.1") -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def _json_or_text(response: requests.Response):
    try:
        return response.json()
    except ValueError:
        return response.text


class Api:
    def __init__(self, port: int):
        self.base = f"http://127.0.0.1:{port}/api/v1"
        self.session = requests.Session()

    def request(self, method: str, path: str, **kwargs):
        kwargs.setdefault("timeout", 20)
        response = self.session.request(method, f"{self.base}{path}", **kwargs)
        if response.status_code >= 400:
            raise RuntimeError(
                f"{method} {path} -> HTTP {response.status_code}: {response.text[:800]}")
        return _json_or_text(response)

    def get(self, path: str, **kwargs):
        return self.request("GET", path, **kwargs)

    def post(self, path: str, **kwargs):
        return self.request("POST", path, **kwargs)

    def wait(self, timeout: float) -> None:
        deadline = time.monotonic() + max(0.0, timeout)
        last = None
        while time.monotonic() < deadline:
            try:
                self.get("/faces")
                return
            except Exception as exc:  # 启动期连接拒绝是正常现象
                last = exc
                time.sleep(0.5)
        raise TimeoutError(f"serve 未在 {timeout:.0f} 秒内就绪：{last}")


def face_payload(name: str) -> dict:
    """与 web/src/views/faces/faceDefaults.ts 的 40180 预设保持一致。"""
    return {
        "id": "",
        "name": name,
        "n_supports": 221,
        "step_m": 1.0,
        "support_spacing_m": 1.75,
        "face_length_m": 386.75,
        "history_xlsx": "",
        "algorithms": ["LightGBM"],
        "source": {
            "type": "opcua",
            "url": MOCK_ENDPOINT,
            "namespace_index": 2,
            "timeout_seconds": 15.0,
            "node_id_mode": "string",
            "node_id_template": "ns={namespace};s=shields/{index}/sensor/{point_id}",
            "index_start": 1,
            "index_end": 221,
            "index_step": 1,
            "points": ["左前立柱压力", "右前立柱压力"],
            "point_ids": {
                "左前立柱压力": "left_pressure1",
                "右前立柱压力": "right_pressure1",
            },
            "refresh_seconds": 0.833,
            "minutes_keep_days": 90,
            "time_step_seconds": 0.0,
            "demo_cut_seconds": DEFAULT_HOLD,
            "demo_interval_seconds": 3600.0,
            "tag": "mock",
            "enabled": True,
            "security_policy": "None",
            "username": "",
            "password": "",
            "configured": True,
        },
        "recognizer": {
            "id": RECOGNIZER,
            "state": "var/faces/pending/recognizer_state.json",
            "decision_minutes": 5,
            "start_cut": 1,
            "base_distance_m": 0.0,
            "maintenance_start_hour": 0,
            "maintenance_end_hour": 0,
            "pressure_min": 0.0,
            "pressure_max": 85.0,
            "fill_value": 30.0,
            "threshold": None,
            "min_gap_bins": None,
            "valid_ratio_min": None,
        },
        "revision": None,
    }


def start_process(argv: list[str], out_path: Path, err_path: Path, cwd: Path = ROOT):
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out = open(out_path, "ab")
    err = open(err_path, "ab")
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
    return subprocess.Popen(argv, cwd=str(cwd), stdout=out, stderr=err,
                            creationflags=flags)


def stop_process(proc) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=20)
        else:
            proc.terminate()
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    try:
        proc.wait(timeout=10)
    except Exception:
        pass


def db_snapshot(db_path: Path, face_id: str) -> dict:
    """读取工作面库的末刀、901–950、951+ 和最近标定缺口。"""
    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute("SELECT MAX(cut_no), COUNT(*) FROM cuts WHERE face_id=?",
                           (face_id,)).fetchone()
        max_cut = int(row[0] or 0)
        count = int(row[1] or 0)
        present = {int(r[0]) for r in conn.execute(
            "SELECT cut_no FROM cuts WHERE face_id=? AND cut_no BETWEEN 901 AND 950",
            (face_id,))}
        after = int(conn.execute(
            "SELECT COUNT(*) FROM cuts WHERE face_id=? AND cut_no BETWEEN 951 AND 1025",
            (face_id,)).fetchone()[0] or 0)
        gap = conn.execute(
            "SELECT cuts_before, cuts_after, confirmed_missing FROM opc_gaps"
            " WHERE face_id=? AND note LIKE 'operator anchor%'"
            " ORDER BY id DESC LIMIT 1", (face_id,)).fetchone()
        return {
            "max_cut": max_cut,
            "count": count,
            "present_901_950": sorted(present),
            "after_951": after,
            "gap": None if gap is None else {
                "cuts_before": int(gap[0]), "cuts_after": int(gap[1]),
                "confirmed_missing": int(gap[2]),
            },
        }
    finally:
        conn.close()


def verify_db(snapshot: dict) -> list[str]:
    problems = []
    if snapshot.get("max_cut") != STOP_CUT:
        problems.append(f"库内末刀应为 {STOP_CUT}，实际 {snapshot.get('max_cut')}")
    expected = set(range(901, 951))
    missing = expected - set(snapshot.get("present_901_950") or [])
    if missing:
        problems.append(f"缺少第 901–950 刀中的 {len(missing)} 刀：{sorted(missing)[:10]}")
    if snapshot.get("after_951"):
        problems.append(f"停机段后不应有刀，实际有 {snapshot['after_951']} 刀")
    gap = snapshot.get("gap") or {}
    if (gap.get("cuts_before"), gap.get("cuts_after"), gap.get("confirmed_missing")) != (
            HISTORY_CUTS, ANCHOR_CUT, ANCHOR_CUT - HISTORY_CUTS):
        problems.append(f"标定缺口应为 800→900（100 刀），实际 {gap}")
    return problems


def verify_heatmap(data: dict) -> list[str]:
    problems = []
    if not data.get("minute_count"):
        problems.append("热力图没有分钟数据")
    cuts = {int(item["cut_no"]) for item in data.get("cuts") or []}
    missing = set(range(901, 951)) - cuts
    if missing:
        problems.append(f"热力图缺少第 901–950 刀中的 {len(missing)} 刀")
    anchors = data.get("anchors") or []
    if not any(int(a.get("from_cut", 0)) == HISTORY_CUTS
               and int(a.get("to_cut", 0)) == ANCHOR_CUT for a in anchors):
        problems.append(f"热力图缺少 800→900 标定线：{anchors[:3]}")
    if not data.get("stalled"):
        problems.append("热力图没有停机/低有效读数区间（stalled）")
    return problems


def db_snapshot_retry(db_path: Path, face_id: str, seconds: float = 5.0) -> dict:
    """serve 正在写入时数据库可能短暂 locked；少量重试后再失败。"""
    deadline = time.monotonic() + max(0.0, seconds)
    last = None
    while True:
        try:
            return db_snapshot(db_path, face_id)
        except sqlite3.OperationalError as exc:
            last = exc
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.2)


def heatmap_window(db_path: Path, face_id: str) -> dict:
    """用本次场景的分钟证据范围查询，避免固定 168 小时把标定锚点挤出窗口。"""
    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute("SELECT MIN(minute), MAX(minute) FROM opc_minutes"
                           " WHERE face_id=?", (face_id,)).fetchone()
    finally:
        conn.close()
    if not row or not row[0] or not row[1]:
        return {"hours": 168}
    try:
        start = datetime.strptime(str(row[0])[:19], "%Y-%m-%d %H:%M:%S") - timedelta(hours=1)
        end = datetime.strptime(str(row[1])[:19], "%Y-%m-%d %H:%M:%S") + timedelta(hours=1)
    except ValueError:
        return {"hours": 168}
    if end - start > timedelta(days=7):
        start = end - timedelta(days=7)
    if start >= end:
        return {"hours": 168}
    return {"start": start.strftime("%Y-%m-%d %H:%M:%S"),
            "end": end.strftime("%Y-%m-%d %H:%M:%S")}


def scan_errors(path: Path, offset: int = 0) -> list[str]:
    if not path.is_file():
        return []
    errors = []
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        # 日志在运行中可能轮转：新文件比旧 offset 短时从头扫描本轮内容。
        if path.stat().st_size < offset:
            offset = 0
        fh.seek(max(0, int(offset)))
        for line in fh:
            text = line.rstrip()
            if text and (ERROR_RE.search(text) or MOCK_ERROR_RE.search(text)):
                errors.append(text[:500])
    return errors


async def _demo(url: str, node: str):
    from asyncua import Client, ua
    async with Client(url) as client:
        var = client.get_node(f"ns=2;s={node}")
        return await var.read_value(), var, ua


async def read_mock_state(url: str) -> str:
    state, _, _ = await _demo(url, "demo/state")
    return str(state)


async def bump_resume(url: str) -> None:
    from asyncua import Client, ua
    async with Client(url) as client:
        var = client.get_node("ns=2;s=demo/resume")
        value = await var.read_value()
        await var.write_value(ua.Variant(int(value or 0) + 1, ua.VariantType.Int32))


def wait_mock_state(url: str, wanted: str, deadline: float) -> None:
    while time.monotonic() < deadline:
        try:
            state = asyncio.run(read_mock_state(url))
            if state == wanted:
                return
        except Exception:
            pass
        time.sleep(3)
    raise TimeoutError(f"mock 未在时限内进入 {wanted} 状态")


def wait_db(api: Api, face_id: str, db_path: Path, predicate, deadline: float,
            label: str) -> dict:
    last = None
    while time.monotonic() < deadline:
        try:
            snap = db_snapshot(db_path, face_id)
            last = snap
            if predicate(snap):
                return snap
        except Exception as exc:
            last = exc
        time.sleep(2)
    raise TimeoutError(f"等待{label}超时，最后状态：{last}")


def wait_job(api: Api, job_id: int, deadline: float) -> dict:
    while time.monotonic() < deadline:
        job = api.get(f"/jobs/{job_id}")
        status = str(job.get("status") or "")
        if status in ("succeeded", "done", "failed", "cancelled"):
            if status not in ("succeeded", "done"):
                raise RuntimeError(f"训练任务 {job_id} 状态 {status}：{job.get('message')}")
            return job
        time.sleep(3)
    raise TimeoutError(f"训练任务 {job_id} 未在时限内完成")


def cleanup_stale_faces(api: Api) -> list[str]:
    """移除上一轮 40180 验收面的配置并停止其 OPC，避免多个面同时连同一个 mock。

    不删除 var/faces/<id> 数据目录：serve 正持有这些库文件，删除会报 WinError 32；
    目录保留不影响后续运行，需要彻底清理时人工删除。
    """
    removed = []
    for item in api.get("/faces") or []:
        name = str(item.get("name") or "")
        face_id = str(item.get("id") or "")
        if face_id and name.startswith(FACE_NAME):
            api.request("DELETE", f"/faces/{face_id}", params={"confirm": face_id})
            removed.append(face_id)
    return removed


def run(args) -> dict:
    started = time.monotonic()
    deadline = started + float(args.timeout)
    serve_out = ROOT / "var" / "logs" / "accept40180-serve.out"
    serve_err = ROOT / "var" / "logs" / "accept40180-serve.err"
    mock_out = ROOT / "var" / "logs" / "accept40180-mock.out"
    mock_err = ROOT / "var" / "logs" / "accept40180-mock.err"
    serve_log = ROOT / "var" / "logs" / "serve.log"
    log_offset = serve_log.stat().st_size if serve_log.is_file() else 0
    for path in (serve_out, serve_err, mock_out, mock_err):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")
    api = Api(args.port)
    serve_proc = None
    mock_proc = None
    face_id = None
    report = {"started_at": _now(), "face": None, "checks": [], "problems": []}

    def check(name: str, ok: bool, detail=""):
        report["checks"].append({"name": name, "ok": bool(ok), "detail": str(detail)})
        _log(f"{'PASS' if ok else 'FAIL'} {name} {detail}")

    def start_serve():
        nonlocal serve_proc
        if port_in_use(args.port):
            raise RuntimeError(f"端口 {args.port} 已被占用；先关闭现有 serve")
        serve_proc = start_process(
            [str(PY), "run.py", "serve", "--port", str(args.port)],
            serve_out, serve_err)
        api.wait(args.start_timeout)
        _log(f"serve 已启动：http://127.0.0.1:{args.port}/")

    def stop_serve():
        nonlocal serve_proc
        stop_process(serve_proc)
        serve_proc = None
        time.sleep(1)

    try:
        _log("1/8 启动 serve 并创建 40180 工作面")
        start_serve()
        removed = cleanup_stale_faces(api)
        if removed:
            report["cleaned_faces"] = removed
            _log(f"已清理上一轮 40180 验收面：{', '.join(removed)}")
        payload = face_payload(f"{FACE_NAME} {datetime.now():%Y%m%d-%H%M%S}")
        created = api.post("/faces", json=payload)
        face_id = str(created.get("id") or "")
        if not face_id:
            raise RuntimeError(f"创建工作面失败：{created}")
        report["face"] = face_id
        db_path = ROOT / "var" / "faces" / face_id / "yyzj.db"
        _log(f"工作面 {face_id} 已创建，重启 serve 加载配置")
        stop_serve()
        start_serve()

        _log("2/8 导入 800 刀历史并训练 LightGBM")
        if not HISTORY.is_file():
            raise RuntimeError(f"历史文件不存在：{HISTORY}")
        api.post(f"/faces/{face_id}/history", params={"filename": HISTORY.name},
                 data=HISTORY.read_bytes(),
                 headers={"Content-Type": "application/octet-stream"})
        try:
            api.post("/trainer/start")
        except Exception:
            pass
        job = api.post(f"/faces/{face_id}/bootstrap",
                       json={"algorithms": ["LightGBM"], "force": True, "parallel": False})
        job_id = int((job.get("job") or {}).get("id") or job.get("id"))
        wait_job(api, job_id, deadline)
        check("历史导入 800 刀",
              db_snapshot_retry(db_path, face_id)["max_cut"] == HISTORY_CUTS)
        check("LightGBM 训练完成", True, f"job={job_id}")

        _log("3/8 停止 serve，mock 回放 801–900 后暂停")
        stop_serve()
        if port_in_use(MOCK_PORT):
            raise RuntimeError(f"mock 端口 {MOCK_PORT} 已被占用；先关闭旧 mock")
        mock_proc = start_process(
            [str(PY), "-m", "yyzj.ingest.mock_opcua_40180", "--start-cut", "801",
             "--hold-seconds", str(args.hold_seconds)], mock_out, mock_err)
        mock_deadline = min(deadline, time.monotonic() + 100 * args.hold_seconds + 120)
        wait_mock_state(MOCK_ENDPOINT, "paused", mock_deadline)
        pause_snap = wait_db(api, face_id, db_path, lambda s: s["max_cut"] == HISTORY_CUTS,
                             min(deadline, time.monotonic() + 30), "暂停后库内末刀")
        check("暂停后库内末刀仍为 800", pause_snap["max_cut"] == HISTORY_CUTS,
              pause_snap["max_cut"])

        _log("4/8 启动 serve，标定第 900 刀")
        start_serve()
        api.wait(args.start_timeout)
        anchor_ready = False
        anchor_wait_deadline = min(deadline, time.monotonic() + args.start_timeout)
        while time.monotonic() < anchor_wait_deadline:
            try:
                info = api.get(f"/faces/{face_id}/anchor")
                anchor_ready = True
                break
            except Exception:
                time.sleep(2)
        if not anchor_ready:
            raise TimeoutError(f"工作面的 anchor 接口 {args.start_timeout:.0f} 秒内未就绪")
        time.sleep(3)
        before = db_snapshot_retry(db_path, face_id)
        check("标定前无伪刀", before["max_cut"] == HISTORY_CUTS, before["max_cut"])
        anchor = api.post(f"/faces/{face_id}/anchor",
                          json={"anchor_cut": ANCHOR_CUT, "operator": "accept40180",
                                "note": "40180 mock 验收"})
        check("标定结果为 900/901",
              int(anchor.get("anchor_cut", 0)) == ANCHOR_CUT
              and int(anchor.get("next_cut_no", 0)) == ANCHOR_CUT + 1, anchor)

        _log("5/8 恢复 mock：901–950 正常，951–1000 停机")
        asyncio.run(bump_resume(MOCK_ENDPOINT))
        finish_deadline = min(deadline, time.monotonic()
                              + 100 * args.hold_seconds + 180)
        wait_mock_state(MOCK_ENDPOINT, "finished", finish_deadline)
        final = wait_db(api, face_id, db_path, lambda s: s["max_cut"] == STOP_CUT,
                        min(deadline, time.monotonic() + 90), "停机后末刀 950")
        problems = verify_db(final)
        check("数据库末刀与刀号范围", not problems, problems or final)

        _log("6/8 校验热力图")
        time.sleep(5)
        window = heatmap_window(db_path, face_id)
        heat = api.get("/opc/heatmap", params={"face": face_id, **window})
        heat_problems = verify_heatmap(heat)
        check("热力图标定线/刀线/停机区间", not heat_problems,
              heat_problems or {"stalled": len(heat.get("stalled") or []),
                                "cuts": len(heat.get("cuts") or [])})
        report["heatmap"] = {
            "minute_count": heat.get("minute_count"),
            "stalled_bins": len(heat.get("stalled") or []),
            "cuts": len(heat.get("cuts") or []),
            "anchors": heat.get("anchors") or [],
        }

        _log("7/8 扫描日志")
        time.sleep(1)
        serve_errors = scan_errors(serve_log, log_offset)
        mock_errors = scan_errors(mock_out) + scan_errors(mock_err)
        check("serve 日志无 ERROR/CRITICAL", not serve_errors, serve_errors[:5])
        check("mock 控制台无异常", not mock_errors, mock_errors[:5])
        report["log_errors"] = {"serve": serve_errors, "mock": mock_errors}

        report["elapsed_seconds"] = round(time.monotonic() - started, 1)
        report["db"] = final
        if report["elapsed_seconds"] > args.timeout:
            report["problems"].append("总耗时超过 30 分钟")
        report["ok"] = (all(item["ok"] for item in report["checks"])
                        and not report["problems"])
        _log(f"8/8 完成：{'PASS' if report['ok'] else 'FAIL'}，"
             f"用时 {report['elapsed_seconds']} 秒")
        return report
    except Exception as exc:
        report["ok"] = False
        report["problems"].append(f"{type(exc).__name__}: {exc}")
        report["traceback"] = traceback.format_exc()
        report["elapsed_seconds"] = round(time.monotonic() - started, 1)
        _log(f"验收失败：{exc}")
        return report
    finally:
        if not args.keep or not report.get("ok"):
            stop_process(mock_proc)
            stop_process(serve_proc)
        else:
            _log(f"保留运行：serve http://127.0.0.1:{args.port}/，mock 已完成")


def write_report(report: dict, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = ["# 40180 标定验收报告", ""]
    lines.append(f"- 结果：{'PASS' if report.get('ok') else 'FAIL'}")
    lines.append(f"- 工作面：{report.get('face')}")
    lines.append(f"- 用时：{report.get('elapsed_seconds')} 秒")
    lines.append("")
    lines.append("## 检查项")
    for item in report.get("checks") or []:
        lines.append(f"- {'PASS' if item['ok'] else 'FAIL'} {item['name']}：{item['detail']}")
    if report.get("problems"):
        lines.append("")
        lines.append("## 问题")
        lines.extend(f"- {item}" for item in report["problems"])
    if report.get("traceback"):
        lines.append("")
        lines.append("```text")
        lines.append(report["traceback"])
        lines.append("```")
    (out_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="40180 标定验收：真实 serve + mock，30 分钟内完成")
    ap.add_argument("--port", type=int, default=8000, help="serve 端口；默认 8000")
    ap.add_argument("--hold-seconds", type=float, default=DEFAULT_HOLD,
                    help="mock 每刀墙钟秒数；默认 5")
    ap.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT,
                    help="总时限秒数；默认 1800（30 分钟）")
    ap.add_argument("--start-timeout", type=float, default=60,
                    help="serve 启动等待秒数；默认 60")
    ap.add_argument("--keep", action="store_true", default=True,
                    help="结束后保留 serve 和 mock（默认开启）")
    ap.add_argument("--no-keep", dest="keep", action="store_false",
                    help="结束后停止 serve 和 mock")
    ap.add_argument("--out-dir", type=Path, default=None,
                    help="报告目录；默认 var/acceptance-40180-<时间戳>")
    ap.add_argument("--dry-run", action="store_true", help="只打印步骤，不启动进程")
    args = ap.parse_args(argv)

    if args.dry_run:
        print("40180 验收步骤：")
        print(f"1. 启动 serve :{args.port}，创建 40180 面（LightGBM）")
        print("2. 重启 serve，导入 800 刀历史，bootstrap 训练")
        print("3. 停止 serve，mock 801-900 后暂停（压力 -1）")
        print("4. 启动 serve，标定 900")
        print("5. 写 demo/resume，901-950 正常，951-1000 停机 2.5 MPa")
        print(f"6. 校验数据库/热力图/日志；总时限 {args.timeout:.0f} 秒")
        print(f"预计回放墙钟：{TOTAL_REPLAY * args.hold_seconds:.0f} 秒")
        return 0

    out_dir = args.out_dir or (ROOT / "var" /
                               f"acceptance-40180-{datetime.now():%Y%m%d-%H%M%S}")
    report = run(args)
    write_report(report, out_dir)
    _log(f"报告：{out_dir / 'report.md'}")
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
