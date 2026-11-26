from pathlib import Path

from pydantic import BaseModel


class Config(BaseModel):
    # 集结不会自动过期，只有发起人或群管理 /结束 才结束
    sc_beacon_db: Path = Path("data/fleet.db")
    # 可以私聊管理所有集结的人（和私聊陪伴共用 .env.dev 里的 SC_COMPANION_OWNER）
    sc_companion_owner: int = 0
