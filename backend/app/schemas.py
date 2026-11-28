"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    action: str
    remark: str | None = None


class GrantPayload(BaseModel):
    """代提核准：一次性出库资格登记。"""
    shipment_id: int
    proxy_name: str
    scope: dict[str, int]
    valid_from: str
    valid_to: str
    registrar: str | None = None


class RevokePayload(BaseModel):
    """主管更正收回代提资格。"""
    grant_id: int | None = None
    grant_no: str | None = None
    reason: str | None = None
    supervisor: str | None = None


class VerifyPayload(BaseModel):
    """交接窗口本人核验。"""
    shipment_id: int
    picker_name: str


class HandoverPayload(BaseModel):
    """成品仓储扫码交接。"""
    shipment_id: int
    picker_name: str
    scanned: dict[str, int]
