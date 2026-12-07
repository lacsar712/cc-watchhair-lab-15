# -*- coding: utf-8 -*-
"""wh_ship 甲案 · 南糯出厂放行三捆死（签章 + 承运单号 + 封箱指纹）。

工单口径：
- 失败测甲：签章已亮而承运单号或封箱指纹空，放行必须正式不立；
- 缺单号或缺指纹整笔回滚（放行条数不增、不留半截承运落账、签章不冒充已放行）；
- 签发列表、详情、复核三面同缺，详情必须写出缺承运或指纹。

本文件在实现前必须先红（模块/路由尚不存在）。
"""
from __future__ import annotations

import json

import pytest

from services import certs_svc, ship_svc


# ---------------------------------------------------------------------------
# 甲-1：签章已亮、承运单号与封箱指纹皆空 —— 偷放行必须被拦且整笔回滚
# ---------------------------------------------------------------------------
def test_alpha_signature_lit_but_carrier_and_fp_empty_blocks_and_rolls_back(lab):
    cert = lab.make_signed_cert()  # status=已签发, seal_code 齐；无承运附页
    assert cert["status"] == "已签发" and cert["seal_code"]

    with pytest.raises(ship_svc.ReleaseBlocked) as ei:
        ship_svc.release_cert(cert["id"], "dispatcher")

    missing = ei.value.missing
    assert "carrier_no" in missing
    assert "box_fingerprint" in missing
    msg = str(ei.value)
    assert "承运单号" in msg
    assert "封箱指纹" in msg

    # 收口：放行条数不增；签章态不得被改成已放行；无承运半截账
    assert lab.count("ship_release") == 0
    assert lab.count("ship_carrier") == 0
    again = certs_svc.get_item(cert["id"])
    assert again["status"] == "已签发"
    assert "已放行" not in again["status"]


# ---------------------------------------------------------------------------
# 甲-2：只钉了承运单号、指纹空 —— 放行请求内的承运 upsert 也要整笔撤回
# ---------------------------------------------------------------------------
def test_alpha_half_bundle_missing_fingerprint_rolls_back_partial_carrier(lab):
    cert = lab.make_signed_cert(cert_no="CERT-NN-HALF")

    with pytest.raises(ship_svc.ReleaseBlocked) as ei:
        ship_svc.release_cert(
            cert["id"], "dispatcher",
            {"carrier_no": "YN-WAYBILL-0001", "box_fingerprint": ""},
        )
    assert ei.value.missing == ["box_fingerprint"]

    # 未齐部分整笔撤回：放行事务里写入的半截承运附页不得留下
    assert lab.count("ship_release") == 0
    assert lab.count("ship_carrier") == 0
    assert lab.rows("ship_carrier") == []


# ---------------------------------------------------------------------------
# 甲-3：有指纹无单号同样拦截（两个缺项分别挂红）
# ---------------------------------------------------------------------------
def test_alpha_missing_carrier_no_with_fingerprint_blocks(lab):
    cert = lab.make_signed_cert(cert_no="CERT-NN-NO-CARRIER")
    ship_svc.bind_carrier(cert["id"], {"carrier_no": "", "box_fingerprint": "FP-abc123"}, "dispatcher")

    with pytest.raises(ship_svc.ReleaseBlocked) as ei:
        ship_svc.release_cert(cert["id"], "dispatcher")
    assert "carrier_no" in ei.value.missing
    assert "box_fingerprint" not in ei.value.missing
    assert lab.count("ship_release") == 0


# ---------------------------------------------------------------------------
# 甲-4：三齐才落账，且放行账册把三要素快照捆死
# ---------------------------------------------------------------------------
def test_alpha_full_bundle_lands_release_with_bound_snapshot(lab):
    cert = lab.make_signed_cert()
    carrier = ship_svc.bind_carrier(
        cert["id"],
        {"carrier_no": "YN-CARRIER-20261207-01", "box_fingerprint": "sha256:9f8e7d6c"},
        "dispatcher",
    )
    assert carrier["carrier_no"] and carrier["box_fingerprint"]

    released = ship_svc.release_cert(cert["id"], "dispatcher")
    assert released["release_no"].startswith("REL-")
    assert released["cert_id"] == cert["id"]
    assert released["carrier_no"] == "YN-CARRIER-20261207-01"
    assert released["box_fingerprint"] == "sha256:9f8e7d6c"
    assert released["seal_code"] == "SEAL-SIG-01"

    assert lab.count("ship_release") == 1
    detail = ship_svc.cert_detail(cert["id"])
    assert detail["lamps"]["signature"]["lit"] is True
    assert detail["lamps"]["carrier_no"]["lit"] is True
    assert detail["lamps"]["box_fingerprint"]["lit"] is True
    assert detail["lamps"]["release"]["lit"] is True
    assert detail["missing"] == []
    assert certs_svc.get_item(cert["id"])["status"] == "已放行"


# ---------------------------------------------------------------------------
# 甲-5：半修假绿 —— 只亮签章、不钉承运单号时，承运灯/指纹灯必须仍红，
#        且该签不得进入可出厂集合
# ---------------------------------------------------------------------------
def test_alpha_half_fix_signature_only_keeps_carrier_lamps_red(lab):
    cert = lab.make_signed_cert()  # 典型“只亮 certs 签章”
    board = ship_svc.release_board()
    mine = [it for it in board["items"] if it["cert_id"] == cert["id"]][0]
    assert mine["lamps"]["signature"]["lit"] is True
    assert mine["lamps"]["carrier_no"]["lit"] is False
    assert mine["lamps"]["box_fingerprint"]["lit"] is False
    assert mine["can_release"] is False
    assert cert["id"] not in board["shippable"]
    assert board["summary"]["released"] == 0


# ---------------------------------------------------------------------------
# 甲-6：列表 / 详情 / 复核 三面同缺，文案写出缺承运或指纹
# ---------------------------------------------------------------------------
def test_alpha_list_detail_review_three_faces_show_same_gap(lab):
    bad = lab.make_signed_cert(cert_no="CERT-NN-BAD")
    good = lab.make_signed_cert(
        cert_no="CERT-NN-GOOD",
        carrier_no="YN-OK-01", box_fingerprint="FP-OK-01",
    )
    ship_svc.release_cert(good["id"], "dispatcher")

    # 签发列表口径（board 合并灯态）
    board = ship_svc.release_board()
    bad_item = [it for it in board["items"] if it["cert_id"] == bad["id"]][0]
    bad_codes = {m["code"] for m in bad_item["missing"]}
    assert {"carrier_no", "box_fingerprint"} <= bad_codes

    # 详情口径
    detail = ship_svc.cert_detail(bad["id"])
    detail_text = json.dumps(detail, ensure_ascii=False)
    assert "承运单号" in detail_text and "封箱指纹" in detail_text
    assert {m["code"] for m in detail["missing"]} == {"carrier_no", "box_fingerprint"}

    # 复核口径（复核队列问题项分席）
    review = board["review"]
    texts = " | ".join(i["text"] for i in review["items"] if i["ref"] == "CERT-NN-BAD")
    assert "承运单号" in texts and "封箱指纹" in texts
    seats = {i["seat"] for i in review["items"] if i["ref"] == "CERT-NN-BAD"}
    assert "承运附页" in seats

    # 好签不在复核红队列
    assert not [i for i in review["items"] if i["ref"] == "CERT-NN-GOOD" and i["level"] == "红"]


# ---------------------------------------------------------------------------
# 甲-7：HTTP 全链路 —— 无承运点放行 400 且条数不增；补齐后 200 落账
# ---------------------------------------------------------------------------
def test_alpha_http_release_400_then_bind_then_200(lab):
    token = lab.login()
    st, data = lab.http("POST", "/api/certs", {
        "cert_no": "CERT-HTTP-01", "rate_no": "RATE-HTTP-01",
        "seal_code": "SEAL-HTTP", "status": "已签发",
    }, token)
    assert st == 200, data
    cert_id = data["item"]["id"]
    lab.make_rate(rate_no="RATE-HTTP-01")

    st, data = lab.http("POST", f"/api/certs/{cert_id}/release", {}, token)
    assert st == 400, data
    assert set(data["missing"]) >= {"carrier_no", "box_fingerprint"}
    assert lab.count("ship_release") == 0

    st, data = lab.http("POST", f"/api/certs/{cert_id}/carrier", {
        "carrier_no": "YN-HTTP-01", "box_fingerprint": "FP-HTTP-01",
    }, token)
    assert st == 200, data

    st, data = lab.http("POST", f"/api/certs/{cert_id}/release", {}, token)
    assert st == 200, data
    assert data["item"]["release_no"]
    assert lab.count("ship_release") == 1

    st, board = lab.http("GET", "/api/ship/board", token=token)
    assert st == 200
    assert board["summary"]["released"] == 1
    assert cert_id in board["shippable"]

    st, detail = lab.http("GET", f"/api/certs/{cert_id}", token=token)
    assert st == 200
    assert detail["item"]["lamps"]["release"]["lit"] is True


# ---------------------------------------------------------------------------
# 甲-8：只读账号（observer）不得触发放行/绑承运
# ---------------------------------------------------------------------------
def test_alpha_observer_write_forbidden(lab):
    cert = lab.make_signed_cert()
    token = lab.login("observer", "watchhair")
    st, data = lab.http("POST", f"/api/certs/{cert['id']}/release",
                         {"carrier_no": "x", "box_fingerprint": "y"}, token)
    assert st == 403
    st, data = lab.http("POST", f"/api/certs/{cert['id']}/carrier",
                        {"carrier_no": "x", "box_fingerprint": "y"}, token)
    assert st == 403
    assert lab.count("ship_release") == 0
