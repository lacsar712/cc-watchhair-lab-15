#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
乙案 · 切流账册物化包端到端验证脚本（watchhair-15）

走一遍工单乙策略的 live HTTP 全链路：
  1. 造「签章已亮」的签与一条活走字（初始态 待走）；
  2. 登记放行意图（承运空）→ ship_intent 物化、complete=False、正式侧 ship_release 不增；
     关联活走字快照入 rate_archive（冻结物化时刻状态）；
  3. 刷活表状态为 已完成 → rate_run 变、rate_archive 快照仍为 待走（两套读集合分叉）；
  4. 无承运升正 → 400 挂红，意图保持 物化；
  5. 钉齐承运单号+封箱指纹 → 升正走同一三捆死门闩落正式账，意图 已升正；
  6. 重复升正幂等返回同一 release_no，正式账仍只有一单。

仅用标准库；退出码 0 = 乙案链路全部符合口径。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import urllib.error
import urllib.request
from typing import Any

PASS, FAIL = 0, 1


def req(method: str, url: str, token: str = "", payload: dict[str, Any] | None = None):
    headers = {"Accept": "application/json"}
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    if token:
        headers["X-Watchhair-Token"] = token
    r = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"raw": raw}


def login(base: str, user: str, pwd: str) -> str:
    st, body = req("POST", f"{base}/api/login", payload={"username": user, "password": pwd})
    assert st == 200 and body.get("token"), (st, body)
    return body["token"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:14300")
    ap.add_argument("--username", default="dispatcher")
    ap.add_argument("--password", default="watchhair")
    args = ap.parse_args()
    base = args.base_url.rstrip("/")
    checks: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append((name, ok, detail))
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail and not ok else ""))

    try:
        tok = login(base, args.username, args.password)
    except Exception as exc:  # noqa: BLE001
        print(f"[FATAL] 登录失败：{exc}")
        return FAIL

    tag = time.strftime("%Y%m%d%H%M%S")
    rate_no = f"BETA-RATE-{tag}"
    cert_no = f"CERT-BETA-{tag}"
    seal = f"SEAL-BETA-{tag}"
    carrier_no = f"YN-BETA-{tag}"
    fp = hashlib.sha256(f"beta-box:{tag}".encode()).hexdigest()

    st, before = req("GET", f"{base}/api/ship/board", tok)
    rel_before = (before.get("summary") or {}).get("released")
    arch_before = (before.get("summary") or {}).get("rate_archived")

    st, rate = req("POST", f"{base}/api/rates", tok, {
        "rate_no": rate_no, "bal_no": "BAL-BETA-01", "spd_s": -3.25,
        "status": "待走", "note": "beta 物化前活表"})
    rate_id = (rate.get("item") or {}).get("id")
    check("乙案夹具：活走字创建（初始态 待走）", st == 200 and rate_id, f"status={st}")

    st, cert = req("POST", f"{base}/api/certs", tok, {
        "cert_no": cert_no, "rate_no": rate_no, "seal_code": seal,
        "status": "已签发", "note": "beta 夹具：签章亮、承运空"})
    cert_id = (cert.get("item") or {}).get("id")
    check("乙案夹具：检定签签章已亮", st == 200 and cert_id, f"status={st}")

    # 1) 物化意图（承运空）
    st, intent_resp = req("POST", f"{base}/api/certs/{cert_id}/intent", tok, {})
    intent = intent_resp.get("item") or {}
    intent_id = intent.get("id")
    check("登记意图 → 200 且 state=物化", st == 200 and intent.get("state") == "物化" and intent_id,
          f"status={st} body={intent_resp}")
    check("未齐承运：意图 complete=False", intent.get("complete") is False, f"complete={intent.get('complete')}")
    check("意图号 INT- 前缀", str(intent.get("intent_no", "")).startswith(f"INT-{cert_id:06d}-"),
          intent.get("intent_no", ""))

    st, board = req("GET", f"{base}/api/ship/board", tok)
    s = board.get("summary") or {}
    rels_for = [r for r in (board.get("sets") or {}).get("formal", []) if int(r["cert_id"]) == cert_id]
    arch_for = [a for a in (board.get("sets") or {}).get("archive_rates", []) if int(a["cert_id"]) == cert_id]
    check("物化后正式侧 ship_release 不增（乙：正式侧先不落）",
          s.get("released") == rel_before and not rels_for,
          f"released {rel_before} -> {s.get('released')} rels_for={len(rels_for)}")
    check("活走字快照入 rate_archive 且冻结为 待走",
          s.get("rate_archived") == arch_before + 1 and len(arch_for) == 1 and arch_for[0].get("status") == "待走",
          f"arch={arch_for}")
    pkg_rate = ((intent.get("package") or {}).get("rate") or {})
    check("物化包 package_json 内含 cert/rate 快照",
          (intent.get("package") or {}).get("mode") == "cut-flow-materialized"
          and pkg_rate.get("rate_no") == rate_no and (intent.get("package") or {}).get("cert", {}).get("cert_no") == cert_no,
          "package 结构不符")

    # 2) 活表后续可改；归档不变
    st, brushed = req("POST", f"{base}/api/rates/{rate_id}/status", tok, {"status": "已完成"})
    check("活表状态刷为 已完成（活表仍可改）", st == 200 and (brushed.get("item") or {}).get("status") == "已完成",
          f"status={st} body={brushed}")
    st, board2 = req("GET", f"{base}/api/ship/board", tok)
    live_now = [r for r in (board2.get("sets") or {}).get("live_rates", []) if int(r["id"]) == int(rate_id)]
    arch_now = [a for a in (board2.get("sets") or {}).get("archive_rates", []) if int(a["cert_id"]) == cert_id]
    check("两套读集合分叉：活表=已完成 而归档快照仍=待走",
          bool(live_now) and live_now[0].get("status") == "已完成"
          and bool(arch_now) and arch_now[0].get("status") == "待走",
          f"live={live_now and live_now[0].get('status')} archive={arch_now and arch_now[0].get('status')}")

    # 3) 无承运升正被拦
    st, prom_bad = req("POST", f"{base}/api/ship/intents/{intent_id}/promote", tok, {})
    check("无承运升正 → 400 且 missing 含承运两项",
          st == 400 and set(prom_bad.get("missing") or []) >= {"carrier_no", "box_fingerprint"},
          f"status={st} missing={prom_bad.get('missing')} error={str(prom_bad.get('error'))[:80]}")
    st, intents = req("GET", f"{base}/api/ship/intents", tok)
    still_mat = next((i for i in intents.get("items", []) if int(i["id"]) == int(intent_id)), None)
    check("被拦后意图保持 物化（未落正式账）", bool(still_mat) and still_mat.get("state") == "物化",
          f"intent={still_mat and still_mat.get('state')}")

    # 4) 钉承运后升正
    st, car = req("POST", f"{base}/api/certs/{cert_id}/carrier", tok,
                  {"carrier_no": carrier_no, "box_fingerprint": fp, "carrier_name": "南糯承运"})
    check("承运附页绑定成功", st == 200 and (car.get("item") or {}).get("carrier_no") == carrier_no, f"status={st}")

    st, prom = req("POST", f"{base}/api/ship/intents/{intent_id}/promote", tok, {})
    rel = prom.get("item") or {}
    check("补齐后升正 → 200 落正式放行单", st == 200 and str(rel.get("release_no", "")).startswith("REL-"),
          f"status={st} body={json.dumps(prom, ensure_ascii=False)[:200]}")
    release_no = rel.get("release_no")
    check("升正单三要素捆死", rel.get("carrier_no") == carrier_no and rel.get("box_fingerprint") == fp
          and rel.get("seal_code") == seal, "三要素不一致")

    st, intents2 = req("GET", f"{base}/api/ship/intents", tok)
    promoted = next((i for i in intents2.get("items", []) if int(i["id"]) == int(intent_id)), None)
    check("意图状态 → 已升正 且回填 release_id",
          bool(promoted) and promoted.get("state") == "已升正" and promoted.get("release_id"),
          f"state={promoted and promoted.get('state')} release_id={promoted and promoted.get('release_id')}")

    # 5) 重复升正幂等
    st, prom2 = req("POST", f"{base}/api/ship/intents/{intent_id}/promote", tok, {})
    rel2 = prom2.get("item") or {}
    check("重复升正幂等：同一 release_no 且 reused", st == 200 and rel2.get("release_no") == release_no
          and rel2.get("reused") is True, f"nos={release_no} vs {rel2.get('release_no')} reused={rel2.get('reused')}")

    st, board3 = req("GET", f"{base}/api/ship/board", tok)
    rels_final = [r for r in (board3.get("sets") or {}).get("formal", []) if int(r["cert_id"]) == cert_id]
    item = next((i for i in board3.get("items", []) if int(i["cert_id"]) == cert_id), {})
    check("该签正式账仍只有一单且 cert=已放行/四灯亮",
          len(rels_final) == 1 and (item.get("status") == "已放行")
          and all((l or {}).get("lit") for l in (item.get("lamps") or {}).values()),
          f"rels={len(rels_final)} status={item.get('status')}")

    print("\n-- 乙案账册摘要 --")
    print(json.dumps(board3.get("summary"), ensure_ascii=False, indent=2))

    failed = [n for n, ok, _ in checks if not ok]
    print("\n== 乙案流程核对 ==")
    for n, ok, d in checks:
        print(f"  {'PASS' if ok else 'FAIL'}  {n}" + (f" | {d}" if d and not ok else ""))
    if failed:
        print(f"BETA_FLOW_RESULT=FAIL：{len(failed)} 项未过：{failed}")
        return FAIL
    print("BETA_FLOW_RESULT=PASS：物化包→活表分叉→归档冻结→补承运→升正→幂等，乙案口径成立。")
    return PASS


if __name__ == "__main__":
    sys.exit(main())
