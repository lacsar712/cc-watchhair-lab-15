# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DATA = Path(os.environ.get("WATCHHAIR_DATA") or "/data")
DB_PATH = DATA / "watchhair.sqlite3"

SCHEMA = """
CREATE TABLE IF NOT EXISTS movement_in(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  move_no TEXT NOT NULL,
  caliber TEXT NOT NULL,
  qty REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS hairspring_pick(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  hair_no TEXT NOT NULL,
  move_no TEXT NOT NULL,
  spring_code TEXT NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS balance_fit(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  bal_no TEXT NOT NULL,
  hair_no TEXT NOT NULL,
  amp_deg REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS isochron_test(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  iso_no TEXT NOT NULL,
  bal_no TEXT NOT NULL,
  delta_s REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS position_test(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  pos_no TEXT NOT NULL,
  bal_no TEXT NOT NULL,
  pos_delta REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS temp_comp(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  temp_no TEXT NOT NULL,
  bal_no TEXT NOT NULL,
  comp_ppm REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS rate_run(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rate_no TEXT NOT NULL,
  bal_no TEXT NOT NULL,
  spd_s REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS final_cert(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cert_no TEXT NOT NULL,
  rate_no TEXT NOT NULL,
  seal_code TEXT NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
-- 南糯出厂放行 · 承运附页：承运单号与封箱指纹的承运链路账（一签一页）
CREATE TABLE IF NOT EXISTS ship_carrier(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cert_id INTEGER NOT NULL UNIQUE,
  cert_no TEXT NOT NULL,
  carrier_no TEXT NOT NULL DEFAULT '',
  box_fingerprint TEXT NOT NULL DEFAULT '',
  carrier_name TEXT NOT NULL DEFAULT '',
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
-- 南糯出厂放行 · 正式放行落账：签章/承运单号/封箱指纹三捆死，一签一单
CREATE TABLE IF NOT EXISTS ship_release(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  release_no TEXT NOT NULL UNIQUE,
  cert_id INTEGER NOT NULL UNIQUE,
  cert_no TEXT NOT NULL,
  rate_no TEXT,
  seal_code TEXT NOT NULL,
  carrier_no TEXT NOT NULL,
  box_fingerprint TEXT NOT NULL,
  actor TEXT,
  created_at TEXT
);
-- 乙案 · 切流账册物化包：放行意图先沉包，正式侧不落，升正后才并账
CREATE TABLE IF NOT EXISTS ship_intent(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  intent_no TEXT NOT NULL UNIQUE,
  cert_id INTEGER NOT NULL,
  cert_no TEXT NOT NULL,
  state TEXT NOT NULL,
  release_id INTEGER,
  carrier_no TEXT NOT NULL DEFAULT '',
  box_fingerprint TEXT NOT NULL DEFAULT '',
  package_json TEXT NOT NULL DEFAULT '{}',
  actor TEXT,
  created_at TEXT,
  updated_at TEXT,
  promoted_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_ship_intent_cert ON ship_intent(cert_id);
-- 乙案 · 活走字只读归档层：物化时刻的 rate_run 快照，活表后续改动不进放行包
CREATE TABLE IF NOT EXISTS rate_archive(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  intent_id INTEGER,
  cert_id INTEGER NOT NULL,
  rate_id INTEGER,
  rate_no TEXT NOT NULL,
  bal_no TEXT,
  spd_s REAL,
  status TEXT,
  snapshot_json TEXT,
  archived_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_rate_archive_cert ON rate_archive(cert_id);
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT UNIQUE NOT NULL,
  password TEXT NOT NULL,
  role TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  table_name TEXT, row_id INTEGER, action TEXT, detail TEXT, actor TEXT, created_at TEXT
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    # 每次连接都按当前环境变量解析：测试可能在 db 模块导入后才 monkeypatch
    # WATCHHAIR_DATA（旧测试与 wh_ship 夹具都依赖这一点）。
    data_dir = Path(os.environ.get("WATCHHAIR_DATA") or str(DATA))
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "watchhair.sqlite3"
    conn = sqlite3.connect(db_path, timeout=15.0)
    conn.row_factory = sqlite3.Row
    # 校准台为单容器实验室账册：NORMAL 在回滚日志模式下兼顾安全与提交延迟，
    # 避免沙箱/卷文件系统上每次提交都全量 fsync 造成的秒级抖动。
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def ensure_db() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
        conn.commit()


def audit(table: str, row_id: int, action: str, detail: str, actor: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO audit_log(table_name, row_id, action, detail, actor, created_at) VALUES (?,?,?,?,?,?)",
            (table, row_id, action, detail, actor, now_iso()),
        )
        conn.commit()
