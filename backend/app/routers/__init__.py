"""业务路由汇总：代提专用接口先注册，通用资源路由兜底按模块分派。"""
from __future__ import annotations

from app.routers import pickup, resource

# pickup 含固定路径 /api/pickup/*，必须放在通配 /api/{module} 之前
ROUTERS = [pickup, resource]
