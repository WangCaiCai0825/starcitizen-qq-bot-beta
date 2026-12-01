from functools import partial
from pathlib import Path

import pytest
from nonebug import NONEBOT_INIT_KWARGS, NONEBOT_START_LIFESPAN


def pytest_configure(config: pytest.Config) -> None:
    config.stash[NONEBOT_INIT_KWARGS] = {"command_start": {"/"}, "command_sep": {" "}}
    # 不跑启动钩子：sc_core 启动时会去下载真实数据，测试里用假服务代替
    config.stash[NONEBOT_START_LIFESPAN] = False


@pytest.fixture(scope="session", autouse=True)
async def after_nonebot_init(after_nonebot_init: None) -> None:
    import nonebot
    from nonebot.adapters.onebot.v11 import Adapter

    nonebot.get_driver().register_adapter(Adapter)
    nonebot.load_from_toml("pyproject.toml")


@pytest.fixture(autouse=True)
def synthetic_group_directory(monkeypatch):
    from scdata import brand
    from src.plugins import sc_social

    example = Path(__file__).parent / "fixtures" / "social.yaml"
    for func in ("fleet_groups", "official_groups", "official_users"):
        monkeypatch.setattr(brand, func, partial(getattr(brand, func), path=example))
    for key, value in sc_social.load_config(example).items():
        monkeypatch.setitem(sc_social.config, key, value)


@pytest.fixture(autouse=True)
def napcat_handles_everything(monkeypatch: pytest.MonkeyPatch):
    """插件测试大多用 NapCat 的事件：默认按「不是官方机器人为主」跑；测路由的用例自己再打开。"""
    from src.plugins import sc_core

    monkeypatch.setattr(sc_core.config, "sc_official_primary", False)


@pytest.fixture
def welcome_enabled(monkeypatch: pytest.MonkeyPatch):
    from src.plugins import sc_social

    monkeypatch.setitem(sc_social.config["welcome"], "enabled", True)


@pytest.fixture
def farewell_enabled(monkeypatch: pytest.MonkeyPatch):
    from src.plugins import sc_social

    monkeypatch.setitem(sc_social.config["farewell"], "enabled", True)
