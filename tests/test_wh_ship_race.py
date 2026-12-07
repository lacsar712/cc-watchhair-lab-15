# -*- coding: utf-8 -*-
"""wh_ship 争用案 · 承运指纹并发双请求 / 两端放行不得双单。

工单口径：争用失败测两端放行双单。收口：双放行不双单 ——
并发下要么同一正式单幂等返回，要么第二笔被唯一约束/事务门闩拦下，
ship_release 对同一 cert_id 永远只有一行。
"""
from __future__ import annotations

import sqlite3
import threading

import pytest

from services import ship_svc

BUNDLE = {
    "carrier_no": "YN-RACE-0001",
    "box_fingerprint": "fp-race-" + "a" * 32,
}


def _barrier_workers(n, fn):
    barrier = threading.Barrier(n)
    out: list[tuple[str, object]] = []

    def worker(idx):
        barrier.wait()
        try:
            out.append(("ok", fn(idx)))
        except Exception as e:  # noqa: BLE001 - 争用测试需收集全部结局
            out.append(("err", e))

    threads = [threading.Thread(target=worker, args=(i,), name=f"race-{i}") for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert all(not t.is_alive() for t in threads), "并发线程超时未结束"
    return out


# ---------------------------------------------------------------------------
# 争用-1：服务层两端同时点放行（同一签章、同一承运单、同一指纹）
# ---------------------------------------------------------------------------
def test_race_two_service_releases_produce_exactly_one_order(lab):
    cert = lab.make_signed_cert(cert_no="CERT-RACE-01")

    def release(_idx):
        return ship_svc.release_cert(cert["id"], f"dispatcher-end-{_idx}", dict(BUNDLE))

    outcomes = _barrier_workers(2, release)

    oks = [v for kind, v in outcomes if kind == "ok"]
    errs = [v for kind, v in outcomes if kind == "err"]
    assert not errs, [repr(e) for e in errs]
    assert len(oks) == 2

    release_nos = {r["release_no"] for r in oks}
    assert len(release_nos) == 1, f"两端放行了不同单号: {release_nos}"

    # 账实：正式放行账册同一 cert 仅一行、单号唯一
    rows = lab.rows("ship_release")
    assert len(rows) == 1
    assert rows[0]["cert_id"] == cert["id"]
    assert rows[0]["release_no"] == next(iter(release_nos))
    assert rows[0]["carrier_no"] == BUNDLE["carrier_no"]
    assert rows[0]["box_fingerprint"] == BUNDLE["box_fingerprint"]
    assert lab.count("ship_release", "cert_id=?", (cert["id"],)) == 1
    assert certs_status(lab, cert["id"]) == "已放行"


def certs_status(lab, cert_id: int) -> str:
    from services import certs_svc
    return certs_svc.get_item(cert_id)["status"]


# ---------------------------------------------------------------------------
# 争用-2：HTTP 口径两端（两个独立登录会话）并发双请求
# ---------------------------------------------------------------------------
def test_race_two_http_requests_two_sessions_one_order(lab):
    cert = lab.make_signed_cert(cert_no="CERT-RACE-HTTP")
    token_a = lab.login("dispatcher", "watchhair")
    token_b = lab.login("dispatcher", "watchhair")
    assert token_a != token_b

    results: list[tuple[int, dict]] = []
    barrier = threading.Barrier(2)

    def http_release(token):
        def worker():
            barrier.wait()
            st, data = lab.http("POST", f"/api/certs/{cert['id']}/release",
                                dict(BUNDLE), token)
            results.append((st, data))
        t = threading.Thread(target=worker)
        t.start()
        return t

    ta = http_release(token_a)
    tb = http_release(token_b)
    ta.join(timeout=30)
    tb.join(timeout=30)
    assert len(results) == 2

    statuses = {st for st, _ in results}
    assert statuses <= {200, 409}, results
    bodies = [data for _, data in results]
    # 成功口径必须指向同一 release_no；若有 409 也不得产生第二单
    nos = {d.get("item", {}).get("release_no") for st, d in results if st == 200}
    assert len(nos) == 1 and None not in nos

    assert lab.count("ship_release") == 1
    row = lab.rows("ship_release")[0]
    assert row["cert_id"] == cert["id"]
    assert row["carrier_no"] == BUNDLE["carrier_no"]


# ---------------------------------------------------------------------------
# 争用-3：数据库唯一约束是双单的硬兜底（绕过服务层直插也插不进第二单）
# ---------------------------------------------------------------------------
def test_race_unique_constraint_backstop_on_cert_id(lab):
    cert = lab.make_signed_cert(cert_no="CERT-RACE-UNIQ")
    ship_svc.release_cert(cert["id"], "dispatcher", dict(BUNDLE))
    with db_connect(lab) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO ship_release(release_no,cert_id,cert_no,rate_no,seal_code,"
                "carrier_no,box_fingerprint,actor,created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                ("REL-DUP-2", cert["id"], cert["cert_no"], cert["rate_no"],
                 cert["seal_code"], BUNDLE["carrier_no"], BUNDLE["box_fingerprint"],
                 "rogue", "2026-12-07T00:00:00+08:00"),
            )
            conn.commit()
    assert lab.count("ship_release") == 1


def db_connect(lab):
    import db
    return db.connect()


# ---------------------------------------------------------------------------
# 争用-4：并发 4 端混发（同一签），仍然恰好一单
# ---------------------------------------------------------------------------
def test_race_four_concurrent_ends_still_single_order(lab):
    cert = lab.make_signed_cert(cert_no="CERT-RACE-4")
    outcomes = _barrier_workers(
        4, lambda i: ship_svc.release_cert(cert["id"], f"end-{i}", dict(BUNDLE))
    )
    errs = [e for kind, e in outcomes if kind == "err"]
    assert not errs, [repr(e) for e in errs]
    oks = [v for kind, v in outcomes if kind == "ok"]
    assert len(oks) == 4
    assert lab.count("ship_release") == 1
    assert len({r["release_no"] for r in oks}) == 1
