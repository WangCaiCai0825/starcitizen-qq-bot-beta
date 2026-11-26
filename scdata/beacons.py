"""舰队集结 / 求援派单：解析指令参数，并用 SQLite 保存集结和报名记录。不依赖 NoneBot。

集结不会自动过期，只有发起人或群管理 /结束 才结束。可以约开始时间（到点前 10 分钟 @ 大家）；
设了人数时，满员后再报名的人进候补，有人退出就按报名顺序转正。
"""

import re
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

# 类型 → 别名。第一个参数命中别名时归到对应类型；不认识的词后面跟着人数时当作自定义类型，否则整段都算说明、类型记为「其他」
KINDS: dict[str, tuple[str, ...]] = {
    "采矿": ("挖矿", "矿", "mining"),
    "打捞": ("拆船", "salvage"),
    "运货": ("跑商", "货运", "运输", "cargo"),
    "护航": ("保镖", "escort"),
    "战斗": ("pvp", "pve", "打架", "开战", "空战", "地面战", "fps"),
    "赏金": ("赏金任务", "bounty"),
    "医疗": ("救援", "医疗兵", "复活", "medic"),
    "探索": ("勘探", "explore"),
    "其他": (),
}
_KIND_LOOKUP = {alias.casefold(): kind for kind, aliases in KINDS.items() for alias in (kind, *aliases)}
_SIZE_RE = re.compile(r"^(\d{1,2})人?$")
MAX_SIZE = 50
# 开始前多少秒提醒；机器人那会儿没开、错过太久的提醒就不补发了
REMIND_BEFORE = 600
REMIND_LATE_LIMIT = 1800

OPEN, FULL, CLOSED, EXPIRED = "open", "full", "closed", "expired"

# ---------- 开始时间 ----------

# 群友都在国内：集结时间一律按北京时间理解和显示（机器人所在的电脑可能在别的时区）
TZ = ZoneInfo("Asia/Shanghai")
_DAY_WORDS = {"今天": 0, "今日": 0, "今晚": 0, "明天": 1, "明日": 1, "明晚": 1, "后天": 2}
_PM_WORDS = ("今晚", "明晚", "晚上", "下午", "傍晚")
_WEEKDAYS = "一二三四五六日"
_WHEN_RE = re.compile(
    # 日期（可选）：10月31日、10.31、10-31、31号、周六、下周六
    r"(?:(?P<mon>\d{1,2})\s*(?:月|[./-])\s*(?P<mday>\d{1,2})\s*[日号]?|(?P<dayonly>\d{1,2})\s*[日号]"
    r"|(?P<nextweek>下)?(?:周|星期|礼拜)(?P<wd>[一二三四五六日天]))?\s*"
    r"(?P<day>今天|今日|今晚|明天|明日|明晚|后天)?\s*(?P<part>凌晨|早上|上午|中午|下午|傍晚|晚上)?\s*"
    # 钟点：21:00、9:30分、9点、9点半、9点15
    r"(?P<hour>\d{1,2})(?:[:：](?P<min>\d{2})分?|点(?:(?P<half>半)|(?P<min2>\d{1,2})分?)?)"
)
_LATER_RE = re.compile(r"(?P<n>\d{1,3}|半)\s*(?P<unit>分钟|小时|个小时)后")


def _beijing(now: datetime | None) -> datetime:
    """现在的北京时间；传进来没带时区的时间当作北京时间。"""
    if now is None:
        return datetime.now(TZ)
    return now.astimezone(TZ) if now.tzinfo else now.replace(tzinfo=TZ)


def _date_of(m: re.Match[str], now: datetime) -> date | None:
    """日期部分落在哪一天；没写日期返回 None。已经过去的日期算下一个月 / 明年。"""
    today = now.date()
    if m.group("mon"):
        mon, mday = int(m.group("mon")), int(m.group("mday"))
        if not (1 <= mon <= 12 and 1 <= mday <= 31):
            return None
        for year in (today.year, today.year + 1):
            try:
                d = date(year, mon, mday)
            except ValueError:
                return None
            if d >= today:
                return d
    if m.group("dayonly"):
        mday = int(m.group("dayonly"))
        for months in range(3):
            y, mo = divmod(today.month - 1 + months, 12)
            try:
                d = date(today.year + y, mo + 1, mday)
            except ValueError:
                continue
            if d >= today:
                return d
        return None
    if m.group("wd"):
        target = _WEEKDAYS.index(m.group("wd").replace("天", "日"))
        ahead = (target - today.weekday()) % 7 + (7 if m.group("nextweek") else 0)
        return today + timedelta(days=ahead)
    return None


def parse_start(text: str, now: datetime | None = None) -> tuple[float | None, str]:
    """从说明里找开始时间：「10月31日晚上9:30」「周六晚上8点」「今晚21:00」「明天晚上8点半」「9点」「30分钟后」。
    一律按北京时间。返回 (开始时间戳, 去掉时间后的文字)；没写时间返回 (None, 原文)。
    只写钟点、而且今天这个点已经过了，就算明天。"""
    now = _beijing(now)
    text = re.sub(r"(北京|中国)时间", " ", text)
    if m := _LATER_RE.search(text):
        n = 0.5 if m.group("n") == "半" else int(m.group("n"))
        delta = timedelta(minutes=n) if m.group("unit") == "分钟" else timedelta(hours=n)
        return (now + delta).timestamp(), _cut(text, m)
    m = _WHEN_RE.search(text)
    if not m:
        return None, " ".join(text.split())
    hour = int(m.group("hour"))
    minute = 30 if m.group("half") else int(m.group("min") or m.group("min2") or 0)
    day, part = m.group("day") or "", m.group("part") or ""
    if hour < 12 and (day in _PM_WORDS or part in _PM_WORDS or (part == "中午" and hour < 3)):
        hour += 12
    if hour > 23 or minute > 59:
        return None, " ".join(text.split())
    on = _date_of(m, now)
    if on is None:
        on = now.date() + timedelta(days=_DAY_WORDS.get(day, 0))
    start = datetime(on.year, on.month, on.day, hour, minute, tzinfo=TZ)
    if not day and _date_of(m, now) is None and start <= now:
        start += timedelta(days=1)
    return start.timestamp(), _cut(text, m)


def _cut(text: str, m: re.Match[str]) -> str:
    return " ".join((text[: m.start()] + " " + text[m.end():]).split())


def when_text(ts: float, now: datetime | None = None) -> str:
    """北京时间的「今天 21:00」「明天 08:30」「10-31 21:30」。"""
    now = _beijing(now)
    at = datetime.fromtimestamp(ts, TZ)
    days = (at.date() - now.date()).days
    label = {0: "今天", 1: "明天", 2: "后天"}.get(days, f"{at:%m-%d}（周{_WEEKDAYS[at.weekday()]}）")
    return f"{label} {at:%H:%M}"


@dataclass(frozen=True)
class BeaconRequest:
    kind: str
    size: int | None
    note: str
    start_at: float | None = None


def parse_request(text: str, now: datetime | None = None) -> BeaconRequest:
    """「采矿 3 今晚21:00 Daymar 缺打手」→ 类型=采矿、招募 3 人、今晚 21:00 开始、说明=Daymar 缺打手。"""
    tokens = text.split()
    kind = "其他"
    if tokens and tokens[0].casefold() in _KIND_LOOKUP:
        kind = _KIND_LOOKUP[tokens.pop(0).casefold()]
    elif len(tokens) > 1 and len(tokens[0]) <= 10 and _SIZE_RE.match(tokens[1]):
        # 不在常用类型里、但后面跟着人数的（「战术打击群 15」），就把它当作自定义类型
        kind = tokens.pop(0)
    size = None
    if tokens and (m := _SIZE_RE.match(tokens[0])):
        size = max(1, min(int(m.group(1)), MAX_SIZE))
        tokens.pop(0)
    start_at, note = parse_start(" ".join(tokens), now)
    # 时间写在人数前面时（「采矿 今晚9点 3」），人数这时才露出来
    rest = note.split()
    if size is None and rest and (m := _SIZE_RE.match(rest[0])) and start_at is not None:
        size = max(1, min(int(m.group(1)), MAX_SIZE))
        note = " ".join(rest[1:])
    return BeaconRequest(kind=kind, size=size, note=note[:200], start_at=start_at)


@dataclass(frozen=True)
class Member:
    user_id: str
    name: str


@dataclass
class Beacon:
    id: int
    group_id: str
    kind: str
    size: int | None
    note: str
    creator: Member
    created_at: float
    status: str
    start_at: float | None = None
    reminded: bool = False
    members: list[Member] = field(default_factory=list)
    waitlist: list[Member] = field(default_factory=list)

    @property
    def is_active(self) -> bool:
        return self.status in (OPEN, FULL)

    def has_member(self, user_id: str) -> bool:
        return any(m.user_id == user_id for m in self.members)

    def waiting_position(self, user_id: str) -> int | None:
        """在候补里排第几（从 1 开始）；不在候补里返回 None。"""
        return next((i for i, m in enumerate(self.waitlist, 1) if m.user_id == user_id), None)

    @property
    def everyone(self) -> list[Member]:
        """发起人加正式队员（不含候补），满员和开始提醒时 @ 这些人。"""
        return [self.creator, *self.members]


@dataclass
class JoinResult:
    beacon: Beacon
    waitlisted: bool = False
    just_filled: bool = False


@dataclass
class LeaveResult:
    beacon: Beacon
    promoted: Member | None = None


class BeaconError(Exception):
    """可以直接回复给群友的业务错误。"""


class BeaconStore:
    def __init__(self, path: Path | str):
        if isinstance(path, Path):
            path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(
            """
            CREATE TABLE IF NOT EXISTS beacons (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                group_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                size INTEGER,
                note TEXT NOT NULL,
                creator_id TEXT NOT NULL,
                creator_name TEXT NOT NULL,
                created_at REAL NOT NULL,
                expires_at REAL NOT NULL DEFAULT 0,
                status TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS beacon_members (
                beacon_id INTEGER NOT NULL REFERENCES beacons(id),
                user_id TEXT NOT NULL,
                name TEXT NOT NULL,
                joined_at REAL NOT NULL,
                PRIMARY KEY (beacon_id, user_id)
            );
            CREATE INDEX IF NOT EXISTS idx_beacons_group_status ON beacons(group_id, status);
            """
        )
        # 老数据库补上新加的列（开始时间、是否已提醒、候补标记）；expires_at 是以前自动过期用的，已经不用了
        self._add_column("beacons", "start_at", "REAL")
        self._add_column("beacons", "reminded", "INTEGER NOT NULL DEFAULT 0")
        self._add_column("beacon_members", "waitlist", "INTEGER NOT NULL DEFAULT 0")

    def _add_column(self, table: str, column: str, spec: str) -> None:
        columns = {r["name"] for r in self._db.execute(f"PRAGMA table_info({table})")}
        if column not in columns:
            with self._db:
                self._db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {spec}")

    def close(self) -> None:
        self._db.close()

    def create(self, group_id: str, creator: Member, request: BeaconRequest, now: float | None = None) -> Beacon:
        now = time.time() if now is None else now
        # 离开始不到 10 分钟才发起的，就不用再提醒一次了
        reminded = request.start_at is not None and request.start_at - now <= REMIND_BEFORE
        with self._db:
            cur = self._db.execute(
                "INSERT INTO beacons (group_id, kind, size, note, creator_id, creator_name, created_at, expires_at,"
                " status, start_at, reminded) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)",
                (group_id, request.kind, request.size, request.note, creator.user_id, creator.name, now, OPEN,
                 request.start_at, int(reminded)),
            )
        return self.get(cur.lastrowid)  # type: ignore[arg-type,return-value]

    def get(self, beacon_id: int) -> Beacon | None:
        row = self._db.execute("SELECT * FROM beacons WHERE id = ?", (beacon_id,)).fetchone()
        return self._load(row) if row else None

    def active_in_group(self, group_id: str) -> list[Beacon]:
        rows = self._db.execute(
            "SELECT * FROM beacons WHERE group_id = ? AND status IN (?, ?) ORDER BY id", (group_id, OPEN, FULL)
        ).fetchall()
        return [self._load(r) for r in rows]

    def resolve(self, group_id: str, beacon_id: int | None) -> Beacon:
        """按编号找本群进行中的集结；不给编号时，本群只有一个进行中的集结就用它。"""
        if beacon_id is None:
            active = self.active_in_group(group_id)
            if not active:
                raise BeaconError("本群现在没有进行中的集结")
            if len(active) > 1:
                ids = "、".join(f"#{b.id}" for b in active)
                raise BeaconError(f"本群有多个集结（{ids}），请带上编号，例如 /加入 {active[0].id}")
            return active[0]
        beacon = self.get(beacon_id)
        if beacon is None or beacon.group_id != group_id:
            raise BeaconError(f"本群没有编号为 #{beacon_id} 的集结")
        if not beacon.is_active:
            raise BeaconError(f"集结 #{beacon_id} 已经结束了")
        return beacon

    def join(self, beacon: Beacon, member: Member, now: float | None = None) -> JoinResult:
        """报名；满员了就进候补。"""
        if member.user_id == beacon.creator.user_id:
            raise BeaconError("你是发起人，不用报名")
        if beacon.has_member(member.user_id):
            raise BeaconError(f"你已经在集结 #{beacon.id} 里了")
        if (pos := beacon.waiting_position(member.user_id)) is not None:
            raise BeaconError(f"你已经在集结 #{beacon.id} 的候补里了（第 {pos} 位）")
        now = time.time() if now is None else now
        full = beacon.size is not None and len(beacon.members) >= beacon.size
        with self._db:
            self._db.execute(
                "INSERT INTO beacon_members (beacon_id, user_id, name, joined_at, waitlist) VALUES (?, ?, ?, ?, ?)",
                (beacon.id, member.user_id, member.name, now, int(full)),
            )
            just_filled = not full and beacon.size is not None and len(beacon.members) + 1 >= beacon.size
            if just_filled:
                self._set_status(beacon.id, FULL)
        return JoinResult(self.get(beacon.id), waitlisted=full, just_filled=just_filled)  # type: ignore[arg-type]

    def leave(self, beacon: Beacon, user_id: str) -> LeaveResult:
        """退出；正式队员退出时，候补第一位自动转正。"""
        if beacon.waiting_position(user_id) is not None:
            with self._db:
                self._db.execute("DELETE FROM beacon_members WHERE beacon_id = ? AND user_id = ?", (beacon.id, user_id))
            return LeaveResult(self.get(beacon.id))  # type: ignore[arg-type]
        if not beacon.has_member(user_id):
            raise BeaconError(f"你不在集结 #{beacon.id} 里")
        promoted = beacon.waitlist[0] if beacon.waitlist else None
        with self._db:
            self._db.execute("DELETE FROM beacon_members WHERE beacon_id = ? AND user_id = ?", (beacon.id, user_id))
            if promoted is not None:
                self._db.execute("UPDATE beacon_members SET waitlist = 0 WHERE beacon_id = ? AND user_id = ?",
                                 (beacon.id, promoted.user_id))
            elif beacon.status == FULL:
                self._set_status(beacon.id, OPEN)
        return LeaveResult(self.get(beacon.id), promoted)  # type: ignore[arg-type]

    def all_active(self) -> list[Beacon]:
        """所有群里进行中的集结（私聊管理用）。"""
        rows = self._db.execute("SELECT * FROM beacons WHERE status IN (?, ?) ORDER BY id", (OPEN, FULL)).fetchall()
        return [self._load(r) for r in rows]

    def active(self, beacon_id: int) -> Beacon:
        """按编号找进行中的集结，不限群。"""
        beacon = self.get(beacon_id)
        if beacon is None:
            raise BeaconError(f"没有编号为 #{beacon_id} 的集结")
        if not beacon.is_active:
            raise BeaconError(f"集结 #{beacon_id} 已经结束了")
        return beacon

    def set_start(self, beacon: Beacon, start_at: float | None, now: float | None = None) -> Beacon:
        """改开始时间（None = 取消时间）；改了之后重新提醒。"""
        now = time.time() if now is None else now
        reminded = start_at is None or start_at - now <= REMIND_BEFORE
        with self._db:
            self._db.execute("UPDATE beacons SET start_at = ?, reminded = ? WHERE id = ?", (start_at, int(reminded), beacon.id))
        return self.get(beacon.id)  # type: ignore[return-value]

    def find_person(self, beacon: Beacon, who: str) -> Member:
        """按 QQ 号或名字找队员 / 候补（名字可以只写一部分，但不能对上好几个人）。"""
        people = beacon.members + beacon.waitlist
        who = who.strip().lstrip("@")
        exact = [m for m in people if who in (m.user_id, m.name)]
        found = exact or [m for m in people if who and who in m.name]
        if not found:
            raise BeaconError(f"集结 #{beacon.id} 里没有「{who}」")
        if len(found) > 1:
            raise BeaconError(f"「{who}」对上了好几个人：{'、'.join(m.name for m in found)}，写全名或 QQ 号")
        return found[0]

    def delete_all(self) -> int:
        """删掉全部集结记录（包括已结束的）；返回删了几个。"""
        count = self._db.execute("SELECT COUNT(*) FROM beacons").fetchone()[0]
        with self._db:
            self._db.execute("DELETE FROM beacon_members")
            self._db.execute("DELETE FROM beacons")
        return count

    def close_beacon(self, beacon: Beacon) -> Beacon:
        with self._db:
            self._set_status(beacon.id, CLOSED)
        return self.get(beacon.id)  # type: ignore[return-value]

    def due_reminders(self, now: float | None = None) -> list[Beacon]:
        """快开始（10 分钟内）还没提醒过的集结：标记为已提醒并返回。错过太久的只标记、不返回。"""
        now = time.time() if now is None else now
        rows = self._db.execute(
            "SELECT * FROM beacons WHERE status IN (?, ?) AND reminded = 0 AND start_at IS NOT NULL AND start_at - ? <= ?",
            (OPEN, FULL, now, REMIND_BEFORE),
        ).fetchall()
        due = [self._load(r) for r in rows]
        with self._db:
            for b in due:
                self._db.execute("UPDATE beacons SET reminded = 1 WHERE id = ?", (b.id,))
        return [b for b in due if now - (b.start_at or 0) <= REMIND_LATE_LIMIT]

    def _set_status(self, beacon_id: int, status: str) -> None:
        self._db.execute("UPDATE beacons SET status = ? WHERE id = ?", (status, beacon_id))

    def _load(self, row: sqlite3.Row) -> Beacon:
        rows = self._db.execute(
            "SELECT user_id, name, waitlist FROM beacon_members WHERE beacon_id = ? ORDER BY joined_at", (row["id"],)
        ).fetchall()
        return Beacon(
            id=row["id"],
            group_id=row["group_id"],
            kind=row["kind"],
            size=row["size"],
            note=row["note"],
            creator=Member(row["creator_id"], row["creator_name"]),
            created_at=row["created_at"],
            status=row["status"],
            start_at=row["start_at"],
            reminded=bool(row["reminded"]),
            members=[Member(r["user_id"], r["name"]) for r in rows if not r["waitlist"]],
            waitlist=[Member(r["user_id"], r["name"]) for r in rows if r["waitlist"]],
        )
