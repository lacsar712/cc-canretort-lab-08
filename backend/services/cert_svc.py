# -*- coding: utf-8 -*-
"""罐头杀菌釜台 · 出库合格单（杀菌釜主链末端，CR-F08 切口：草稿合格单禁冒充已签发）。

签发唯一合法入口是 :func:`issue_cert`（联读席抬签）：
  联读七闸（装罐齐套→正式排气→曲线闭档→F0 达标→冷却稳温→商检已过→保温通过）
  全过 + 账册占用锁（BEGIN IMMEDIATE + 事务内复核 + 条件更新）+ 签发切流票夹。
通用状态口 :func:`update_status` 与新建口 :func:`create_item` 均不得把草稿写成已签发；
拒因持久留在 out_cert.reject_reason；纹章色调只认本行 status/emblem_key，
草稿永远是 draft 银灰纹章，不得被批次齐套或同批正式单染成签绿。
"""
from __future__ import annotations

import sqlite3
from typing import Any

import db
from db import audit, connect, now_iso


# ---------------------------------------------------------------------------
# 域异常
# ---------------------------------------------------------------------------
class CertError(ValueError):
    """出库合格单签发域错误基类（同时是 ValueError，HTTP 层按 4xx 映射）。"""


class CertIssueBlocked(CertError):
    """联读闸/状态/归档轨不允许抬签；拒因已留在合格单条与票夹。"""

    def __init__(self, message: str, *, reason: str | None = None, item: dict[str, Any] | None = None):
        super().__init__(message)
        self.reason = reason or str(message)
        self.item = item


class CertIssueOccupied(CertError):
    """同窗抢抬签：账册占用锁/条件更新判定已有一端落签，败端不得并写。"""

    def __init__(self, message: str, *, item: dict[str, Any] | None = None):
        super().__init__(message)
        self.item = item


# ---------------------------------------------------------------------------
# 行级纹章（唯一色调权威：只看本行，不看批次/最新行/邻表）
# ---------------------------------------------------------------------------
SEAL_DRAFT = "draft"
SEAL_ISSUED = "issued"
SEAL_VOID = "void"


def badge_of(row: dict[str, Any]) -> dict[str, str]:
    """返回合格单行的纹章描述。草稿恒为银灰 draft，绝不可能返回签绿 issued。"""
    status = str(row.get("status") or "")
    key = str(row.get("emblem_key") or "")
    cert_no = str(row.get("cert_no") or "")
    if status == "已签发":
        return {"key": key or "issued", "tone": SEAL_ISSUED, "label": "已签发纹章", "cls": "seal-issued"}
    if status == "作废":
        return {"key": key or "void", "tone": SEAL_VOID, "label": "作废纹章", "cls": "seal-void"}
    return {
        "key": key or ("draft:" + cert_no if cert_no else "draft"),
        "tone": SEAL_DRAFT,
        "label": "草稿纹章",
        "cls": "seal-draft",
    }


def serialize(row: dict[str, Any] | sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    data.setdefault("reject_reason", "")
    data.setdefault("emblem_key", "")
    data.setdefault("corner_ref", "")
    data.setdefault("archived", 0)
    data.setdefault("issued_at", "")
    data["badge"] = badge_of(data)
    data["archived"] = int(data.get("archived") or 0)
    return data


# ---------------------------------------------------------------------------
# 读口
# ---------------------------------------------------------------------------
def list_items(limit: int = 200, *, include_archived: bool = False) -> list[dict[str, Any]]:
    sql = "SELECT * FROM out_cert"
    if not include_archived:
        sql += " WHERE COALESCE(archived,0)=0"
    sql += " ORDER BY id DESC LIMIT ?"
    with connect() as conn:
        rows = conn.execute(sql, (limit,)).fetchall()
    return [serialize(r) for r in rows]


def list_issued(limit: int = 200) -> list[dict[str, Any]]:
    """正式集合：现行、未归档、status=已签发 的行（抬签验核只看这里不增生）。"""
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM out_cert WHERE status='已签发' AND COALESCE(archived,0)=0 "
            "ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [serialize(r) for r in rows]


def list_archive(limit: int = 200) -> list[dict[str, Any]]:
    """归档屉：已沉轨的旧影/草稿，只读。"""
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM out_cert WHERE COALESCE(archived,0)=1 ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [serialize(r) for r in rows]


def get_item(item_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM out_cert WHERE id=?", (item_id,)).fetchone()
    return serialize(r) if r else None


# ---------------------------------------------------------------------------
# 写口：新建（只能是草稿）
# ---------------------------------------------------------------------------
def create_item(payload: dict[str, Any], actor: str) -> dict[str, Any]:
    data = dict(payload or {})
    data.setdefault("note", "")
    data.setdefault("actor", "system")
    if data.get("cert_no") in (None, ""):
        raise ValueError("cert_no不能为空")
    if data.get("batch_no") in (None, ""):
        raise ValueError("batch_no不能为空")
    if data.get("f0_ref") in (None, ""):
        raise ValueError("f0_ref不能为空")

    raw_status = str(data.get("status") or "草稿")
    if raw_status != "草稿":
        raise ValueError(
            "出库合格单新建只能为「草稿」；合格单命运须经联读席抬签裁定，禁止直接写入已签发/作废"
        )
    data["status"] = "草稿"
    draft_key = "draft:" + str(data["cert_no"])
    data["emblem_key"] = draft_key

    data["created_at"] = now_iso()
    data["updated_at"] = now_iso()
    data["actor"] = actor or data.get("actor") or "system"
    cols = [
        "cert_no", "batch_no", "f0_ref", "status", "note", "actor",
        "created_at", "updated_at", "reject_reason", "emblem_key",
        "corner_ref", "archived", "issued_at",
    ]
    values = [
        data.get(c) if c not in ("reject_reason", "corner_ref", "archived", "issued_at")
        else (data.get(c) or ("" if c != "archived" else 0))
        for c in cols
    ]
    ph = ", ".join("?" for _ in cols)
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO out_cert (" + ", ".join(cols) + ") VALUES (" + ph + ")",
            values,
        )
        conn.commit()
        item_id = int(cur.lastrowid)
    audit("out_cert", item_id, "create", "出库合格单草稿写入（草稿纹章 %s）" % draft_key, actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("写入后读取失败")
    return item


# ---------------------------------------------------------------------------
# 写口：通用状态变更（不得充当抬签旁路）
# ---------------------------------------------------------------------------
def update_status(item_id: int, status: str, actor: str) -> dict[str, Any]:
    if not status:
        raise ValueError("状态不能为空")
    from services.policy import transition_note, validate_status

    validate_status("out_cert", status)
    old = get_item(item_id)
    if not old:
        raise ValueError("记录不存在")
    old_status = str(old.get("status") or "")
    if status == "已签发" and old_status != "已签发":
        raise ValueError(
            "草稿/非签发态合格单不得经通用状态口直接抬成已签发；"
            "请走联读席签发 POST /api/certificates/%s/issue（联读闸＋账册占用锁＋签发切流票夹）" % item_id
        )
    if old_status == "已签发" and status == "草稿":
        raise ValueError("已签发合格单禁回改草稿；签发轨与草稿轨分轨只读")

    with connect() as conn:
        conn.execute(
            "UPDATE out_cert SET status=?, updated_at=? WHERE id=?",
            (status, now_iso(), item_id),
        )
        conn.commit()
    audit("out_cert", item_id, "status",
          transition_note("out_cert", old_status, status), actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("记录不存在")
    return item


# ---------------------------------------------------------------------------
# 归档屉：草稿影沉轨（纹章/状态不变，只读）
# ---------------------------------------------------------------------------
def archive_cert(item_id: int, actor: str, reason: str = "草稿影沉只读归档屉") -> dict[str, Any]:
    old = get_item(item_id)
    if not old:
        raise ValueError("记录不存在")
    if int(old.get("archived") or 0) == 1:
        return old
    if str(old.get("status") or "") == "已签发":
        raise ValueError("现行已签发纹章不得沉入归档屉；归档屉只收草稿影/作废单")
    ts = now_iso()
    with connect() as conn:
        conn.execute("UPDATE out_cert SET archived=1, updated_at=? WHERE id=?", (ts, item_id))
        conn.execute(
            "INSERT INTO cert_issue_ticket(cert_id,cert_no,batch_no,draft_emblem_key,outcome,reason,actor,created_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (item_id, old["cert_no"], old["batch_no"], old.get("emblem_key") or "",
             "archived", reason, actor or "system", ts),
        )
        conn.commit()
    audit("out_cert", item_id, "archive", reason, actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("写入后读取失败")
    return item


# ---------------------------------------------------------------------------
# 联读席签发：唯一抬签入口（占用锁 + 票夹 + 拒因留条）
# ---------------------------------------------------------------------------
def _ticket_insert(
    conn: sqlite3.Connection,
    cert: dict[str, Any],
    actor: str,
    outcome: str,
    reason: str,
    draft_key: str,
    ts: str,
) -> None:
    conn.execute(
        "INSERT INTO cert_issue_ticket(cert_id,cert_no,batch_no,draft_emblem_key,outcome,reason,actor,created_at)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (int(cert["id"]), cert.get("cert_no", ""), cert.get("batch_no", ""),
         draft_key, outcome, reason, actor or "system", ts),
    )


def _audit_insert(
    conn: sqlite3.Connection,
    row_id: int,
    action: str,
    detail: str,
    actor: str,
    ts: str,
) -> None:
    conn.execute(
        "INSERT INTO audit_log(table_name,row_id,action,detail,actor,created_at) VALUES (?,?,?,?,?,?)",
        ("out_cert", row_id, action, detail, actor or "system", ts),
    )


def issue_cert(item_id: int, actor: str) -> dict[str, Any]:
    """联读席抬签。成功返回已签发的合格单行（含行级 badge）；失败抛 CertIssueBlocked/
    CertIssueOccupied，且拒因/占用记录已落票夹与合格单条。"""
    actor = actor or "system"
    # 独立连接 + 显式立即写锁：同窗并发抬签在此串行化，败端事务内复核到已签发。
    conn = sqlite3.connect(str(db.DB_PATH), timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout=30000")
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM out_cert WHERE id=?", (item_id,)).fetchone()
        if row is None:
            conn.execute("COMMIT")
            raise CertError("合格单不存在")
        cert = dict(row)
        cid = int(cert["id"])
        cert_no = str(cert.get("cert_no") or "")
        batch_no = str(cert.get("batch_no") or "")
        status = str(cert.get("status") or "")
        draft_key = str(cert.get("emblem_key") or "") or ("draft:" + cert_no)
        ts = now_iso()

        # 已签发：同窗重复抬签 -> 占用拒绝（叠两份已签发的第一道闸）
        if status == "已签发":
            reason = "同窗抬签占用：合格单 %s 已签发，账册占用锁拒绝并写" % cert_no
            _ticket_insert(conn, cert, actor, "occupied", reason, draft_key, ts)
            _audit_insert(conn, cid, "issue_occupied", reason, actor, ts)
            conn.execute("COMMIT")
            raise CertIssueOccupied(reason, item=get_item(cid))

        # 作废/归档轨：不得抬签
        if status == "作废" or int(cert.get("archived") or 0) == 1:
            reason = "作废/归档屉合格单 %s 为只读轨，不得抬签" % cert_no
            conn.execute(
                "UPDATE out_cert SET reject_reason=?, emblem_key=?, updated_at=? WHERE id=?",
                (reason, draft_key, ts, cid),
            )
            _ticket_insert(conn, cert, actor, "rejected", reason, draft_key, ts)
            _audit_insert(conn, cid, "issue_rejected", reason, actor, ts)
            conn.execute("COMMIT")
            raise CertIssueBlocked(reason, reason=reason, item=get_item(cid))

        # 批次级唯一正式集合：同批已有另一张现行已签发单时，草稿影不得重复抬签
        other = conn.execute(
            "SELECT * FROM out_cert WHERE batch_no=? AND status='已签发' "
            "AND id<>? AND COALESCE(archived,0)=0 ORDER BY id LIMIT 1",
            (batch_no, cid),
        ).fetchone()
        if other is not None:
            reason = ("批次 %s 已有正式签发 %s；草稿影不得重复抬签，"
                      "应沉只读归档屉（双轨分流，不得叠两份已签发）"
                      % (batch_no, other["cert_no"]))
            conn.execute(
                "UPDATE out_cert SET reject_reason=?, emblem_key=?, updated_at=? WHERE id=?",
                (reason, draft_key, ts, cid),
            )
            _ticket_insert(conn, cert, actor, "rejected", reason, draft_key, ts)
            _audit_insert(conn, cid, "issue_rejected", reason, actor, ts)
            conn.execute("COMMIT")
            raise CertIssueBlocked(reason, reason=reason, item=get_item(cid))

        # 联读七闸（只读拼装；商检旁证以 insp_svc 行级证据为准）
        from services import batch_gate

        gate = batch_gate.issue_gate(batch_no)
        if not gate.get("ready"):
            detail = "；".join(str(r) for r in gate.get("reasons") if r) or "联读齐套闸未过"
            reason = "联读席签发被拒：" + detail
            conn.execute(
                "UPDATE out_cert SET reject_reason=?, emblem_key=?, updated_at=? WHERE id=?",
                (reason, draft_key, ts, cid),
            )
            _ticket_insert(conn, cert, actor, "rejected", reason, draft_key, ts)
            _audit_insert(conn, cid, "issue_rejected", reason, actor, ts)
            conn.execute("COMMIT")
            raise CertIssueBlocked(reason, reason=reason, item=get_item(cid))

        # 齐套拍板：条件更新只允许 草稿 -> 已签发；rowcount 兜底竞态
        cur = conn.execute(
            "UPDATE out_cert SET status='已签发', reject_reason='', emblem_key='issued', "
            "corner_ref=COALESCE(NULLIF(corner_ref,''), ?), issued_at=?, updated_at=? "
            "WHERE id=? AND status='草稿'",
            (draft_key, ts, ts, cid),
        )
        if cur.rowcount != 1:
            conn.execute("ROLLBACK")
            reason = "抬签竞态：合格单 %s 状态已被同窗改动，占用锁拒绝并写" % cert_no
            raise CertIssueOccupied(reason, item=get_item(cid))

        _ticket_insert(
            conn, cert, actor, "issued",
            "联读七闸齐套通过；草稿纹章键 %s 捺入签发切流票夹，签发函绑定草稿角标帖" % draft_key,
            draft_key, ts,
        )
        _audit_insert(
            conn, cid, "issue",
            "联读席签发：%s 草稿纹章[%s] -> 已签发纹章（批 %s）" % (cert_no, draft_key, batch_no),
            actor, ts,
        )
        conn.execute("COMMIT")
    except CertError:
        raise
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise
    finally:
        conn.close()

    item = get_item(item_id)
    if not item:
        raise CertError("签发后读取失败")
    return item


# ---------------------------------------------------------------------------
# 通用检索/汇总/跨表（脚手架保留）
# ---------------------------------------------------------------------------
def search_keyword(kw: str) -> list[dict[str, Any]]:
    kw = (kw or "").strip()
    rows = list_items(500, include_archived=True)
    if not kw:
        return rows
    return [r for r in rows if kw in "|".join(str(v) for v in r.values())]


def summarize() -> dict[str, Any]:
    rows = list_items(500)
    by: dict[str, int] = {}
    for r in rows:
        st = str(r.get("status") or "未知")
        by[st] = by.get(st, 0) + 1
    return {"title": "出库合格单", "total": len(rows), "by_status": by}


def page_bundle() -> dict[str, Any]:
    return {
        "service": "cert_svc.py",
        "title": "出库合格单",
        "table": "out_cert",
        "summary": summarize(),
        "note": "出库合格单写口只服务本工序；签发须走联读席 issue_cert，下游可读须走 batch_gate 联读。",
    }


def batch_cross_snapshot(batch_no: str) -> dict[str, Any]:
    with connect() as conn:
        pile = conn.execute("SELECT * FROM pile_batch WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,)).fetchone()
        intake = None
        if pile:
            intake = conn.execute("SELECT * FROM leaf_intake WHERE intake_no=? ORDER BY id DESC LIMIT 1", (pile["intake_no"],)).fetchone()
        turn = conn.execute("SELECT * FROM turn_log WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,)).fetchone()
        climate = conn.execute("SELECT * FROM climate_patrol WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,)).fetchone()
        moisture = conn.execute("SELECT * FROM moisture_test WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,)).fetchone()
        judge = conn.execute("SELECT * FROM ferment_judge WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,)).fetchone()
        store = conn.execute("SELECT * FROM dry_store WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,)).fetchone()
        blend = conn.execute("SELECT * FROM blend_seal WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,)).fetchone()
    return {
        "batch_no": batch_no,
        "intake": dict(intake) if intake else None,
        "pile": dict(pile) if pile else None,
        "turn": dict(turn) if turn else None,
        "climate": dict(climate) if climate else None,
        "moisture": dict(moisture) if moisture else None,
        "judge": dict(judge) if judge else None,
        "store": dict(store) if store else None,
        "blend": dict(blend) if blend else None,
    }


def retort_check_01() -> str:
    """釜台值班核对 1：出库合格单与邻工序对照。"""
    s = summarize()
    return '出库合格单核对1 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_02() -> str:
    """釜台值班核对 2：出库合格单与邻工序对照。"""
    s = summarize()
    return '出库合格单核对2 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_03() -> str:
    """釜台值班核对 3：出库合格单与邻工序对照。"""
    s = summarize()
    return '出库合格单核对3 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_04() -> str:
    """釜台值班核对 4：出库合格单与邻工序对照。"""
    s = summarize()
    return '出库合格单核对4 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_05() -> str:
    """釜台值班核对 5：出库合格单与邻工序对照。"""
    s = summarize()
    return '出库合格单核对5 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_06() -> str:
    """釜台值班核对 6：出库合格单与邻工序对照。"""
    s = summarize()
    return '出库合格单核对6 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_07() -> str:
    """釜台值班核对 7：出库合格单与邻工序对照。"""
    s = summarize()
    return '出库合格单核对7 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_08() -> str:
    """釜台值班核对 8：出库合格单与邻工序对照。"""
    s = summarize()
    return '出库合格单核对8 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_09() -> str:
    """釜台值班核对 9：出库合格单与邻工序对照。"""
    s = summarize()
    return '出库合格单核对9 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_10() -> str:
    """釜台值班核对 10：出库合格单与邻工序对照。"""
    s = summarize()
    return '出库合格单核对10 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_11() -> str:
    """釜台值班核对 11：出库合格单与邻工序对照。"""
    s = summarize()
    return '出库合格单核对11 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_12() -> str:
    """釜台值班核对 12：出库合格单与邻工序对照。"""
    s = summarize()
    return '出库合格单核对12 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_13() -> str:
    """釜台值班核对 13：出库合格单与邻工序对照。"""
    s = summarize()
    return '出库合格单核对13 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_14() -> str:
    """釜台值班核对 14：出库合格单与邻工序对照。"""
    s = summarize()
    return '出库合格单核对14 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_15() -> str:
    """釜台值班核对 15：出库合格单与邻工序对照。"""
    s = summarize()
    return '出库合格单核对15 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_16() -> str:
    """釜台值班核对 16：出库合格单与邻工序对照。"""
    s = summarize()
    return '出库合格单核对16 total=' + str(s['total']) + ' by=' + str(s['by_status'])


def retort_bundle() -> list[str]:
    return [fn() for fn in [retort_check_01, retort_check_02, retort_check_03, retort_check_04, retort_check_05, retort_check_06, retort_check_07, retort_check_08, retort_check_09, retort_check_10, retort_check_11, retort_check_12, retort_check_13, retort_check_14, retort_check_15, retort_check_16]]
