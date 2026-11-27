"""黑海岸 · 守岸人主题用到的素材：舰队徽标、守岸人形象、守岸人 PV 里截出的蝴蝶。

素材放在 scdata/assets/，读成 data URI 嵌进卡片（截图时不访问网络）。
舰队徽标来自 RSI 官网舰队页，通过服务的图片缓存下载。

卡片署名分两种：舰队群（data/social.yaml 的 fleet_groups）署「黑海岸驻斯坦顿分部 · 守岸人号舰载AI」，
其他群只署「守岸人号舰载AI」。当前消息来自哪个群由机器人插件装上的 group_resolver 提供。
"""

import base64
from collections.abc import Callable
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

ASSETS = Path(__file__).parent / "assets"
KOOK_ART = Path(__file__).resolve().parents[1] / "预览" / "模板素材"
FLEET_NAME = "黑海岸驻斯坦顿分部"
AI_NAME = "守岸人号舰载AI"
FLEET_LOGO_URL = "https://robertsspaceindustries.com/media/x1xc0zal85c71r/logo/125848202-Logo.png"
SOCIAL_FILE = Path("data/social.yaml")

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
    """QQ 官方机器人那边的群 ID（加密过的 group_openid）→ 真实群号（data/social.yaml 的 official_groups）。"""
    if not path.exists():
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError:
        return {}
    return {str(k).upper(): int(v) for k, v in (data.get("official_groups") or {}).items()}


@lru_cache(maxsize=None)
def official_users(path: Path = SOCIAL_FILE) -> dict[str, int]:
    """QQ 官方机器人那边的用户 ID（加密过的 openid）→ 真实 QQ 号（data/social.yaml 的 official_users）。"""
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
    """缓存图片时区分两种署名：舰队群是空字符串，其他群是「_group」。"""
    return "" if in_fleet() else "_group"


async def brand_context(svc: Any) -> dict[str, Any]:
    """模板里的 brand 变量；非舰队群没有舰队名和舰队徽标。"""
    fleet = in_fleet()
    return {
        "fleet": FLEET_NAME if fleet else None,
        "ai": AI_NAME,
        "logo": await svc.image_data_uri(FLEET_LOGO_URL) if fleet else None,
        "avatar": asset_uri("persona_avatar.jpg"),
        "persona": asset_uri("persona.jpg"),
        "butterflies": [u for u in (asset_uri(f"butterfly_{i}.png") for i in (1, 2, 3)) if u],
    }


def kook_artwork(brand: dict[str, Any]) -> dict[str, Any]:
    """KOOK 面板的页眉和署名，原图缺失时使用本机保存的参考图装饰。"""
    original_header = asset_uri("butterfly_3.png")
    original_footer = asset_uri("butterfly_2.png")
    header = original_header or asset_uri("butterfly-header.png", KOOK_ART)
    footer = original_footer or asset_uri("butterfly-signature.png", KOOK_ART)
    return {
        **brand,
        "logo": (brand["logo"] or asset_uri("fleet-logo.png", KOOK_ART)) if brand["fleet"] else None,
        "avatar": brand["avatar"] or asset_uri("persona-avatar.png", KOOK_ART),
        "butterflies": [None, footer or header, header or footer] if header or footer else [],
        "cropped_header": not original_header and bool(header),
        "cropped_footer": not original_footer and bool(footer),
    }
