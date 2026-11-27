import json
from pathlib import Path

import pytest
from bs4 import BeautifulSoup

from scdata.troubleshooting import load_catalog


def entry(code, entry_id, *, terms=(), group="游戏登录与连接"):
    return {
        "id": entry_id, "codes": [code], "search_terms": list(terms),
        "context": "服务器连接" if group == "游戏登录与连接" else group,
        "group": group,
    }


@pytest.fixture
def library(tmp_path: Path):
    document = {
        "checked_at": "2026-11-27",
        "entries": [
            entry("30000", "SC-002", terms=["30k"]),
            entry("30000", "SC-100", group="客户端提示文本"),
            entry("30005", "SC-097", group="反作弊组件"),
            entry("30005", "SC-105", group="客户端提示文本"),
            entry("3005", "SC-027", group="启动器"),
            entry("HTTP 500", "SC-096", terms=["500"]),
            entry("Code 0", "SC-081", terms=["Error 0", "0"]),
            entry("3221225477", "SC-073", terms=["0xC0000005", "EXCEPTION_ACCESS_VIOLATION"]),
            entry("Session Expired", "SC-067"),
            entry("5001", "SC-030", terms=["50xx"]),
            entry("5031", "SC-040", terms=["50xx"]),
        ],
        "family_titles": {"30000": "网络错误", "50000": "数据持久化错误", "0": "组队错误"},
        "unverified_community_mentions": {"50000": "https://example.com"},
    }
    path = tmp_path / "sample.json"
    path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
    return load_catalog(path)


@pytest.mark.parametrize(("term", "expected"), [
    ("错误码：３００００", "SC-002"), ("30K", "SC-002"),
    ("30K 2", "SC-100"), ("SC-100", "SC-100"),
    ("http 500", "SC-096"), ("ｅｒｒｏｒ　ｃｏｄｅ ３００５", "SC-027"),
    ("code 0", "SC-081"), ("0", "SC-081"),
    ("0XC0000005", "SC-073"), ("exception_access_violation", "SC-073"),
    ("session   Expired", "SC-067"), ("30005 2", "SC-105"),
    ("FAMILY-50000", "FAMILY-50000"), ("pending-50000", "PENDING-50000"),
])
def test_resolves_exact_alias_and_explicit_choice(library, term, expected):
    assert library.resolve(term).entry["id"] == expected


def test_different_contexts_require_selection(library):
    reply = library.resolve("30005")
    assert reply.entry is None
    assert "反作弊组件" in reply.text and "客户端提示文本" in reply.text
    assert "/排障 30005 1" in reply.text
    assert "序号范围" in library.resolve("30005 100000000000000000").text
    assert "序号范围" in library.resolve("30005 0").text
    assert "序号范围" in library.resolve("30005 3").text


def test_primary_with_other_entries(library):
    assert library.resolve("30000").entry["id"] == "SC-002"
    assert "客户端提示文本" in library.resolve("30000").text
    assert library.resolve("30000 3").entry["id"] == "FAMILY-30000"
    assert library.resolve("50000").entry is None
    assert {library.resolve(f"50000 {n}").entry["id"] for n in (1, 2)} == {"FAMILY-50000", "PENDING-50000"}


def test_exact_numeric_bounds_and_help(library):
    assert "用法" in library.resolve("").text
    assert "暂未收录" in library.resolve("300").text
    assert "暂未收录" in library.resolve("../../SC-002").text
    assert "暂未收录" in library.resolve("999999").text
    assert "5001、5031" in library.resolve("50XX").text


def test_every_record_id_opens_its_own_card(library):
    for record in library.entries:
        assert library.resolve(record["id"]).entry is record


def test_bundled_catalog_matches_shipped_cards(tmp_path, monkeypatch):
    from scdata.troubleshooting_cards import CARD_DIR

    monkeypatch.chdir(tmp_path)
    catalog = load_catalog()
    assert catalog.resolve("30000").entry["id"] == "SC-002"
    assert {entry["id"] for entry in catalog.entries} == {path.stem for path in CARD_DIR.glob("*.jpg")}


def test_public_card_embeds_only_its_source_qr():
    from scdata.troubleshooting_cards import card_html

    catalog = load_catalog()
    doc = BeautifulSoup(card_html(catalog.resolve("30000").entry, catalog.checked_at), "html.parser")
    images = doc.select("img")
    assert len(images) == 1
    assert images[0].get("class") == ["qr"]
    assert images[0]["src"].startswith("data:image/png;base64,")
