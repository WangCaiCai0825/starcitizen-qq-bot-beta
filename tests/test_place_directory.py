import httpx
import pytest

from scdata.errors import DataSourceError
from scdata.place_directory import PLACE_SOURCES, directory_places, fetch_directory


def test_arc_l1_preserves_conflicting_elevator_evidence_and_distinct_services():
    station = dict(id=1, name="ARC-L1 Wide Forest Station", nickname="ARC-L1", id_orbit=326,
                   star_system_name="Stanton", planet_name="ArcCorp", orbit_name="ArcCorp Lagrange Point 1",
                   has_refinery=1, has_cargo_center=0, has_freight_elevator=0, is_available_live=1)
    terminals = [
        dict(id=1, name="Admin - ARC-L1", id_space_station=1, type="commodity", is_available_live=1,
             has_freight_elevator=1, code="ARCL1"),
        dict(id=246, name="Refinement Processing - ARC-L1", id_space_station=1, type="refinery", is_available_live=1),
    ]
    place, admin, refinery = directory_places({"space_stations": [station], "terminals": terminals})
    assert place.key == "space_stations:1" and admin.key == "terminals:1"
    assert place.path == ("Stanton", "ArcCorp", "ArcCorp Lagrange Point 1")
    assert place.live is True and place.decommissioned is None
    assert place.facilities["has_cargo_center"] is False
    assert place.facilities["has_refinery"] is place.facilities["has_trade_terminal"] is True
    assert place.conflicts == ("has_freight_elevator",)
    assert place.facilities["has_freight_elevator"] is None
    assert "has_freight_elevator" in place.terminal_facilities
    assert place.source_url.endswith("/space_stations?id_orbit=326")
    assert place.terminal_source_url.endswith("/terminals?id_space_station=1")
    assert admin.source_url.endswith("/terminals?code=ARCL1")
    assert refinery.facilities["has_refinery"] is True


def test_does_not_attribute_child_flags_to_other_locations_or_infer_processing_from_sales():
    data = {"cities": [dict(id=1, name="City")], "space_stations": [dict(id=1, name="Station")],
            "poi": [dict(id=1, name="Area")], "terminals": [
                dict(id=1, name="Old Cargo", id_city=1, is_available_live=0, is_cargo_center=1),
                dict(id=2, name="Private", id_city=1, is_available_live=1, is_cargo_center=1, is_player_owned=1),
                dict(id=3, name="POI Cargo", id_city=1, id_poi=1, is_available_live=1, is_cargo_center=1),
                dict(id=4, name="Ore Sales", id_space_station=1, type="commodity_raw", is_available_live=1, is_refinery=1),
                dict(id=5, name="Pharmacy", id_space_station=1, type="item", is_available_live=1, is_medical=1),
            ]}
    places = {p.key: p for p in directory_places(data)}
    assert "terminals:2" not in places
    assert places["cities:1"].facilities["has_cargo_center"] is None
    assert places["poi:1"].facilities["has_cargo_center"] is True
    assert places["space_stations:1"].facilities["has_trade_terminal"] is True
    assert places["space_stations:1"].facilities["has_clinic"] is places["space_stations:1"].facilities["has_refinery"] is None


def test_catalog_keeps_distinct_ids_non_live_places_and_directional_jump_points():
    snapshot = {
        "planets": [dict(id=4, name="ArcCorp", id_star_system=68, is_available_live=1)],
        "orbits": [dict(id=4, name="ArcCorp", id_star_system=68), dict(id=326, name="ArcCorp Lagrange Point 1")],
        "poi": [dict(id=5, name="Landing Zone", is_available_live=0, has_cargo_center=None),
                dict(id=6, name="Landing Zone", has_cargo_center="unconfirmed")],
        "jump_points": [dict(id=1, star_system_origin_name="Stanton", star_system_destination_name="Pyro", id_star_system_origin=68),
                        dict(id=2, star_system_origin_name="Pyro", star_system_destination_name="Stanton", id_star_system_origin=64)],
    }
    places = {p.key: p for p in directory_places(snapshot)}
    assert "orbits:4" not in places and "orbits:326" in places
    assert places["poi:5"].live is False and places["poi:6"].live is None
    assert places["poi:5"].facilities["has_cargo_center"] is places["poi:6"].facilities["has_cargo_center"] is None
    assert places["jump_points:1"].name == "Stanton → Pyro"
    assert places["jump_points:2"].name == "Pyro → Stanton"


@pytest.mark.parametrize("bad", [None, [], [{"id": 1, "name": {"malformed": True}}],
                                 [{"id": 1, "name": "A"}, {"id": 1, "name": "B"}]])
async def test_snapshot_is_complete_or_raises(bad):
    visited = set()
    def response(req):
        resource = req.url.path.rsplit("/", 1)[-1]
        visited.add(resource)
        record = {"name": "A", "id": 1} if resource != "jump_points" else {
            "id": 1, "star_system_origin_name": "A", "star_system_destination_name": "B"}
        return httpx.Response(200, json={"status": "ok", "data": bad if resource == "poi" and bad is not None else [record]})
    async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
        if bad is None:
            assert set(await fetch_directory(client)) == set(PLACE_SOURCES)
        else:
            with pytest.raises(DataSourceError, match="poi"):
                await fetch_directory(client)
    assert visited == set(PLACE_SOURCES)
