#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
承运与活表联查核对账实脚本（watchhair-15 · 收口对账）

跨四个只读口径联查，核对「放行落账」账实相符：
  GET /api/ship/board         统一读模型（items / sets.formal / sets.live_rates /
                              sets.archive_rates / carrier_set / summary / review）
  GET /api/ship/releases      正式放行账 ship_release 全量
  GET /api/ship/carrier-set   承运附页 ship_carrier 全量
  GET /api/rates              走字活表 rate_run 全量

核对项：
  1. 每条正式放行单的 carrier_no/box_fingerprint 必须与承运附页同 cert 行一致；
  2. 放行单 seal_code 必须与 final_cert 签章码一致且 cert 状态=已放行；
  3. 放行单 rate_no 必须能在活表 rate_run 或归档层 rate_archive 找到对应行
     （承运与活表联查；乙案后活表可改，以归档快照为物化时刻账实）；
  4. summary 计数与各数组长度、shippable 集合、/api/ship/releases 三者一致；
  5. 每个 board item 的灯态与 missing_codes 自洽：有 release 则四灯全亮。

仅用标准库。退出码 0=账实相符；非 0=存在账实不符。
用法：python3 scripts/wh_carrier_rate_reconcile.py [--base-url ...] [--username ...]
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.request
import urllib.error
from typing import Any

PASS, FAIL = 0, 1


def get_json(base: str, path: str, token: str, timeout: float = 30.0):
    req = urllib.request.Request(f"{base}{path}", headers={
        "Accept": "application/json", "X-Watchhair-Token": token})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"raw": raw}


def login(base: str, username: str, password: str) -> str:
    payload = json.dumps({"username": username, "password": password}).encode("utf-8")
    req = urllib.request.Request(f"{base}/api/login", data=payload,
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=20) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    return body["token"]


def fp_short(fp: str) -> str:
    fp = fp or ""
    return fp if len(fp) <= 20 else fp[:18] + "…"


def main() -> int:
    ap = argparse.ArgumentParser(description="承运与活表联查核对账实")
    ap.add_argument("--base-url", default="http://127.0.0.1:14300")
    ap.add_argument("--username", default="dispatcher")
    ap.add_argument("--password", default="watchhair")
    args = ap.parse_args()
    base = args.base_url.rstrip("/")

    problems: list[str] = []
    rows_out: list[dict[str, Any]] = []

    try:
        token = login(base, args.username, args.password)
    except Exception as exc:  # noqa: BLE001
        print(f"[FATAL] 登录失败：{exc}")
        return FAIL

    st, board = get_json(base, "/api/ship/board", token)
    if st != 200:
        print(f"[FATAL] /api/ship/board -> {st} {board}")
        return FAIL
    st, rel_resp = get_json(base, "/api/ship/releases", token)
    releases_api = (rel_resp or {}).get("items") if st == 200 else None
    st, car_resp = get_json(base, "/api/ship/carrier-set", token)
    carriers_api = (car_resp or {}).get("items") if st == 200 else None
    st, rates_resp = get_json(base, "/api/rates", token)
    rates_api = (rates_resp or {}).get("items") if st == 200 else None
    if releases_api is None or carriers_api is None or rates_api is None:
        print(f"[FATAL] 关联接口取数失败 releases={st}")
        return FAIL

    sets = board.get("sets") or {}
    formal = sets.get("formal") or board.get("releases") or []
    live = sets.get("live_rates") or rates_api or []
    archive = sets.get("archive_rates") or []
    items = board.get("items") or []
    summary = board.get("summary") or {}

    cert_by_id = {int(i["cert_id"]): i for i in items}
    carrier_by_cert = {int(c["cert_id"]): c for c in carriers_api}
    live_by_no: dict[str, list[dict[str, Any]]] = {}
    for r in live:
        live_by_no.setdefault(r.get("rate_no") or "", []).append(r)
    arch_by_no: dict[str, list[dict[str, Any]]] = {}
    for r in archive:
        arch_by_no.setdefault(r.get("rate_no") or "", []).append(r)

    print("== 承运与活表联查核对账实 ==")
    print(f"base={base}")
    print(f"口径计数：board.summary={json.dumps(summary, ensure_ascii=False)}")
    print(f"数组长度：formal={len(formal)} releases_api={len(releases_api)} "
          f"carrier_rows={len(carriers_api)} live_rates={len(live)} archive_rates={len(archive)} "
          f"board_items={len(items)} review_items={(board.get('review') or {}).get('count')}")
    print()
    header = f"{'release_no':<22}{'cert_no':<16}{'carrier_no':<22}{'fp':<22}{'seal':<16}{'rate 联查':<34}状态"
    print(header)
    print("-" * 130)

    for rel in formal:
        cert_id = int(rel["cert_id"])
        cert_item = cert_by_id.get(cert_id)
        carrier = carrier_by_cert.get(cert_id)
        rate_no = rel.get("rate_no") or ""

        # 1) 承运三要素一致性
        if carrier is None:
            problems.append(f"{rel.get('release_no')}: 承运附页缺 cert_id={cert_id} 行")
        else:
            if (carrier.get("carrier_no") or "") != (rel.get("carrier_no") or ""):
                problems.append(f"{rel.get('release_no')}: carrier_no 账实不符 "
                                f"release={rel.get('carrier_no')!r} carrier={carrier.get('carrier_no')!r}")
            if (carrier.get("box_fingerprint") or "") != (rel.get("box_fingerprint") or ""):
                problems.append(f"{rel.get('release_no')}: box_fingerprint 账实不符")

        # 2) 签章与 cert 状态
        if cert_item is None:
            problems.append(f"{rel.get('release_no')}: board.items 缺 cert_id={cert_id}")
        else:
            cert = cert_item.get("cert") if isinstance(cert_item.get("cert"), dict) else None
            # board item 本身把 cert 字段平铺了；cert_detail 才有 cert 子对象
            seal_now = cert_item.get("seal_code") or (cert or {}).get("seal_code") or ""
            status_now = cert_item.get("status") or (cert or {}).get("status") or ""
            if seal_now != rel.get("seal_code"):
                problems.append(f"{rel.get('release_no')}: seal_code 不一致 "
                                f"release={rel.get('seal_code')!r} cert={seal_now!r}")
            if status_now != "已放行":
                problems.append(f"{rel.get('release_no')}: final_cert 状态={status_now!r}，应为 已放行")
            lamps = cert_item.get("lamps") or {}
            if not all((lamps.get(k) or {}).get("lit") for k in
                       ("signature", "carrier_no", "box_fingerprint", "release")):
                problems.append(f"{rel.get('release_no')}: 列表灯态未四面全亮 {json.dumps(lamps, ensure_ascii=False)}")
            if cert_item.get("missing_codes"):
                problems.append(f"{rel.get('release_no')}: 已放行签仍有 missing_codes={cert_item.get('missing_codes')}")

        # 3) rate_no 与活表/归档联查
        rate_loc = "未找到"
        live_hits = live_by_no.get(rate_no) or []
        arch_hits = arch_by_no.get(rate_no) or []
        if live_hits:
            newest = sorted(live_hits, key=lambda r: int(r.get("id") or 0), reverse=True)[0]
            rate_loc = f"live#id={newest.get('id')}({newest.get('status')})"
        if arch_hits:
            a = sorted(arch_hits, key=lambda r: int(r.get("id") or 0), reverse=True)[0]
            rate_loc += f" | archive#id={a.get('id')}快照={a.get('status')}"
        if not live_hits and not arch_hits:
            problems.append(f"{rel.get('release_no')}: rate_no={rate_no} 在活表与归档层均查无此行")

        rows_out.append({
            "release_no": rel.get("release_no"), "cert_no": rel.get("cert_no"),
            "carrier_no": rel.get("carrier_no"), "box_fingerprint": rel.get("box_fingerprint"),
            "seal_code": rel.get("seal_code"), "rate_no": rate_no, "rate_location": rate_loc,
            "cert_status": (cert_item or {}).get("status"),
        })
        print(f"{str(rel.get('release_no')):<22}{str(rel.get('cert_no')):<16}"
              f"{str(rel.get('carrier_no')):<22}{fp_short(rel.get('box_fingerprint') or ''):<22}"
              f"{str(rel.get('seal_code')):<16}{rate_loc:<34}{(cert_item or {}).get('status')}")

    if not formal:
        print("（正式放行集合为空：无单可对；这在未执行放行的环境是合法初态，"
              "但本脚本要求至少有账可对时才判 PASS 之外的提示——见下。）")

    # 4) 计数与集合一致性（注意 0 是合法计数，不能用 `x or -1` 真值陷阱）
    def sum_int(key: str) -> int:
        val = summary.get(key)
        return int(val) if val is not None else -1

    count_checks = [
        ("summary.released == formal 行数", sum_int("released") == len(formal)),
        ("summary.released == /api/ship/releases 行数", sum_int("released") == len(releases_api or [])),
        ("len(formal) == len(/api/ship/releases)", len(formal) == len(releases_api or [])),
        ("summary.certs == board.items", sum_int("certs") == len(items)),
        ("summary.rate_live == sets.live_rates", sum_int("rate_live") == len(live)),
        ("summary.rate_archived == sets.archive_rates", sum_int("rate_archived") == len(archive)),
        ("shippable == 正式单 cert_id 集合",
         sorted(int(x) for x in (board.get("shippable") or [])) == sorted(int(r["cert_id"]) for r in formal)),
    ]
    print("\n-- 计数/集合一致性 --")
    for name, ok in count_checks:
        print(f"[{'PASS' if ok else 'FAIL'}] {name}")
        if not ok:
            problems.append(name)

    # 5) 反假绿：任何「签章亮但承运/指纹缺」的 item 都不得出现在 formal/shippable
    fake_green = []
    for it in items:
        codes = it.get("missing_codes") or []
        if it.get("release") and codes:
            fake_green.append((it.get("cert_no"), codes))
        if (it.get("lamps") or {}).get("signature", {}).get("lit") and \
                not (it.get("lamps") or {}).get("carrier_no", {}).get("lit"):
            # 半修状态：签章灯亮、承运单号灯必须仍红（这是期望态，不是错误；记录为三红分落证据）
            print(f"[半修挂红证据] {it.get('cert_no')}: 签章亮="
                  f"{(it['lamps']['signature']['lit'])} 承运单号灯="
                  f"{(it['lamps']['carrier_no']['lit'])} 指纹灯="
                  f"{(it['lamps']['box_fingerprint']['lit'])}")
    if fake_green:
        problems.append(f"发现签章冒充放行的假绿签：{fake_green}")

    # 输出机器可读账实
    out_path = None
    print("\n-- 账实明细 JSON --")
    print(json.dumps({"rows": rows_out, "problems": problems}, ensure_ascii=False, indent=2))

    print("\n== 联查结论 ==")
    if problems:
        print(f"RECONCILE_RESULT=FAIL：{len(problems)} 项不符：")
        for p in problems:
            print(f"  - {p}")
        return FAIL
    if not formal:
        print("RECONCILE_RESULT=WARN：账册为空，计数自洽但无放行单可核（请先运行 race 脚本或页面放行）。")
        return PASS
    print(f"RECONCILE_RESULT=PASS：{len(formal)} 条正式放行单的签章/承运单号/封箱指纹与承运附页、"
          f"检定签、走字活表/归档层全部账实相符。")
    return PASS


if __name__ == "__main__":
    sys.exit(main())
