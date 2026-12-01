"""卡片使用本地黑海岸美术资产。群归属仅供权限、业务逻辑及缓存分区使用。"""

import base64
from collections.abc import Callable
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

ASSETS = Path(__file__).parent / "assets"
FLEET_NAME = "黑海岸驻斯坦顿分部"
AI_NAME = "守岸人号舰载AI"


def social_config_path(directory: Path = Path("data")) -> Path:
    override = directory / "social.local.yaml"
    return override if override.is_file() else directory / "social.yaml"


SOCIAL_FILE = social_config_path()

# 当前这条消息来自哪个群：机器人插件启动时装上读取当前事件群号的函数（scdata 不依赖 NoneBot）
group_resolver: Callable[[], int | None] | None = None
# 定时任务这类没有事件的场合可以直接指定（True 舰队群 / False 其他群）
fleet_context: ContextVar[bool | None] = ContextVar("fleet_context", default=None)


@lru_cache(maxsize=None)
def asset_uri(name: str, directory: Path = ASSETS) -> str | None:
    path = directory / name
    if not path.exists():
        return None
    mime = "image/png" if path.suffix == ".png" else "image/jpeg"
    return f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode()}"


@lru_cache(maxsize=None)
def fleet_groups(path: Path = SOCIAL_FILE) -> frozenset[int]:
    if not path.exists():
        return frozenset()
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError:
        return frozenset()
    return frozenset(int(g) for g in data.get("fleet_groups") or [])


@lru_cache(maxsize=None)
def official_groups(path: Path = SOCIAL_FILE) -> dict[str, int]:
    """QQ 官方机器人那边的群 ID（加密过的 group_openid）→ 真实群号（社交配置的 official_groups）。"""
    if not path.exists():
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError:
        return {}
    return {str(k).upper(): int(v) for k, v in (data.get("official_groups") or {}).items()}


@lru_cache(maxsize=None)
def official_users(path: Path = SOCIAL_FILE) -> dict[str, int]:
    """QQ 官方机器人那边的用户 ID（加密过的 openid）→ 真实 QQ 号（社交配置的 official_users）。"""
    if not path.exists():
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError:
        return {}
    return {str(k).upper(): int(v) for k, v in (data.get("official_users") or {}).items()}


def real_user_id(user_id: int | str | None) -> int | None:
    """真实 QQ 号：NapCat 给的就是 QQ 号；官方机器人给的 openid 按对照表换算，对不上返回 None。"""
    if user_id is None:
        return None
    text = str(user_id)
    if text.isdigit():
        return int(text)
    return official_users().get(text.upper())


def official_group_openid(group_id: int) -> str | None:
    """真实群号 → 官方机器人那边的群 ID（主动给这个群发消息时要用）。"""
    return next((k for k, v in official_groups().items() if v == int(group_id)), None)


def real_group_id(group_id: int | str | None) -> int | None:
    """真实群号：NapCat 给的本来就是群号；官方机器人给的 group_openid 按对照表换算，对不上返回 None。"""
    if group_id is None:
        return None
    text = str(group_id)
    if text.isdigit():
        return int(text)
    return official_groups().get(text.upper())


def is_fleet_group(group_id: int | str | None) -> bool:
    """群号是否是舰队群；没有群号（私聊）算舰队；官方机器人里对照表没登记的群按普通群处理。"""
    if group_id is None:
        return True
    real = real_group_id(group_id)
    return real is not None and real in fleet_groups()


def in_fleet() -> bool:
    """当前要画的卡片是不是给舰队群的（私聊、预生成按舰队处理）。"""
    forced = fleet_context.get()
    if forced is not None:
        return forced
    return is_fleet_group(group_resolver() if group_resolver else None)


def variant() -> str:
    """沿用现有图片缓存分区：舰队群是空字符串，其他群是「_group」。"""
    return "" if in_fleet() else "_group"


def card_brand() -> dict[str, Any]:
    """所有投放场景使用同一出品署名和本地图片。"""
    header = asset_uri("butterfly-header.png")
    footer = asset_uri("butterfly-signature.png")
    return {
        "fleet": FLEET_NAME,
        "ai": AI_NAME,
        "logo": asset_uri("fleet-logo.png"),
        "avatar": asset_uri("persona-avatar.png"),
        "persona": asset_uri("persona.jpg"),
        "butterflies": [header, footer, header] if header and footer else [],
    }


async def brand_context(svc: Any = None) -> dict[str, Any]:
    """沿用异步卡片入口，生成品牌栏无需访问外部服务。"""
    return card_brand()
