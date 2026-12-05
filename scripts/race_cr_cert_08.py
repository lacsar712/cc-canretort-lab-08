#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""race_cr_cert_08 · CR-F08 双路抢抬签脚本（收工必录）。

针对同一草稿合格单 CERT-景迈03（齐套主链），从两条路径同时抢抬签，
验证“账册占用锁同窗抬签不得并写”：

  路一 service：同进程两个线程 + Barrier 同时调用 cert_svc.issue_cert
                （BEGIN IMMEDIATE 占用锁 + 事务内复核 + 条件更新）；
  路二 http   ：脚本内启动 aiohttp 真机服务，dispatcher 登录拿 token，
                两个客户端线程同时 POST /api/certificates/{id}/issue
                （路由把阻塞事务放进线程池，形成真并发争用）。

每路都断言：恰好一端成功（200/ok），败端为占用拒绝（CertIssueOccupied / HTTP 409）；
账册中 CERT-景迈03 已签发行=1、outcome=issued 票夹=1、action=issue 审计=1。

用法（仓库根目录）：
  /tmp/cr08venv/bin/python scripts/race_cr_cert_08.py --mode both
  /tmp/cr08venv/bin/python scripts/race_cr_cert_08.py --mode service
  /tmp/cr08venv/bin/python scripts/race_cr_cert_08.py --mode http --port 13891
退出码 0 = 双路均“一胜一拒、无并写”；非 0 = 出现双成/并写。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "scripts"))

from cr08_world import CERT_MAIN, build_world  # noqa: E402


def _ts() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _db_counts(main_id: int) -> dict:
    import db

    with db.connect() as conn:
        issued_rows = conn.execute(
            "SELECT COUNT(*) c FROM out_cert WHERE cert_no=? AND status='已签发'",
            (CERT_MAIN,),
        ).fetchone()["c"]
        ticket_rows = conn.execute(
            "SELECT outcome, COUNT(*) AS c FROM cert_issue_ticket WHERE cert_id=? GROUP BY outcome",
            (main_id,),
        ).fetchall()
        issue_audits = conn.execute(
            "SELECT COUNT(*) c FROM audit_log WHERE table_name='out_cert' AND row_id=? AND action='issue'",
            (main_id,),
        ).fetchone()["c"]
    return {
        "issued_rows_for_cert": int(issued_rows),
        "tickets_by_outcome": {r["outcome"]: int(r["c"]) for r in ticket_rows},
        "issue_audits": int(issue_audits),
    }


# ---------------------------------------------------------------------------
# 路一：进程内服务层双线程抢抬签
# ---------------------------------------------------------------------------
def run_service_path(root: Path) -> dict:
    data_dir = root / "service_world"
    world = build_world(data_dir)
    main_id = world["main_id"]
    from services import cert_svc

    barrier = threading.Barrier(2, timeout=20)
    outcomes: list[dict] = []
    olock = threading.Lock()

    def lift(tag: str) -> None:
        barrier.wait()
        try:
            item = cert_svc.issue_cert(main_id, f"race-svc-{tag}")
            with olock:
                outcomes.append({"end": tag, "result": "ok", "status": item["status"],
                                 "badge": item["badge"]["tone"]})
        except Exception as exc:  # noqa: BLE001
            with olock:
                outcomes.append({"end": tag, "result": "rejected",
                                 "error_type": type(exc).__name__, "error": str(exc)[:160]})

    t0 = time.perf_counter()
    threads = [threading.Thread(target=lift, args=(tag,), name=f"svc-race-{tag}") for tag in ("A", "B")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=40)
    elapsed = round(time.perf_counter() - t0, 3)

    counts = _db_counts(main_id)
    oks = [o for o in outcomes if o["result"] == "ok"]
    rej = [o for o in outcomes if o["result"] == "rejected"]
    loser_occupied = any(o.get("error_type") == "CertIssueOccupied" for o in rej)
    ok = (
        len(outcomes) == 2 and len(oks) == 1 and len(rej) == 1 and loser_occupied
        and counts["issued_rows_for_cert"] == 1
        and counts["tickets_by_outcome"].get("issued") == 1
        and counts["issue_audits"] == 1
    )
    return {"path": "service-threads", "elapsed_s": elapsed, "outcomes": outcomes,
            "counts": counts, "exactly_one_winner": ok}


# ---------------------------------------------------------------------------
# 路二：真机 HTTP 双客户端并发抢抬签
# ---------------------------------------------------------------------------
def _http_json(method: str, url: str, token: str | None = None, body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body or {}).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Canretort-Token"] = token
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            payload = json.loads(e.read().decode("utf-8"))
        except Exception:  # noqa: BLE001
            payload = {}
        return e.code, payload


def _start_server(port: int):
    from aiohttp import web
    from app_factory import create_app

    app = create_app()
    ready = threading.Event()
    box: dict = {}

    def serve() -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        async def boot() -> None:
            runner = web.AppRunner(app)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", port)
            await site.start()
            box["runner"] = runner
            ready.set()

        loop.run_until_complete(boot())
        loop.run_forever()

    thread = threading.Thread(target=serve, name="cr08-http-server", daemon=True)
    thread.start()
    if not ready.wait(timeout=30):
        raise RuntimeError("HTTP 服务启动超时")
    return thread


def run_http_path(root: Path, port: int) -> dict:
    data_dir = root / "http_world"
    world = build_world(data_dir)
    main_id = world["main_id"]
    _start_server(port)
    base = f"http://127.0.0.1:{port}"

    status, login = _http_json("POST", base + "/api/login",
                               body={"username": "dispatcher", "password": "canretort"})
    if status != 200 or not login.get("token"):
        raise RuntimeError(f"登录失败 status={status} body={login}")
    token = login["token"]

    # 只读核对：抬签前列表中正本仍是草稿纹章
    status, listed = _http_json("GET", base + "/api/certificates", token=token)
    before = next((i for i in listed.get("items", []) if i["id"] == main_id), None)
    assert before and before["status"] == "草稿" and before["badge"]["tone"] == "draft", before

    barrier = threading.Barrier(2, timeout=20)
    outcomes: list[dict] = []
    olock = threading.Lock()

    def hit(tag: str) -> None:
        barrier.wait()
        code, payload = _http_json("POST", f"{base}/api/certificates/{main_id}/issue", token=token)
        with olock:
            outcomes.append({"end": tag, "http_status": code,
                             "code": payload.get("code"),
                             "ok": bool(payload.get("ok")),
                             "error": str(payload.get("error") or "")[:160]})

    t0 = time.perf_counter()
    clients = [threading.Thread(target=hit, args=(tag,), name=f"http-race-{tag}") for tag in ("A", "B")]
    for t in clients:
        t.start()
    for t in clients:
        t.join(timeout=40)
    elapsed = round(time.perf_counter() - t0, 3)

    # 败端之后再做一次顺序重抬：仍应 409
    code3, payload3 = _http_json("POST", f"{base}/api/certificates/{main_id}/issue", token=token)
    time.sleep(0.2)
    counts = _db_counts(main_id)

    wins = [o for o in outcomes if o["http_status"] == 200 and o["ok"]]
    occupied = [o for o in outcomes if o["http_status"] == 409 and o["code"] == "occupied"]
    ok = (
        len(outcomes) == 2 and len(wins) == 1 and len(occupied) == 1
        and code3 == 409 and payload3.get("code") == "occupied"
        and counts["issued_rows_for_cert"] == 1
        and counts["tickets_by_outcome"].get("issued") == 1
        and counts["issue_audits"] == 1
    )
    return {"path": "http-dual-post", "base": base, "elapsed_s": elapsed,
            "outcomes": outcomes, "sequential_reissue": {"http_status": code3, "code": payload3.get("code")},
            "counts": counts, "exactly_one_winner": ok}


def main() -> int:
    ap = argparse.ArgumentParser(description="CR-F08 双路抢抬签 race_cr_cert_08")
    ap.add_argument("--mode", choices=["both", "service", "http"], default="both")
    ap.add_argument("--root", default="/tmp/cr08_race")
    ap.add_argument("--port", type=int, default=13891)
    args = ap.parse_args()

    root = Path(args.root)
    # 每次收工复跑都用全新世界，避免 build_world 累积同名正本使账册计数失真
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True, exist_ok=True)
    record = {"script": "scripts/race_cr_cert_08.py", "label": "cr-f08-pub",
              "ran_at": _ts(), "mode": args.mode, "paths": []}

    try:
        if args.mode in ("both", "service"):
            record["paths"].append(run_service_path(root))
        if args.mode in ("both", "http"):
            record["paths"].append(run_http_path(root, args.port))
    except Exception as exc:  # noqa: BLE001
        record["fatal"] = f"{type(exc).__name__}: {exc}"
        print(json.dumps(record, ensure_ascii=False, indent=2))
        raise

    all_ok = all(p.get("exactly_one_winner") for p in record["paths"])
    record["verdict"] = "PASS：双路均恰好一端落签，账册无并写、已签发不增生" if all_ok else "FAIL：出现双成/并写或计数不符"
    print("=" * 78)
    print("CR-F08 双路抢抬签 · 收工记录  @", record["ran_at"], " mode=", args.mode)
    print("=" * 78)
    for p in record["paths"]:
        print(f"[{p['path']}] exactly_one_winner={p['exactly_one_winner']} elapsed={p.get('elapsed_s')}s")
        for o in p["outcomes"]:
            print("   端%s -> %s" % (o.get("end"), json.dumps({k: v for k, v in o.items() if k != "end"}, ensure_ascii=False)))
        if "sequential_reissue" in p:
            print("   顺序重抬 ->", json.dumps(p["sequential_reissue"], ensure_ascii=False))
        print("   账册计数 ->", json.dumps(p["counts"], ensure_ascii=False))
    print("-" * 78)
    print("判定:", record["verdict"])
    print("=" * 78)

    result_path = ROOT / "scripts" / "race_cr_cert_08.result.json"
    result_path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    print("记录已写入:", result_path)
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
