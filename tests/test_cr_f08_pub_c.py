# -*- coding: utf-8 -*-
"""CR-F08 红档丙 · 同一合格单两端同时抬签不得双成（钉 batch_gate 联读锁 /
cert_svc 账册占用锁 + 条件更新 + 票夹）。

失败形态（基线已复现）：两线程同时走通用状态口，两次 UPDATE 都成功，
留下两条签发审计、等效叠两份已签发。
修复后：BEGIN IMMEDIATE 占用锁 + 事务内状态复核 + 条件 UPDATE，
恰好一端成功，另一端收到 CertIssueOccupied；已签发行/签发票/签发审计各只一。
"""
from __future__ import annotations

import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import db  # noqa: E402
from services import cert_svc  # noqa: E402


def _insert_full_chain(conn, batch_no: str = "BATCH-景迈03") -> None:
    ts = db.now_iso()
    conn.execute(
        "INSERT INTO can_batch(batch_no,sku,qty,status,note,actor,created_at,updated_at)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (batch_no, "景迈山茶罐头", 600, "齐套", "fixture", "fixture", ts, ts),
    )
    for table, cols, vals in [
        ("vent_seal",
         "(vent_no,batch_no,seal_bar,status,note,actor,created_at,updated_at)",
         ("VT-JM03", batch_no, 1.8, "正式排气", "fixture", "fixture", ts, ts)),
        ("retort_curve",
         "(curve_no,batch_no,target_c,status,note,actor,created_at,updated_at)",
         ("CV-JM03", batch_no, 121.0, "已闭档", "fixture", "fixture", ts, ts)),
        ("f0_total",
         "(f0_no,batch_no,f0_min,status,note,actor,created_at,updated_at)",
         ("F0-JM03", batch_no, 15.6, "已达标", "fixture", "fixture", ts, ts)),
        ("cool_depress",
         "(cool_no,batch_no,psi_end,status,note,actor,created_at,updated_at)",
         ("CL-JM03", batch_no, 0.12, "已稳温", "fixture", "fixture", ts, ts)),
        ("qc_inspection",
         "(insp_no,batch_no,sample_n,status,note,actor,created_at,updated_at)",
         ("QC-JM03", batch_no, 12, "已过", "fixture", "fixture", ts, ts)),
        ("hold_incubation",
         "(incu_no,batch_no,hours_48,status,note,actor,created_at,updated_at)",
         ("HB-JM03", batch_no, 48, "已通过", "fixture", "fixture", ts, ts)),
    ]:
        ph = ",".join("?" for _ in vals)
        conn.execute(f"INSERT INTO {table} {cols} VALUES ({ph})", vals)


@pytest.fixture()
def world(tmp_path, monkeypatch):
    data = tmp_path / "cr08_data"
    data.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(db, "DATA", data)
    monkeypatch.setattr(db, "DB_PATH", data / "cr08.sqlite3")
    db.ensure_db()
    with db.connect() as conn:
        _insert_full_chain(conn)
        conn.commit()
    cert = cert_svc.create_item(
        {"cert_no": "CERT-景迈03", "batch_no": "BATCH-景迈03",
         "f0_ref": "F0-JM03", "status": "草稿", "note": "争用抬签单"},
        "dispatcher",
    )
    return cert["id"]


def test_c_two_ends_race_same_cert_exactly_one_issued(world):
    cid = world
    barrier = threading.Barrier(2, timeout=15)
    outcomes: list[tuple[str, str, object]] = []
    lock = threading.Lock()

    def lift(tag: str) -> None:
        barrier.wait()
        try:
            item = cert_svc.issue_cert(cid, f"racer-{tag}")
            with lock:
                outcomes.append((tag, "ok", item))
        except Exception as exc:  # noqa: BLE001 - 记录任一端的拒因
            with lock:
                outcomes.append((tag, "err", exc))

    t_a = threading.Thread(target=lift, args=("A",), name="race-A")
    t_b = threading.Thread(target=lift, args=("B",), name="race-B")
    t_a.start()
    t_b.start()
    t_a.join(timeout=30)
    t_b.join(timeout=30)
    assert not t_a.is_alive() and not t_b.is_alive(), "抢抬签线程超时未结束"
    assert len(outcomes) == 2, outcomes

    oks = [o for o in outcomes if o[1] == "ok"]
    errs = [o for o in outcomes if o[1] == "err"]
    assert len(oks) == 1, f"双成！两端都抬签成功: {[(t, k, str(e)) for t, k, e in outcomes]}"
    assert len(errs) == 1, f"应当恰有一端被占用锁拒绝: {outcomes}"
    loser_exc = errs[0][2]
    assert isinstance(loser_exc, cert_svc.CertIssueOccupied), (
        f"败端应为 CertIssueOccupied（同窗占用），实际 {type(loser_exc).__name__}: {loser_exc}"
    )

    # 账册终态：同一合格单只一张已签发；票夹/审计各只一条签发
    final = cert_svc.get_item(cid)
    assert final["status"] == "已签发"
    assert final["badge"]["tone"] == "issued"
    with db.connect() as conn:
        issued_rows = conn.execute(
            "SELECT COUNT(*) c FROM out_cert WHERE cert_no=? AND status='已签发'",
            ("CERT-景迈03",),
        ).fetchone()["c"]
        assert issued_rows == 1
        issued_tickets = conn.execute(
            "SELECT COUNT(*) c FROM cert_issue_ticket WHERE cert_id=? AND outcome='issued'",
            (cid,),
        ).fetchone()["c"]
        assert issued_tickets == 1
        occupied_tickets = conn.execute(
            "SELECT COUNT(*) c FROM cert_issue_ticket WHERE cert_id=? AND outcome='occupied'",
            (cid,),
        ).fetchone()["c"]
        assert occupied_tickets >= 1
        issue_audits = conn.execute(
            "SELECT COUNT(*) c FROM audit_log WHERE table_name='out_cert' AND row_id=? AND action='issue'",
            (cid,),
        ).fetchone()["c"]
        assert issue_audits == 1
        # 两条端的 actor 都进了票夹（可追溯双路抢抬），但只有一条落签发
        actors = {r["actor"] for r in conn.execute(
            "SELECT DISTINCT actor FROM cert_issue_ticket WHERE cert_id=?", (cid,)).fetchall()}
        assert {"racer-A", "racer-B"} <= actors


def test_c_sequential_reissue_after_issued_is_occupied(world):
    cid = world
    first = cert_svc.issue_cert(cid, "dispatcher")
    assert first["status"] == "已签发"
    with pytest.raises(cert_svc.CertIssueOccupied):
        cert_svc.issue_cert(cid, "dispatcher")
    with db.connect() as conn:
        assert conn.execute(
            "SELECT COUNT(*) c FROM cert_issue_ticket WHERE cert_id=? AND outcome='issued'",
            (cid,)).fetchone()["c"] == 1
