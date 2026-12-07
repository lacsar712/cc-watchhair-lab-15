# -*- coding: utf-8 -*-
"""wh_ship 乙案 · 走字席假绿拦截与切流账册物化包。

工单口径：
- 失败测乙：rates 把无承运放行刷成可出厂 —— 走时走字活表可改，但任何 rates 侧
  状态/汇总刷新都不得产生正式放行或“可出厂”集合；
- 放行意图沉“切流账册物化包”（ship_intent），正式侧先不落（ship_release 为空）；
- 升正后才让出厂改读承运集合；活走字沉入只读归档层（rate_archive），
  活表后续改动不进放行包；下游 formal / intent 两套读集合允许分叉。
"""
from __future__ import annotations

import pytest

from services import rates_svc, ship_svc


def _signed_cert_with_live_rate(lab, cert_no="CERT-BETA-01", rate_status="待走"):
    rate = lab.make_rate(rate_no="RATE-BETA-01", status=rate_status, spd_s=-2.5)
    cert = lab.make_signed_cert(cert_no=cert_no, rate_no=rate["rate_no"],
                                cert_status="已签发")
    return cert, rate


# ---------------------------------------------------------------------------
# 乙-1：rates 任意刷新/改态，都不能把无承运签刷成“可出厂”
# ---------------------------------------------------------------------------
def test_beta_rates_cannot_brush_carrierless_release_shippable(lab):
    cert, rate = _signed_cert_with_live_rate(lab)

    # 走字席全力“刷绿”：新建高态活表、状态一路推到已签发、跑汇总
    rates_svc.create_item(
        {"rate_no": "RATE-BETA-NEW", "bal_no": "BAL-BETA-02", "spd_s": 0.1,
         "status": "已签发", "note": "rates 刷绿尝试"}, "dispatcher")
    rates_svc.update_status(rate["id"], "已完成", "dispatcher")
    rates_svc.update_status(rate["id"], "已签发", "dispatcher")
    summary = rates_svc.summarize()
    assert summary["total"] >= 2  # 活表确实可改、可汇总

    # 关键断言：出厂读集合只认三捆死的正式放行账
    board = ship_svc.release_board()
    assert board["summary"]["released"] == 0
    assert board["sets"]["formal"] == []
    assert board["shippable"] == []
    assert cert["id"] not in board["shippable"]

    mine = [it for it in board["items"] if it["cert_id"] == cert["id"]][0]
    assert mine["lamps"]["signature"]["lit"] is True       # 签章链路本身是亮的
    assert mine["lamps"]["carrier_no"]["lit"] is False     # 承运链路红
    assert mine["lamps"]["box_fingerprint"]["lit"] is False
    assert mine["lamps"]["release"]["lit"] is False

    detail = ship_svc.cert_detail(cert["id"])
    assert detail["can_release"] is False
    assert {m["code"] for m in detail["missing"]} == {"carrier_no", "box_fingerprint"}
    assert lab.count("ship_release") == 0


# ---------------------------------------------------------------------------
# 乙-2：HTTP 走字状态口刷绿同样无效（跨席位口径一致）
# ---------------------------------------------------------------------------
def test_beta_http_rate_status_brush_still_not_shippable(lab):
    cert, rate = _signed_cert_with_live_rate(lab)
    token = lab.login()
    st, data = lab.http("POST", f"/api/rates/{rate['id']}/status",
                         {"status": "已签发"}, token)
    assert st == 200, data

    st, board = lab.http("GET", "/api/ship/board", token=token)
    assert st == 200
    assert board["summary"]["released"] == 0
    assert board["shippable"] == []

    # 温补席读承运集合：无承运时必须为空（“温补读承运空”）
    st, carrier_set = lab.http("GET", "/api/ship/carrier-set", token=token)
    assert st == 200
    assert carrier_set["items"] == []


# ---------------------------------------------------------------------------
# 乙-3：放行意图物化 —— 切流账册落包，正式侧先不落；活走字快照入只读归档
# ---------------------------------------------------------------------------
def test_beta_intent_materializes_package_without_formal_landing(lab):
    cert, rate = _signed_cert_with_live_rate(lab, rate_status="已完成")

    intent = ship_svc.materialize_intent(cert["id"], "dispatcher")
    assert intent["intent_no"].startswith("INT-")
    assert intent["state"] == "物化"
    assert intent["cert_id"] == cert["id"]
    assert intent["complete"] is False  # 承运/指纹尚空

    # 正式侧不落
    assert lab.count("ship_release") == 0
    board = ship_svc.release_board()
    assert board["sets"]["formal"] == []
    assert len(board["sets"]["intent"]) == 1
    assert board["shippable"] == []

    # 活走字沉入只读归档层（快照）
    archives = lab.rows("rate_archive")
    assert len(archives) == 1
    arc = archives[0]
    assert arc["rate_no"] == "RATE-BETA-01"
    assert arc["status"] == "已完成"
    assert arc["intent_id"] == intent["id"]
    import json as _json
    pkg = _json.loads(intent["package_json"])
    assert pkg["rate"]["rate_no"] == "RATE-BETA-01"
    assert pkg["cert"]["cert_no"] == "CERT-BETA-01"


# ---------------------------------------------------------------------------
# 乙-4：物化后活表仍可改，但改动不进放行包、不回写归档
# ---------------------------------------------------------------------------
def test_beta_live_rate_edits_stay_out_of_frozen_archive(lab):
    cert, rate = _signed_cert_with_live_rate(lab, rate_status="待走")
    intent = ship_svc.materialize_intent(cert["id"], "dispatcher")

    # 活走字继续改（工单：活表仍可改）
    changed = rates_svc.update_status(rate["id"], "已完成", "dispatcher")
    assert changed["status"] == "已完成"

    arc = lab.rows("rate_archive")[0]
    assert arc["status"] == "待走"  # 归档层冻结在物化时刻
    board = ship_svc.release_board()
    live = [r for r in board["sets"]["live_rates"] if r["rate_no"] == "RATE-BETA-01"][0]
    assert live["status"] == "已完成"
    assert board["sets"]["formal"] == []  # 活表再怎么改也不进放行


# ---------------------------------------------------------------------------
# 乙-5：未齐升正被拒，意图留在物化包；补齐承运后升正，两套读集合分叉收敛
# ---------------------------------------------------------------------------
def test_beta_promote_requires_complete_carrier_then_converges(lab):
    cert, _rate = _signed_cert_with_live_rate(lab)
    intent = ship_svc.materialize_intent(cert["id"], "dispatcher")

    with pytest.raises(ship_svc.ReleaseBlocked):
        ship_svc.promote_intent(intent["id"], "dispatcher")
    assert lab.count("ship_release") == 0
    assert ship_svc.get_intent(intent["id"])["state"] == "物化"

    # 承运附页补齐（单号 + 指纹），温补/出厂改读承运集合
    ship_svc.bind_carrier(cert["id"], {
        "carrier_no": "YN-BETA-CARRIER-09",
        "box_fingerprint": "fp-beta-deadbeef",
    }, "dispatcher")
    carrier_set = ship_svc.list_carriers()
    assert len(carrier_set) == 1
    assert carrier_set[0]["carrier_no"] == "YN-BETA-CARRIER-09"

    promoted = ship_svc.promote_intent(intent["id"], "dispatcher")
    assert promoted["release_no"]
    assert lab.count("ship_release") == 1
    assert ship_svc.get_intent(intent["id"])["state"] == "已升正"

    board = ship_svc.release_board()
    assert board["summary"]["released"] == 1
    assert board["shippable"] == [cert["id"]]
    # 两套读集合：正式侧一条；意图侧仍保留物化包记录（分叉可溯）
    assert len(board["sets"]["formal"]) == 1
    assert len(board["sets"]["intent"]) == 1

    # 升正幂等：重复升正不双单
    again = ship_svc.promote_intent(intent["id"], "dispatcher")
    assert again["release_no"] == promoted["release_no"]
    assert lab.count("ship_release") == 1


# ---------------------------------------------------------------------------
# 乙-6：HTTP 物化 + 升正路由全链路
# ---------------------------------------------------------------------------
def test_beta_http_intent_and_promote_routes(lab):
    cert, _rate = _signed_cert_with_live_rate(lab, cert_no="CERT-BETA-HTTP")
    token = lab.login()

    st, data = lab.http("POST", f"/api/certs/{cert['id']}/intent", {}, token)
    assert st == 200, data
    intent_id = data["item"]["id"]
    assert data["item"]["state"] == "物化"

    st, data = lab.http("POST", f"/api/ship/intents/{intent_id}/promote", {}, token)
    assert st == 400, data  # 承运未齐
    assert "missing" in data

    lab.http("POST", f"/api/certs/{cert['id']}/carrier", {
        "carrier_no": "YN-BETA-HTTP", "box_fingerprint": "FP-BETA-HTTP",
    }, token)
    st, data = lab.http("POST", f"/api/ship/intents/{intent_id}/promote", {}, token)
    assert st == 200, data
    assert data["item"]["release_no"]

    st, board = lab.http("GET", "/api/ship/intents", token=token)
    assert st == 200 and len(board["items"]) == 1
