"""代提核准（一次性出库资格）端到端业务测试。

场景：发运单 3 只装仓位 A（A:10），原车司机老马、有效代提人、无效第三人
三张资格；主管收回第三人授权；原车先扫码交接，再同时尝试确认与补扫仓位 B；
最后用原号重扫验证幂等回执，并核对 A/B 剩余量与实际能领货的司机。
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest

from app.services.pickup_proxy import (
    GRANT_TABLE,
    HANDOVER_TABLE,
    REVOKE_TABLE,
    PickupProxyService,
)
from app.store import store

SHIPMENT_ID = 3
WAREHOUSE_ID = 3
ORIGINAL_DRIVER = "原车司机-老马"
VALID_PROXY = "有效代提-小钱"
INVALID_THIRD = "无效第三人-孙七"


@pytest.fixture()
def svc() -> PickupProxyService:
    """每个用例前清掉代提三张表并重置发运单/仓储现场数据，保证相互独立。"""
    service = PickupProxyService()
    store.rows(GRANT_TABLE).clear()
    store.rows(REVOKE_TABLE).clear()
    store.rows(HANDOVER_TABLE).clear()

    shipment = store.find("shipment_honey", SHIPMENT_ID)
    shipment["发运仓位"] = {"A": 10}
    shipment["已交接明细"] = {}
    shipment["已交接箱数"] = 0
    shipment["交接状态"] = "未交接"

    warehouse = store.find("warehouse_honey", WAREHOUSE_ID)
    warehouse["仓储库存"] = {"A": 12, "B": 8}
    return service


def _window() -> tuple[str, str]:
    now = datetime.now()
    return (
        (now - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M"),
        (now + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M"),
    )


def _register_three(svc: PickupProxyService) -> dict[str, int]:
    """为只装仓位 A 的发运单登记三人的资格，返回资格 ID 映射。"""
    valid_from, valid_to = _window()
    ids: dict[str, int] = {}
    for name in (ORIGINAL_DRIVER, VALID_PROXY, INVALID_THIRD):
        entry, msg = svc.grant({
            "shipment_id": SHIPMENT_ID,
            "proxy_name": name,
            "scope": {"A": 10},
            "valid_from": valid_from,
            "valid_to": valid_to,
            "registrar": "调度员-周敏",
        })
        assert entry is not None, msg
        ids[name] = entry["id"]
    return ids


class TestGrantRegistration:
    """资格签发：只覆盖发运单列的仓位和箱数。"""

    def test_register_three_grants_for_position_a_only(self, svc):
        ids = _register_three(svc)
        assert len(ids) == 3
        grants = store.rows(GRANT_TABLE)
        assert all(g["status"] == "有效" for g in grants)
        # 授权范围只能是发运单上的仓位 A
        for grant in grants:
            assert grant["提货范围"] == {"A": 10}
            assert grant["发运单"] == SHIPMENT_ID

    def test_grant_cannot_cover_position_b(self, svc):
        valid_from, valid_to = _window()
        entry, msg = svc.grant({
            "shipment_id": SHIPMENT_ID, "proxy_name": "越权代提",
            "scope": {"B": 5}, "valid_from": valid_from, "valid_to": valid_to,
        })
        assert entry is None
        assert "B" in msg and "不在发运单" in msg

    def test_grant_quantity_cannot_exceed_shipment(self, svc):
        valid_from, valid_to = _window()
        entry, msg = svc.grant({
            "shipment_id": SHIPMENT_ID, "proxy_name": "超量代提",
            "scope": {"A": 11}, "valid_from": valid_from, "valid_to": valid_to,
        })
        assert entry is None
        assert "超出" in msg

    def test_duplicate_active_grant_rejected(self, svc):
        _register_three(svc)
        valid_from, valid_to = _window()
        entry, msg = svc.grant({
            "shipment_id": SHIPMENT_ID, "proxy_name": VALID_PROXY,
            "scope": {"A": 2}, "valid_from": valid_from, "valid_to": valid_to,
        })
        assert entry is None
        assert "已持有有效出库资格" in msg

    def test_expired_or_invalid_window_rejected(self, svc):
        # 结束早于开始
        entry, msg = svc.grant({
            "shipment_id": SHIPMENT_ID, "proxy_name": "时段错误",
            "scope": {"A": 1},
            "valid_from": "2026-12-01 10:00", "valid_to": "2026-12-01 09:00",
        })
        assert entry is None and "结束时间" in msg

        # 已过期的资格在核验时不可用
        entry, msg = svc.grant({
            "shipment_id": SHIPMENT_ID, "proxy_name": "过期代提",
            "scope": {"A": 1},
            "valid_from": "2026-11-01 08:00", "valid_to": "2026-11-02 08:00",
        })
        assert entry is not None
        verify = svc.verify_picker(SHIPMENT_ID, "过期代提")
        assert verify["ok"] is False and "有效时段已过" in verify["reason"]


class TestRevocation:
    """主管更正收回：无效第三人授权失效，且不扣库存。"""

    def test_revoke_third_party_blocks_pickup_without_stock_change(self, svc):
        ids = _register_three(svc)
        before = dict(store.find("warehouse_honey", WAREHOUSE_ID)["仓储库存"])

        entry, msg = svc.revoke({
            "grant_id": ids[INVALID_THIRD], "reason": "主管更正：第三人授权无效",
            "supervisor": "仓储主管-吴主管",
        })
        assert entry is not None and entry["status"] == "已撤回"
        # 撤回单独登记一张收回记录
        revocations = store.rows(REVOKE_TABLE)
        assert len(revocations) == 1 and revocations[0]["代提人"] == INVALID_THIRD

        # 已撤回代提不能出库
        verify = svc.verify_picker(SHIPMENT_ID, INVALID_THIRD)
        assert verify["ok"] is False and "收回" in verify["reason"]

        # 撤回不产生任何库存扣减
        after = store.find("warehouse_honey", WAREHOUSE_ID)["仓储库存"]
        assert after == before
        # 也没有交接记录
        assert store.rows(HANDOVER_TABLE) == []

    def test_revoke_idempotent_and_does_not_restore_handed_goods(self, svc):
        ids = _register_three(svc)
        # 原司机先完成交接
        record, msg = svc.handover({
            "shipment_id": SHIPMENT_ID, "picker_name": ORIGINAL_DRIVER,
            "scanned": {"A": 10},
        })
        assert record is not None
        original_receipt = record["交接回执"]

        # 已交接的资格不能撤回，库存不回滚
        grant_id = ids[ORIGINAL_DRIVER]
        entry, msg = svc.revoke({"grant_id": grant_id})
        assert entry is None and "已完成交接" in msg
        warehouse = store.find("warehouse_honey", WAREHOUSE_ID)
        assert warehouse["仓储库存"]["A"] == 2  # 12 - 10，未恢复

        # 重复撤回第三人保持幂等，不重复登记
        svc.revoke({"grant_id": ids[INVALID_THIRD]})
        again, _ = svc.revoke({"grant_id": ids[INVALID_THIRD]})
        assert again["status"] == "已撤回"
        assert len(store.rows(REVOKE_TABLE)) == 1
        # 已交接回执仍然存在
        assert store.find(HANDOVER_TABLE, record["id"])["交接回执"] == original_receipt


class TestHandoverScenario:
    """完整交接情景：原车先扫、代提就位、撤回第三人、同时确认并补扫 B。"""

    def test_full_scenario_remaining_and_receipt(self, svc):
        ids = _register_three(svc)

        # 原车与有效代提均可在交接时段本人核验，第三人撤回后不行
        assert svc.verify_picker(SHIPMENT_ID, ORIGINAL_DRIVER)["ok"] is True
        assert svc.verify_picker(SHIPMENT_ID, VALID_PROXY)["ok"] is True
        svc.revoke({"grant_id": ids[INVALID_THIRD]})
        assert svc.verify_picker(SHIPMENT_ID, INVALID_THIRD)["ok"] is False

        # 原车先扫码，完成唯一一次交接（A 10 箱）
        record, msg = svc.handover({
            "shipment_id": SHIPMENT_ID, "picker_name": ORIGINAL_DRIVER,
            "scanned": {"A": 10},
        })
        assert record is not None, msg
        receipt_no = record["交接回执"]
        assert record["实际交接"] == {"A": 10} and record["交接件数"] == 10

        # 此时有效代提再确认交接：发运单 A 已交满，应被拦住（两者都没有第二次扣库）
        blocked, block_msg = svc.handover({
            "shipment_id": SHIPMENT_ID, "picker_name": VALID_PROXY,
            "scanned": {"A": 10},
        })
        assert blocked is None and "仅剩 0 箱" in block_msg

        # 同时尝试补扫仓位 B：有效代提没有交接记录，范围校验直接拦截
        b_attempt, b_msg = svc.handover({
            "shipment_id": SHIPMENT_ID, "picker_name": VALID_PROXY,
            "scanned": {"B": 1},
        })
        assert b_attempt is None and "B" in b_msg and "授权范围" in b_msg

        # 已撤回第三人尝试扫码 B，同样被拦
        third_attempt, third_msg = svc.handover({
            "shipment_id": SHIPMENT_ID, "picker_name": INVALID_THIRD,
            "scanned": {"A": 1},
        })
        assert third_attempt is None and "收回" in third_msg

        # 库存核对：A 实扣 10（12->2），B 一箱未动（仍为 8）
        stock = store.find("warehouse_honey", WAREHOUSE_ID)["仓储库存"]
        assert stock == {"A": 2, "B": 8}

        # 发运单剩余量：A 剩 0；B 不属于本单，不在剩余可交中
        view = svc.shipment_view(SHIPMENT_ID)
        assert view["剩余可交"] == {"A": 0}
        assert view["已交接明细"] == {"A": 10}
        assert view["已交接箱数"] == 10
        assert view["交接状态"] == "已交接"
        # 现场库存里 B 仍保留
        assert view["仓储现场库存"]["B"] == 8

        # 实际能领货的只有原车司机；交接记录仅一条
        handovers = store.rows(HANDOVER_TABLE)
        assert len(handovers) == 1
        assert handovers[0]["提货人"] == ORIGINAL_DRIVER

        # 原号重扫：取回同一回执，不重复扣库
        rescan, rescan_msg = svc.handover({
            "shipment_id": SHIPMENT_ID, "picker_name": ORIGINAL_DRIVER,
            "scanned": {"A": 10},
        })
        assert rescan is not None
        assert rescan["交接回执"] == receipt_no
        assert "幂等" in rescan_msg
        assert store.find("warehouse_honey", WAREHOUSE_ID)["仓储库存"] == {"A": 2, "B": 8}
        assert len(store.rows(HANDOVER_TABLE)) == 1

    def test_valid_proxy_can_handover_when_original_has_not(self, svc):
        """代提车先就位也能交接：未被撤回的有效代提独立可办同一张单。"""
        _register_three(svc)
        record, msg = svc.handover({
            "shipment_id": SHIPMENT_ID, "picker_name": VALID_PROXY,
            "scanned": {"A": 6},
        })
        assert record is not None, msg
        assert record["身份"] == "代提人" and record["资格编号"]
        first_receipt = record["交接回执"]

        # 资格一次性消费：同一代提重扫取回同一回执，不重复扣库
        again, again_msg = svc.handover({
            "shipment_id": SHIPMENT_ID, "picker_name": VALID_PROXY,
            "scanned": {"A": 1},
        })
        assert again is not None and again["交接回执"] == first_receipt
        assert "幂等" in again_msg
        # 仓储只扣了第一次的 6 箱
        assert store.find("warehouse_honey", WAREHOUSE_ID)["仓储库存"]["A"] == 6

        # 原车司机仍可把剩余 A:4 交掉（同单累计不超过 10）
        rest, rest_msg = svc.handover({
            "shipment_id": SHIPMENT_ID, "picker_name": ORIGINAL_DRIVER,
            "scanned": {"A": 4},
        })
        assert rest is not None, rest_msg
        view = svc.shipment_view(SHIPMENT_ID)
        assert view["已交接明细"] == {"A": 10} and view["剩余可交"] == {"A": 0}
        # 仓储 A：12 - 6 - 4 = 2
        assert view["仓储现场库存"]["A"] == 2

    def test_partial_handover_then_rescan_same_grant_returns_same_receipt(self, svc):
        """同一份资格重复扫码始终取回同一结果。"""
        _register_three(svc)
        first, _ = svc.handover({
            "shipment_id": SHIPMENT_ID, "picker_name": VALID_PROXY,
            "scanned": {"A": 3},
        })
        second, msg = svc.handover({
            "shipment_id": SHIPMENT_ID, "picker_name": VALID_PROXY,
            "scanned": {"A": 3},
        })
        assert second["id"] == first["id"]
        assert second["交接回执"] == first["交接回执"]
        assert "幂等" in msg
        # 只扣一次 3 箱
        assert store.find("warehouse_honey", WAREHOUSE_ID)["仓储库存"]["A"] == 9


class TestSeparationAndConcurrency:
    """更换记录与扣库记录分离；并发交接只允许一次成功。"""

    def test_records_kept_in_separate_tables(self, svc):
        ids = _register_three(svc)
        svc.revoke({"grant_id": ids[INVALID_THIRD]})
        svc.handover({
            "shipment_id": SHIPMENT_ID, "picker_name": ORIGINAL_DRIVER,
            "scanned": {"A": 10},
        })
        # 撤回（未完成的更换）与交接（库存扣减）分表
        assert len(store.rows(REVOKE_TABLE)) == 1
        assert len(store.rows(HANDOVER_TABLE)) == 1
        assert store.rows(REVOKE_TABLE)[0]["资格编号"] != \
            store.rows(HANDOVER_TABLE)[0]["交接回执"]

    def test_concurrent_handover_only_one_succeeds(self, svc):
        _register_three(svc)

        def attempt(name: str):
            return svc.handover({
                "shipment_id": SHIPMENT_ID, "picker_name": name,
                "scanned": {"A": 10},
            })

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(attempt, [ORIGINAL_DRIVER, VALID_PROXY]))

        successes = [r for r in results if r[0] is not None]
        failures = [r for r in results if r[0] is None]
        assert len(successes) == 1
        assert len(failures) == 1
        # 只扣一次库存：A 12 -> 2
        assert store.find("warehouse_honey", WAREHOUSE_ID)["仓储库存"]["A"] == 2
        assert len(store.rows(HANDOVER_TABLE)) == 1

    def test_generic_create_entry_is_blocked(self, svc):
        entry, missing = svc.create_entry({"代提人": "绕过校验"})
        assert entry is None
        assert "专用接口" in missing[0]
