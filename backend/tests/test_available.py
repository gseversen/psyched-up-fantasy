from collections.abc import Callable
from typing import Any

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.models.athlete import Athlete
from backend.db.models.meet import Meet
from backend.db.models.relay_entry import RelayEntry
from backend.db.models.user import User
from backend.tests.builders import MeetBuilder, new_meet

FLORIDA_RELAY = "Florida 200 Medley Relay"
TEXAS_RELAY = "Texas 200 Medley Relay"


@pytest_asyncio.fixture
async def users(session: AsyncSession) -> list[User]:
    created = [
        User(username=f"avail_{name}", email=f"avail_{name}@example.com", password_hash="!")
        for name in ["alice", "bob", "carol"]
    ]
    session.add_all(created)
    await session.flush()
    return created


@pytest_asyncio.fixture
async def seeded_meet(
    session: AsyncSession,
) -> tuple[Meet, dict[str, Athlete], dict[str, RelayEntry]]:
    """Projections: Florida relay 40, Mid 37, Texas relay 34, Slow 33, Fast 20."""
    builder = MeetBuilder(session, await new_meet(session, "Available Meet"))
    free = await builder.event(1, "50 Freestyle")
    fly = await builder.event(4, "100 Butterfly")
    medley = await builder.event(2, "200 Medley Relay", is_relay=True)
    athletes = {
        "Fast": await builder.athlete("Fast", "Florida"),
        "Mid": await builder.athlete("Mid", "Texas"),
        "Slow": await builder.athlete("Slow", "Texas"),
    }
    await builder.entry(free, athletes["Fast"], 1900)
    await builder.entry(free, athletes["Mid"], 1950)
    await builder.entry(free, athletes["Slow"], 2000)
    await builder.entry(fly, athletes["Mid"], 4400)
    await builder.entry(fly, athletes["Slow"], 4500)
    relays = {
        "FLORIDA": await builder.relay(medley, "FLORIDA", 8190),
        "TEXAS": await builder.relay(medley, "TEXAS", 8215),
    }
    return builder.meet, athletes, relays


async def _create_league(
    client: AsyncClient,
    auth_headers: Callable[[User], dict[str, str]],
    owner: User,
    member: User,
    meet: Meet,
    *,
    relays_enabled: bool = True,
) -> int:
    created = await client.post(
        "/api/v1/leagues",
        headers=auth_headers(owner),
        json={
            "name": "Available League",
            "meet_id": meet.id,
            "roster_size": 2,
            "relays_enabled": relays_enabled,
        },
    )
    assert created.status_code == 201
    joined = await client.post(
        "/api/v1/leagues/join",
        headers=auth_headers(member),
        json={"invite_code": created.json()["invite_code"]},
    )
    assert joined.status_code == 200
    return created.json()["id"]


async def _available(
    client: AsyncClient, headers: dict[str, str], league_id: int, **params: Any
) -> list[dict[str, Any]]:
    resp = await client.get(
        f"/api/v1/leagues/{league_id}/draft/available", headers=headers, params=params
    )
    assert resp.status_code == 200
    return resp.json()


@pytest.mark.asyncio
async def test_available_lists_pool_sorted_by_projection(
    client: AsyncClient,
    users: list[User],
    seeded_meet: tuple[Meet, dict[str, Athlete], dict[str, RelayEntry]],
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob, _carol = users
    meet, athletes, relays = seeded_meet
    league_id = await _create_league(client, auth_headers, alice, bob, meet)

    items = await _available(client, auth_headers(bob), league_id)

    assert [(i["display_name"], i["projected_points"]) for i in items] == [
        (FLORIDA_RELAY, 40),
        ("Swimmer Mid", 37),
        (TEXAS_RELAY, 34),
        ("Swimmer Slow", 33),
        ("Swimmer Fast", 20),
    ]
    assert items[1] == {
        "kind": "swimmer",
        "id": athletes["Mid"].id,
        "display_name": "Swimmer Mid",
        "team_key": "TEXAS",
        "team_display": "Texas",
        "projected_points": 37,
        "events": [
            {"event_number": 1, "event_name": "50 Freestyle", "seed_time_cs": 1950, "seed_rank": 2},
            {"event_number": 4, "event_name": "100 Butterfly", "seed_time_cs": 4400, "seed_rank": 1},
        ],
        "event": None,
    }
    assert items[0] == {
        "kind": "relay",
        "id": relays["FLORIDA"].id,
        "display_name": FLORIDA_RELAY,
        "team_key": "FLORIDA",
        "team_display": "Florida",
        "projected_points": 40,
        "events": None,
        "event": {
            "event_number": 2,
            "event_name": "200 Medley Relay",
            "seed_time_cs": 8190,
            "seed_rank": 1,
        },
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"kind": "swimmer"}, ["Swimmer Mid", "Swimmer Slow", "Swimmer Fast"]),
        ({"kind": "relay"}, [FLORIDA_RELAY, TEXAS_RELAY]),
        ({"event_number": 4}, ["Swimmer Mid", "Swimmer Slow"]),
        ({"event_number": 2}, [FLORIDA_RELAY, TEXAS_RELAY]),
        ({"event_number": 99}, []),
        ({"team_key": "texas"}, ["Swimmer Mid", TEXAS_RELAY, "Swimmer Slow"]),
        ({"q": "FLOR"}, [FLORIDA_RELAY, "Swimmer Fast"]),
        ({"kind": "swimmer", "team_key": "TEXAS", "q": "slow"}, ["Swimmer Slow"]),
    ],
)
async def test_available_filters(
    client: AsyncClient,
    users: list[User],
    seeded_meet: tuple[Meet, dict[str, Athlete], dict[str, RelayEntry]],
    auth_headers: Callable[[User], dict[str, str]],
    params: dict[str, Any],
    expected: list[str],
):
    alice, bob, _carol = users
    meet, _athletes, _relays = seeded_meet
    league_id = await _create_league(client, auth_headers, alice, bob, meet)

    items = await _available(client, auth_headers(alice), league_id, **params)

    assert [i["display_name"] for i in items] == expected


@pytest.mark.asyncio
async def test_available_excludes_picked_swimmers_and_relays(
    client: AsyncClient,
    users: list[User],
    seeded_meet: tuple[Meet, dict[str, Athlete], dict[str, RelayEntry]],
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob, _carol = users
    meet, athletes, relays = seeded_meet
    league_id = await _create_league(client, auth_headers, alice, bob, meet)
    await client.post(f"/api/v1/leagues/{league_id}/draft/start", headers=auth_headers(alice))
    first = await client.post(
        f"/api/v1/leagues/{league_id}/draft/pick",
        headers=auth_headers(alice),
        json={"athlete_id": athletes["Mid"].id},
    )
    second = await client.post(
        f"/api/v1/leagues/{league_id}/draft/pick",
        headers=auth_headers(bob),
        json={"relay_entry_id": relays["FLORIDA"].id},
    )
    assert first.status_code == second.status_code == 200

    items = await _available(client, auth_headers(alice), league_id)

    assert [i["display_name"] for i in items] == [TEXAS_RELAY, "Swimmer Slow", "Swimmer Fast"]


@pytest.mark.asyncio
async def test_available_omits_relays_when_disabled(
    client: AsyncClient,
    users: list[User],
    seeded_meet: tuple[Meet, dict[str, Athlete], dict[str, RelayEntry]],
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob, _carol = users
    meet, _athletes, _relays = seeded_meet
    league_id = await _create_league(
        client, auth_headers, alice, bob, meet, relays_enabled=False
    )

    items = await _available(client, auth_headers(alice), league_id)
    relay_items = await _available(client, auth_headers(alice), league_id, kind="relay")

    assert [i["kind"] for i in items] == ["swimmer"] * 3
    assert relay_items == []


@pytest.mark.asyncio
async def test_available_non_member_returns_403(
    client: AsyncClient,
    users: list[User],
    seeded_meet: tuple[Meet, dict[str, Athlete], dict[str, RelayEntry]],
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob, carol = users
    meet, _athletes, _relays = seeded_meet
    league_id = await _create_league(client, auth_headers, alice, bob, meet)

    resp = await client.get(
        f"/api/v1/leagues/{league_id}/draft/available", headers=auth_headers(carol)
    )

    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_available_unknown_league_returns_404(
    client: AsyncClient,
    users: list[User],
    auth_headers: Callable[[User], dict[str, str]],
):
    resp = await client.get(
        "/api/v1/leagues/999999999/draft/available", headers=auth_headers(users[0])
    )

    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_available_bad_kind_returns_422(
    client: AsyncClient,
    users: list[User],
    seeded_meet: tuple[Meet, dict[str, Athlete], dict[str, RelayEntry]],
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob, _carol = users
    meet, _athletes, _relays = seeded_meet
    league_id = await _create_league(client, auth_headers, alice, bob, meet)

    resp = await client.get(
        f"/api/v1/leagues/{league_id}/draft/available",
        headers=auth_headers(alice),
        params={"kind": "diver"},
    )

    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_available_without_session_returns_401(
    client: AsyncClient,
    users: list[User],
    seeded_meet: tuple[Meet, dict[str, Athlete], dict[str, RelayEntry]],
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob, _carol = users
    meet, _athletes, _relays = seeded_meet
    league_id = await _create_league(client, auth_headers, alice, bob, meet)

    resp = await client.get(f"/api/v1/leagues/{league_id}/draft/available")

    assert resp.status_code == 401
