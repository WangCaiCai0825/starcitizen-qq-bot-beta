"""测试共用的假数据：本地化文件、Wiki 舰船列表、UEX 商品列表，以及对应的 respx 路由。"""

import httpx
import respx

from scdata.service import EN_LABELS_URLS, ZH_INI_URLS

ZH_INI = (
    "vehicle_NameDRAK_Cutlass_Black=德雷克 黑弯刀\nitems_commodities_agricium=艾格瑞金属\n"
    "vehicle_NameDRAK_Kraken=德雷克 海妖\n"
)
EN_LABELS = {"vehicle_NameDRAK_Cutlass_Black": "Drake Cutlass Black", "vehicle_NameDRAK_Kraken": "Kraken", "items_commodities_agricium": "Agricium"}


def _vehicle(slug: str, class_name: str, name: str, game_name: str) -> dict:
    return {
        "slug": slug,
        "class_name": class_name,
        "name": name,
        "game_name": game_name,
        "shipmatrix_name": name,
        "manufacturer": {"code": "DRAK"},
    }


VEHICLES = [
    _vehicle("drak-cutlass-black", "DRAK_Cutlass_Black", "Cutlass Black", "Drake Cutlass Black"),
    _vehicle("drak-cutlass-black-bis2950", "DRAK_Cutlass_Black_BIS2950", "Cutlass Black", "Drake Cutlass Black"),
    _vehicle("drak-corsair-exec-military", "DRAK_Corsair_Exec_Military", "Corsair PYAM Exec", "Corsair PYAM Exec"),
    _vehicle("drak-corsair-exec-stealth", "DRAK_Corsair_Exec_Stealth", "Corsair PYAM Exec", "Corsair PYAM Exec"),
]

def _concept(slug: str, name: str, status: str = "in-concept") -> dict:
    return {
        "slug": slug,
        "name": name,
        "manufacturer": {"code": "DRAK", "name": "Drake Interplanetary"},
        "production_status": {"en_EN": status, "zh_CN": "概念"},
        "size": {"en_EN": "capital", "zh_CN": "capital"},
        "foci": [{"en_EN": "Light Carrier", "zh_CN": "轻型载体"}],
        "crew": {"min": 0, "max": 10},
        "cargo_capacity": 3792,
        "dimension": {"length": 270, "width": 104, "height": 64},
        "msrp": None,
        "description": {"en_EN": "The Kraken is a protector.", "zh_CN": "克拉肯是一个保护者。"},
        "loaner": [{"name": "Cutlass Black", "slug": "drak-cutlass-black"}],
    }


# 舰船矩阵里的未上线船；黑弯刀已经在游戏数据里，不应重复收录
CONCEPTS = [_concept("kraken", "Kraken"), _concept("cutlass-black", "Cutlass Black", "in-production")]

COMMODITIES = [
    {"id": 1, "name": "Agricium", "code": "AGRI", "kind": "Metal", "price_buy": 6840, "price_sell": 9489, "is_visible": 1},
    {"id": 2, "name": "Agricium (Ore)", "code": "AGRI", "kind": "Metal", "price_buy": 0, "price_sell": 3000, "is_visible": 1},
]


def mock_localization(router: respx.Router, ok: bool = True) -> None:
    for url in ZH_INI_URLS:
        router.get(url).mock(return_value=httpx.Response(200, text=ZH_INI) if ok else httpx.Response(503))
    for url in EN_LABELS_URLS:
        router.get(url).mock(return_value=httpx.Response(200, json=EN_LABELS) if ok else httpx.Response(503))


def mock_vehicles(router: respx.Router) -> None:
    router.get("https://api.star-citizen.wiki/api/v2/vehicles").mock(
        return_value=httpx.Response(200, json={"data": VEHICLES, "meta": {"last_page": 1}})
    )
    router.get("https://api.star-citizen.wiki/api/shipmatrix/vehicles").mock(
        return_value=httpx.Response(200, json={"data": CONCEPTS, "meta": {"last_page": 1}})
    )


def mock_commodities(router: respx.Router) -> None:
    router.get("https://api.uexcorp.uk/2.0/commodities").mock(
        return_value=httpx.Response(200, json={"status": "ok", "data": COMMODITIES})
    )
