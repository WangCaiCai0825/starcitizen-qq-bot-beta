"""星际公民数据层：数据源客户端、中英名称对照、搜索与回复格式化。不依赖 NoneBot，可以单独测试。"""

from .config import Settings
from .errors import DataSourceError
from .service import AnyRef, CommodityRef, ItemRef, SCService, VehicleRef

_service: SCService | None = None


def init_service(settings: Settings) -> SCService:
    global _service
    _service = SCService(settings)
    return _service


def get_service() -> SCService:
    if _service is None:
        raise RuntimeError("SCService 尚未初始化，请确认 sc_core 插件已加载")
    return _service


__all__ = [
    "AnyRef",
    "CommodityRef",
    "DataSourceError",
    "ItemRef",
    "SCService",
    "Settings",
    "VehicleRef",
    "get_service",
    "init_service",
]
