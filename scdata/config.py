from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    cache_dir: Path = Path("data/cache")
    alias_file: Path = Path("data/aliases.yaml")
    # NPC 舰船（孟加拉、剜度主力舰等玩家买不到的船）
    npc_ship_file: Path = Path("data/npc_ships.yaml")
    # 本地游戏数据库（全部飞船、物品），每天重建
    database_path: Path = Path("data/game.db")
    uex_token: str | None = None
    http_proxy: str | None = None
    show_links: bool = True
    # 卡片主题："shore" 为黑海岸 · 守岸人主题，"plain" 为原来的样式
    card_theme: str = "shore"
    user_agent: str = "SCFleetBot/0.1 (Star Citizen fleet QQ bot)"
    # 本地化文件、舰船列表、商品列表这类变化很慢的数据
    static_ttl: timedelta = timedelta(hours=24)
    # Wiki 上的舰船、物品详情这类数据
    price_ttl: timedelta = timedelta(minutes=10)
    status_ttl: timedelta = timedelta(minutes=1)
    profile_ttl: timedelta = timedelta(minutes=10)
