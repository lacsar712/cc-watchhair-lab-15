# -*- coding: utf-8 -*-
"""联读门闩 · 钟表游丝校准台。"""
from __future__ import annotations
from typing import Any

from db import connect


def snapshot(ref: str = "") -> dict[str, Any]:
    with connect() as conn:
        packs = {
        "movements": conn.execute("SELECT * FROM movement_in ORDER BY id DESC LIMIT 8").fetchall(),
        "hairs": conn.execute("SELECT * FROM hairspring_pick ORDER BY id DESC LIMIT 8").fetchall(),
        "balances": conn.execute("SELECT * FROM balance_fit ORDER BY id DESC LIMIT 8").fetchall(),
        "isochrons": conn.execute("SELECT * FROM isochron_test ORDER BY id DESC LIMIT 8").fetchall(),
        "positions": conn.execute("SELECT * FROM position_test ORDER BY id DESC LIMIT 8").fetchall(),
        "temps": conn.execute("SELECT * FROM temp_comp ORDER BY id DESC LIMIT 8").fetchall(),
        "rates": conn.execute("SELECT * FROM rate_run ORDER BY id DESC LIMIT 8").fetchall(),
        "certs": conn.execute("SELECT * FROM final_cert ORDER BY id DESC LIMIT 8").fetchall(),
        }
    out = {k: [dict(r) for r in rows] for k, rows in packs.items()}
    checks = []
    for k, rows in out.items():
        ok = bool(rows)
        checks.append({
            "title": k,
            "ok": ok,
            "detail": ("已有记录" if ok else "尚无记录") + (f" · 引用={ref}" if ref else ""),
        })
    from services.rules import rules_bundle
    from services import ship_svc
    ship = ship_svc.release_board()
    ss = ship["summary"]

    def _ship_check(title: str, ok: bool, detail: str) -> dict[str, Any]:
        return {"title": title, "ok": ok,
                "detail": detail + (f" · 引用={ref}" if ref else "")}

    # 南糯出厂放行三捆死：三面（列表/详情/复核）同缺的灯态经检定闸向五页联读分发
    all_sig = bool(ship["items"]) and all(i["lamps"]["signature"]["lit"] for i in ship["items"])
    all_carrier = bool(ship["items"]) and all(i["lamps"]["carrier_no"]["lit"] for i in ship["items"])
    all_fp = bool(ship["items"]) and all(i["lamps"]["box_fingerprint"]["lit"] for i in ship["items"])
    checks.append(_ship_check(
        "放行·签章席", all_sig,
        f"签章亮 {ss['signature_lit']}/{ss['certs']}；只亮签章不算放行"))
    checks.append(_ship_check(
        "放行·承运单号", all_carrier,
        f"承运单号齐 {ss['carrier_bound']}/{ss['certs']}；缺单号放行正式不立"))
    checks.append(_ship_check(
        "放行·封箱指纹", all_fp,
        f"封箱指纹齐 {ss['fingerprint_bound']}/{ss['certs']}；缺指纹整笔回滚"))
    checks.append(_ship_check(
        "放行·正式落账", ss["released"] > 0,
        f"放行条数={ss['released']}（双放行不双单）；未齐阻断={ss['blocked']}"))

    return {
        "ref": ref,
        "pages": out,
        "rules": rules_bundle(),
        "ship": ship,
        "readiness": {
            "summary_zh": "联读齐套概览：南糯出厂放行须签章+承运单号+封箱指纹三捆死，缺则正式不立",
            "checks": checks,
        },
    }


def triage() -> dict[str, Any]:
    items = []
    snap = snapshot()
    for c in snap["readiness"]["checks"]:
        if not c["ok"]:
            items.append({"kind": "缺册/挂红", "ref": c["title"], "text": c["detail"]})
    from services.rules import all_rule_entries
    for e in all_rule_entries():
        if e.get("status") in {"草稿", "试焙", "试煮", "试凝", "试拆", "试配", "失败"}:
            items.append({"kind": "规则提示", "ref": e["slug"], "text": e["hint"]})
    for issue in snap["ship"]["review"]["items"]:
        items.append({"kind": f"放行红·{issue['seat']}", "ref": issue["ref"], "text": issue["text"]})
    return {"count": len(items), "items": items}


def board() -> dict[str, Any]:
    t = triage()
    from services.rules import rules_bundle
    from services import ship_svc
    return {"title": '钟表游丝校准台', "triage": t,
            "chain": '机芯入台 → 游丝选配 → 摆轮装校 → 等时性测 → 位差测 → 温度补偿 → 走时走字 → 出厂检定签',
            "rules": rules_bundle(),
            "ship_summary": ship_svc.release_board()["summary"]}
