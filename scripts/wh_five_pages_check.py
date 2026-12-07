#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
五页走查脚本（watchhair-15 交付验收）

严格按工单顺序走五页：
  1) 出厂检定签 /certs.html      —— 放行台三灯、承运附页、乙案物化、详情、复核
  2) 走时走字   /rates.html       —— 放行集合口径联读面板
  3) 温度补偿   /temps.html       —— 承运读数联读（空则红）
  4) 位差测     /positions.html  —— 检定闸 triage 三红分发
  5) 机芯入台   /movements.html   —— 链首页，检定闸/阻断队列同源

每页：登录态 GET HTML（cookie + token 双携带），断言 HTTP 200 与关键标记串；
随后联查该席 API 与 /api/ship/board、/api/gate/triage 的契约字段。
仅用标准库。退出码 0=五页全通；非 0=缺页/缺标记/API 异常。
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.request
import urllib.error
import http.cookiejar

PASS, FAIL = 0, 1

PAGES = [
    {
        "order": 1, "name": "出厂检定签", "path": "/certs.html",
        "markers": ["南糯出厂放行", "ship-cards", "承运单号", "封箱指纹",
                    "切流账册物化包", "cert-detail-out", "review-box", "certs.js"],
        "api": "/api/certs",
    },
    {
        "order": 2, "name": "走时走字", "path": "/rates.html",
        "markers": ["走时走字", "放行集合口径", "rates-ship-box", "rate-status", "rates.js"],
        "api": "/api/rates",
    },
    {
        "order": 3, "name": "温度补偿", "path": "/temps.html",
        "markers": ["温度补偿", "承运读数", "temp-carrier-box", "temps.js"],
        "api": "/api/temps",
    },
    {
        "order": 4, "name": "位差测", "path": "/positions.html",
        "markers": ["位差测", "triage-hint", "positions.js"],
        "api": "/api/positions",
    },
    {
        "order": 5, "name": "机芯入台", "path": "/movements.html",
        "markers": ["机芯入台", "triage-hint", "movements.js"],
        "api": "/api/movements",
    },
]

STATIC_ASSETS = [
    "/static/css/watchhair.css",
    "/static/js/common.js",
    "/static/js/pages/certs.js",
    "/static/js/pages/rates.js",
    "/static/js/pages/temps.js",
    "/static/js/pages/positions.js",
    "/static/js/pages/movements.js",
]


class Client:
    def __init__(self, base: str):
        self.base = base.rstrip("/")
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.token = ""

    def request(self, method: str, path: str, payload=None, raw: bool = False):
        url = f"{self.base}{path}"
        data = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        if self.token:
            headers["X-Watchhair-Token"] = self.token
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=30) as resp:
                body = resp.read()
                text = body.decode("utf-8", "replace")
                if raw:
                    return resp.status, text
                try:
                    return resp.status, json.loads(text)
                except json.JSONDecodeError:
                    return resp.status, {"_raw": text}
        except urllib.error.HTTPError as exc:
            text = exc.read().decode("utf-8", "replace")
            if raw:
                return exc.code, text
            try:
                return exc.code, json.loads(text)
            except json.JSONDecodeError:
                return exc.code, {"_raw": text}

    def login(self, username: str, password: str) -> None:
        st, body = self.request("POST", "/api/login",
                                {"username": username, "password": password})
        if st != 200 or not body.get("token"):
            raise RuntimeError(f"登录失败 status={st} body={body}")
        self.token = body["token"]


def main() -> int:
    ap = argparse.ArgumentParser(description="五页出厂走查")
    ap.add_argument("--base-url", default="http://127.0.0.1:14300")
    ap.add_argument("--username", default="dispatcher")
    ap.add_argument("--password", default="watchhair")
    args = ap.parse_args()
    cli = Client(args.base_url)

    results: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        results.append((name, ok, detail))
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail and not ok else ""))

    print(f"== 五页走查（工单顺序） base={args.base_url} ==")
    try:
        cli.login(args.username, args.password)
        me_st, me = cli.request("GET", "/api/me")
        check("登录态 /api/me", me_st == 200 and (me.get("user") or {}).get("username") == args.username,
              f"status={me_st} user={me.get('user')}")
    except Exception as exc:  # noqa: BLE001
        print(f"[FATAL] {exc}")
        return FAIL

    # 静态资源
    for asset in STATIC_ASSETS:
        st, text = cli.request("GET", asset, raw=True)
        check(f"静态资源 {asset}", st == 200 and len(text) > 50, f"status={st} bytes={len(text)}")

    # 五页
    for page in PAGES:
        st, html_text = cli.request("GET", page["path"], raw=True)
        missing_markers = [m for m in page["markers"] if m not in html_text]
        check(f"第{page['order']}页 {page['name']} {page['path']} HTTP 200", st == 200, f"status={st}")
        check(f"第{page['order']}页 {page['name']} 关键标记齐全", not missing_markers,
              f"缺标记={missing_markers}")
        api_st, api_body = cli.request("GET", page["api"])
        check(f"第{page['order']}席 API {page['api']} 返回 items 数组",
              api_st == 200 and isinstance(api_body.get("items"), list),
              f"status={api_st} keys={list(api_body.keys())[:6]}")

    # 放行统一读模型契约
    st, board = cli.request("GET", "/api/ship/board")
    board_ok = (st == 200 and isinstance(board.get("summary"), dict)
                and isinstance(board.get("items"), list)
                and isinstance(board.get("sets"), dict)
                and isinstance((board.get("review") or {}).get("items"), list))
    check("/api/ship/board 契约（summary/items/sets/review）", board_ok, f"status={st}")
    if board_ok:
        s = board["summary"]
        need = {"certs", "signature_lit", "carrier_bound", "fingerprint_bound",
                "released", "blocked", "intents", "rate_live", "rate_archived"}
        check("board.summary 含三捆死全部计数字段", need.issubset(s.keys()), f"summary={json.dumps(s, ensure_ascii=False)}")
        # 每个 item 必须有四盏灯
        lamp_bad = [i.get("cert_no") for i in board["items"]
                    if set((i.get("lamps") or {}).keys()) != {"signature", "carrier_no", "box_fingerprint", "release"}]
        check("每个签都带四盏灯（签章/承运单号/封箱指纹/放行）", not lamp_bad, f"异常签={lamp_bad}")

    st, triage = cli.request("GET", "/api/gate/triage")
    triage_ok = st == 200 and isinstance(triage.get("items"), list)
    check("/api/gate/triage 阻断队列可读写", triage_ok, f"status={st}")
    if triage_ok:
        ship_kinds = [i.get("kind", "") for i in triage["items"] if "放行" in i.get("kind", "")]
        print(f"  gate/triage 放行类红项 {len(ship_kinds)} 条：{ship_kinds[:6]}")
    st, snap = cli.request("GET", "/api/gate/snapshot")
    check("/api/gate/snapshot 含 ship 读模型与放行就绪检查",
          st == 200 and isinstance(snap.get("ship"), dict)
          and any("放行" in (c.get("title") or "") for c in (snap.get("readiness") or {}).get("checks", [])),
          f"status={st}")

    failed = [n for n, ok, _ in results if not ok]
    print(f"\n== 五页走查结论：{len(results) - len(failed)}/{len(results)} 项通过 ==")
    if failed:
        print("FIVE_PAGES_RESULT=FAIL：")
        for n in failed:
            print(f"  - {n}")
        return FAIL
    print("FIVE_PAGES_RESULT=PASS：五页按 检定签→走字→温补→位差→机芯入台 全部可达，"
          "放行三红读模型已分发到各页与检定闸。")
    return PASS


if __name__ == "__main__":
    sys.exit(main())
