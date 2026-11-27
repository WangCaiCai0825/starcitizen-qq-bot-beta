from pathlib import Path

from pydantic import BaseModel


class Config(BaseModel):
    sc_beacon_db: Path = Path("data/fleet.db")
    # 可以私聊管理所有集结的人（和私聊陪伴共用 .env.dev 里的 SC_COMPANION_OWNER）
    sc_companion_owner: int = 0
