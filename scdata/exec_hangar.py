"""行政机库（PYAM Executive Hangar）开关时间：按固定周期从某次开放时间往后推算。不依赖 NoneBot。

周期和灯的规律参考 exec.xyxyll.com（MIT 许可）：开放 65 分钟，开始时 5 盏灯全绿、每 12 分钟灭一盏，
最后 5 分钟全灭；关闭 120 分钟，开始时 5 盏全红、每 24 分钟有一盏变绿，第 5 盏变绿时重新开放。
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import yaml

HANGAR_FILE = Path("data/sc_exec_hangar.yaml")
DEFAULTS = {"anchor": "2026-10-29T18:01:09.073-04:00", "online_minutes": 65, "offline_minutes": 120, "drift_ms": 350}


def load_hangar(path: Path = HANGAR_FILE) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        data = {}
    return {**DEFAULTS, **data}


def save_anchor(when: datetime, path: Path = HANGAR_FILE) -> None:
    """改校准时间，只替换 anchor 那一行，保留文件里的注释。"""
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    line = f'anchor: "{when.isoformat(timespec="milliseconds")}"   # 某一次开放开始的时间'
    lines = [line if raw.startswith("anchor:") else raw for raw in text.splitlines()]
    if line not in lines:
        lines.append(line)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


@dataclass(frozen=True)
class HangarState:
    online: bool
    next_change: datetime
    lights: tuple[str, ...]  # 每盏灯：green / red / off
    cycle_start: datetime  # 这一轮开放开始的时间

    def windows(self, count: int, cycle: timedelta, open_len: timedelta) -> list[tuple[datetime, datetime]]:
        """接下来几次开放的时间段（正在开放的话包括这一次）。"""
        start = self.cycle_start if self.online else self.cycle_start + cycle
        return [(start + cycle * i, start + cycle * i + open_len) for i in range(count)]


def durations(cfg: dict[str, Any]) -> tuple[timedelta, timedelta, timedelta]:
    """(整个周期, 开放时长, 关闭时长)；漂移按设计时长的比例分给开放和关闭。"""
    online, offline = float(cfg["online_minutes"]), float(cfg["offline_minutes"])
    cycle_ms = (online + offline) * 60_000 + float(cfg.get("drift_ms") or 0)
    open_ms = round(cycle_ms * online / (online + offline))
    return timedelta(milliseconds=cycle_ms), timedelta(milliseconds=open_ms), timedelta(milliseconds=cycle_ms - open_ms)


def state_at(now: datetime, cfg: dict[str, Any]) -> HangarState:
    anchor = datetime.fromisoformat(str(cfg["anchor"]))
    cycle, open_len, close_len = durations(cfg)
    elapsed = (now - anchor) % cycle
    cycle_start = now - elapsed
    if elapsed < open_len:
        # 开放：前 60/65 的时间里每 12/65 灭一盏（从第 5 盏开始灭），最后一段全灭
        step = int(elapsed / open_len * 65 // 12)
        lit = max(0, 5 - step)
        lights = tuple("green" if i < lit else "off" for i in range(5))
        return HangarState(True, cycle_start + open_len, lights, cycle_start)
    into_close = elapsed - open_len
    greens = min(4, int(into_close / close_len * 5))
    lights = tuple("green" if i < greens else "red" for i in range(5))
    return HangarState(False, cycle_start + cycle, lights, cycle_start)
