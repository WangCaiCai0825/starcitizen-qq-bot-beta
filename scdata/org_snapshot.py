"""保存已核对 SID 的 RSI 舰队档案，供官网暂不可用时显示。"""

import json
import logging
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from .sources.rsi_web import Organization

logger = logging.getLogger("scdata")


def read_snapshot(path: Path, sid: str) -> Organization | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        stamp = datetime.fromisoformat(data["cached_at"])
        if not isinstance(data["sid"], str) or data["sid"].upper() != sid:
            return None
        if stamp.tzinfo is None or stamp > datetime.now(timezone.utc):
            return None
        data["cached_at"] = stamp
        return Organization(**data)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError) as error:
        logger.warning("忽略无法读取的舰队缓存 %s（%s）", sid, type(error).__name__)
        return None


def update_snapshot(path: Path, org: Organization | None) -> None:
    temp: Path | None = None
    try:
        if org is None:
            path.unlink(missing_ok=True)
            return
        data = asdict(org)
        data["cached_at"] = datetime.now(timezone.utc).isoformat()
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temp = Path(stream.name)
            json.dump(data, stream, ensure_ascii=False)
        temp.replace(path)
        temp = None
    except OSError as error:
        logger.warning("无法更新舰队缓存 %s（%s）", path.name, type(error).__name__)
    finally:
        if temp is not None:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                logger.warning("临时舰队缓存未能清理：%s", temp.name)
