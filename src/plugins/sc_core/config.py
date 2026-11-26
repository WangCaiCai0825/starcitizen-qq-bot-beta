from pathlib import Path

from pydantic import BaseModel


class Config(BaseModel):
    sc_uex_token: str | None = None
    sc_show_links: bool = True
    sc_http_proxy: str | None = None
    sc_cache_dir: Path = Path("data/cache")
    sc_alias_file: Path = Path("data/aliases.yaml")
    # 官方机器人为主：群里的功能都由官方机器人回复，NapCat 小号只做官方机器人在平台上做不到的
    # （主动推送、进退群欢迎兜底）、舰团长私聊管理，以及 DeepSeek 相关功能（官方机器人不接 DeepSeek）
    sc_official_primary: bool = True
