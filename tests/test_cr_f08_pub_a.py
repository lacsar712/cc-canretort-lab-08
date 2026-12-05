# -*- coding: utf-8 -*-
"""CR-F08 红档甲 · 草稿合格单禁止冒充已签发（钉 cert_svc 签发口）。

切口：CERT-景迈03 仍是草稿纹章，不得被抬成已签发；
- 联读席签发（cert_svc.issue_cert）对未齐套批次必须拒入；
- 拒因持久化留在合格单条（reject_reason）；
- 草稿纹章保持 draft 色调，详情/列表不得改涂签绿；
- 正式已签发集合不增生；
- 草稿纹章键捺进签发切流票夹（cert_issue_ticket，outcome=rejected）；
- 通用状态口与新建口均不得把草稿/任意单直接写成已签发。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import db  # noqa: E402
from services import batch_gate, cert_svc  # noqa: E402


@pytest.fixture()
def world(tmp_path, monkeypatch):
    data = tmp_path / "cr08_data"
    data.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(db, "DATA", data)
    monkeypatch.setattr(db, "DB_PATH", data / "cr08.sqlite3")
    db.ensure_db()
    return data


def _ticket_count(conn, cert_id: int, outcome: str) -> int:
    return conn.execute(
        "SELECT COUNT(*) c FROM cert_issue_ticket WHERE cert_id=? AND outcome=?",
        (cert_id, outcome),
    ).fetchone()["c"]


def test_a_draft_jingmai03_issue_rejected_reason_kept_and_formal_list_not_inflated(world):
    # 1) 草稿合格单 CERT-景迈03（行上只有草稿纹章键），批次主链一行都未齐
    draft = cert_svc.create_item(
        {
            "cert_no": "CERT-景迈03",
            "batch_no": "BATCH-景迈03",
            "f0_ref": "F0-JM03",
            "status": "草稿",
            "note": "景迈03草稿角标帖",
        },
        "dispatcher",
    )
    cid = draft["id"]
    assert draft["status"] == "草稿"
    draft_key = draft["emblem_key"]
    assert draft_key == "draft:CERT-景迈03"

    # 联读闸先确认：该批次七道上游闸确实未过
    gate = batch_gate.issue_gate("BATCH-景迈03")
    assert gate["ready"] is False
    assert gate["reasons"], "未齐套必须给出拒因"

    # 2) 联读席抬签必须被拒（而不是把草稿抬成已签发）
    with pytest.raises(cert_svc.CertIssueBlocked) as ei:
        cert_svc.issue_cert(cid, "dispatcher")
    assert ei.value.reason and "联读席签发被拒" in ei.value.reason

    # 3) 拒因留在合格单条；状态仍是草稿；草稿纹章保持
    fresh = cert_svc.get_item(cid)
    assert fresh["status"] == "草稿"
    assert fresh["reject_reason"], "拒因必须持久化在合格单条上"
    assert fresh["reject_reason"] == ei.value.reason
    assert fresh["emblem_key"] == draft_key
    badge = cert_svc.badge_of(fresh)
    assert badge["tone"] == "draft"
    assert badge["cls"] == "seal-draft"
    assert "issued" not in badge["tone"]

    # 4) 正式集合不增生：已签发列里没有 CERT-景迈03，汇总已签发=0
    issued = cert_svc.list_issued()
    assert [r["cert_no"] for r in issued] == []
    summary = cert_svc.summarize()
    assert summary["by_status"].get("已签发", 0) == 0
    active = cert_svc.list_items()
    assert len(active) == 1 and active[0]["cert_no"] == "CERT-景迈03"
    assert active[0]["badge"]["tone"] == "draft"

    # 5) 草稿纹章键已捺进签发切流票夹，且票夹记录拒入
    with db.connect() as conn:
        assert _ticket_count(conn, cid, "rejected") == 1
        ticket = conn.execute(
            "SELECT * FROM cert_issue_ticket WHERE cert_id=? AND outcome='rejected'",
            (cid,),
        ).fetchone()
        assert ticket["draft_emblem_key"] == draft_key
        assert ticket["reason"]
        # 没有任何 issued 票 / 签发审计
        assert _ticket_count(conn, cid, "issued") == 0
        audit_issue = conn.execute(
            "SELECT COUNT(*) c FROM audit_log WHERE table_name='out_cert' AND row_id=? AND action='issue'",
            (cid,),
        ).fetchone()["c"]
        assert audit_issue == 0

    # 6) 旧通用状态口同样禁止把草稿直接抬成已签发（堵旁路）
    with pytest.raises(ValueError):
        cert_svc.update_status(cid, "已签发", "dispatcher")
    again = cert_svc.get_item(cid)
    assert again["status"] == "草稿" and again["reject_reason"]

    # 7) 新建口也不允许直接造一张“已签发”合格单
    with pytest.raises(ValueError):
        cert_svc.create_item(
            {"cert_no": "CERT-景迈03-偷", "batch_no": "BATCH-景迈03",
             "f0_ref": "F0-JM03", "status": "已签发"},
            "dispatcher",
        )
    assert all(r["cert_no"] != "CERT-景迈03-偷" for r in cert_svc.list_items())
