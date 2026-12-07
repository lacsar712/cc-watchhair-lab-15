# -*- coding: utf-8 -*-
"""Framework-agnostic handlers; adapters translate Request/Response."""
from __future__ import annotations

import json
import re
from importlib import import_module
from pathlib import Path
import os

from auth import ensure_users, login, user_of
from db import ensure_db
from seed import seed_data
from session_util import COOKIE, TOKEN_HDR, current_user, require_login, require_write
from services.policy import policy_bundle
from services import GATE_MOD, ship_svc

FRONTEND = Path(os.environ.get("LAB_FRONTEND") or str(Path(__file__).resolve().parents[1] / "frontend"))


def boot() -> None:
    ensure_users()
    ensure_db()
    seed_data()


def json_bytes(data, status: int = 200):
    return status, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8"


def html_bytes(name: str):
    path = FRONTEND / name
    if not path.is_file():
        return 404, b"not found", "text/plain"
    return 200, path.read_text(encoding="utf-8").encode("utf-8"), "text/html; charset=utf-8"


def static_bytes(rel: str):
    base = FRONTEND.resolve()
    fp = (FRONTEND / rel).resolve()
    if not str(fp).startswith(str(base)) or not fp.is_file():
        return 404, b"not found", "text/plain"
    ctype = "application/octet-stream"
    if fp.suffix == ".css":
        ctype = "text/css; charset=utf-8"
    elif fp.suffix == ".js":
        ctype = "application/javascript; charset=utf-8"
    return 200, fp.read_bytes(), ctype


def handle(method: str, path: str, body: dict | None, cookies: dict, headers: dict, path_params: dict | None = None):
    """Return (status, body_bytes, content_type, set_cookie|None, del_cookie|None, redirect|None)."""
    class R:
        pass
    req = R()
    req.cookies = cookies or {}
    req.headers = headers or {}
    req.json_body = body or {}
    req.query = {}
    if "?" in path:
        path, qs = path.split("?", 1)
        for part in qs.split("&"):
            if "=" in part:
                k, v = part.split("=", 1)
                req.query[k] = v

    path_params = path_params or {}

    def _user():
        return current_user(req)

    def _login_401():
        return json_bytes({"error": "未登录"}, 401) + (None, None, None)

    def _write_403(exc: PermissionError):
        return json_bytes({"error": str(exc)}, 403) + (None, None, None)

    def _value_error(exc: Exception, status: int = 400):
        return json_bytes(
            {"error": str(exc), "missing": getattr(exc, "missing", []) or []},
            status,
        ) + (None, None, None)

    if method == "GET" and path == "/login":
        st, b, ct = html_bytes("login.html")
        return st, b, ct, None, None, None
    if method == "GET" and path in ("/", ""):
        if not _user():
            return 302, b"", "text/plain", None, None, "/login"
        # first page
        from services import FIRST_PAGE
        st, b, ct = html_bytes(f"{FIRST_PAGE}.html")
        return st, b, ct, None, None, None
    if method == "GET" and path.endswith(".html"):
        if not _user():
            return 302, b"", "text/plain", None, None, "/login"
        st, b, ct = html_bytes(path.lstrip("/"))
        return st, b, ct, None, None, None
    if method == "GET" and path.startswith("/static/"):
        st, b, ct = static_bytes(path[len("/static/"):])
        return st, b, ct, None, None, None

    if method == "POST" and path == "/api/login":
        token = login(str((body or {}).get("username") or ""), str((body or {}).get("password") or ""))
        if not token:
            return json_bytes({"error": "用户名或密码错误"}, 401) + (None, None, None)
        st, b, ct = json_bytes({"ok": True, "user": user_of(token), "token": token})
        return st, b, ct, (COOKIE, token), None, None
    if method == "POST" and path == "/api/logout":
        st, b, ct = json_bytes({"ok": True})
        return st, b, ct, None, COOKIE, None
    if method == "GET" and path == "/api/me":
        try:
            u = require_login(req)
        except PermissionError:
            return _login_401()
        return json_bytes({"user": u}) + (None, None, None)
    if method == "GET" and path == "/api/policy":
        try:
            require_login(req)
        except PermissionError:
            return _login_401()
        return json_bytes(policy_bundle()) + (None, None, None)

    gate = import_module(f"services.{GATE_MOD}")
    if method == "GET" and path.startswith("/api/gate/snapshot"):
        try:
            require_login(req)
        except PermissionError:
            return _login_401()
        return json_bytes(gate.snapshot(req.query.get("ref") or req.query.get("batch_no") or "")) + (None, None, None)
    if method == "GET" and path == "/api/gate/triage":
        try:
            require_login(req)
        except PermissionError:
            return _login_401()
        return json_bytes(gate.triage()) + (None, None, None)
    if method == "GET" and path == "/api/gate/board":
        try:
            require_login(req)
        except PermissionError:
            return _login_401()
        return json_bytes(gate.board()) + (None, None, None)

    # ===== 南糯出厂放行：签章 / 承运单号 / 封箱指纹 三捆死 专属口 =====
    if method == "GET" and path == "/api/ship/board":
        try:
            require_login(req)
        except PermissionError:
            return _login_401()
        return json_bytes(ship_svc.release_board()) + (None, None, None)
    if method == "GET" and path == "/api/ship/releases":
        try:
            require_login(req)
        except PermissionError:
            return _login_401()
        return json_bytes({"items": ship_svc.list_releases()}) + (None, None, None)
    if method == "GET" and path == "/api/ship/carrier-set":
        try:
            require_login(req)
        except PermissionError:
            return _login_401()
        return json_bytes({"items": ship_svc.list_carriers()}) + (None, None, None)
    if method == "GET" and path == "/api/ship/intents":
        try:
            require_login(req)
        except PermissionError:
            return _login_401()
        return json_bytes({"items": ship_svc.list_intents()}) + (None, None, None)
    if method == "POST" and path == "/api/ship/intent":
        try:
            u = require_write(req)
        except PermissionError as e:
            return _write_403(e)
        try:
            cert_id = int((body or {}).get("cert_id") or 0)
            item = ship_svc.materialize_intent(cert_id, u["username"], body or {})
        except ValueError as e:
            return _value_error(e, 404 if "不存在" in str(e) else 400)
        return json_bytes({"item": item}) + (None, None, None)

    m_intent_action = re.fullmatch(r"/api/ship/intents/(\d+)/(promote|withdraw)", path)
    if m_intent_action and method == "POST":
        try:
            u = require_write(req)
        except PermissionError as e:
            return _write_403(e)
        intent_id = int(m_intent_action.group(1))
        action = m_intent_action.group(2)
        try:
            if action == "promote":
                item = ship_svc.promote_intent(intent_id, u["username"])
            else:
                item = ship_svc.withdraw_intent(intent_id, u["username"])
        except ship_svc.ReleaseBlocked as e:
            return _value_error(e, 400)
        except ValueError as e:
            return _value_error(e, 404 if "不存在" in str(e) else 400)
        return json_bytes({"item": item}) + (None, None, None)

    m_cert_ship = re.fullmatch(r"/api/certs/(\d+)(?:/(carrier|release|intent))?", path)
    if m_cert_ship:
        cert_id = int(m_cert_ship.group(1))
        action = m_cert_ship.group(2)
        if method == "GET" and action is None:
            try:
                require_login(req)
            except PermissionError:
                return _login_401()
            try:
                detail = ship_svc.cert_detail(cert_id)
            except ValueError as e:
                return _value_error(e, 404)
            return json_bytes({"item": detail}) + (None, None, None)
        if method == "POST" and action in {"carrier", "release", "intent"}:
            try:
                u = require_write(req)
            except PermissionError as e:
                return _write_403(e)
            try:
                if action == "carrier":
                    item = ship_svc.bind_carrier(cert_id, body or {}, u["username"])
                elif action == "release":
                    item = ship_svc.release_cert(cert_id, u["username"], body or {})
                else:
                    item = ship_svc.materialize_intent(cert_id, u["username"], body or {})
            except ship_svc.ReleaseBlocked as e:
                return _value_error(e, 400)
            except ValueError as e:
                return _value_error(e, 404 if "不存在" in str(e) else 400)
            return json_bytes({"item": item}) + (None, None, None)

    from services import API_MAP
    for slug, modname in API_MAP.items():
        base = f"/api/{slug}"
        if path == base and method == "GET":
            try:
                require_login(req)
            except PermissionError:
                return _login_401()
            svc = import_module(f"services.{modname}")
            return json_bytes({"items": svc.list_items()}) + (None, None, None)
        if path == base + "/summary" and method == "GET":
            try:
                require_login(req)
            except PermissionError:
                return _login_401()
            svc = import_module(f"services.{modname}")
            return json_bytes(svc.summarize()) + (None, None, None)
        if path == base and method == "POST":
            try:
                u = require_write(req)
            except PermissionError as e:
                return json_bytes({"error": str(e)}, 403) + (None, None, None)
            svc = import_module(f"services.{modname}")
            try:
                item = svc.create_item(body or {}, u["username"])
            except ValueError as e:
                return json_bytes({"error": str(e)}, 400) + (None, None, None)
            return json_bytes({"item": item}) + (None, None, None)
        if path.startswith(base + "/") and path.endswith("/status") and method == "POST":
            try:
                u = require_write(req)
            except PermissionError as e:
                return json_bytes({"error": str(e)}, 403) + (None, None, None)
            parts = path.strip("/").split("/")
            # api/{slug}/{id}/status
            try:
                item_id = int(parts[2])
            except Exception:
                return json_bytes({"error": "bad id"}, 400) + (None, None, None)
            svc = import_module(f"services.{modname}")
            try:
                item = svc.update_status(item_id, str((body or {}).get("status") or ""), u["username"])
            except ValueError as e:
                return json_bytes({"error": str(e)}, 400) + (None, None, None)
            return json_bytes({"item": item}) + (None, None, None)

    return 404, b"not found", "text/plain", None, None, None
