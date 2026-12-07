#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
承运指纹并发双请求脚本（watchhair-15 · 南糯出厂放行收口验证）

验证口径：
1. 夹具先造一张「签章已亮、承运单号/封箱指纹空」的检定签；
2. 先偷发一笔半截放行（有单号、无指纹），必须被三捆死门闩挂红（HTTP 400，
   missing 含 box_fingerprint），且放行条数不增、半截承运随事务整笔回滚；
3. 两个独立登录会话在 Barrier 后同一瞬间对同一签并发提交**完全相同**的
   承运单号 + 封箱指纹，模拟双端抢放行；
4. 回放 /api/ship/board 核对：ship_release 对该 cert 恰好一行，两端拿到的
   release_no 相同（双放行不双单），落账三要素与请求完全一致。

仅用 Python 标准库；用法：
  python3 scripts/wh_ship_race_requests.py [--base-url http://127.0.0.1:14300]
      [--username dispatcher] [--password watchhair] [--cert-id ID]
退出码 0 = 全部断言通过；非 0 = 存在双单/漏拦/账实不符。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import threading
import time
import urllib.error
import urllib.request
from typing import Any

PASS = 0
FAIL = 1


def http_request(method: str, url: str, token: str | None = None,
                 payload: dict[str, Any] | None = None, timeout: float = 30.0):
    headers = {"Accept": "application/json"}
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    if token:
        headers["X-Watchhair-Token"] = token
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = {"raw": raw}
        return exc.code, parsed


def login(base: str, username: str, password: str) -> str:
    st, body = http_request("POST", f"{base}/api/login",
                            payload={"username": username, "password": password})
    if st != 200 or not body.get("token"):
        raise RuntimeError(f"登录失败 status={st} body={body}")
    return body["token"]


def make_fixture(base: str, token: str, tag: str) -> tuple[int, str, str]:
    """造 rate + 已签发 cert（签章亮、承运空），返回 (cert_id, cert_no, rate_no)。"""
    rate_no = f"RACE-RATE-{tag}"
    cert_no = f"CERT-RACE-{tag}"
    st, body = http_request("POST", f"{base}/api/rates", token, {
        "rate_no": rate_no, "bal_no": "BAL-RACE-01", "spd_s": 11.875,
        "status": "已完成", "note": "wh_ship_race_requests 夹具活表",
    })
    if st != 200:
        raise RuntimeError(f"创建走字行失败 status={st} body={body}")
    st, body = http_request("POST", f"{base}/api/certs", token, {
        "cert_no": cert_no, "rate_no": rate_no,
        "seal_code": f"SEAL-RACE-{tag}", "status": "已签发",
        "note": "race 夹具：签章已亮、承运与指纹空",
    })
    if st != 200 or not body.get("item", {}).get("id"):
        raise RuntimeError(f"创建检定签失败 status={st} body={body}")
    return int(body["item"]["id"]), cert_no, rate_no


def board_for_cert(base: str, token: str, cert_id: int) -> dict[str, Any]:
    st, board = http_request("GET", f"{base}/api/ship/board", token)
    if st != 200:
        raise RuntimeError(f"读取放行账册失败 status={st} body={board}")
    return board


def releases_for_cert(board: dict[str, Any], cert_id: int) -> list[dict[str, Any]]:
    formal = (board.get("sets") or {}).get("formal") or board.get("releases") or []
    return [r for r in formal if int(r.get("cert_id") or 0) == cert_id]


def main() -> int:
    ap = argparse.ArgumentParser(description="承运指纹并发双请求验证（双放行不双单）")
    ap.add_argument("--base-url", default="http://127.0.0.1:14300")
    ap.add_argument("--username", default="dispatcher")
    ap.add_argument("--password", default="watchhair")
    ap.add_argument("--cert-id", type=int, default=None,
                    help="复用已有检定签 id（须签章已亮且未放行）；缺省自动造夹具")
    ap.add_argument("--carrier-no", default=None, help="默认按时间戳生成")
    args = ap.parse_args()
    base = args.base_url.rstrip("/")

    checks: list[tuple[str, bool, str]] = []

    def record(name: str, ok: bool, detail: str = "") -> None:
        checks.append((name, ok, detail))
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))

    print(f"== 承运指纹并发双请求脚本 == base={base} time={time.strftime('%Y-%m-%d %H:%M:%S')}")
    try:
        token_a = login(base, args.username, args.password)
        token_b = login(base, args.username, args.password)
        record("两个独立会话登录（双客户端身份）", bool(token_a and token_b) and token_a != token_b,
               f"token_a={token_a[:8]}… token_b={token_b[:8]}…")
    except Exception as exc:  # noqa: BLE001
        print(f"[FATAL] {exc}")
        return FAIL

    tag = time.strftime("%Y%m%d%H%M%S") + f"-{threading.get_ident() % 10000:04d}"
    if args.cert_id is None:
        try:
            cert_id, cert_no, rate_no = make_fixture(base, token_a, tag)
        except Exception as exc:  # noqa: BLE001
            print(f"[FATAL] 夹具创建失败：{exc}")
            return FAIL
        print(f"夹具已造：cert_id={cert_id} cert_no={cert_no} rate_no={rate_no}（签章已亮/承运空）")
    else:
        cert_id = args.cert_id
        board0 = board_for_cert(base, token_a, cert_id)
        item = next((i for i in board0["items"] if int(i["cert_id"]) == cert_id), None)
        if not item:
            print(f"[FATAL] cert_id={cert_id} 在 /api/ship/board 中不存在")
            return FAIL
        cert_no = item["cert_no"]
        rate_no = item.get("rate_no") or ""
        print(f"复用检定签：cert_id={cert_id} cert_no={cert_no} 当前态={item.get('status')}")

    carrier_no = args.carrier_no or f"YN-RACE-{tag}"
    box_fp = hashlib.sha256(f"nannuo-box:{cert_no}:{tag}".encode("utf-8")).hexdigest()
    bundle = {"carrier_no": carrier_no, "box_fingerprint": box_fp}
    print(f"本次双发同捆：carrier_no={carrier_no} box_fingerprint={box_fp[:24]}…")

    # ---- 红探针：半截放行（有单号、缺指纹）必须挂红且整笔回滚 ----
    half = {"carrier_no": carrier_no, "box_fingerprint": ""}
    st, body = http_request("POST", f"{base}/api/certs/{cert_id}/release", token_a, half)
    missing = body.get("missing") or []
    red_ok = st == 400 and "box_fingerprint" in missing
    record("偷放行红探针：缺封箱指纹 → HTTP 400 且 missing 含 box_fingerprint", red_ok,
           f"status={st} missing={missing} error={body.get('error', '')[:80]}")

    board = board_for_cert(base, token_a, cert_id)
    red_releases = releases_for_cert(board, cert_id)
    item = next((i for i in board["items"] if int(i["cert_id"]) == cert_id), {})
    carrier_row = item.get("carrier")
    rollback_ok = (len(red_releases) == 0
                   and not (carrier_row and (carrier_row.get("carrier_no") or "")))
    record("红探针收口：放行条数不增且半截承运随事务整笔回滚（ship_carrier 无单号残留）",
           rollback_ok,
           f"release 数={len(red_releases)} carrier={carrier_row}")

    # ---- 并发双请求：Barrier 同步同一瞬间开火 ----
    barrier = threading.Barrier(2)
    outcomes: list[tuple[str, int, dict[str, Any]]] = []
    lock = threading.Lock()

    def worker(idx: int, token: str) -> None:
        barrier.wait(timeout=15)
        t0 = time.time()
        st, resp = http_request("POST", f"{base}/api/certs/{cert_id}/release", token, bundle)
        dt = (time.time() - t0) * 1000
        with lock:
            outcomes.append((f"client-{idx}", st, resp))
            print(f"  client-{idx}: HTTP {st} {dt:.1f}ms resp={json.dumps(resp, ensure_ascii=False)[:220]}")

    threads = [threading.Thread(target=worker, args=(1, token_a)),
               threading.Thread(target=worker, args=(2, token_b))]
    t_start = time.time()
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=40)
    wall = (time.time() - t_start) * 1000
    print(f"双发墙钟耗时 {wall:.0f} ms（含 Barrier 同步）")

    if len(outcomes) != 2:
        record("两个并发请求均返回", False, f"实际收到 {len(outcomes)} 个结果（可能线程超时）")
        return FAIL
    statuses = sorted(st for _, st, _ in outcomes)
    record("双请求均被服务端受理（HTTP 200；本实现幂等回读，无 5xx）",
           all(st == 200 for _, st, _ in outcomes), f"statuses={statuses}")

    nos = []
    for who, st, resp in outcomes:
        no = (resp.get("item") or {}).get("release_no")
        if no:
            nos.append(no)
    record("两端返回同一 release_no（重复请求幂等，不产生第二单）",
           len(nos) == 2 and nos[0] == nos[1], f"release_nos={nos}")

    # ---- 账册回放核对 ----
    board = board_for_cert(base, token_a, cert_id)
    rels = releases_for_cert(board, cert_id)
    record("/api/ship/board 中该 cert 恰好 1 条 ship_release（双放行不双单）",
           len(rels) == 1, f"rows={[r.get('release_no') for r in rels]}")

    if rels:
        r = rels[0]
        bundle_ok = (r.get("carrier_no") == carrier_no
                     and r.get("box_fingerprint") == box_fp
                     and r.get("cert_no") == cert_no)
        record("正式落账三要素与双发同捆完全一致（签章/单号/指纹）", bundle_ok,
               f"release={r.get('release_no')} seal={r.get('seal_code')} "
               f"carrier={r.get('carrier_no')} fp={str(r.get('box_fingerprint'))[:20]}…")
        item = next((i for i in board["items"] if int(i["cert_id"]) == cert_id), {})
        lamps = item.get("lamps") or {}
        lamps_ok = all((lamps.get(k) or {}).get("lit") for k in
                       ("signature", "carrier_no", "box_fingerprint", "release"))
        record("列表灯态四面全亮（签章/承运单号/封箱指纹/放行落账）", lamps_ok,
               json.dumps({k: v.get("lit") for k, v in lamps.items()}, ensure_ascii=False))
        detail_st, detail = http_request("GET", f"{base}/api/certs/{cert_id}", token_a)
        d = detail.get("item") or {}
        detail_ok = detail_st == 200 and d.get("missing_codes") == [] and (d.get("release") or {}).get("release_no") == r["release_no"]
        record("详情面与列表/正式账同一单（详情 missing_codes=[]）", detail_ok,
               f"status={detail_st} missing_codes={d.get('missing_codes')}")
        review_refs = [i.get("ref") for i in (board.get("review") or {}).get("items", [])]
        record("复核队列不再把该签列为红项（三面同缺→三面同齐）", cert_no not in review_refs,
               f"review 红项 ref 数={len(review_refs)}")

    summary = board.get("summary") or {}
    print("\n-- 账册 summary --")
    print(json.dumps(summary, ensure_ascii=False, indent=2))

    failed = [name for name, ok, _ in checks if not ok]
    print("\n== 脚本核对结果 ==")
    for name, ok, detail in checks:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" | {detail}" if detail and not ok else ""))
    if failed:
        print(f"RACE_SCRIPT_RESULT=FAIL（{len(failed)} 项未过：{failed}）")
        return FAIL
    print("RACE_SCRIPT_RESULT=PASS：承运指纹并发双请求只落一单，红探针挂红且整笔回滚。")
    return PASS


if __name__ == "__main__":
    sys.exit(main())
