from collections.abc import Callable
from datetime import date, datetime, timezone

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.models.athlete import Athlete
from backend.db.models.event import Event
from backend.db.models.meet import Meet
from backend.db.models.meet_entry import MeetEntry
from backend.db.models.meet_event import MeetEvent
from backend.db.models.relay_entry import RelayEntry
from backend.db.models.user import User
from backend.services.draft_service import snake_drafter_user_id


@pytest_asyncio.fixture
async def users(session: AsyncSession) -> list[User]:
    alice = User(username="draft_alice", email="draft_alice@example.com", password_hash="!")
    bob = User(username="draft_bob", email="draft_bob@example.com", password_hash="!")
    session.add_all([alice, bob])
    await session.flush()
    return [alice, bob]


@pytest_asyncio.fixture
async def pool(session: AsyncSession) -> tuple[Meet, list[Athlete], Athlete]:
    """Meet with four entered athletes plus one athlete not in the pool."""
    event = Event(name="100 Yard Freestyle", stroke="freestyle", distance=100, gender="M")
    session.add(event)
    await session.flush()

    meet = Meet(name="Draft Test Meet", start_date=date(2026, 3, 1), end_date=None)
    session.add(meet)
    await session.flush()

    me = MeetEvent(meet_id=meet.id, event_id=event.id, event_number=1)
    session.add(me)
    await session.flush()

    entered: list[Athlete] = []
    for i, last in enumerate(["Alpha", "Bravo", "Charlie", "Delta"], start=1):
        athlete = Athlete(
            first_name="Swimmer",
            last_name=last,
            gender="M",
            team_display="Test Univ",
            team_key=f"T{i}",
        )
        session.add(athlete)
        entered.append(athlete)
    outsider = Athlete(
        first_name="Out",
        last_name="Sider",
        gender="M",
        team_display="Other Univ",
        team_key="OUT",
    )
    session.add(outsider)
    await session.flush()

    now = datetime.now(timezone.utc)
    for athlete in entered:
        session.add(
            MeetEntry(
                meet_event_id=me.id,
                athlete_id=athlete.id,
                seed_time_cs=5000,
                lane=None,
                entry_status="entered",
                source_hash=f"hash-{athlete.id}",
                ingested_at=now,
            )
        )
    await session.flush()
    return meet, entered, outsider


@pytest_asyncio.fixture
async def relays(
    session: AsyncSession, pool: tuple[Meet, list[Athlete], Athlete]
) -> tuple[list[RelayEntry], RelayEntry]:
    """Two relay entries in the pool meet plus one relay entry in another meet."""
    meet, _entered, _outsider = pool
    relay_event = Event(
        name="200 Medley Relay", stroke="medley", distance=200, gender="M", is_relay=True
    )
    other_meet = Meet(name="Other Relay Meet", start_date=date(2026, 3, 2), end_date=None)
    session.add_all([relay_event, other_meet])
    await session.flush()

    me = MeetEvent(meet_id=meet.id, event_id=relay_event.id, event_number=2)
    other_me = MeetEvent(meet_id=other_meet.id, event_id=relay_event.id, event_number=2)
    session.add_all([me, other_me])
    await session.flush()

    now = datetime.now(timezone.utc)

    def _relay(meet_event_id: int, team_key: str, seed_time_cs: int) -> RelayEntry:
        return RelayEntry(
            meet_event_id=meet_event_id,
            team_key=team_key,
            team_display=team_key.title(),
            seed_time_cs=seed_time_cs,
            entry_status="entered",
            source_hash=f"relay-{team_key}",
            ingested_at=now,
        )

    in_pool = [_relay(me.id, "FLORIDA", 8190), _relay(me.id, "TEXAS", 8215)]
    outsider = _relay(other_me.id, "CALIFORNIA", 8250)
    session.add_all([*in_pool, outsider])
    await session.flush()
    return in_pool, outsider


async def _create_two_member_league(
    client: AsyncClient,
    auth_headers: Callable[[User], dict[str, str]],
    alice: User,
    bob: User,
    meet: Meet,
    *,
    roster_size: int = 2,
    relays_enabled: bool = True,
) -> int:
    created = await client.post(
        "/api/v1/leagues",
        headers=auth_headers(alice),
        json={
            "name": "Draft League",
            "meet_id": meet.id,
            "roster_size": roster_size,
            "relays_enabled": relays_enabled,
        },
    )
    assert created.status_code == 201
    league_id = created.json()["id"]
    joined = await client.post(
        "/api/v1/leagues/join",
        headers=auth_headers(bob),
        json={"invite_code": created.json()["invite_code"]},
    )
    assert joined.status_code == 200
    return league_id


def test_snake_order_two_members():
    order = [1, 2]
    assert snake_drafter_user_id(order, 1) == 1
    assert snake_drafter_user_id(order, 2) == 2
    assert snake_drafter_user_id(order, 3) == 2
    assert snake_drafter_user_id(order, 4) == 1


@pytest.mark.asyncio
async def test_start_draft_sets_join_order_and_first_turn(
    client: AsyncClient,
    users: list[User],
    pool: tuple[Meet, list[Athlete], Athlete],
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob = users
    meet, entered, _outsider = pool
    league_id = await _create_two_member_league(client, auth_headers, alice, bob, meet)

    start = await client.post(
        f"/api/v1/leagues/{league_id}/draft/start", headers=auth_headers(alice)
    )
    assert start.status_code == 200
    state = start.json()
    assert state["status"] == "drafting"
    assert state["draft_order"] == [alice.id, bob.id]
    assert state["current_pick_number"] == 1
    assert state["current_drafter_user_id"] == alice.id
    assert state["picks_made"] == 0
    assert state["total_picks"] == 4
    assert state["available_count"] == len(entered)


@pytest.mark.asyncio
async def test_pick_advances_turn(
    client: AsyncClient,
    users: list[User],
    pool: tuple[Meet, list[Athlete], Athlete],
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob = users
    meet, entered, _outsider = pool
    league_id = await _create_two_member_league(client, auth_headers, alice, bob, meet)
    await client.post(
        f"/api/v1/leagues/{league_id}/draft/start", headers=auth_headers(alice)
    )

    pick = await client.post(
        f"/api/v1/leagues/{league_id}/draft/pick",
        headers=auth_headers(alice),
        json={"athlete_id": entered[0].id},
    )
    assert pick.status_code == 200
    state = pick.json()
    assert state["picks_made"] == 1
    assert state["current_pick_number"] == 2
    assert state["current_drafter_user_id"] == bob.id
    assert state["available_count"] == len(entered) - 1


@pytest.mark.asyncio
async def test_snake_reverses_on_second_round(
    client: AsyncClient,
    users: list[User],
    pool: tuple[Meet, list[Athlete], Athlete],
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob = users
    meet, entered, _outsider = pool
    league_id = await _create_two_member_league(client, auth_headers, alice, bob, meet)
    await client.post(
        f"/api/v1/leagues/{league_id}/draft/start", headers=auth_headers(alice)
    )
    await client.post(
        f"/api/v1/leagues/{league_id}/draft/pick",
        headers=auth_headers(alice),
        json={"athlete_id": entered[0].id},
    )
    second = await client.post(
        f"/api/v1/leagues/{league_id}/draft/pick",
        headers=auth_headers(bob),
        json={"athlete_id": entered[1].id},
    )
    assert second.status_code == 200
    state = second.json()
    assert state["picks_made"] == 2
    assert state["current_drafter_user_id"] == bob.id


@pytest.mark.asyncio
async def test_pick_when_not_your_turn_returns_403(
    client: AsyncClient,
    users: list[User],
    pool: tuple[Meet, list[Athlete], Athlete],
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob = users
    meet, entered, _outsider = pool
    league_id = await _create_two_member_league(client, auth_headers, alice, bob, meet)
    await client.post(
        f"/api/v1/leagues/{league_id}/draft/start", headers=auth_headers(alice)
    )
    resp = await client.post(
        f"/api/v1/leagues/{league_id}/draft/pick",
        headers=auth_headers(bob),
        json={"athlete_id": entered[0].id},
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_duplicate_athlete_across_league_returns_409(
    client: AsyncClient,
    users: list[User],
    pool: tuple[Meet, list[Athlete], Athlete],
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob = users
    meet, entered, _outsider = pool
    league_id = await _create_two_member_league(client, auth_headers, alice, bob, meet)
    await client.post(
        f"/api/v1/leagues/{league_id}/draft/start", headers=auth_headers(alice)
    )
    first = await client.post(
        f"/api/v1/leagues/{league_id}/draft/pick",
        headers=auth_headers(alice),
        json={"athlete_id": entered[0].id},
    )
    assert first.status_code == 200
    dup = await client.post(
        f"/api/v1/leagues/{league_id}/draft/pick",
        headers=auth_headers(bob),
        json={"athlete_id": entered[0].id},
    )
    assert dup.status_code == 409


@pytest.mark.asyncio
async def test_athlete_not_in_pool_returns_422(
    client: AsyncClient,
    users: list[User],
    pool: tuple[Meet, list[Athlete], Athlete],
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob = users
    meet, _entered, outsider = pool
    league_id = await _create_two_member_league(client, auth_headers, alice, bob, meet)
    await client.post(
        f"/api/v1/leagues/{league_id}/draft/start", headers=auth_headers(alice)
    )
    resp = await client.post(
        f"/api/v1/leagues/{league_id}/draft/pick",
        headers=auth_headers(alice),
        json={"athlete_id": outsider.id},
    )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_draft_completes_and_rejects_further_picks(
    client: AsyncClient,
    users: list[User],
    pool: tuple[Meet, list[Athlete], Athlete],
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob = users
    meet, entered, _outsider = pool
    league_id = await _create_two_member_league(client, auth_headers, alice, bob, meet)
    await client.post(
        f"/api/v1/leagues/{league_id}/draft/start", headers=auth_headers(alice)
    )

    sequence = [
        (alice, entered[0].id),
        (bob, entered[1].id),
        (bob, entered[2].id),
        (alice, entered[3].id),
    ]
    last = None
    for user, athlete_id in sequence:
        last = await client.post(
            f"/api/v1/leagues/{league_id}/draft/pick",
            headers=auth_headers(user),
            json={"athlete_id": athlete_id},
        )
        assert last.status_code == 200

    assert last is not None
    assert last.json()["status"] == "complete"
    assert last.json()["picks_made"] == 4
    assert last.json()["current_drafter_user_id"] is None

    extra = await client.post(
        f"/api/v1/leagues/{league_id}/draft/pick",
        headers=auth_headers(alice),
        json={"athlete_id": entered[0].id},
    )
    assert extra.status_code == 409

    roster = await client.get(
        f"/api/v1/leagues/{league_id}/roster", headers=auth_headers(alice)
    )
    assert roster.status_code == 200
    members = {m["username"]: m for m in roster.json()["members"]}
    assert len(members["draft_alice"]["picks"]) == 2
    assert len(members["draft_bob"]["picks"]) == 2


@pytest.mark.asyncio
async def test_start_requires_two_members(
    client: AsyncClient,
    users: list[User],
    pool: tuple[Meet, list[Athlete], Athlete],
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, _bob = users
    meet, _entered, _outsider = pool
    created = await client.post(
        "/api/v1/leagues",
        headers=auth_headers(alice),
        json={"name": "Solo", "meet_id": meet.id, "roster_size": 2},
    )
    league_id = created.json()["id"]
    resp = await client.post(
        f"/api/v1/leagues/{league_id}/draft/start", headers=auth_headers(alice)
    )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_start_rejected_if_already_drafting(
    client: AsyncClient,
    users: list[User],
    pool: tuple[Meet, list[Athlete], Athlete],
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob = users
    meet, _entered, _outsider = pool
    league_id = await _create_two_member_league(client, auth_headers, alice, bob, meet)
    first = await client.post(
        f"/api/v1/leagues/{league_id}/draft/start", headers=auth_headers(alice)
    )
    assert first.status_code == 200
    second = await client.post(
        f"/api/v1/leagues/{league_id}/draft/start", headers=auth_headers(alice)
    )
    assert second.status_code == 409


@pytest.mark.asyncio
async def test_set_draft_order_valid_permutation(
    client: AsyncClient,
    users: list[User],
    pool: tuple[Meet, list[Athlete], Athlete],
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob = users
    meet, _entered, _outsider = pool
    league_id = await _create_two_member_league(client, auth_headers, alice, bob, meet)

    before = await client.get(
        f"/api/v1/leagues/{league_id}/draft/state", headers=auth_headers(bob)
    )
    assert before.json()["draft_order"] == [alice.id, bob.id]

    resp = await client.put(
        f"/api/v1/leagues/{league_id}/draft/order",
        headers=auth_headers(alice),
        json={"user_ids": [bob.id, alice.id]},
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "setup"
    assert resp.json()["draft_order"] == [bob.id, alice.id]

    after = await client.get(
        f"/api/v1/leagues/{league_id}/draft/state", headers=auth_headers(bob)
    )
    assert after.json()["draft_order"] == [bob.id, alice.id]


@pytest.mark.asyncio
async def test_set_draft_order_non_owner_returns_403(
    client: AsyncClient,
    users: list[User],
    pool: tuple[Meet, list[Athlete], Athlete],
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob = users
    meet, _entered, _outsider = pool
    league_id = await _create_two_member_league(client, auth_headers, alice, bob, meet)
    resp = await client.put(
        f"/api/v1/leagues/{league_id}/draft/order",
        headers=auth_headers(bob),
        json={"user_ids": [bob.id, alice.id]},
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_set_draft_order_rejects_non_permutations(
    client: AsyncClient,
    session: AsyncSession,
    users: list[User],
    pool: tuple[Meet, list[Athlete], Athlete],
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob = users
    meet, _entered, _outsider = pool
    stranger = User(username="draft_stranger", email="draft_stranger@example.com", password_hash="!")
    session.add(stranger)
    await session.flush()
    league_id = await _create_two_member_league(client, auth_headers, alice, bob, meet)

    for user_ids in (
        [alice.id],
        [alice.id, alice.id],
        [alice.id, stranger.id],
        [alice.id, bob.id, stranger.id],
    ):
        resp = await client.put(
            f"/api/v1/leagues/{league_id}/draft/order",
            headers=auth_headers(alice),
            json={"user_ids": user_ids},
        )
        assert resp.status_code == 422, user_ids


@pytest.mark.asyncio
async def test_set_draft_order_after_start_returns_409(
    client: AsyncClient,
    users: list[User],
    pool: tuple[Meet, list[Athlete], Athlete],
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob = users
    meet, _entered, _outsider = pool
    league_id = await _create_two_member_league(client, auth_headers, alice, bob, meet)
    await client.post(f"/api/v1/leagues/{league_id}/draft/start", headers=auth_headers(alice))
    resp = await client.put(
        f"/api/v1/leagues/{league_id}/draft/order",
        headers=auth_headers(alice),
        json={"user_ids": [bob.id, alice.id]},
    )
    assert resp.status_code == 409


@pytest.mark.asyncio
async def test_randomize_draft_order_returns_member_permutation(
    client: AsyncClient,
    users: list[User],
    pool: tuple[Meet, list[Athlete], Athlete],
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob = users
    meet, _entered, _outsider = pool
    league_id = await _create_two_member_league(client, auth_headers, alice, bob, meet)
    resp = await client.post(
        f"/api/v1/leagues/{league_id}/draft/order/randomize", headers=auth_headers(alice)
    )
    assert resp.status_code == 200
    order = resp.json()["draft_order"]
    assert sorted(order) == sorted([alice.id, bob.id])

    state = await client.get(
        f"/api/v1/leagues/{league_id}/draft/state", headers=auth_headers(bob)
    )
    assert state.json()["draft_order"] == order


@pytest.mark.asyncio
async def test_randomize_draft_order_non_owner_returns_403(
    client: AsyncClient,
    users: list[User],
    pool: tuple[Meet, list[Athlete], Athlete],
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob = users
    meet, _entered, _outsider = pool
    league_id = await _create_two_member_league(client, auth_headers, alice, bob, meet)
    resp = await client.post(
        f"/api/v1/leagues/{league_id}/draft/order/randomize", headers=auth_headers(bob)
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_randomize_draft_order_after_start_returns_409(
    client: AsyncClient,
    users: list[User],
    pool: tuple[Meet, list[Athlete], Athlete],
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob = users
    meet, _entered, _outsider = pool
    league_id = await _create_two_member_league(client, auth_headers, alice, bob, meet)
    await client.post(f"/api/v1/leagues/{league_id}/draft/start", headers=auth_headers(alice))
    resp = await client.post(
        f"/api/v1/leagues/{league_id}/draft/order/randomize", headers=auth_headers(alice)
    )
    assert resp.status_code == 409


@pytest.mark.asyncio
async def test_randomize_unknown_league_returns_404(
    client: AsyncClient,
    users: list[User],
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, _bob = users
    resp = await client.post(
        "/api/v1/leagues/999999999/draft/order/randomize", headers=auth_headers(alice)
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_start_draft_uses_chosen_order(
    client: AsyncClient,
    users: list[User],
    pool: tuple[Meet, list[Athlete], Athlete],
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob = users
    meet, entered, _outsider = pool
    league_id = await _create_two_member_league(client, auth_headers, alice, bob, meet)
    await client.put(
        f"/api/v1/leagues/{league_id}/draft/order",
        headers=auth_headers(alice),
        json={"user_ids": [bob.id, alice.id]},
    )
    start = await client.post(
        f"/api/v1/leagues/{league_id}/draft/start", headers=auth_headers(alice)
    )
    assert start.status_code == 200
    assert start.json()["draft_order"] == [bob.id, alice.id]
    assert start.json()["current_drafter_user_id"] == bob.id

    alice_first = await client.post(
        f"/api/v1/leagues/{league_id}/draft/pick",
        headers=auth_headers(alice),
        json={"athlete_id": entered[0].id},
    )
    assert alice_first.status_code == 403
    bob_first = await client.post(
        f"/api/v1/leagues/{league_id}/draft/pick",
        headers=auth_headers(bob),
        json={"athlete_id": entered[0].id},
    )
    assert bob_first.status_code == 200


@pytest.mark.asyncio
async def test_start_draft_after_join_reset_uses_join_order(
    client: AsyncClient,
    session: AsyncSession,
    users: list[User],
    pool: tuple[Meet, list[Athlete], Athlete],
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob = users
    meet, _entered, _outsider = pool
    carol = User(username="draft_carol", email="draft_carol@example.com", password_hash="!")
    session.add(carol)
    await session.flush()
    league_id = await _create_two_member_league(client, auth_headers, alice, bob, meet)
    await client.put(
        f"/api/v1/leagues/{league_id}/draft/order",
        headers=auth_headers(alice),
        json={"user_ids": [bob.id, alice.id]},
    )
    league = await client.get(f"/api/v1/leagues/{league_id}", headers=auth_headers(alice))
    await client.post(
        "/api/v1/leagues/join",
        headers=auth_headers(carol),
        json={"invite_code": league.json()["invite_code"]},
    )
    start = await client.post(
        f"/api/v1/leagues/{league_id}/draft/start", headers=auth_headers(alice)
    )
    assert start.json()["draft_order"] == [alice.id, bob.id, carol.id]
    assert start.json()["current_drafter_user_id"] == alice.id


async def _start_league_with_relays(
    client: AsyncClient,
    auth_headers: Callable[[User], dict[str, str]],
    users: list[User],
    meet: Meet,
) -> int:
    alice, bob = users
    league_id = await _create_two_member_league(client, auth_headers, alice, bob, meet)
    await client.post(
        f"/api/v1/leagues/{league_id}/draft/start", headers=auth_headers(alice)
    )
    return league_id


@pytest.mark.asyncio
async def test_relay_pick_counts_in_pool_and_shows_on_roster(
    client: AsyncClient,
    users: list[User],
    pool: tuple[Meet, list[Athlete], Athlete],
    relays: tuple[list[RelayEntry], RelayEntry],
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob = users
    meet, entered, _outsider = pool
    in_pool, _other = relays
    league_id = await _start_league_with_relays(client, auth_headers, users, meet)

    state = await client.get(
        f"/api/v1/leagues/{league_id}/draft/state", headers=auth_headers(alice)
    )
    assert state.json()["available_count"] == len(entered) + len(in_pool)

    pick = await client.post(
        f"/api/v1/leagues/{league_id}/draft/pick",
        headers=auth_headers(alice),
        json={"relay_entry_id": in_pool[0].id},
    )
    assert pick.status_code == 200
    assert pick.json()["available_count"] == len(entered) + len(in_pool) - 1
    assert pick.json()["current_drafter_user_id"] == bob.id

    roster = await client.get(
        f"/api/v1/leagues/{league_id}/roster", headers=auth_headers(alice)
    )
    members = {m["username"]: m for m in roster.json()["members"]}
    [alice_pick] = members["draft_alice"]["picks"]
    assert alice_pick["athlete"] is None
    assert alice_pick["relay"] == {
        "id": in_pool[0].id,
        "event_name": "200 Medley Relay",
        "team_display": "Florida",
        "seed_time_cs": 8190,
    }


@pytest.mark.asyncio
async def test_relay_already_picked_in_league_returns_409(
    client: AsyncClient,
    users: list[User],
    pool: tuple[Meet, list[Athlete], Athlete],
    relays: tuple[list[RelayEntry], RelayEntry],
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob = users
    meet, _entered, _outsider = pool
    in_pool, _other = relays
    league_id = await _start_league_with_relays(client, auth_headers, users, meet)

    first = await client.post(
        f"/api/v1/leagues/{league_id}/draft/pick",
        headers=auth_headers(alice),
        json={"relay_entry_id": in_pool[0].id},
    )
    assert first.status_code == 200
    dup = await client.post(
        f"/api/v1/leagues/{league_id}/draft/pick",
        headers=auth_headers(bob),
        json={"relay_entry_id": in_pool[0].id},
    )
    assert dup.status_code == 409
    assert dup.json()["detail"] == "Relay has already been picked in this league"


@pytest.mark.asyncio
async def test_relay_from_another_meet_returns_422(
    client: AsyncClient,
    users: list[User],
    pool: tuple[Meet, list[Athlete], Athlete],
    relays: tuple[list[RelayEntry], RelayEntry],
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, _bob = users
    meet, _entered, _outsider = pool
    _in_pool, other = relays
    league_id = await _start_league_with_relays(client, auth_headers, users, meet)

    resp = await client.post(
        f"/api/v1/leagues/{league_id}/draft/pick",
        headers=auth_headers(alice),
        json={"relay_entry_id": other.id},
    )
    assert resp.status_code == 422
    assert resp.json()["detail"] == "Relay is not in the meet entry pool"


@pytest.mark.asyncio
@pytest.mark.parametrize("body_kind", ["both", "neither"])
async def test_pick_needs_exactly_one_target(
    client: AsyncClient,
    users: list[User],
    pool: tuple[Meet, list[Athlete], Athlete],
    relays: tuple[list[RelayEntry], RelayEntry],
    auth_headers: Callable[[User], dict[str, str]],
    body_kind: str,
):
    alice, _bob = users
    meet, entered, _outsider = pool
    in_pool, _other = relays
    league_id = await _start_league_with_relays(client, auth_headers, users, meet)

    body = (
        {"athlete_id": entered[0].id, "relay_entry_id": in_pool[0].id}
        if body_kind == "both"
        else {}
    )
    resp = await client.post(
        f"/api/v1/leagues/{league_id}/draft/pick", headers=auth_headers(alice), json=body
    )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_mixed_swimmer_and_relay_rosters_complete_draft(
    client: AsyncClient,
    users: list[User],
    pool: tuple[Meet, list[Athlete], Athlete],
    relays: tuple[list[RelayEntry], RelayEntry],
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob = users
    meet, entered, _outsider = pool
    in_pool, _other = relays
    league_id = await _start_league_with_relays(client, auth_headers, users, meet)

    sequence = [
        (alice, {"athlete_id": entered[0].id}),
        (bob, {"relay_entry_id": in_pool[0].id}),
        (bob, {"athlete_id": entered[1].id}),
        (alice, {"relay_entry_id": in_pool[1].id}),
    ]
    for user, body in sequence:
        last = await client.post(
            f"/api/v1/leagues/{league_id}/draft/pick", headers=auth_headers(user), json=body
        )
        assert last.status_code == 200
    assert last.json()["status"] == "complete"

    roster = await client.get(
        f"/api/v1/leagues/{league_id}/roster", headers=auth_headers(alice)
    )
    kinds = {
        m["username"]: ["relay" if p["relay"] else "athlete" for p in m["picks"]]
        for m in roster.json()["members"]
    }
    assert kinds == {
        "draft_alice": ["athlete", "relay"],
        "draft_bob": ["relay", "athlete"],
    }


@pytest.mark.asyncio
async def test_relays_disabled_league_drafts_swimmers_only(
    client: AsyncClient,
    users: list[User],
    pool: tuple[Meet, list[Athlete], Athlete],
    relays: tuple[list[RelayEntry], RelayEntry],
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob = users
    meet, entered, _outsider = pool
    in_pool, _other = relays
    league_id = await _create_two_member_league(
        client, auth_headers, alice, bob, meet, relays_enabled=False
    )
    start = await client.post(
        f"/api/v1/leagues/{league_id}/draft/start", headers=auth_headers(alice)
    )
    assert start.json()["available_count"] == len(entered)

    relay_pick = await client.post(
        f"/api/v1/leagues/{league_id}/draft/pick",
        headers=auth_headers(alice),
        json={"relay_entry_id": in_pool[0].id},
    )
    assert relay_pick.status_code == 422
    assert relay_pick.json()["detail"] == "Relays are disabled in this league"

    swimmer_pick = await client.post(
        f"/api/v1/leagues/{league_id}/draft/pick",
        headers=auth_headers(alice),
        json={"athlete_id": entered[0].id},
    )
    assert swimmer_pick.status_code == 200
    assert swimmer_pick.json()["available_count"] == len(entered) - 1
