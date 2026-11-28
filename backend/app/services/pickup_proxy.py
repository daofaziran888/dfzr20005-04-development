"""代提核准领域服务。

发运单临时换司机时，调度员在这里为当次发运登记一次性出库资格（代提授权），
成品仓储凭资格办理出库交接。核心规则：

1. 资格按「当次发运 + 代提人 + 提货范围 + 有效时段」签发，只覆盖发运单已列明的
   仓位和箱数，超出范围的登记和扫码都要拦住。
2. 原车司机凭发运单本身始终具备本人核验资格；代提人必须持有有效资格。
3. 主管的「更正收回」只让授权本身失效：未发生交接时不扣库存；已交接的库存不回滚，
   也不会再次扣库存。
4. 同一份资格只能完成一次交接，重复扫码返回同一份回执（幂等），不重复扣库。
5. 成功交接的件数回写给发运单，并按仓位实扣成品仓储现场库存；未完成的更换
   （授权登记/撤回）与已交接的库存扣减分表记录。
"""
from __future__ import annotations

import threading
from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.store import store

# 内存仓库里本模块使用的三张表
GRANT_TABLE = "pickup_grant"      # 出库资格（授权）登记
REVOKE_TABLE = "pickup_revoke"    # 主管更正收回记录
HANDOVER_TABLE = "pickup_handover"  # 成品仓储实际交接（库存扣减）记录

GRANT_STATUSES = ["有效", "已撤回", "已交接"]
TIME_FMT = "%Y-%m-%d %H:%M"


def _now_text() -> str:
    return datetime.now().strftime(TIME_FMT)


def _parse_time(value: str) -> datetime | None:
    for fmt in (TIME_FMT, "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(value).strip(), fmt)
        except (ValueError, TypeError):
            continue
    return None


class PickupProxyService(BaseModuleService):
    """代提核准：一次性出库资格的签发、撤回与交接消费。"""

    MODULE = "pickup_grant"
    ENTITY = "出库资格"
    LIST_FIELDS = [
        "资格编号", "发运单", "代提人", "角色", "提货范围", "有效开始", "有效结束",
        "登记人", "登记时间", "撤回时间", "交接回执",
    ]
    REQUIRED_FIELDS: list[str] = []
    STATUS_ORDER = GRANT_STATUSES
    ACTION_RULES: dict[str, str] = {}

    _lock = threading.RLock()

    def __init__(self) -> None:
        # 与通用资源路由兼容：保证三张表在内存仓库中存在
        for table in (GRANT_TABLE, REVOKE_TABLE, HANDOVER_TABLE):
            store.rows(table)

    # ------------------------------------------------------------------ 工具方法

    def _table(self, name: str) -> list[dict[str, Any]]:
        return store.rows(name)

    def _find_grant(self, grant_id: int) -> dict[str, Any] | None:
        return store.find(GRANT_TABLE, grant_id)

    def _find_revoke(self, revoke_id: int) -> dict[str, Any] | None:
        return store.find(REVOKE_TABLE, revoke_id)

    def _find_handover(self, handover_id: int) -> dict[str, Any] | None:
        return store.find(HANDOVER_TABLE, handover_id)

    def _next_id(self, table: str) -> int:
        return max((int(row.get("id", 0)) for row in self._table(table)), default=0) + 1

    def _find_by_no(self, table: str, field: str, value: str) -> dict[str, Any] | None:
        for row in self._table(table):
            if str(row.get(field, "")) == str(value):
                return row
        return None

    def _active_grants_for_shipment(self, shipment_id: int) -> list[dict[str, Any]]:
        return [
            row for row in self._table(GRANT_TABLE)
            if int(row.get("发运单", 0)) == shipment_id and row.get("status") == "有效"
        ]

    # ------------------------------------------------------------------ 通用资源路由兼容

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        # 通用登记入口不允许直接写入授权，避免绕过范围/时段校验
        return None, ["代提核准请使用专用接口 /api/pickup/grants 登记一次性出库资格"]

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        return None, "代提核准的撤回与交接请使用 /api/pickup 专用接口"

    # ------------------------------------------------------------------ 资格签发

    def grant(self, payload: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        """登记一次性出库资格。

        payload: shipment_id、proxy_name、scope（{仓位: 箱数}）、
        valid_from、valid_to、registrar。
        """
        with self._lock:
            try:
                shipment_id = int(payload.get("shipment_id"))
            except (TypeError, ValueError):
                return None, "发运单 ID 无效"

            shipment = store.find("shipment_honey", shipment_id)
            if shipment is None or shipment.get("status") == "已撤回":
                return None, f"发运单 {shipment_id} 不存在或已撤回，无法登记代提资格"

            proxy_name = str(payload.get("proxy_name") or "").strip()
            if not proxy_name:
                return None, "代提人不能为空"

            raw_scope = payload.get("scope")
            scope = self._normalize_scope(raw_scope)
            if scope is None:
                return None, "提货范围格式无效，应为 {仓位: 箱数} 且箱数为正整数"
            if not scope:
                return None, "提货范围不能为空"

            valid_from = _parse_time(str(payload.get("valid_from") or ""))
            valid_to = _parse_time(str(payload.get("valid_to") or ""))
            if valid_from is None or valid_to is None:
                return None, "有效时段格式无效，应为 YYYY-MM-DD HH:MM"
            if valid_to <= valid_from:
                return None, "有效结束时间必须晚于开始时间"

            # 授权只能覆盖发运单已列明的仓位和箱数
            shipment_scope = self._normalize_scope(shipment.get("发运仓位")) or {}
            if not shipment_scope:
                return None, f"发运单 {shipment_id} 未列明提货仓位，不能登记代提资格"
            for position, qty in scope.items():
                if position not in shipment_scope:
                    return None, f"仓位 {position} 不在发运单 {shipment_id} 的提货范围内，授权被拦截"
                if qty > shipment_scope[position]:
                    return None, (
                        f"仓位 {position} 申请 {qty} 箱，超出发运单授权 "
                        f"{shipment_scope[position]} 箱，授权被拦截"
                    )

            # 同一发运单的同一代提人，存在未失效资格时不重复签发
            for row in self._table(GRANT_TABLE):
                if (
                    int(row.get("发运单", 0)) == shipment_id
                    and str(row.get("代提人", "")) == proxy_name
                    and row.get("status") == "有效"
                ):
                    return None, f"代提人 {proxy_name} 在发运单 {shipment_id} 上已持有有效出库资格"

            grant_id = self._next_id(GRANT_TABLE)
            grant_no = f"PG-{shipment_id}-{grant_id:03d}"
            entry = {
                "id": grant_id,
                "status": "有效",
                "pending": True,
                "abnormal": False,
                "资格编号": grant_no,
                "发运单": shipment_id,
                "代提人": proxy_name,
                "角色": "代提人",
                "提货范围": dict(scope),
                "有效开始": valid_from.strftime(TIME_FMT),
                "有效结束": valid_to.strftime(TIME_FMT),
                "登记人": str(payload.get("registrar") or "调度员").strip(),
                "登记时间": _now_text(),
                "撤回时间": None,
                "撤回原因": None,
                "交接回执": None,
            }
            self._table(GRANT_TABLE).append(entry)
            return dict(entry), f"一次性出库资格 {grant_no} 已签发"

    # ------------------------------------------------------------------ 更正收回

    def revoke(self, payload: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        """主管更正收回：让资格失效。已交接的资格不能撤回、库存不回滚。"""
        with self._lock:
            grant_id = payload.get("grant_id")
            grant_no = payload.get("grant_no")
            grant: dict[str, Any] | None = None
            if grant_id not in (None, ""):
                try:
                    grant = self._find_grant(int(grant_id))
                except (TypeError, ValueError):
                    grant = None
            elif grant_no:
                grant = self._find_by_no(GRANT_TABLE, "资格编号", str(grant_no))
            if grant is None:
                return None, "待撤回的出库资格不存在"

            if grant.get("status") == "已交接":
                return None, (
                    f"资格 {grant['资格编号']} 已完成交接并扣减库存，"
                    "撤回不能恢复已交接的货"
                )
            if grant.get("status") == "已撤回":
                # 重复撤回保持幂等：返回既有记录，不重复登记、不影响库存
                return dict(grant), f"资格 {grant['资格编号']} 已处于已撤回状态"

            revoke_id = self._next_id(REVOKE_TABLE)
            reason = str(payload.get("reason") or "主管更正收回无效授权").strip()
            record = {
                "id": revoke_id,
                "status": "已撤回",
                "pending": False,
                "abnormal": True,
                "收回编号": f"PR-{revoke_id:03d}",
                "资格编号": grant["资格编号"],
                "发运单": grant["发运单"],
                "代提人": grant["代提人"],
                "收回时间": _now_text(),
                "操作人": str(payload.get("supervisor") or "仓储主管").strip(),
                "收回原因": reason,
            }
            self._table(REVOKE_TABLE).append(record)

            grant["status"] = "已撤回"
            grant["pending"] = False
            grant["abnormal"] = True
            grant["撤回时间"] = record["收回时间"]
            grant["撤回原因"] = reason
            return dict(grant), f"资格 {grant['资格编号']} 已由主管更正收回，未发生库存扣减"

    # ------------------------------------------------------------------ 本人核验

    def verify_picker(self, shipment_id: int, picker_name: str) -> dict[str, Any]:
        """交接窗口本人核验：原车司机始终可核验；代提人须持有效且在时段内的资格。"""
        shipment = store.find("shipment_honey", shipment_id)
        if shipment is None or shipment.get("status") == "已撤回":
            return {"ok": False, "reason": "发运单不存在或已撤回"}

        if str(shipment.get("原车司机") or "") == str(picker_name).strip():
            return {
                "ok": True,
                "身份": "原车司机",
                "资格编号": None,
                "可提范围": self._normalize_scope(shipment.get("发运仓位")) or {},
            }

        matched = [
            row for row in self._table(GRANT_TABLE)
            if int(row.get("发运单", 0)) == shipment_id
            and str(row.get("代提人", "")) == str(picker_name).strip()
        ]
        if not matched:
            return {"ok": False, "reason": f"{picker_name} 未登记任何代提资格，不能出库"}

        grant = matched[-1]
        if grant.get("status") == "已撤回":
            return {"ok": False, "reason": f"代提资格 {grant['资格编号']} 已被主管收回，不能出库",
                    "资格编号": grant["资格编号"]}
        if grant.get("status") == "已交接":
            return {"ok": False, "reason": f"代提资格 {grant['资格编号']} 已使用完毕（一次性）",
                    "资格编号": grant["资格编号"]}

        now = datetime.now()
        start = _parse_time(grant["有效开始"])
        end = _parse_time(grant["有效结束"])
        if start is not None and now < start:
            return {"ok": False, "reason": "未到资格有效开始时间", "资格编号": grant["资格编号"]}
        if end is not None and now > end:
            return {"ok": False, "reason": "资格有效时段已过", "资格编号": grant["资格编号"]}

        return {
            "ok": True,
            "身份": "代提人",
            "资格编号": grant["资格编号"],
            "可提范围": dict(grant["提货范围"]),
        }

    # ------------------------------------------------------------------ 交接消费

    def handover(self, payload: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        """成品仓储办理交接并实际消费一次性出库资格。

        payload: shipment_id、picker_name、scanned（{仓位: 箱数}）。
        成功则扣仓储库存、回写发运单；同一资格重复扫码返回同一回执。
        """
        with self._lock:
            try:
                shipment_id = int(payload.get("shipment_id"))
            except (TypeError, ValueError):
                return None, "发运单 ID 无效"
            picker_name = str(payload.get("picker_name") or "").strip()
            scanned = self._normalize_scope(payload.get("scanned"))
            if scanned is None or not scanned:
                return None, "扫码明细格式无效或为空，应为 {仓位: 箱数}"

            shipment = store.find("shipment_honey", shipment_id)
            if shipment is None or shipment.get("status") == "已撤回":
                return None, f"发运单 {shipment_id} 不存在或已撤回"

            # 1) 幂等优先：同一提货人在本单已成功交接过，重扫（即使扫的明细不同、
            #    资格已转为已交接）一律取回同一份回执，不再核验、不再扣库
            prior = next(
                (row for row in self._table(HANDOVER_TABLE)
                 if int(row.get("发运单", 0)) == shipment_id
                 and str(row.get("提货人", "")) == picker_name),
                None,
            )
            if prior is not None:
                label = f"资格 {prior['资格编号']}" if prior.get("资格编号") else "本次出库"
                return dict(prior), f"{label}已交接，返回原回执（幂等），未重复扣库"

            # 2) 本人核验：原车司机或持有效资格的代提人（已撤回/过期/已用完在此拦截）
            verify = self.verify_picker(shipment_id, picker_name)
            if not verify.get("ok"):
                return None, str(verify.get("reason") or "本人核验未通过")
            identity = verify["身份"]
            grant_no = verify.get("资格编号")
            allowed_scope = verify["可提范围"]

            # 3) 范围校验：超出授权范围的扫码（如补扫仓位 B）必须拦截
            shipment_scope = self._normalize_scope(shipment.get("发运仓位")) or {}
            for position in scanned:
                if position not in shipment_scope:
                    return None, f"仓位 {position} 超出发运单 {shipment_id} 授权范围，扫码已拦截"
                if position not in allowed_scope:
                    return None, f"仓位 {position} 不在本次提货人可提范围内，扫码已拦截"

            # 4) 发运单级别剩余量：任一仓位累计交接不得超过发运单列明箱数
            handed: dict[str, int] = {}
            for row in self._table(HANDOVER_TABLE):
                if int(row.get("发运单", 0)) != shipment_id:
                    continue
                for position, qty in (row.get("实际交接") or {}).items():
                    handed[position] = handed.get(position, 0) + int(qty)
            for position, qty in scanned.items():
                already = handed.get(position, 0)
                if already + qty > shipment_scope[position]:
                    remain = shipment_scope[position] - already
                    return None, (
                        f"仓位 {position} 本次要交 {qty} 箱，但发运单仅剩 {remain} 箱可交，"
                        "出库被拦截"
                    )

            # 5) 成品仓储现场库存校验并实扣（任何一箱不足则整单拦截，不做部分扣减）
            warehouse = store.find("warehouse_honey", int(shipment["关联仓储记录"]))
            if warehouse is None:
                return None, "关联成品仓储记录不存在，无法办理交接"
            stock = self._normalize_scope(warehouse.get("仓储库存")) or {}
            for position, qty in scanned.items():
                if stock.get(position, 0) < qty:
                    return None, (
                        f"仓位 {position} 现场库存仅 {stock.get(position, 0)} 箱，"
                        f"不足以交付 {qty} 箱，出库被拦截"
                    )
            for position, qty in scanned.items():
                stock[position] = stock[position] - qty
            warehouse["仓储库存"] = stock

            # 6) 登记交接记录（库存扣减与授权撤回分表）
            handover_id = self._next_id(HANDOVER_TABLE)
            receipt_no = f"PH-{shipment_id}-{handover_id:03d}"
            total_qty = sum(scanned.values())
            record = {
                "id": handover_id,
                "status": "已交接",
                "pending": False,
                "abnormal": False,
                "交接回执": receipt_no,
                "发运单": shipment_id,
                "提货人": picker_name,
                "身份": identity,
                "资格编号": grant_no,
                "实际交接": dict(scanned),
                "交接件数": total_qty,
                "交接时间": _now_text(),
                "关联仓储记录": warehouse["id"],
            }
            self._table(HANDOVER_TABLE).append(record)

            # 7) 资格一次性消费：代提资格直接标记；原车司机若登记过同名资格一并标记
            consumed_grant = None
            if grant_no:
                consumed_grant = self._find_by_no(GRANT_TABLE, "资格编号", grant_no)
            else:
                consumed_grant = next(
                    (row for row in self._table(GRANT_TABLE)
                     if int(row.get("发运单", 0)) == shipment_id
                     and str(row.get("代提人", "")) == picker_name
                     and row.get("status") == "有效"),
                    None,
                )
            if consumed_grant is not None:
                consumed_grant["status"] = "已交接"
                consumed_grant["pending"] = False
                consumed_grant["交接回执"] = receipt_no

            # 8) 成功交接件数回写发运单
            new_detail = dict(handed)
            for position, qty in scanned.items():
                new_detail[position] = new_detail.get(position, 0) + qty
            shipment["已交接明细"] = new_detail
            shipment["已交接箱数"] = sum(new_detail.values())
            shipment["交接状态"] = "已交接" if new_detail else shipment.get("交接状态", "未交接")

            return dict(record), f"交接成功，出库 {total_qty} 箱，回执 {receipt_no}"

    # ------------------------------------------------------------------ 发运单交接视图

    def shipment_view(self, shipment_id: int) -> dict[str, Any] | None:
        """汇总发运单的授权、交接、剩余量与仓储现场库存。"""
        shipment = store.find("shipment_honey", shipment_id)
        if shipment is None:
            return None
        shipment_scope = self._normalize_scope(shipment.get("发运仓位")) or {}
        handed = self._normalize_scope(shipment.get("已交接明细")) or {}

        remaining: dict[str, int] = {}
        for position, qty in shipment_scope.items():
            remaining[position] = qty - handed.get(position, 0)

        grants = [
            dict(row) for row in self._table(GRANT_TABLE)
            if int(row.get("发运单", 0)) == shipment_id
        ]
        handovers = [
            dict(row) for row in self._table(HANDOVER_TABLE)
            if int(row.get("发运单", 0)) == shipment_id
        ]
        warehouse = store.find("warehouse_honey", int(shipment["关联仓储记录"]))
        return {
            "发运单": shipment_id,
            "登记编号": shipment.get("登记编号"),
            "原车司机": shipment.get("原车司机"),
            "发运仓位": shipment_scope,
            "已交接明细": handed,
            "已交接箱数": shipment.get("已交接箱数", 0),
            "交接状态": shipment.get("交接状态", "未交接"),
            "剩余可交": remaining,
            "授权清单": grants,
            "交接记录": handovers,
            "仓储现场库存": self._normalize_scope(warehouse.get("仓储库存")) if warehouse else {},
        }

    @staticmethod
    def _normalize_scope(raw: Any) -> dict[str, int] | None:
        """把 {仓位: 箱数} 规整为正整数字典；非法返回 None。"""
        if not isinstance(raw, dict):
            return None
        result: dict[str, int] = {}
        for key, value in raw.items():
            try:
                qty = int(value)
            except (TypeError, ValueError):
                return None
            if qty <= 0:
                return None
            result[str(key).strip()] = qty
        return result
