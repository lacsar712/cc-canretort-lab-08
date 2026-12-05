# -*- coding: utf-8 -*-
"""杀菌釜联读：跨表只读拼装 + CR-F08 联读席签发闸。

CR-F08 切口：
- snapshot 的 cert 不再按 id DESC 取“最新一行”（后插的草稿影会抢走正式签发帖），
  改由 :func:`authoritative_cert` 按“现行已签发 > 现行草稿 > 作废”选权威行；
- :func:`cert_tracks` 给出正式轨 / 草稿轨 / 归档屉的分轨只读视图，纹章色调逐行权威；
- :func:`issue_gate` 只评七道上游闸（cert_issued 是被决定项，不入闸），
  商检以 insp_svc.inspection_evidence 行级旁证为准，防跨表假绿；
- 真正的占用锁/票夹/条件更新在 cert_svc.issue_cert 的原子事务内，
  :func:`joint_issue_cert` 是联读席唯一抬签入口。
"""
from __future__ import annotations

from typing import Any

from db import connect
from services.retort_rules import readiness_from_snapshot


def _row(conn, sql: str, args: tuple = ()) -> Any:
    return conn.execute(sql, args).fetchone()


def authoritative_cert(batch_no: str) -> dict[str, Any] | None:
    """选该批次当前权威合格单：现行（未归档）已签发优先，其次现行草稿，再作废。

    杜绝“后插草稿影 id 更大 -> ORDER BY id DESC 抢读”导致签发帖与草稿纹不同步。
    """
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM out_cert WHERE batch_no=? AND COALESCE(archived,0)=0 "
            "ORDER BY CASE status WHEN '已签发' THEN 0 WHEN '草稿' THEN 1 "
            "WHEN '作废' THEN 2 ELSE 3 END, id DESC LIMIT 1",
            (batch_no,),
        ).fetchone()
    return dict(row) if row else None


def cert_tracks(batch_no: str) -> dict[str, Any]:
    """合格单分轨视图：正式轨（已签发）、草稿轨（未归档草稿）、归档屉（只读旧影）。"""
    from services import cert_svc

    with connect() as conn:
        active = conn.execute(
            "SELECT * FROM out_cert WHERE batch_no=? AND COALESCE(archived,0)=0 ORDER BY id ASC",
            (batch_no,),
        ).fetchall()
        archived = conn.execute(
            "SELECT * FROM out_cert WHERE batch_no=? AND COALESCE(archived,0)=1 ORDER BY id ASC",
            (batch_no,),
        ).fetchall()
    formal: dict[str, Any] | None = None
    drafts: list[dict[str, Any]] = []
    for r in active:
        item = cert_svc.serialize(dict(r))
        if item["status"] == "已签发" and formal is None:
            formal = item
        elif item["status"] == "草稿":
            drafts.append(item)
        elif item["status"] == "作废":
            drafts.append(item)
    return {
        "batch_no": batch_no,
        "formal": formal,
        "drafts": drafts,
        "archive": [cert_svc.serialize(dict(r)) for r in archived],
    }


def snapshot(batch_no: str) -> dict[str, Any]:
    with connect() as conn:
        can = _row(conn, "SELECT * FROM can_batch WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,))
        vent = _row(conn, "SELECT * FROM vent_seal WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,))
        curve = _row(conn, "SELECT * FROM retort_curve WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,))
        f0 = _row(conn, "SELECT * FROM f0_total WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,))
        cool = _row(conn, "SELECT * FROM cool_depress WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,))
        insp = _row(conn, "SELECT * FROM qc_inspection WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,))
        incu = _row(conn, "SELECT * FROM hold_incubation WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,))
    cert = authoritative_cert(batch_no)
    snap = {
        "batch_no": batch_no,
        "can": dict(can) if can else None,
        "vent": dict(vent) if vent else None,
        "curve": dict(curve) if curve else None,
        "f0": dict(f0) if f0 else None,
        "cool": dict(cool) if cool else None,
        "insp": dict(insp) if insp else None,
        "incu": dict(incu) if incu else None,
        "cert": cert,
        "cert_tracks": cert_tracks(batch_no),
    }
    snap["readiness"] = readiness_from_snapshot(snap)
    return snap


def issue_gate(batch_no: str) -> dict[str, Any]:
    """联读席抬签闸：七道上游工序齐套判定（不含 cert_issued 本身）。

    返回 {ready, reasons, checks, insp_evidence}。任一闸不过即 ready=False，
    reasons 为可直接落到合格单条的中文拒因。
    """
    snap = snapshot(batch_no)
    checks = [c for c in snap["readiness"]["checks"] if c["code"] != "cert_issued"]
    reasons = [str(c["detail"]) for c in checks if not c["ok"]]

    # 商检旁证以 insp_svc 行级证据为权威（防止 cert/insp 跨表假绿互相染红）
    from services import insp_svc

    evidence = insp_svc.inspection_evidence(batch_no)
    if not evidence.get("passed"):
        reasons = [r for r in reasons if "商检" not in r]
        reasons.append(str(evidence.get("reason") or "商检须已过"))

    # 去重保序
    seen: set[str] = set()
    uniq: list[str] = []
    for r in reasons:
        if r and r not in seen:
            seen.add(r)
            uniq.append(r)
    return {
        "batch_no": batch_no,
        "ready": not uniq,
        "reasons": uniq,
        "checks": checks,
        "insp_evidence": evidence,
        "cert_tracks": snap.get("cert_tracks"),
    }


def joint_issue_cert(cert_id: int, actor: str) -> dict[str, Any]:
    """联读席签发唯一入口：转 cert_svc 原子占用锁事务（闸判定在锁内由其调用）。"""
    from services import cert_svc

    return cert_svc.issue_cert(cert_id, actor)


def triage() -> dict[str, Any]:
    hints: list[dict[str, str]] = []
    with connect() as conn:
        for row in conn.execute("SELECT * FROM can_batch WHERE status='草稿'").fetchall():
            hints.append({"kind": "装罐草稿", "ref": row["batch_no"], "text": "草稿装罐不得开排气封口"})
        for row in conn.execute("SELECT * FROM vent_seal WHERE status='试排'").fetchall():
            hints.append({"kind": "试排", "ref": row["batch_no"], "text": "试排禁开杀菌曲线"})
        for row in conn.execute("SELECT * FROM retort_curve WHERE status='杀菌中'").fetchall():
            hints.append({"kind": "杀菌中", "ref": row["batch_no"], "text": "杀菌进行中禁改目标温度工艺档"})
        for row in conn.execute("SELECT * FROM retort_curve WHERE status!='已闭档'").fetchall():
            if row["status"] == "杀菌中":
                continue
            hints.append({"kind": "曲线未闭", "ref": row["batch_no"], "text": "曲线未闭禁累计 F0"})
        for row in conn.execute("SELECT * FROM f0_total WHERE status!='已达标'").fetchall():
            hints.append({"kind": "F0未达", "ref": row["batch_no"], "text": "F0 未达禁开冷却减压"})
        for row in conn.execute("SELECT * FROM cool_depress WHERE status!='已稳温'").fetchall():
            hints.append({"kind": "冷却未稳", "ref": row["batch_no"], "text": "冷却未稳禁商检抽样"})
        for row in conn.execute("SELECT * FROM qc_inspection WHERE status!='已过'").fetchall():
            hints.append({"kind": "商检未过", "ref": row["batch_no"], "text": "商检未过禁开保温试验"})
        for row in conn.execute("SELECT * FROM hold_incubation WHERE status='失败'").fetchall():
            hints.append({"kind": "保温失败", "ref": row["batch_no"], "text": "保温失败禁签发合格单"})
        for row in conn.execute("SELECT * FROM out_cert WHERE status='草稿' AND COALESCE(archived,0)=0").fetchall():
            reason = row["reject_reason"] if "reject_reason" in row.keys() else ""
            text = "草稿合格单不得冒充已签发" + (("；拒因：" + reason) if reason else "")
            hints.append({"kind": "草稿合格单", "ref": row["cert_no"], "text": text})
        for row in conn.execute("SELECT * FROM out_cert WHERE status='已签发'").fetchall():
            hints.append({"kind": "已签发", "ref": row["cert_no"], "text": "已签发禁回改草稿合格单"})
        for row in conn.execute("SELECT * FROM out_cert WHERE COALESCE(archived,0)=1").fetchall():
            hints.append({"kind": "归档影", "ref": row["cert_no"], "text": "草稿影沉归档屉，只读不得抬签"})
    return {"count": len(hints), "items": hints[:80]}


def board() -> dict[str, Any]:
    with connect() as conn:
        batches = conn.execute("SELECT batch_no, status FROM can_batch ORDER BY id").fetchall()
    cards = []
    for p in batches:
        snap = snapshot(p["batch_no"])
        cards.append(
            {
                "batch_no": p["batch_no"],
                "status": p["status"],
                "blocked_count": snap["readiness"]["blocked_count"],
                "summary_zh": snap["readiness"]["summary_zh"],
            }
        )
    return {"count": len(cards), "items": cards}
