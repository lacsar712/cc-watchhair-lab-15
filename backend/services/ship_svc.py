# -*- coding: utf-8 -*-
"""南糯出厂放行席 · 签章 / 承运单号 / 封箱指纹 三捆死账册。

口径（watchhair-15 切口）：
- 放行落账必须把「出厂检定签章(seal_code + 签发态)」「承运单号(carrier_no)」
  「封箱指纹(box_fingerprint)」捆死；缺承运单号或缺封箱指纹，正式放行不立。
- 甲案 ``release_cert``：单事务 ``BEGIN IMMEDIATE`` 门闩，未齐即抛
  ``ReleaseBlocked``，事务整笔回滚（放行条数不增、不留半截账、签章不冒充已放行）。
- 乙案 ``materialize_intent``：放行意图沉入切流账册物化包 ``ship_intent``，
  正式侧 ``ship_release`` 先不落；关联活走字快照进只读归档层 ``rate_archive``；
  ``promote_intent`` 补齐承运后走同一道门升正；formal / intent 两套读集合分叉可溯。
- 争用：``BEGIN IMMEDIATE`` 串行化 + ``ship_release.cert_id UNIQUE`` 硬兜底，
  同一检定签并发两端只许一单，重复请求幂等返回同一 release_no（双放行不双单）。
"""
from __future__ import annotations

import json
import secrets
import sqlite3
from typing import Any

from db import connect, now_iso

# 签章席：检定签进入这些态才视为“签章已亮”（草稿/失败不算）
SIGN_SIGNED_STATES = {"已签发", "已放行", "已封", "正式"}
RELEASED_STATUS = "已放行"

INTENT_MATERIALIZED = "物化"
INTENT_PROMOTED = "已升正"
INTENT_WITHDRAWN = "已撤回"

MISSING_LABELS = {
    "signature": "签章（检定签签章码与签发态）",
    "carrier_no": "承运单号",
    "box_fingerprint": "封箱指纹",
}
SEAT_OF = {
    "signature": "签章席",
    "carrier_no": "承运附页",
    "box_fingerprint": "承运附页",
}

_CARRIER_KEYS = ("carrier_no", "waybill_no", "tracking_no", "carrier_waybill", "运单号")
_FP_KEYS = ("box_fingerprint", "seal_fingerprint", "fingerprint", "pack_fingerprint",
            "box_seal_fp", "封箱指纹")
_NAME_KEYS = ("carrier_name", "carrier", "承运商")


class ReleaseBlocked(ValueError):
    """放行门闩未齐；missing 为缺项代码列表，HTTP 层映射 400。"""

    def __init__(self, message: str, missing: list[str] | None = None,
                 detail: dict[str, Any] | None = None):
        super().__init__(message)
        self.missing = list(missing or [])
        self.detail = detail or {}


# ---------------------------------------------------------------------------
# 基础归一化与灯态
# ---------------------------------------------------------------------------
def _clean(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _pick(payload: dict[str, Any], keys: tuple[str, ...]) -> str:
    for k in keys:
        if k in (payload or {}):
            return _clean(payload.get(k))
    return ""


def carrier_from_payload(payload: dict[str, Any] | None) -> dict[str, str]:
    payload = payload or {}
    return {
        "carrier_no": _pick(payload, _CARRIER_KEYS),
        "box_fingerprint": _pick(payload, _FP_KEYS),
        "carrier_name": _pick(payload, _NAME_KEYS),
    }


def _payload_has_carrier_fields(payload: dict[str, Any] | None) -> bool:
    payload = payload or {}
    return any(k in payload for k in _CARRIER_KEYS + _FP_KEYS)


def signature_state(cert: dict[str, Any]) -> dict[str, Any]:
    code = _clean(cert.get("seal_code"))
    status = _clean(cert.get("status"))
    lit = bool(code) and status in SIGN_SIGNED_STATES
    if not code:
        text = "签章未亮：检定签缺签章码 seal_code"
    elif status == "失败":
        text = "签章未亮：检定签处于失败档"
    elif status not in SIGN_SIGNED_STATES:
        text = f"签章未亮：检定签当前态={status}，需先签发（已签发）"
    else:
        text = f"签章已亮（{status} · {code}）"
    return {"lit": lit, "code": code, "status": status, "text": text}


def _missing_codes(cert: dict[str, Any], carrier: dict[str, Any] | None) -> list[str]:
    missing: list[str] = []
    if not signature_state(cert)["lit"]:
        missing.append("signature")
    if not _clean((carrier or {}).get("carrier_no")):
        missing.append("carrier_no")
    if not _clean((carrier or {}).get("box_fingerprint")):
        missing.append("box_fingerprint")
    return missing


def _issue(cert: dict[str, Any], code: str) -> dict[str, str]:
    cert_no = _clean(cert.get("cert_no"))
    if code == "signature":
        text = f"{cert_no} 签章席红：{signature_state(cert)['text']}；禁止只亮签章冒充已放行"
    elif code == "carrier_no":
        text = f"{cert_no} 承运附页红：缺承运单号，放行正式不立，未齐部分整笔回滚"
    else:
        text = f"{cert_no} 承运附页红：缺封箱指纹，放行正式不立，未齐部分整笔回滚"
    return {"level": "红", "seat": SEAT_OF[code], "ref": cert_no,
            "code": code, "label": MISSING_LABELS[code], "text": text}


def _lamps(cert: dict[str, Any], carrier: dict[str, Any] | None,
           release: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    sig = signature_state(cert)
    carrier_no = _clean((carrier or {}).get("carrier_no"))
    fingerprint = _clean((carrier or {}).get("box_fingerprint"))
    return {
        "signature": {"lit": sig["lit"], "label": "签章", "text": sig["text"],
                     "code": sig["code"]},
        "carrier_no": {"lit": bool(carrier_no), "label": "承运单号",
                       "text": carrier_no or "缺承运单号"},
        "box_fingerprint": {"lit": bool(fingerprint), "label": "封箱指纹",
                            "text": fingerprint or "缺封箱指纹"},
        "release": {"lit": bool(release), "label": "放行落账",
                    "text": (release or {}).get("release_no") or "未放行"},
    }


def _block_message(missing: list[str]) -> str:
    labels = "、".join(MISSING_LABELS[m] for m in missing)
    return f"南糯出厂放行被拦：未齐项={labels}；缺承运单号或缺封箱指纹则放行正式不立，未齐部分整笔回滚"


def _audit_conn(conn: sqlite3.Connection, table: str, row_id: int, action: str,
                detail: str, actor: str) -> None:
    conn.execute(
        "INSERT INTO audit_log(table_name, row_id, action, detail, actor, created_at) "
        "VALUES (?,?,?,?,?,?)",
        (table, row_id, action, detail, actor or "system", now_iso()),
    )


# ---------------------------------------------------------------------------
# 承运附页（承运链路席）
# ---------------------------------------------------------------------------
def get_carrier(cert_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM ship_carrier WHERE cert_id=?", (cert_id,)).fetchone()
    return dict(row) if row else None


def list_carriers(limit: int = 500) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM ship_carrier ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def _upsert_carrier_conn(conn: sqlite3.Connection, cert: dict[str, Any],
                          data: dict[str, str], actor: str) -> dict[str, Any]:
    now = now_iso()
    conn.execute(
        "INSERT INTO ship_carrier(cert_id, cert_no, carrier_no, box_fingerprint, "
        "carrier_name, actor, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?) "
        "ON CONFLICT(cert_id) DO UPDATE SET cert_no=excluded.cert_no, "
        "carrier_no=excluded.carrier_no, box_fingerprint=excluded.box_fingerprint, "
        "carrier_name=excluded.carrier_name, actor=excluded.actor, updated_at=excluded.updated_at",
        (cert["id"], cert.get("cert_no") or "", data["carrier_no"], data["box_fingerprint"],
         data["carrier_name"], actor or "system", now, now),
    )
    row = conn.execute("SELECT * FROM ship_carrier WHERE cert_id=?", (cert["id"],)).fetchone()
    return dict(row) if row else data


def bind_carrier(cert_id: int, payload: dict[str, Any], actor: str) -> dict[str, Any]:
    """保存承运附页（可先存半截；灯态按字段分别挂红）。"""
    data = carrier_from_payload(payload)
    with connect() as conn:
        conn.execute("PRAGMA busy_timeout=10000")
        cert_row = conn.execute("SELECT * FROM final_cert WHERE id=?", (cert_id,)).fetchone()
        if not cert_row:
            raise ValueError("出厂检定签不存在")
        cert = dict(cert_row)
        carrier = _upsert_carrier_conn(conn, cert, data, actor)
        _audit_conn(conn, "ship_carrier", carrier["id"], "carrier_bind",
                    f"承运附页绑定 cert={cert['cert_no']} 单号={data['carrier_no'] or '空'} "
                    f"指纹={'有' if data['box_fingerprint'] else '空'}", actor)
        conn.commit()
    return carrier


def _carrier_for_release_conn(conn: sqlite3.Connection, cert: dict[str, Any],
                               payload: dict[str, Any] | None) -> dict[str, str]:
    """放行事务内取承运绑定；若请求自带承运字段则在同一事务内 upsert（失败随事务回滚）。"""
    if _payload_has_carrier_fields(payload):
        data = carrier_from_payload(payload)
        row = _upsert_carrier_conn(conn, cert, data, (payload or {}).get("_actor", "system"))
        return {"carrier_no": row.get("carrier_no") or "",
                "box_fingerprint": row.get("box_fingerprint") or "",
                "carrier_name": row.get("carrier_name") or ""}
    row = conn.execute("SELECT * FROM ship_carrier WHERE cert_id=?", (cert["id"],)).fetchone()
    if row:
        d = dict(row)
        return {"carrier_no": d.get("carrier_no") or "",
                "box_fingerprint": d.get("box_fingerprint") or "",
                "carrier_name": d.get("carrier_name") or ""}
    return {"carrier_no": "", "box_fingerprint": "", "carrier_name": ""}


# ---------------------------------------------------------------------------
# 正式放行落账（甲案门闩 + 争用安全）
# ---------------------------------------------------------------------------
def list_releases(limit: int = 500) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM ship_release ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def get_release(release_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM ship_release WHERE id=?", (release_id,)).fetchone()
    return dict(row) if row else None


def get_release_by_cert(cert_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM ship_release WHERE cert_id=?", (cert_id,)).fetchone()
    return dict(row) if row else None


def _new_release_no(cert_id: int) -> str:
    return f"REL-{cert_id:06d}-{secrets.token_hex(3)}"


def _formal_release_in_conn(conn: sqlite3.Connection, cert: dict[str, Any], actor: str,
                            carrier: dict[str, str]) -> tuple[dict[str, Any], bool]:
    """调用方已持有 BEGIN IMMEDIATE 锁。三捆死门闩 + 落账；返回 (release, reused)。"""
    missing = _missing_codes(cert, carrier)
    if missing:
        raise ReleaseBlocked(_block_message(missing), missing=missing,
                             detail={"cert_id": cert["id"], "cert_no": cert.get("cert_no"),
                                     "missing": missing})

    existing_row = conn.execute(
        "SELECT * FROM ship_release WHERE cert_id=?", (cert["id"],)).fetchone()
    now = now_iso()
    if existing_row:
        existing = dict(existing_row)
        # 同一签的重复放行：同捆要素幂等返回原单；要素冲突视为双单篡改，拒绝
        same = (existing["carrier_no"] == carrier["carrier_no"]
                and existing["box_fingerprint"] == carrier["box_fingerprint"]
                and existing["seal_code"] == _clean(cert.get("seal_code")))
        if same:
            return existing, True
        raise ReleaseBlocked(
            f"该检定签已有正式放行单 {existing['release_no']}，承运单号/封箱指纹/签章绑定不一致，"
            "禁止改写与双单", missing=[])

    release_no = _new_release_no(cert["id"])
    cur = conn.execute(
        "INSERT INTO ship_release(release_no, cert_id, cert_no, rate_no, seal_code, "
        "carrier_no, box_fingerprint, actor, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (release_no, cert["id"], cert.get("cert_no") or "", cert.get("rate_no") or "",
         _clean(cert.get("seal_code")), carrier["carrier_no"], carrier["box_fingerprint"],
         actor or "system", now),
    )
    release_id = int(cur.lastrowid)
    conn.execute("UPDATE final_cert SET status=?, updated_at=? WHERE id=?",
                (RELEASED_STATUS, now, cert["id"]))
    _audit_conn(conn, "final_cert", cert["id"], "release",
                f"南糯出厂放行落账 {release_no}｜签章={_clean(cert.get('seal_code'))}｜"
                f"承运单号={carrier['carrier_no']}｜封箱指纹={carrier['box_fingerprint']}", actor)
    _audit_conn(conn, "ship_release", release_id, "create", "签章+承运单号+封箱指纹三捆死正式放行", actor)
    row = conn.execute("SELECT * FROM ship_release WHERE id=?", (release_id,)).fetchone()
    return dict(row), False


def release_cert(cert_id: int, actor: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """甲案放行口：缺任一要素整笔回滚；并发双请求只落一单。"""
    payload = dict(payload or {})
    payload.setdefault("_actor", actor)
    with connect() as conn:
        conn.execute("PRAGMA busy_timeout=15000")
        conn.execute("BEGIN IMMEDIATE")
        cert_row = conn.execute("SELECT * FROM final_cert WHERE id=?", (cert_id,)).fetchone()
        if not cert_row:
            raise ValueError("出厂检定签不存在")
        cert = dict(cert_row)
        carrier = _carrier_for_release_conn(conn, cert, payload)
        try:
            release, reused = _formal_release_in_conn(conn, cert, actor, carrier)
        except sqlite3.IntegrityError:
            # UNIQUE(cert_id) 硬兜底：并发抢写时另一笔已落账，回读原单幂等返回
            existing_row = conn.execute(
                "SELECT * FROM ship_release WHERE cert_id=?", (cert_id,)).fetchone()
            if existing_row:
                conn.commit()
                out = dict(existing_row)
                out["reused"] = True
                return out
            raise
        conn.commit()
    out = dict(release)
    out["reused"] = reused
    return out


# ---------------------------------------------------------------------------
# 乙案 · 切流账册物化包 + 只读归档 + 升正
# ---------------------------------------------------------------------------
def _intent_view(row: dict[str, Any]) -> dict[str, Any]:
    view = dict(row)
    try:
        view["package"] = json.loads(row.get("package_json") or "{}")
    except json.JSONDecodeError:
        view["package"] = {}
    carrier = {"carrier_no": row.get("carrier_no") or "",
               "box_fingerprint": row.get("box_fingerprint") or ""}
    cert_like = {"seal_code": view.get("package", {}).get("cert", {}).get("seal_code") or "",
                 "status": view.get("package", {}).get("cert", {}).get("status") or ""}
    view["complete"] = not _missing_codes(cert_like, carrier)
    return view


def get_intent(intent_id: int) -> dict[str, Any]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM ship_intent WHERE id=?", (intent_id,)).fetchone()
    if not row:
        raise ValueError("放行意图不存在")
    return _intent_view(dict(row))


def list_intents(limit: int = 500) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM ship_intent ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [_intent_view(dict(r)) for r in rows]


def latest_intent_id(cert_id: int) -> int | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT id FROM ship_intent WHERE cert_id=? ORDER BY id DESC LIMIT 1",
            (cert_id,)).fetchone()
    return int(row["id"]) if row else None


def materialize_intent(cert_id: int, actor: str,
                       payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """把放行意图沉为切流账册物化包；正式放行账不落；活走字快照入只读归档层。"""
    payload = dict(payload or {})
    with connect() as conn:
        conn.execute("PRAGMA busy_timeout=15000")
        conn.execute("BEGIN IMMEDIATE")
        cert_row = conn.execute("SELECT * FROM final_cert WHERE id=?", (cert_id,)).fetchone()
        if not cert_row:
            raise ValueError("出厂检定签不存在")
        cert = dict(cert_row)
        carrier = _carrier_for_release_conn(conn, cert, payload)

        rate_row = conn.execute(
            "SELECT * FROM rate_run WHERE rate_no=? ORDER BY id DESC LIMIT 1",
            (cert.get("rate_no") or "",)).fetchone()
        rate = dict(rate_row) if rate_row else None

        now = now_iso()
        intent_no = f"INT-{cert_id:06d}-{secrets.token_hex(3)}"
        package = {
            "mode": "cut-flow-materialized",
            "materialized_at": now,
            "cert": cert,
            "rate": rate,
            "carrier": carrier,
        }
        cur = conn.execute(
            "INSERT INTO ship_intent(intent_no, cert_id, cert_no, state, release_id, "
            "carrier_no, box_fingerprint, package_json, actor, created_at, updated_at, promoted_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (intent_no, cert_id, cert.get("cert_no") or "", INTENT_MATERIALIZED, None,
             carrier["carrier_no"], carrier["box_fingerprint"],
             json.dumps(package, ensure_ascii=False), actor or "system", now, now, None),
        )
        intent_id = int(cur.lastrowid)
        if rate:
            conn.execute(
                "INSERT INTO rate_archive(intent_id, cert_id, rate_id, rate_no, bal_no, "
                "spd_s, status, snapshot_json, archived_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (intent_id, cert_id, rate["id"], rate["rate_no"], rate.get("bal_no"),
                 float(rate["spd_s"]), rate.get("status"),
                 json.dumps(rate, ensure_ascii=False), now),
            )
        _audit_conn(conn, "ship_intent", intent_id, "materialize",
                    f"切流账册物化 {intent_no} cert={cert.get('cert_no')} "
                    f"rate={'已归档' if rate else '无关联活表'}", actor)
        conn.commit()
    return get_intent(intent_id)


def promote_intent(intent_id: int, actor: str) -> dict[str, Any]:
    """升正：补齐三要素后走同一放行门闩落正式账，并把物化包标记已升正。"""
    with connect() as conn:
        conn.execute("PRAGMA busy_timeout=15000")
        conn.execute("BEGIN IMMEDIATE")
        intent_row = conn.execute("SELECT * FROM ship_intent WHERE id=?", (intent_id,)).fetchone()
        if not intent_row:
            raise ValueError("放行意图不存在")
        intent = dict(intent_row)
        if intent["state"] == INTENT_WITHDRAWN:
            raise ReleaseBlocked("该放行意图已撤回，不能升正", missing=[])
        if intent["state"] == INTENT_PROMOTED and intent.get("release_id"):
            rel = conn.execute("SELECT * FROM ship_release WHERE id=?",
                               (intent["release_id"],)).fetchone()
            if rel:
                conn.commit()
                out = dict(rel)
                out["reused"] = True
                out["intent_id"] = intent_id
                return out

        cert_row = conn.execute(
            "SELECT * FROM final_cert WHERE id=?", (intent["cert_id"],)).fetchone()
        if not cert_row:
            raise ValueError("出厂检定签不存在")
        cert = dict(cert_row)
        carrier_row = conn.execute(
            "SELECT * FROM ship_carrier WHERE cert_id=?", (cert["id"],)).fetchone()
        if carrier_row:
            cd = dict(carrier_row)
            carrier = {"carrier_no": cd.get("carrier_no") or "",
                       "box_fingerprint": cd.get("box_fingerprint") or "",
                       "carrier_name": cd.get("carrier_name") or ""}
        else:
            carrier = {"carrier_no": intent.get("carrier_no") or "",
                       "box_fingerprint": intent.get("box_fingerprint") or "",
                       "carrier_name": ""}

        release, reused = _formal_release_in_conn(conn, cert, actor, carrier)
        now = now_iso()
        conn.execute(
            "UPDATE ship_intent SET state=?, release_id=?, updated_at=?, promoted_at=? WHERE id=?",
            (INTENT_PROMOTED, release["id"], now, now, intent_id),
        )
        _audit_conn(conn, "ship_intent", intent_id, "promote",
                    f"物化包升正 -> {release['release_no']}", actor)
        conn.commit()
    out = dict(release)
    out["reused"] = reused
    out["intent_id"] = intent_id
    return out


def withdraw_intent(intent_id: int, actor: str) -> dict[str, Any]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM ship_intent WHERE id=?", (intent_id,)).fetchone()
        if not row:
            raise ValueError("放行意图不存在")
        if dict(row)["state"] == INTENT_PROMOTED:
            raise ValueError("已升正的物化包不能撤回")
        now = now_iso()
        conn.execute("UPDATE ship_intent SET state=?, updated_at=? WHERE id=?",
                     (INTENT_WITHDRAWN, now, intent_id))
        _audit_conn(conn, "ship_intent", intent_id, "withdraw", "放行意图整笔撤回", actor)
        conn.commit()
    return get_intent(intent_id)


# ---------------------------------------------------------------------------
# 详情 / 复核 / 读集合（列表、详情、复核三面同缺的统一读模型）
# ---------------------------------------------------------------------------
def cert_detail(cert_id: int) -> dict[str, Any]:
    with connect() as conn:
        cert_row = conn.execute("SELECT * FROM final_cert WHERE id=?", (cert_id,)).fetchone()
    if not cert_row:
        raise ValueError("出厂检定签不存在")
    cert = dict(cert_row)
    carrier = get_carrier(cert_id)
    release = get_release_by_cert(cert_id)
    intent_id = latest_intent_id(cert_id)
    intent = get_intent(intent_id) if intent_id else None
    codes = _missing_codes(cert, carrier)
    missing = [_issue(cert, code) for code in codes]
    return {
        "cert": cert,
        "carrier": carrier,
        "release": release,
        "intent": intent,
        "lamps": _lamps(cert, carrier, release),
        "missing": missing,
        "missing_codes": codes,
        "can_release": not codes,
    }


def release_board() -> dict[str, Any]:
    """出厂放行统一读模型：签发列表灯态 + 复核红队列 + 两套读集合 + 承运集合。"""
    with connect() as conn:
        certs = [dict(r) for r in conn.execute(
            "SELECT * FROM final_cert ORDER BY id DESC LIMIT 500").fetchall()]
        carrier_rows = [dict(r) for r in conn.execute(
            "SELECT * FROM ship_carrier ORDER BY id DESC LIMIT 500").fetchall()]
        release_rows = [dict(r) for r in conn.execute(
            "SELECT * FROM ship_release ORDER BY id DESC LIMIT 1000").fetchall()]
        intent_rows = [dict(r) for r in conn.execute(
            "SELECT * FROM ship_intent ORDER BY id DESC LIMIT 500").fetchall()]
        rate_rows = [dict(r) for r in conn.execute(
            "SELECT * FROM rate_run ORDER BY id DESC LIMIT 1000").fetchall()]
        archive_rows = [dict(r) for r in conn.execute(
            "SELECT * FROM rate_archive ORDER BY id DESC LIMIT 1000").fetchall()]

    carriers_by_cert = {c["cert_id"]: c for c in carrier_rows}
    releases_by_cert = {r["cert_id"]: r for r in release_rows}
    intents = [_intent_view(r) for r in intent_rows]
    latest_intent_by_cert: dict[int, dict[str, Any]] = {}
    for it in intents:  # 已按 id DESC
        latest_intent_by_cert.setdefault(it["cert_id"], it)

    items: list[dict[str, Any]] = []
    review_items: list[dict[str, str]] = []
    sig_lit = carrier_bound = fp_bound = 0
    for cert in certs:
        carrier = carriers_by_cert.get(cert["id"])
        release = releases_by_cert.get(cert["id"])
        lamps = _lamps(cert, carrier, release)
        codes = _missing_codes(cert, carrier)
        missing = [_issue(cert, code) for code in codes]
        if lamps["signature"]["lit"]:
            sig_lit += 1
        if lamps["carrier_no"]["lit"]:
            carrier_bound += 1
        if lamps["box_fingerprint"]["lit"]:
            fp_bound += 1
        items.append({
            "cert_id": cert["id"],
            "cert_no": cert.get("cert_no"),
            "rate_no": cert.get("rate_no"),
            "status": cert.get("status"),
            "seal_code": cert.get("seal_code"),
            "carrier": carrier,
            "release": release,
            "intent": latest_intent_by_cert.get(cert["id"]),
            "lamps": lamps,
            "missing": missing,
            "missing_codes": codes,
            "can_release": not codes,
        })
        review_items.extend(missing)

    carrier_set = [c for c in carrier_rows
                   if _clean(c.get("carrier_no")) or _clean(c.get("box_fingerprint"))]
    shippable = [r["cert_id"] for r in release_rows]  # 可出厂集合只认正式放行账
    summary = {
        "certs": len(certs),
        "signature_lit": sig_lit,
        "carrier_bound": carrier_bound,
        "fingerprint_bound": fp_bound,
        "released": len(release_rows),
        "blocked": sum(1 for it in items if not it["can_release"]),
        "intents": len(intents),
        "intent_materialized": sum(1 for i in intents if i.get("state") == INTENT_MATERIALIZED),
        "rate_live": len(rate_rows),
        "rate_archived": len(archive_rows),
    }
    return {
        "title": "南糯出厂放行账册 · 签章/承运单号/封箱指纹三捆死",
        "summary": summary,
        "items": items,
        "releases": release_rows,
        "intents": intents,
        "carrier_set": carrier_set,
        "shippable": shippable,
        "sets": {
            "formal": release_rows,        # 正式侧：升正/甲案落账的放行集合
            "intent": intents,             # 切流账册物化包（意图侧，可与正式侧分叉）
            "live_rates": rate_rows,       # 走时走字活表（可改，不进放行）
            "archive_rates": archive_rows,  # 只读归档层（物化时刻冻结）
        },
        "review": {"count": len(review_items), "items": review_items},
    }
