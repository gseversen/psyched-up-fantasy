from collections.abc import Callable

import pytest
import pytest_asyncio
from datetime import date

from httpx import AsyncClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.models.league import League
from backend.db.models.meet import Meet
from backend.db.models.user import User
from backend.services.auth_service import create_access_token
from backend.services.league_service import INVITE_CODE_ALPHABET


@pytest_asyncio.fixture
async def users(session: AsyncSession) -> list[User]:
    alice = User(username="alice_test", email="alice_test@example.com", password_hash="!")
    bob = User(username="bob_test", email="bob_test@example.com", password_hash="!")
    carol = User(username="carol_test", email="carol_test@example.com", password_hash="!")
    session.add_all([alice, bob, carol])
    await session.flush()
    return [alice, bob, carol]


@pytest_asyncio.fixture
async def meet(session: AsyncSession) -> Meet:
    m = Meet(name="League Test Meet", start_date=date(2026, 3, 1), end_date=None)
    session.add(m)
    await session.flush()
    return m


@pytest.mark.asyncio
async def test_create_league_and_join(
    client: AsyncClient,
    users: list[User],
    meet: Meet,
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob, _carol = users
    resp = await client.post(
        "/api/v1/leagues",
        headers=auth_headers(alice),
        json={"name": "Test League", "meet_id": meet.id, "roster_size": 2},
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["name"] == "Test League"
    assert data["status"] == "setup"
    assert data["roster_size"] == 2
    assert data["pick_seconds"] == 90
    assert data["relays_enabled"] is True
    assert data["member_count"] == 1
    assert data["owner"]["username"] == "alice_test"
    assert data["meet"]["id"] == meet.id
    league_id = data["id"]

    join = await client.post(
        "/api/v1/leagues/join",
        headers=auth_headers(bob),
        json={"invite_code": data["invite_code"]},
    )
    assert join.status_code == 200
    assert join.json()["member_count"] == 2

    members = await client.get(
        f"/api/v1/leagues/{league_id}/members",
        headers=auth_headers(alice),
    )
    assert members.status_code == 200
    names = {m["username"] for m in members.json()}
    assert names == {"alice_test", "bob_test"}
    roles = {m["username"]: m["role"] for m in members.json()}
    assert roles["alice_test"] == "owner"
    assert roles["bob_test"] == "member"


@pytest.mark.asyncio
async def test_join_twice_returns_409(
    client: AsyncClient,
    users: list[User],
    meet: Meet,
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob, _carol = users
    created = await client.post(
        "/api/v1/leagues",
        headers=auth_headers(alice),
        json={"name": "Dup Join", "meet_id": meet.id},
    )
    code = created.json()["invite_code"]
    await client.post(
        "/api/v1/leagues/join", headers=auth_headers(bob), json={"invite_code": code}
    )
    again = await client.post(
        "/api/v1/leagues/join", headers=auth_headers(bob), json={"invite_code": code}
    )
    assert again.status_code == 409


@pytest.mark.asyncio
async def test_missing_session_cookie_returns_401(client: AsyncClient, meet: Meet):
    resp = await client.post(
        "/api/v1/leagues",
        json={"name": "No Auth", "meet_id": meet.id},
    )
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_unknown_user_returns_401(client: AsyncClient, meet: Meet):
    resp = await client.post(
        "/api/v1/leagues",
        headers={"Cookie": f"session={create_access_token(999999999)}"},
        json={"name": "Ghost", "meet_id": meet.id},
    )
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_non_member_cannot_view_league(
    client: AsyncClient,
    users: list[User],
    meet: Meet,
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, _bob, carol = users
    created = await client.post(
        "/api/v1/leagues",
        headers=auth_headers(alice),
        json={"name": "Private", "meet_id": meet.id},
    )
    league_id = created.json()["id"]
    resp = await client.get(
        f"/api/v1/leagues/{league_id}",
        headers=auth_headers(carol),
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_create_with_missing_meet_returns_422(
    client: AsyncClient,
    users: list[User],
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, _bob, _carol = users
    resp = await client.post(
        "/api/v1/leagues",
        headers=auth_headers(alice),
        json={"name": "Bad Meet", "meet_id": 999999},
    )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_create_league_generates_invite_code(
    client: AsyncClient,
    users: list[User],
    meet: Meet,
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, _bob, _carol = users
    resp = await client.post(
        "/api/v1/leagues",
        headers=auth_headers(alice),
        json={"name": "Coded", "meet_id": meet.id},
    )
    assert resp.status_code == 201
    code = resp.json()["invite_code"]
    assert len(code) == 8
    assert set(code) <= set(INVITE_CODE_ALPHABET)

    fetched = await client.get(
        f"/api/v1/leagues/{resp.json()['id']}", headers=auth_headers(alice)
    )
    assert fetched.json()["invite_code"] == code


@pytest.mark.asyncio
async def test_invite_codes_differ_between_leagues(
    client: AsyncClient,
    users: list[User],
    meet: Meet,
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, _bob, _carol = users
    codes = set()
    for i in range(5):
        resp = await client.post(
            "/api/v1/leagues",
            headers=auth_headers(alice),
            json={"name": f"League {i}", "meet_id": meet.id},
        )
        codes.add(resp.json()["invite_code"])
    assert len(codes) == 5


@pytest.mark.asyncio
async def test_non_member_cannot_see_invite_code(
    client: AsyncClient,
    users: list[User],
    meet: Meet,
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, _bob, carol = users
    created = await client.post(
        "/api/v1/leagues",
        headers=auth_headers(alice),
        json={"name": "Secret Code", "meet_id": meet.id},
    )
    resp = await client.get(
        f"/api/v1/leagues/{created.json()['id']}", headers=auth_headers(carol)
    )
    assert resp.status_code == 403
    assert "invite_code" not in resp.text


@pytest.mark.asyncio
async def test_duplicate_invite_code_rejected_by_db(
    session: AsyncSession, users: list[User], meet: Meet
):
    alice, _bob, _carol = users
    session.add(League(name="One", meet_id=meet.id, owner_id=alice.id, invite_code="SAMECODE"))
    await session.flush()
    with pytest.raises(IntegrityError):
        async with session.begin_nested():
            session.add(
                League(name="Two", meet_id=meet.id, owner_id=alice.id, invite_code="SAMECODE")
            )
            await session.flush()


@pytest.mark.asyncio
async def test_join_by_code_is_case_insensitive_and_resets_order(
    client: AsyncClient,
    session: AsyncSession,
    users: list[User],
    meet: Meet,
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob, _carol = users
    created = await client.post(
        "/api/v1/leagues",
        headers=auth_headers(alice),
        json={"name": "Reset Order", "meet_id": meet.id},
    )
    league = await session.get(League, created.json()["id"])
    assert league is not None
    league.draft_order = [alice.id]
    await session.flush()

    join = await client.post(
        "/api/v1/leagues/join",
        headers=auth_headers(bob),
        json={"invite_code": f" {created.json()['invite_code'].lower()} "},
    )
    assert join.status_code == 200
    assert join.json()["member_count"] == 2
    await session.refresh(league)
    assert league.draft_order is None


@pytest.mark.asyncio
async def test_join_unknown_code_returns_404(
    client: AsyncClient,
    users: list[User],
    auth_headers: Callable[[User], dict[str, str]],
):
    _alice, bob, _carol = users
    resp = await client.post(
        "/api/v1/leagues/join",
        headers=auth_headers(bob),
        json={"invite_code": "NOPE2345"},
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_join_after_draft_started_returns_409(
    client: AsyncClient,
    users: list[User],
    meet: Meet,
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob, carol = users
    created = await client.post(
        "/api/v1/leagues",
        headers=auth_headers(alice),
        json={"name": "Started", "meet_id": meet.id},
    )
    code = created.json()["invite_code"]
    await client.post(
        "/api/v1/leagues/join", headers=auth_headers(bob), json={"invite_code": code}
    )
    start = await client.post(
        f"/api/v1/leagues/{created.json()['id']}/draft/start",
        headers=auth_headers(alice),
    )
    assert start.status_code == 200
    late = await client.post(
        "/api/v1/leagues/join", headers=auth_headers(carol), json={"invite_code": code}
    )
    assert late.status_code == 409


@pytest.mark.asyncio
async def test_join_by_league_id_route_removed(
    client: AsyncClient,
    users: list[User],
    meet: Meet,
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob, _carol = users
    created = await client.post(
        "/api/v1/leagues",
        headers=auth_headers(alice),
        json={"name": "Old Route", "meet_id": meet.id},
    )
    resp = await client.post(
        f"/api/v1/leagues/{created.json()['id']}/join", headers=auth_headers(bob)
    )
    assert resp.status_code in (404, 405)


@pytest.mark.asyncio
async def test_list_my_leagues_returns_owned_and_joined(
    client: AsyncClient,
    users: list[User],
    meet: Meet,
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob, carol = users
    owned = await client.post(
        "/api/v1/leagues", headers=auth_headers(bob), json={"name": "Bob Owns", "meet_id": meet.id}
    )
    joined = await client.post(
        "/api/v1/leagues", headers=auth_headers(alice), json={"name": "Alice Owns", "meet_id": meet.id}
    )
    await client.post(
        "/api/v1/leagues/join",
        headers=auth_headers(bob),
        json={"invite_code": joined.json()["invite_code"]},
    )
    await client.post(
        "/api/v1/leagues", headers=auth_headers(carol), json={"name": "Carol Only", "meet_id": meet.id}
    )

    resp = await client.get("/api/v1/leagues", headers=auth_headers(bob))
    assert resp.status_code == 200
    data = resp.json()
    assert [league["id"] for league in data] == [owned.json()["id"], joined.json()["id"]]
    assert data[1]["member_count"] == 2
    assert data[1]["owner"]["username"] == "alice_test"


@pytest.mark.asyncio
async def test_list_my_leagues_empty_for_user_without_leagues(
    client: AsyncClient,
    users: list[User],
    auth_headers: Callable[[User], dict[str, str]],
):
    _alice, _bob, carol = users
    resp = await client.get("/api/v1/leagues", headers=auth_headers(carol))
    assert resp.status_code == 200
    assert resp.json() == []


@pytest.mark.asyncio
async def test_list_my_leagues_excludes_other_users_leagues(
    client: AsyncClient,
    users: list[User],
    meet: Meet,
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob, _carol = users
    await client.post(
        "/api/v1/leagues", headers=auth_headers(alice), json={"name": "Not Bobs", "meet_id": meet.id}
    )
    resp = await client.get("/api/v1/leagues", headers=auth_headers(bob))
    assert resp.status_code == 200
    assert resp.json() == []


@pytest.mark.asyncio
async def test_list_my_leagues_requires_auth(client: AsyncClient):
    resp = await client.get("/api/v1/leagues")
    assert resp.status_code == 401


async def _create_league_with_member(
    client: AsyncClient,
    auth_headers: Callable[[User], dict[str, str]],
    owner: User,
    member: User,
    meet: Meet,
) -> int:
    created = await client.post(
        "/api/v1/leagues", headers=auth_headers(owner), json={"name": "Settings", "meet_id": meet.id}
    )
    await client.post(
        "/api/v1/leagues/join",
        headers=auth_headers(member),
        json={"invite_code": created.json()["invite_code"]},
    )
    return created.json()["id"]


@pytest.mark.asyncio
async def test_owner_updates_settings(
    client: AsyncClient,
    users: list[User],
    meet: Meet,
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob, _carol = users
    league_id = await _create_league_with_member(client, auth_headers, alice, bob, meet)
    resp = await client.patch(
        f"/api/v1/leagues/{league_id}",
        headers=auth_headers(alice),
        json={"name": "Renamed", "roster_size": 12, "pick_seconds": 45},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert (data["name"], data["roster_size"], data["pick_seconds"]) == ("Renamed", 12, 45)

    partial = await client.patch(
        f"/api/v1/leagues/{league_id}", headers=auth_headers(alice), json={"pick_seconds": 600}
    )
    assert partial.status_code == 200
    assert (partial.json()["name"], partial.json()["pick_seconds"]) == ("Renamed", 600)


@pytest.mark.asyncio
async def test_non_owner_cannot_update_settings(
    client: AsyncClient,
    users: list[User],
    meet: Meet,
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob, _carol = users
    league_id = await _create_league_with_member(client, auth_headers, alice, bob, meet)
    resp = await client.patch(
        f"/api/v1/leagues/{league_id}", headers=auth_headers(bob), json={"pick_seconds": 30}
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_update_settings_after_draft_start_returns_409(
    client: AsyncClient,
    users: list[User],
    meet: Meet,
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob, _carol = users
    league_id = await _create_league_with_member(client, auth_headers, alice, bob, meet)
    await client.post(f"/api/v1/leagues/{league_id}/draft/start", headers=auth_headers(alice))
    resp = await client.patch(
        f"/api/v1/leagues/{league_id}", headers=auth_headers(alice), json={"roster_size": 4}
    )
    assert resp.status_code == 409


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [{"pick_seconds": 14}, {"pick_seconds": 601}, {"roster_size": 0}, {"roster_size": 33}, {"name": ""}],
)
async def test_update_settings_out_of_range_returns_422(
    client: AsyncClient,
    users: list[User],
    meet: Meet,
    auth_headers: Callable[[User], dict[str, str]],
    body: dict[str, object],
):
    alice, bob, _carol = users
    league_id = await _create_league_with_member(client, auth_headers, alice, bob, meet)
    resp = await client.patch(
        f"/api/v1/leagues/{league_id}", headers=auth_headers(alice), json=body
    )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_update_unknown_league_returns_404(
    client: AsyncClient,
    users: list[User],
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, _bob, _carol = users
    resp = await client.patch(
        "/api/v1/leagues/999999999", headers=auth_headers(alice), json={"pick_seconds": 30}
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_create_league_without_relays(
    client: AsyncClient,
    users: list[User],
    meet: Meet,
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, _bob, _carol = users
    resp = await client.post(
        "/api/v1/leagues",
        headers=auth_headers(alice),
        json={"name": "Swimmers Only", "meet_id": meet.id, "relays_enabled": False},
    )
    assert resp.status_code == 201
    assert resp.json()["relays_enabled"] is False


@pytest.mark.asyncio
async def test_owner_toggles_relays_in_setup(
    client: AsyncClient,
    users: list[User],
    meet: Meet,
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob, _carol = users
    league_id = await _create_league_with_member(client, auth_headers, alice, bob, meet)
    off = await client.patch(
        f"/api/v1/leagues/{league_id}", headers=auth_headers(alice), json={"relays_enabled": False}
    )
    assert off.status_code == 200
    assert off.json()["relays_enabled"] is False

    unrelated = await client.patch(
        f"/api/v1/leagues/{league_id}", headers=auth_headers(alice), json={"pick_seconds": 60}
    )
    assert unrelated.json()["relays_enabled"] is False

    on = await client.patch(
        f"/api/v1/leagues/{league_id}", headers=auth_headers(alice), json={"relays_enabled": True}
    )
    assert on.json()["relays_enabled"] is True


@pytest.mark.asyncio
async def test_non_owner_cannot_toggle_relays(
    client: AsyncClient,
    users: list[User],
    meet: Meet,
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob, _carol = users
    league_id = await _create_league_with_member(client, auth_headers, alice, bob, meet)
    resp = await client.patch(
        f"/api/v1/leagues/{league_id}", headers=auth_headers(bob), json={"relays_enabled": False}
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_toggle_relays_after_draft_start_returns_409(
    client: AsyncClient,
    users: list[User],
    meet: Meet,
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob, _carol = users
    league_id = await _create_league_with_member(client, auth_headers, alice, bob, meet)
    await client.post(f"/api/v1/leagues/{league_id}/draft/start", headers=auth_headers(alice))
    resp = await client.patch(
        f"/api/v1/leagues/{league_id}", headers=auth_headers(alice), json={"relays_enabled": False}
    )
    assert resp.status_code == 409


@pytest.mark.asyncio
async def test_toggle_relays_rejects_non_boolean(
    client: AsyncClient,
    users: list[User],
    meet: Meet,
    auth_headers: Callable[[User], dict[str, str]],
):
    alice, bob, _carol = users
    league_id = await _create_league_with_member(client, auth_headers, alice, bob, meet)
    resp = await client.patch(
        f"/api/v1/leagues/{league_id}", headers=auth_headers(alice), json={"relays_enabled": "maybe"}
    )
    assert resp.status_code == 422
