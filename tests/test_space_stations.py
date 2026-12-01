from dataclasses import replace

import pytest

from scdata.space_stations import (
    station_catalog, station_family_note, station_kind, station_record_count, station_status,
    station_system, station_wiki_names,
)
from test_place_lookup_data import index, uex, wiki


def test_gateway_matches_same_direction_in_two_systems():
    stations = [uex(n, f"Stanton Gateway ({system})", system=system) for n, system in [(1, "Nyx"), (2, "Pyro")]]
    rows = [wiki(n, "Stanton Gateway", system=system) for n, system in [(3, "Nyx"), (4, "Pyro")]]
    hits = station_catalog(index(rows, stations))
    assert len(hits) == 2
    for hit in hits:
        assert hit.uex.path[0] == station_system(hit) == hit.wiki["system"].removesuffix(" System")
        assert station_kind(hit) == "星门中转站"
    assert not station_wiki_names(replace(stations[0], name="Stanton Gateway (Pyro)"))


def test_retired_stations_terminals_and_placeholders_do_not_enter_directory():
    retired = replace(uex(10, "Port Olisar"), decommissioned=True, live=False)
    shop = uex(11, "Repair - Port Olisar", resource="terminals")
    rows = [wiki(12, "WIP Refinery 001"), wiki(13, "R R P6 L1", system="Pyro"),
            wiki(14, "QV Breaker Station", kind="Asteroid_ValidQT", system="Nyx")]
    assert station_catalog(index(rows, [retired, shop])) == []


def test_grim_hex_uex_full_name_and_jericho_l1_parent_are_matched():
    grim = uex(20, "Green Imperial Housing Exchange", nickname="Grim HEX")
    jericho = uex(21, "INS Jericho", parents=("microTech", "microTech Lagrange Point 1"))
    game = [wiki(22, "Grim HEX", kind="Manmade"), wiki(23, "INS Jericho", kind="Manmade", parent="MIC L1"),
            wiki(24, "INS Jericho", kind="Anomaly", parent="Pyro Gateway")]
    hits = station_catalog(index(game, [grim, jericho]))
    assert {(h.name, station_status(h)) for h in hits} == {("Grim HEX", "open"), ("INS Jericho", "restricted")}
    assert all(h.uex and h.wiki for h in hits)


@pytest.mark.parametrize("name,kind,desc", [
    ("PYAM-SUPVISR-3-4", "Asteroid_ValidQT", "ATTENTION: This Pyrotechnic Amalgamated Supervisor Control station is no longer in service."),
    ("PYAM-FARSTAT-2-0", "Manmade", "ATTENTION: This station is no longer in service."),
    ("RAB-ALPHA", "Asteroid_ValidQT", "This remote asteroid base is no longer in active operation."),
    ("RMB-GALT", "Asteroid", "This remote mining base is no longer in active operation."),
])
def test_official_closure_precedes_potential_amenities(name, kind, desc):
    row = dict(wiki(30, name, kind=kind, system="Pyro", amenities=("Refinery",)), description=desc)
    u = [uex(31, name, system="Pyro", facilities={"has_refinery": True})] if name.startswith("PYAM-") else []
    [hit] = station_catalog(index([row], u))
    assert station_status(hit) == "closed"
    assert hit.wiki and (hit.uex is not None) == bool(u)


def test_orbital_platform_is_separate_from_ground_alignment_post():
    orbital = dict(wiki(40, "Lamina OLP", kind="Outpost"), description="DECOMISSIONED - This Orbital Laser Platform is owned by Hathor.")
    ground = dict(wiki(41, "Lamina PAF-I", kind="Outpost"), description="DECOMISSIONED - a platform alignment facility.")
    [hit] = station_catalog(index([ground, orbital]))
    assert hit.name == "Lamina OLP" and station_status(hit) == "closed"


def test_qv_shared_name_records_are_grouped_by_star_system_and_number():
    g = dict(wiki(50, "QV Logistics Station", kind="Outpost", system="Nyx"), description="[ CLOSED ] Logistics.")
    nav = dict(g, id="second", type="Asteroid_ValidQT")
    extraction = wiki(51, "QV Extraction Station", kind="Asteroid", system="Nyx")
    breaker = dict(wiki(52, "QV Breaker Station BRK-204", kind="Manmade", system="Nyx"),
                   description="This shuttered breaker station processed asteroids.")
    hidden = dict(breaker, id="hidden", hide_in_world=True, hide_in_starmap=True)
    idx = index([g, nav, extraction, breaker, hidden])
    catalog = {h.name: h for h in station_catalog(idx)}
    assert len(catalog) == 3
    assert station_record_count(idx, catalog[g["name"]]) == 2
    assert station_record_count(idx, catalog[breaker["name"]]) == 2
    assert catalog[breaker["name"]].wiki["id"] == breaker["id"]
    assert not station_family_note(catalog[breaker["name"]])
    for name in (g["name"], extraction["name"]):
        assert station_family_note(catalog[name])
        assert station_status(catalog[name]) == "restricted"
