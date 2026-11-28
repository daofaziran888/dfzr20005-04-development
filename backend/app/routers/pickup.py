"""代提核准专用接口。

成品仓储与调度在这里完成一次性出库资格的签发、收回、本人核验和扫码交接。
路径固定在 /api/pickup 下，先于通用资源路由注册，避免被 /api/{module} 抢占。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.schemas import (
    ActionResult,
    GrantPayload,
    HandoverPayload,
    RevokePayload,
    VerifyPayload,
)
from app.services.pickup_proxy import HANDOVER_TABLE, REVOKE_TABLE, PickupProxyService
from app.store import store

router = APIRouter(prefix="/api/pickup", tags=["代提核准"])

service = PickupProxyService()


def _result(entry: dict[str, Any] | None, message: str) -> ActionResult:
    if entry is None:
        raise HTTPException(status_code=400, detail=message)
    return ActionResult(ok=True, message=message, entry=entry)


@router.post("/grants", response_model=ActionResult)
def create_grant(payload: GrantPayload) -> ActionResult:
    """调度员登记一次性出库资格。"""
    entry, message = service.grant(payload.model_dump())
    return _result(entry, message)


@router.post("/revocations", response_model=ActionResult)
def revoke_grant(payload: RevokePayload) -> ActionResult:
    """主管更正收回无效的第三人授权。"""
    entry, message = service.revoke(payload.model_dump(exclude_none=True))
    return _result(entry, message)


@router.post("/verify")
def verify_picker(payload: VerifyPayload) -> dict[str, Any]:
    """交接窗口本人核验，返回可提范围与资格编号。"""
    return service.verify_picker(payload.shipment_id, payload.picker_name)


@router.post("/handovers", response_model=ActionResult)
def handover(payload: HandoverPayload) -> ActionResult:
    """成品仓储扫码交接：消费一次性资格、扣库存、回写发运单。"""
    entry, message = service.handover(payload.model_dump())
    return _result(entry, message)


@router.get("/shipments/{shipment_id}")
def shipment_view(shipment_id: int) -> dict[str, Any]:
    """发运单的授权清单、交接记录与剩余可交量。"""
    view = service.shipment_view(shipment_id)
    if view is None:
        raise HTTPException(status_code=404, detail=f"发运单 {shipment_id} 不存在")
    return view


@router.get("/grants")
def list_grants(shipment_id: int | None = None) -> dict[str, Any]:
    """出库资格台账，可按发运单过滤。"""
    rows = store.rows("pickup_grant")
    if shipment_id is not None:
        rows = [row for row in rows if int(row.get("发运单", 0)) == shipment_id]
    return {"items": rows, "total": len(rows)}


@router.get("/revocations")
def list_revocations() -> dict[str, Any]:
    """更正收回台账（未完成的更换单独记录）。"""
    rows = store.rows(REVOKE_TABLE)
    return {"items": rows, "total": len(rows)}


@router.get("/handovers")
def list_handovers(shipment_id: int | None = None) -> dict[str, Any]:
    """交接扣库台账（已交接的库存扣减单独记录）。"""
    rows = store.rows(HANDOVER_TABLE)
    if shipment_id is not None:
        rows = [row for row in rows if int(row.get("发运单", 0)) == shipment_id]
    return {"items": rows, "total": len(rows)}
