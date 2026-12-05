# -*- coding: utf-8 -*-
"""CR-F08 共享夹具：在指定数据目录构建 CERT-景迈03 齐套主链世界。

主链八段（装罐批→排气封口→杀菌釜曲线→F0累计→冷却减压→商检抽样→保温试验→出库合格单）
全部处于可签发态；out_cert 含：
  - CERT-景迈03     正本草稿（draft:CERT-景迈03 草稿纹章键），供抢抬签；
  - CERT-景迈03-影  后插的旁路草稿影（id 更大，复现 id DESC 抢读/错涂风险）。

被 scripts/race_cr_cert_08.py 与 scripts/cr08_patrol_seed.py 复用；
三个 pytest 红档各自在 tests/ 内用 tmp_path 自建等价夹具，互不依赖。
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import db  # noqa: E402
from services import cert_svc  # noqa: E402

BATCH = "BATCH-景迈03"
CERT_MAIN = "CERT-景迈03"
CERT_SHADOW = "CERT-景迈03-影"


def build_world(data_dir: str | Path, *, with_shadow: bool = True) -> dict[str, Any]:
    data = Path(data_dir)
    data.mkdir(parents=True, exist_ok=True)
    # 显式重定向 db 全局路径（脚本既可被 import，也可 CLI 直接运行）
    db.DATA = data
    db.DB_PATH = data / "canretort.sqlite3"
    db.ensure_db()
    ts = db.now_iso()

    with db.connect() as conn:
        exists = conn.execute(
            "SELECT COUNT(*) c FROM can_batch WHERE batch_no=?", (BATCH,)
        ).fetchone()["c"]
        if not exists:
            conn.execute(
                "INSERT INTO can_batch(batch_no,sku,qty,status,note,actor,created_at,updated_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (BATCH, "景迈山茶罐头", 600, "齐套", "CR-F08 巡页夹具", "cr08", ts, ts),
            )
            chain = [
                ("vent_seal",
                 "(vent_no,batch_no,seal_bar,status,note,actor,created_at,updated_at)",
                 ("VT-JM03", BATCH, 1.8, "正式排气", "齐套", "cr08", ts, ts)),
                ("retort_curve",
                 "(curve_no,batch_no,target_c,status,note,actor,created_at,updated_at)",
                 ("CV-JM03", BATCH, 121.0, "已闭档", "121℃ 闭档", "cr08", ts, ts)),
                ("f0_total",
                 "(f0_no,batch_no,f0_min,status,note,actor,created_at,updated_at)",
                 ("F0-JM03", BATCH, 15.6, "已达标", "F0=15.6≥12", "cr08", ts, ts)),
                ("cool_depress",
                 "(cool_no,batch_no,psi_end,status,note,actor,created_at,updated_at)",
                 ("CL-JM03", BATCH, 0.12, "已稳温", "冷却减压 0.12MPa", "cr08", ts, ts)),
                ("qc_inspection",
                 "(insp_no,batch_no,sample_n,status,note,actor,created_at,updated_at)",
                 ("QC-JM03", BATCH, 12, "已过", "商检旁证已过", "cr08", ts, ts)),
                ("hold_incubation",
                 "(incu_no,batch_no,hours_48,status,note,actor,created_at,updated_at)",
                 ("HB-JM03", BATCH, 48, "已通过", "48h 保温通过", "cr08", ts, ts)),
            ]
            for table, cols, vals in chain:
                ph = ",".join("?" for _ in vals)
                conn.execute(f"INSERT INTO {table} {cols} VALUES ({ph})", vals)
        conn.commit()

    main = cert_svc.create_item(
        {"cert_no": CERT_MAIN, "batch_no": BATCH, "f0_ref": "F0-JM03",
         "status": "草稿", "note": "景迈03草稿角标帖（CR-F08 争用正本）"},
        "cr08-fixture",
    )
    shadow = None
    if with_shadow:
        shadow = cert_svc.create_item(
            {"cert_no": CERT_SHADOW, "batch_no": BATCH, "f0_ref": "F0-JM03",
             "status": "草稿", "note": "旁路草稿影/旧影（双轨分流，待沉归档屉）"},
            "cr08-shadow",
        )
    return {"data_dir": str(data), "batch_no": BATCH,
            "main_id": main["id"], "main": main,
            "shadow_id": shadow["id"] if shadow else None, "shadow": shadow}


def main() -> int:
    import argparse

    ap = argparse.ArgumentParser(description="构建 CR-F08 CERT-景迈03 巡页/抢抬签夹具世界")
    ap.add_argument("--data-dir", default="/tmp/cr08_jingmai_data")
    ap.add_argument("--no-shadow", action="store_true")
    args = ap.parse_args()
    world = build_world(args.data_dir, with_shadow=not args.no_shadow)
    print("CR-F08 world ready:")
    print("  data_dir =", world["data_dir"])
    print("  batch    =", world["batch_no"])
    print("  main     = id=%s cert_no=%s status=%s emblem=%s"
          % (world["main_id"], CERT_MAIN, world["main"]["status"], world["main"]["emblem_key"]))
    if world["shadow_id"]:
        print("  shadow   = id=%s cert_no=%s status=%s emblem=%s"
              % (world["shadow_id"], CERT_SHADOW, world["shadow"]["status"],
                 world["shadow"]["emblem_key"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
