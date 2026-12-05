# -*- coding: utf-8 -*-
"""CR-F08 红档乙 · 签发齐套时草稿影不得被错涂成签绿（钉 cert_svc 行级纹章 +
insp_svc 商检旁证 + batch_gate 权威联读）。

场景：BATCH-景迈03 主链八段齐套；存在两张同批合格单——
  - CERT-景迈03     ：正本草稿，经联读席拍板后挂“已签发纹章”（新纹/签发函绑草稿角标键）；
  - CERT-景迈03-影 ：旁路双轨留下的草稿影（id 更大），必须永远保持草稿纹章灰色，
                     不得因批次已齐套/正本已签发而被涂成签绿；拍板后沉只读归档屉。
另设 BATCH-景迈04：商检未过却挂了已签发 cert，insp_svc 旁证不得借 cert 假绿。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import db  # noqa: E402
from services import batch_gate, cert_svc, insp_svc  # noqa: E402


def _insert_full_chain(conn, batch_no: str = "BATCH-景迈03", ts: str | None = None) -> None:
    ts = ts or db.now_iso()
    conn.execute(
        "INSERT INTO can_batch(batch_no,sku,qty,status,note,actor,created_at,updated_at)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (batch_no, "景迈山茶罐头", 600, "齐套", "fixture", "fixture", ts, ts),
    )
    rows = [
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
    ]
    for table, cols, vals in rows:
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
    return data


def test_b_full_kit_issues_formal_but_draft_shadow_keeps_draft_seal(world):
    main_draft = cert_svc.create_item(
        {"cert_no": "CERT-景迈03", "batch_no": "BATCH-景迈03",
         "f0_ref": "F0-JM03", "status": "草稿", "note": "景迈03草稿角标帖"},
        "dispatcher",
    )
    shadow = cert_svc.create_item(
        {"cert_no": "CERT-景迈03-影", "batch_no": "BATCH-景迈03",
         "f0_ref": "F0-JM03", "status": "草稿", "note": "旁路草稿影/旧影（双轨分流）"},
        "shadow-writer",
    )
    assert main_draft["id"] < shadow["id"]  # 草稿影后插，正是 id DESC 抢读的形态

    # 商检旁证只认真实 qc_inspection 行
    ev = insp_svc.inspection_evidence("BATCH-景迈03")
    assert ev["present"] is True and ev["passed"] is True
    assert ev["insp_no"] == "QC-JM03"
    gate = batch_gate.issue_gate("BATCH-景迈03")
    assert gate["ready"] is True and gate["reasons"] == []

    # 拍板：正本草稿过联读席签发 -> 同轨挂新纹
    issued = cert_svc.issue_cert(main_draft["id"], "dispatcher")
    assert issued["status"] == "已签发"
    assert issued["badge"]["tone"] == "issued"
    assert issued["badge"]["cls"] == "seal-issued"
    assert issued["emblem_key"] == "issued"
    assert issued["reject_reason"] == ""
    # 签发函改绑草稿角标帖：角标键保留在正式行上
    assert issued["corner_ref"] == "draft:CERT-景迈03"
    assert issued["issued_at"]

    # 联读快照必须认正本正式签发行，而不是后插的草稿影
    snap = batch_gate.snapshot("BATCH-景迈03")
    assert snap["cert"]["cert_no"] == "CERT-景迈03"
    cert_check = [c for c in snap["readiness"]["checks"] if c["code"] == "cert_issued"][0]
    assert cert_check["ok"] is True
    assert snap["readiness"]["blocked_count"] == 0

    tracks = snap["cert_tracks"]
    assert tracks["formal"]["cert_no"] == "CERT-景迈03"
    assert cert_svc.badge_of(tracks["formal"])["tone"] == "issued"
    draft_nos = [d["cert_no"] for d in tracks["drafts"]]
    assert "CERT-景迈03-影" in draft_nos
    shadow_track = next(d for d in tracks["drafts"] if d["cert_no"] == "CERT-景迈03-影")
    assert shadow_track["status"] == "草稿"
    assert cert_svc.badge_of(shadow_track)["tone"] == "draft"
    assert cert_svc.badge_of(shadow_track)["cls"] == "seal-draft"

    # 列表逐行对读：任何草稿行都不得带签绿纹章；正式集合只有正本一张（不增生）
    rows = {r["cert_no"]: r for r in cert_svc.list_items()}
    assert rows["CERT-景迈03"]["badge"]["tone"] == "issued"
    assert rows["CERT-景迈03-影"]["badge"]["tone"] == "draft"
    assert rows["CERT-景迈03-影"]["badge"]["cls"] != "seal-issued"
    assert [r["cert_no"] for r in cert_svc.list_issued()] == ["CERT-景迈03"]

    # 票夹：签发票捺入的是正本草稿纹章键
    with db.connect() as conn:
        ticket = conn.execute(
            "SELECT * FROM cert_issue_ticket WHERE cert_id=? AND outcome='issued'",
            (main_draft["id"],),
        ).fetchone()
        assert ticket is not None
        assert ticket["draft_emblem_key"] == "draft:CERT-景迈03"

    # 旧影沉只读归档屉：状态/纹章不变（草稿灰），归档轨只读、不得再抬签
    archived = cert_svc.archive_cert(shadow["id"], "dispatcher", reason="草稿影沉只读归档屉")
    assert archived["archived"] == 1
    assert archived["status"] == "草稿"
    assert cert_svc.badge_of(archived)["tone"] == "draft"
    assert [r["cert_no"] for r in cert_svc.list_items()] == ["CERT-景迈03"]
    archive_rows = cert_svc.list_archive()
    assert [r["cert_no"] for r in archive_rows] == ["CERT-景迈03-影"]
    assert cert_svc.badge_of(archive_rows[0])["tone"] == "draft"
    with pytest.raises(cert_svc.CertIssueBlocked):
        cert_svc.issue_cert(shadow["id"], "dispatcher")


def test_b_insp_evidence_does_not_borrow_cert_fake_green(world):
    # BATCH-景迈04：商检未过，却存在一张已签发合格单（跨表假绿旁路）
    ts = db.now_iso()
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO can_batch(batch_no,sku,qty,status,note,actor,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            ("BATCH-景迈04", "景迈04", 300, "齐套", "fx", "fx", ts, ts),
        )
        conn.execute(
            "INSERT INTO qc_inspection(insp_no,batch_no,sample_n,status,note,actor,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            ("QC-JM04", "BATCH-景迈04", 8, "未过", "商检未过", "fx", ts, ts),
        )
        conn.execute(
            "INSERT INTO out_cert(cert_no,batch_no,f0_ref,status,note,actor,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            ("CERT-景迈04", "BATCH-景迈04", "F0-JM04", "已签发", "旁路假绿单", "fx", ts, ts),
        )
        conn.commit()

    ev = insp_svc.inspection_evidence("BATCH-景迈04")
    assert ev["passed"] is False
    assert "已过" in ev["reason"] or "未过" in ev["reason"]
    gate = batch_gate.issue_gate("BATCH-景迈04")
    assert gate["ready"] is False
    assert any("商检" in r for r in gate["reasons"])
    # 该假绿 cert 不得作为任何后续抬签的依据；它本身已签发也不会被联读席重写
    snap = batch_gate.snapshot("BATCH-景迈04")
    assert snap["cert"]["cert_no"] == "CERT-景迈04"
    assert snap["readiness"]["blocked_count"] >= 1
