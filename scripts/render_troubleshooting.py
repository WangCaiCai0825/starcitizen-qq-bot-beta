"""从经核对的资料生成 /排障 命令使用的本地图片。"""

import argparse
import asyncio
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))

from scdata.renderer import close_renderer, get_renderer
from scdata.troubleshooting import DEFAULT_CATALOG
from scdata.troubleshooting_cards import CARD_DIR, card_html
from scdata.troubleshooting_supplements import supplemental_entries


async def render_all(catalog, directory):
    entries = [*catalog["entries"], *supplemental_entries(catalog)]
    ids = [entry["id"] for entry in entries]
    if not entries or len(ids) != len(set(ids)) or any(not re.fullmatch(r"(?:SC|FAMILY|PENDING)-\d+", item) for item in ids):
        raise ValueError("资料缺少有效的唯一条目标识")
    directory.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone(timedelta(hours=8))).strftime("%m-%d %H:%M")
    checked_at = catalog["checked_at"]
    limit = asyncio.Semaphore(4)

    async def render(entry):
        output = directory / (entry["id"] + ".jpg")
        async with limit:
            html = card_html(entry, checked_at, now)
            image = await get_renderer().screenshot(html)
            if not image.startswith(b"\xff\xd8") or not image.endswith(b"\xff\xd9"):
                raise ValueError(f"{entry['id']} 生成了无效图片")
            with NamedTemporaryFile(dir=directory, prefix=output.stem+"-", suffix=".tmp", delete=False) as tmp:
                stage = Path(tmp.name)
            try:
                stage.write_bytes(image)
                stage.replace(output)
            finally:
                stage.unlink(missing_ok=True)

    try:
        await asyncio.gather(*(render(entry) for entry in entries))
    finally:
        await close_renderer()
    return len(entries)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG)
    parser.add_argument("--output", type=Path, default=CARD_DIR)
    args = parser.parse_args()
    data = json.loads(args.catalog.read_text(encoding="utf-8-sig"))
    print(f"{asyncio.run(render_all(data, args.output))} images")
