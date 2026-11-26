from pydantic import BaseModel


class Config(BaseModel):
    # 机器人主人的 QQ 号：私聊机器人「/B站推送 UID」可以改要盯的 UP 主；0 = 关闭
    sc_companion_owner: int = 0
    # 要盯的 B 站 UID，0 = 不推送；推到哪些群（真实群号，需要 NapCat 小号才发得出去）
    sc_bili_push_uid: int = 0
    sc_bili_push_groups: list[int] = []
    sc_bili_push_minutes: int = 5
