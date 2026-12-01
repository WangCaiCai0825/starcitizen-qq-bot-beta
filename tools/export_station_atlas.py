"""从开发副本导出全部空间站地点卡及可离线浏览的图鉴。"""

import asyncio
import hashlib
import os
import re
import runpy
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import datetime
from html import escape
from pathlib import Path
from urllib.parse import quote


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "预览" / "空间站图鉴"
SYSTEMS = {"Stanton": "斯坦顿", "Pyro": "派罗", "Nyx": "尼克斯"}
FACILITIES = ("货运中心", "货运电梯", "商品交易", "矿石精炼")


def file_stem(name):
    clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")[:90].rstrip(" .")
    if not clean or clean.partition(".")[0].upper() in {"CON", "PRN", "AUX", "NUL",
            *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}:
        clean = "_" + clean
    return clean


def verdict(value):
    if value.startswith("有"):
        return "有（来源有分歧）" if "标为无" in value else "有"
    if value.startswith("待核实"):
        return "待核实"
    return value


def html_index(groups, versions):
    total = sum(map(len, groups.values()))
    section_links, sections = [], []
    for system, rows in groups.items():
        name = SYSTEMS.get(system, system)
        section_links.append(f'<a href="#{escape(system)}">{escape(name)} · {len(rows)}</a>')
        body = []
        for hit, details, status, image, duplicate, _ in rows:
            title = escape(hit.title)
            if duplicate:
                title += f" · {escape(hit.key)}"
            link = escape(quote(image.as_posix(), safe="/"))
            caption = "" if hit.title == hit.name else f"<small lang='en'>{escape(hit.name)}</small>"
            first = f'<th scope="row"><a data-card href="{link}">{title}</a>{caption}</th>'
            cells = []
            for key in FACILITIES:
                result = details.services.get(key, "资料未注明")
                cells.append(f'<td title="{escape(result)}">{escape(verdict(result))}</td>')
            refs = " · ".join(f'<a href="{escape(url)}">{escape(label)}</a>' for label, url in details.sources if url)
            terms = " ".join([name, system, hit.title, hit.name, hit.key, status, *sorted(hit.station_codes)])
            body.append(f'<tr data-search="{escape(terms)}">{first}<td>{escape(status)}</td>'
                        f"{''.join(cells)}<td>{refs}</td></tr>")
        headers = "".join(f'<th scope="col">{item}</th>' for item in ("空间站", "状态", *FACILITIES, "资料来源"))
        sections.append(f'<section id="{escape(system)}"><h2>{escape(name)} <small>{len(rows)} 份档案</small></h2>'
                        f'<div class="scroll"><table><thead><tr>{headers}</tr></thead>'
                        f'<tbody>{"".join(body)}</tbody></table></div></section>')
    version = escape("、".join(sorted(versions)) or "版本未注明")
    date = datetime.now().astimezone().strftime("%Y-%m-%d")
    return fr"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>星际公民空间站图鉴</title><style>
*{{box-sizing:border-box}}html{{color-scheme:dark}}body{{margin:auto;max-width:1460px;padding:clamp(14px,4vw,60px);
background:#0a1020;color:#e8edf8;font:16px/1.55 system-ui,"Microsoft YaHei",sans-serif}}h1,h2{{line-height:1.25}}
a{{color:#8dddfd;text-underline-offset:3px}}small,p{{color:#b6c5da}}th small{{display:block;font-size:.82rem}}
nav{{display:flex;gap:12px;flex-wrap:wrap}}nav a{{padding:6px 12px;border:1px solid #47617e;border-radius:6px}}
section{{margin-top:2.5rem}}.scroll{{overflow-x:auto}}table{{width:100%;border-collapse:collapse;min-width:780px}}
th,td{{padding:.65rem .75rem;border-bottom:1px solid #334058;text-align:left;vertical-align:top}}thead th{{background:#172238}}
tbody tr:nth-child(even){{background:#0e172a}}td:last-child{{max-width:220px;font-size:.85rem}}h2 small{{font-weight:400;font-size:.9rem}}
[hidden]{{display:none!important}}label{{display:block;margin:1rem 0}}input{{max-width:100%;padding:.55rem;margin:0 .5em;border:1px solid #47617e;border-radius:4px}}
</style></head><body><main><h1>星际公民空间站图鉴</h1>
<p>共 {total} 份空间站档案 · {version} · 制作于 {date}</p>
<p>点击站名查看地点介绍、设施明细和核实依据。资料来源链接需联网打开。</p>
<nav aria-label="星系">{"".join(section_links)}</nav>
<label hidden id="filter">筛选空间站 <input type="search" id="query" size="30" placeholder="站名、简称、星系或地点编号">
<output id="count" aria-live="polite"></output></label>{"".join(sections)}</main>
<script>
const filter = document.querySelector('#filter'), query = document.querySelector('#query');
filter.hidden = false;
const normal = s => s.normalize('NFKC').toLowerCase().replace(/[\s-]/g,'');
const rows = Array.from(document.querySelectorAll('tr[data-search]'), row => [row, normal(row.dataset.search)]);
query.addEventListener('input', () => {{
  const terms = query.value.trim().split(/\s+/).map(normal);
  let matches = 0;
  for (const [row, names] of rows) {{
    row.hidden = !terms.every(t => names.includes(t));
    if (!row.hidden) matches++;
  }}
  for (const group of document.querySelectorAll('section')) group.hidden = !group.querySelector('tbody tr:not([hidden])');
  document.querySelector('#count').textContent = query.value.trim() ? '匹配 ' + matches + ' 份' : '';
}});
</script></body></html>"""


async def verify_index(path, expected):
    from playwright.async_api import async_playwright

    async with async_playwright() as driver:
        browser = await driver.chromium.launch()
        try:
            page = await browser.new_page()
            await page.goto(path.resolve().as_uri())
            search = page.get_by_role("searchbox")
            await search.fill("0f3ab不存在的空间站")
            if await page.locator("tbody tr:visible").count():
                raise ValueError("离线筛选器未正确隐藏无关记录。")
            await search.fill("")
            if await page.locator("tbody tr:visible").count() != expected:
                raise ValueError("离线筛选器未恢复完整目录。")
            sizes = await page.locator("a[data-card]").evaluate_all("""async links => {
                const sizes = [];
                for (const link of links) {
                    const image = new Image();
                    image.src = link.href;
                    await image.decode();
                    sizes.push([image.naturalWidth, image.naturalHeight]);
                }
                return sizes;
            }""")
            if len(sizes) != expected or any(w < 720 or h < 400 for w, h in sizes):
                raise ValueError("离线图鉴包含未能完整打开的卡片。")
            print(f"已验证 {len(sizes)} 张卡片，宽 {min(w for w, _ in sizes)}–{max(w for w, _ in sizes)}，"
                  f"高 {min(h for _, h in sizes)}–{max(h for _, h in sizes)}", flush=True)
        finally:
            await browser.close()


async def export():
    from scdata import Settings, init_service
    from scdata.place_lookup import _index, describe_place
    from scdata.renderer import close_renderer
    from scdata.space_stations import STATION_STATUS_ZH, station_catalog, station_status, station_system
    from src.plugins.sc_core import config
    from src.plugins.sc_query.place_lookup import render_place_card

    svc = init_service(Settings(cache_dir=config.sc_cache_dir, alias_file=config.sc_alias_file,
                                uex_token=config.sc_uex_token or None, http_proxy=config.sc_http_proxy or None,
                                show_links=config.sc_show_links))
    try:
        index = await _index(svc)
        if index.partial:
            raise RuntimeError("地点数据不完整，暂时无法重新导出全部空间站。")
        hits = station_catalog(index)
        if not set(SYSTEMS).issubset({station_system(h) for h in hits}):
            raise RuntimeError("空间站名录缺少已开放星系。")
        OUTPUT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".station-atlas-", dir=OUTPUT) as temp:
            stage = Path(temp)
            versions = set()
            groups = defaultdict(list)
            counts = Counter((station_system(h), file_stem(h.title).casefold()) for h in hits)
            used = set()
            for hit in sorted(hits, key=lambda h: (h.title.casefold(), h.name.casefold(), h.key)):
                system = station_system(hit)
                folder = file_stem(SYSTEMS.get(system, system))
                stem = file_stem(hit.title)
                duplicate = counts[system, stem.casefold()] > 1
                if duplicate:
                    stem += "-" + hashlib.sha256(hit.key.encode()).hexdigest()[:12]
                details = await describe_place(svc, hit)
                raw = await render_place_card(hit, details)
                if raw.startswith(b"\xff\xd8") and raw.endswith(b"\xff\xd9"):
                    suffix = ".jpg"
                elif raw.startswith(b"\x89PNG\r\n\x1a\n"):
                    suffix = ".png"
                else:
                    raise ValueError(f"无法辨识卡片格式：{hit.name}")
                path = Path(folder, stem + suffix)
                if path in used:
                    raise RuntimeError(f"卡片重名：{path}")
                used.add(path)
                (stage / folder).mkdir(exist_ok=True)
                (stage / path).write_bytes(raw)
                if hit.wiki and hit.wiki.get("version"):
                    versions.add(hit.wiki["version"])
                access = station_status(hit)
                status = STATION_STATUS_ZH.get(access, "待核实")
                priority = {"open": 0, "restricted": 1, "closed": 2}.get(access, 3)
                groups[system].append((hit, details, status, path, duplicate, priority))
                if len(used) % 50 == 0:
                    print(f"已生成 {len(used)}/{len(hits)} 张", flush=True)
            ordered = {system: sorted(groups[system], key=lambda row: row[-1])
                       for system in dict.fromkeys((*SYSTEMS, *sorted(groups)))}
            (stage / "index.html").write_text(html_index(ordered, versions), encoding="utf-8")
            await verify_index(stage / "index.html", len(used))
            for path in sorted(used):
                (OUTPUT / path.parent).mkdir(exist_ok=True)
                (stage / path).replace(OUTPUT / path)
            (stage / "index.html").replace(OUTPUT / "index.html")
            print({sysname: len(group) for sysname, group in ordered.items()}, flush=True)
            print(OUTPUT / "index.html", flush=True)
    finally:
        await close_renderer()
        await svc.close()


if __name__ == "__main__":
    runtime = ROOT.parent / "SC-Environment"
    if (runtime / "tmp").is_dir():
        os.environ["TEMP"] = os.environ["TMP"] = str(runtime / "tmp")
    entry = runtime / "official.py"
    sys.argv = [str(entry), "--development", "--check"]
    runpy.run_path(str(entry), run_name="__station_export__")
    asyncio.run(export())
