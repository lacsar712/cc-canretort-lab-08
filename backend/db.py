# -*- coding: utf-8 -*-
from __future__ import annotations
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DATA = Path(os.environ.get("CANRETORT_DATA") or "/data")
DB_PATH = DATA / "canretort.sqlite3"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT UNIQUE NOT NULL,
  password TEXT NOT NULL,
  role TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS can_batch(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  batch_no TEXT NOT NULL, sku TEXT NOT NULL, qty REAL NOT NULL,
  status TEXT NOT NULL, note TEXT, actor TEXT, created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS vent_seal(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  vent_no TEXT NOT NULL, batch_no TEXT NOT NULL, seal_bar REAL NOT NULL,
  status TEXT NOT NULL, note TEXT, actor TEXT, created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS retort_curve(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  curve_no TEXT NOT NULL, batch_no TEXT NOT NULL, target_c REAL NOT NULL,
  status TEXT NOT NULL, note TEXT, actor TEXT, created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS f0_total(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  f0_no TEXT NOT NULL, batch_no TEXT NOT NULL, f0_min REAL NOT NULL,
  status TEXT NOT NULL, note TEXT, actor TEXT, created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS cool_depress(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cool_no TEXT NOT NULL, batch_no TEXT NOT NULL, psi_end REAL NOT NULL,
  status TEXT NOT NULL, note TEXT, actor TEXT, created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS qc_inspection(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  insp_no TEXT NOT NULL, batch_no TEXT NOT NULL, sample_n REAL NOT NULL,
  status TEXT NOT NULL, note TEXT, actor TEXT, created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS hold_incubation(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  incu_no TEXT NOT NULL, batch_no TEXT NOT NULL, hours_48 REAL NOT NULL,
  status TEXT NOT NULL, note TEXT, actor TEXT, created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS out_cert(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cert_no TEXT NOT NULL, batch_no TEXT NOT NULL, f0_ref TEXT NOT NULL,
  status TEXT NOT NULL, note TEXT, actor TEXT, created_at TEXT, updated_at TEXT,
  reject_reason TEXT NOT NULL DEFAULT '',
  emblem_key TEXT NOT NULL DEFAULT '',
  corner_ref TEXT NOT NULL DEFAULT '',
  archived INTEGER NOT NULL DEFAULT 0,
  issued_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS cert_issue_ticket(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cert_id INTEGER NOT NULL,
  cert_no TEXT NOT NULL,
  batch_no TEXT NOT NULL,
  draft_emblem_key TEXT NOT NULL DEFAULT '',
  outcome TEXT NOT NULL,
  reason TEXT NOT NULL DEFAULT '',
  actor TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cert_ticket_cert ON cert_issue_ticket(cert_id, outcome);
CREATE TABLE IF NOT EXISTS audit_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  table_name TEXT, row_id INTEGER, action TEXT, detail TEXT, actor TEXT, created_at TEXT
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    DATA.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    """旧库补列 + 草稿纹章键回填（幂等）。"""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(out_cert)").fetchall()}
    additions = {
        "reject_reason": "TEXT NOT NULL DEFAULT ''",
        "emblem_key": "TEXT NOT NULL DEFAULT ''",
        "corner_ref": "TEXT NOT NULL DEFAULT ''",
        "archived": "INTEGER NOT NULL DEFAULT 0",
        "issued_at": "TEXT NOT NULL DEFAULT ''",
    }
    for name, decl in additions.items():
        if name not in cols:
            conn.execute(f"ALTER TABLE out_cert ADD COLUMN {name} {decl}")
    conn.execute(
        "UPDATE out_cert SET emblem_key = CASE "
        "WHEN status='已签发' THEN 'issued' "
        "WHEN status='作废' THEN 'void' "
        "ELSE 'draft:' || cert_no END "
        "WHERE emblem_key IS NULL OR emblem_key = ''"
    )
    # 依赖新列 archived 的索引在补列之后创建（旧库迁移安全）
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_out_cert_batch_status "
        "ON out_cert(batch_no, status, archived)"
    )


def ensure_db() -> None:
    with connect() as conn:
        # 整份 DDL 包在一个事务里：避免 executescript 逐条自动提交，
        # 在 fsync 昂贵的挂载（9p/drvfs、容器 overlay）上把十几次落盘合并为一次。
        conn.executescript("BEGIN;\n" + SCHEMA + "\nCOMMIT;")
        _migrate(conn)
        conn.commit()


def audit(table: str, row_id: int, action: str, detail: str, actor: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO audit_log(table_name, row_id, action, detail, actor, created_at) VALUES (?,?,?,?,?,?)",
            (table, row_id, action, detail, actor, now_iso()),
        )
        conn.commit()