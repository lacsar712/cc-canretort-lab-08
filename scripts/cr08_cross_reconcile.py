#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cr08_cross_reconcile · CR-F08 跨表账实联剔（巡页五页 + 合格单对读）。

对巡页落账的 CERT-景迈03 / BATCH-景迈03 世界做一次跨表勾稽：

  装罐批 can_batch ── 排气封口 vent_seal ── 杀菌釜曲线 retort_curve
  ── F0累计 f0_total ── 冷却减压 cool_depress ── 商检抽样 qc_inspection
  ── 保温试验 hold_incubation ── 出库合格单 out_cert / cert_issue_ticket / audit_log

核对口径（与三红测试、batch_gate 七闸一致）：
  1. 七段上游状态全部到达签发态，F0≥MIN_F0(12.0)，各单号与批号串联；
  2. 出库合格单正本 CERT-景迈03 唯一已签发：行状态/纹章键/角标绑定/签发时间/空拒因；
  3. 合格单 F0 引用 == f0_total.F0-JM03 单号（跨表账实相符）；
  4. 旁路影 CERT-景迈03-影 已沉只读归档屉：archived=1、状态仍草稿、纹章仍 draft:…；
  5. 票夹：正本 issued 票恰好 1 张且草稿纹章键捺入；审计 action='issue' 恰好 1 条；
  6. 服务层行级纹章对读：正本 seal-issued/green，归档影 seal-draft/silver。

用法：
  /tmp/cr08venv/bin/python scripts/cr08_cross_reconcile.py \
      --data-dir /tmp/cr08_jingmai_data
退出码 0 = 全部勾稽相符；1 = 有账实不符（打印 FAIL 明细）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import db  # noqa: E402
from services import cert_svc  # noqa: E402
from services.policy import MIN_F0  # noqa: E402

BATCH = "BATCH-景迈03"
CERT_MAIN = "CERT-景迈03"
CERT_SHADOW = "CERT-景迈03-影"

CHAIN = [
    ("装罐批", "can_batch", "batch_no", "齐套", lambda r: r["status"]),
    ("排气封口", "vent_seal", "vent_no", "正式排气", lambda r: r["status"]),
    ("杀菌釜曲线", "retort_curve", "curve_no", "已闭档", lambda r: r["status"]),
    ("F0累计", "f0_total", "f0_no", "已达标", lambda r: r["status"]),
    ("冷却减压", "cool_depress", "cool_no", "已稳温", lambda r: r["status"]),
    ("商检抽样", "qc_inspection", "insp_no", "已过", lambda r: r["status"]),
    ("保温试验", "hold_incubation", "incu_no", "已通过", lambda r: r["status"]),
]


class Report:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    def check(self, stage: str, item: str, actual, expected, ok: bool) -> bool:
        self.rows.append({"stage": stage, "item": item, "actual": str(actual),
                          "expected": str(expected), "ok": bool(ok)})
        return bool(ok)

    @property
    def passed(self) -> int:
        return sum(1 for r in self.rows if r["ok"])

    @property
    def failed(self) -> int:
        return sum(1 for r in self.rows if not r["ok"])


def run(data_dir: Path) -> Report:
    rep = Report()
    db.DATA = data_dir
    db.DB_PATH = data_dir / "canretort.sqlite3"
    if not db.DB_PATH.is_file():
        rep.check("账册", "数据库存在", db.DB_PATH, "已由 cr08_world 播种", False)
        return rep

    with db.connect() as conn:
        # ---- 七段主链逐表勾稽 ----
        for stage, table, no_col, want_status, status_of in CHAIN:
            row = conn.execute(
                f"SELECT * FROM {table} WHERE batch_no=? ORDER BY id DESC LIMIT 1", (BATCH,)
            ).fetchone()
            if row is None:
                rep.check(stage, f"{table} 有 {BATCH} 落账", "无行", "存在主链行", False)
                continue
            no_val = row[no_col]
            status = status_of(row)
            rep.check(stage, f"{no_col}={no_val} 状态", status, want_status, status == want_status)
            rep.check(stage, "批号串联", row["batch_no"], BATCH, row["batch_no"] == BATCH)

        f0 = conn.execute("SELECT * FROM f0_total WHERE batch_no=? ORDER BY id DESC LIMIT 1", (BATCH,)).fetchone()
        if f0 is not None:
            rep.check("F0累计", "F0 最小值达标", f0["f0_min"], f">= {MIN_F0}",
                      float(f0["f0_min"]) >= float(MIN_F0))

        # ---- 合格单正本 ----
        main = conn.execute("SELECT * FROM out_cert WHERE cert_no=? ORDER BY id DESC LIMIT 1", (CERT_MAIN,)).fetchone()
        if main is None:
            rep.check("出库合格单", f"{CERT_MAIN} 存在", "无行", "存在正本", False)
        else:
            rep.check("出库合格单", "正本状态", main["status"], "已签发", main["status"] == "已签发")
            rep.check("出库合格单", "正本现行轨 archived", main["archived"], 0, int(main["archived"]) == 0)
            rep.check("出库合格单", "正本纹章键", main["emblem_key"], "issued", main["emblem_key"] == "issued")
            rep.check("出库合格单", "签发函改绑草稿角标帖", main["corner_ref"], f"draft:{CERT_MAIN}",
                      main["corner_ref"] == f"draft:{CERT_MAIN}")
            rep.check("出库合格单", "签发时间已落", main["issued_at"], "非空 ISO 时间", bool(main["issued_at"]))
            rep.check("出库合格单", "签发后拒因清空", repr(main["reject_reason"]), "''", main["reject_reason"] == "")
            if f0 is not None:
                rep.check("跨表账实", "合格单 F0 引用 == F0 累计单号", main["f0_ref"], f0["f0_no"],
                          main["f0_ref"] == f0["f0_no"])

            issued_active = conn.execute(
                "SELECT COUNT(*) c FROM out_cert WHERE batch_no=? AND status='已签发' AND archived=0",
                (BATCH,),
            ).fetchone()["c"]
            rep.check("分轨唯一", "本批现行已签发合格单数", issued_active, 1, int(issued_active) == 1)

            # ---- 票夹 / 审计 ----
            t_issued = conn.execute(
                "SELECT COUNT(*) c FROM cert_issue_ticket WHERE cert_id=? AND outcome='issued'",
                (main["id"],),
            ).fetchone()["c"]
            rep.check("签发切流票夹", "正本 issued 票张数", t_issued, 1, int(t_issued) == 1)
            t_key = conn.execute(
                "SELECT draft_emblem_key FROM cert_issue_ticket WHERE cert_id=? AND outcome='issued' ORDER BY id DESC LIMIT 1",
                (main["id"],),
            ).fetchone()
            rep.check("签发切流票夹", "草稿纹章键捺入票夹",
                      t_key["draft_emblem_key"] if t_key else None, f"draft:{CERT_MAIN}",
                      t_key is not None and t_key["draft_emblem_key"] == f"draft:{CERT_MAIN}")
            a_issue = conn.execute(
                "SELECT COUNT(*) c FROM audit_log WHERE table_name='out_cert' AND row_id=? AND action='issue'",
                (main["id"],),
            ).fetchone()["c"]
            rep.check("审计账册", "action=issue 条数", a_issue, 1, int(a_issue) == 1)

        # ---- 旁路影：沉只读归档屉，草稿纹章保持 ----
        shadow = conn.execute("SELECT * FROM out_cert WHERE cert_no=? ORDER BY id DESC LIMIT 1", (CERT_SHADOW,)).fetchone()
        if shadow is None:
            rep.check("旧影归档屉", f"{CERT_SHADOW} 存在", "无行", "存在草稿影", False)
        else:
            rep.check("旧影归档屉", "影状态保持草稿", shadow["status"], "草稿", shadow["status"] == "草稿")
            rep.check("旧影归档屉", "影已归档 archived=1", shadow["archived"], 1, int(shadow["archived"]) == 1)
            rep.check("旧影归档屉", "影草稿纹章键保持", shadow["emblem_key"], f"draft:{CERT_SHADOW}",
                      shadow["emblem_key"] == f"draft:{CERT_SHADOW}")

    # ---- 服务层行级纹章对读（前端同一权威口径）----
    issued_list = cert_svc.list_issued()
    rep.check("服务层对读", "list_issued 单号序列",
              [i["cert_no"] for i in issued_list], [CERT_MAIN],
              [i["cert_no"] for i in issued_list] == [CERT_MAIN])
    archive_list = cert_svc.list_archive()
    sh = next((i for i in archive_list if i["cert_no"] == CERT_SHADOW), None)
    rep.check("服务层对读", "归档屉可见草稿影", bool(sh), True, sh is not None)
    if sh is not None:
        rep.check("服务层对读", "归档影徽章色调", sh["badge"]["tone"], "draft（银灰）",
                  sh["badge"]["tone"] == "draft" and sh["badge"]["cls"] == "seal-draft")
        rep.check("服务层对读", "归档影不在现行列表",
                  all(i["cert_no"] != CERT_SHADOW for i in cert_svc.list_items()), True,
                  all(i["cert_no"] != CERT_SHADOW for i in cert_svc.list_items()))
    if main is not None:
        fresh = cert_svc.get_item(main["id"])
        rep.check("服务层对读", "正本徽章色调/样式",
                  (fresh["badge"]["tone"], fresh["badge"]["cls"]), ("issued", "seal-issued"),
                  fresh["badge"]["tone"] == "issued" and fresh["badge"]["cls"] == "seal-issued")

    return rep


def main() -> int:
    ap = argparse.ArgumentParser(description="CR-F08 跨表账实联剔")
    ap.add_argument("--data-dir", default="/tmp/cr08_jingmai_data")
    args = ap.parse_args()
    rep = run(Path(args.data_dir))

    print("=" * 96)
    print(f"CR-F08 跨表账实联剔 · 数据目录 {args.data_dir}")
    print("=" * 96)
    print(f"{'环节':<10}{'核对项':<34}{'账内实况':<28}{'期望':<22}判定")
    print("-" * 96)
    for r in rep.rows:
        mark = "✓ PASS" if r["ok"] else "✗ FAIL"
        print(f"{r['stage']:<10}{r['item']:<34}{r['actual']:<28}{r['expected']:<22}{mark}")
    print("-" * 96)
    verdict = f"勾稽相符：{rep.passed} 项通过，{rep.failed} 项不符" if rep.failed == 0 else f"账实不符：{rep.failed} 项 FAIL"
    print("判定:", verdict)
    print("=" * 96)

    out = ROOT / "scripts" / "cr08_cross_reconcile.result.json"
    out.write_text(json.dumps({"data_dir": args.data_dir, "passed": rep.passed,
                               "failed": rep.failed, "rows": rep.rows}, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print("明细已写入:", out)
    return 0 if rep.failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
