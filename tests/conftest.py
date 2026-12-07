# -*- coding: utf-8 -*-
"""wh_ship 三席复现套件共享夹具：每个测试一个隔离 sqlite 账册。"""
from __future__ import annotations

import json
import pathlib
import sys

import pytest

BACKEND = pathlib.Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import db  # noqa: E402


class Lab:
    """对服务层与 http_core.handle 双口径的轻量测试台。"""

    def __init__(self, tmp_path, handle):
        self.tmp_path = tmp_path
        self.handle = handle

    # ---- HTTP 口径 ----
    def login(self, username: str = "dispatcher", password: str = "watchhair") -> str:
        st, body, _ct, _sc, _dc, _redir = self.handle(
            "POST", "/api/login", {"username": username, "password": password}, {}, {}
        )
        assert st == 200, body
        return json.loads(body.decode("utf-8"))["token"]

    def http(self, method: str, path: str, body=None, token: str | None = None):
        headers = {"X-Watchhair-Token": token} if token else {}
        st, raw, _ct, _sc, _dc, _redir = self.handle(
            method, path, body or {}, {}, headers
        )
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            data = {"_raw": raw.decode("utf-8", "replace")}
        return st, data

    # ---- 账册直查 ----
    def count(self, table: str, where: str = "", args=()) -> int:
        with db.connect() as conn:
            sql = f"SELECT COUNT(*) AS c FROM {table}"
            if where:
                sql += f" WHERE {where}"
            return int(conn.execute(sql, args).fetchone()["c"])

    def rows(self, table: str):
        with db.connect() as conn:
            return [dict(r) for r in conn.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()]

    # ---- 业务夹具 ----
    def make_rate(self, rate_no: str = "RATE-NN-01", status: str = "已完成",
                  bal_no: str = "BAL-NN-01", spd_s: float = 1.23) -> dict:
        from services import rates_svc
        return rates_svc.create_item(
            {"rate_no": rate_no, "bal_no": bal_no, "spd_s": spd_s,
             "status": status, "note": "南糯活走字"},
            "dispatcher",
        )

    def make_signed_cert(self, cert_no: str = "CERT-NN-01",
                          rate_no: str | None = "RATE-NN-01",
                          seal_code: str = "SEAL-SIG-01",
                          cert_status: str = "已签发",
                          carrier_no: str | None = None,
                          box_fingerprint: str | None = None) -> dict:
        """签章已亮的检定签；默认不挂承运（复现'偷放行'夹具）。"""
        from services import certs_svc, ship_svc
        if rate_no is not None and not self._rate_exists(rate_no):
            self.make_rate(rate_no=rate_no)
        cert = certs_svc.create_item(
            {"cert_no": cert_no, "rate_no": rate_no or "RATE-NA",
             "seal_code": seal_code, "status": cert_status,
             "note": "南糯出厂检定签"},
            "dispatcher",
        )
        if carrier_no is not None or box_fingerprint is not None:
            ship_svc.bind_carrier(
                cert["id"],
                {"carrier_no": carrier_no or "", "box_fingerprint": box_fingerprint or ""},
                "dispatcher",
            )
        return cert

    def _rate_exists(self, rate_no: str) -> bool:
        with db.connect() as conn:
            r = conn.execute("SELECT id FROM rate_run WHERE rate_no=?", (rate_no,)).fetchone()
        return r is not None


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.setenv("WATCHHAIR_DATA", str(tmp_path))
    # db.DATA/DB_PATH 在 import 时按环境变量固化，测试内显式改指隔离账册
    db.DATA = tmp_path
    db.DB_PATH = tmp_path / "watchhair.sqlite3"
    db.ensure_db()
    from auth import ensure_users
    ensure_users()
    from http_core import handle
    return Lab(tmp_path, handle)
