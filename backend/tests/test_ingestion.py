import pytest
import pytest_asyncio
from datetime import date, datetime, timezone

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.models.athlete import Athlete
from backend.db.models.event import Event
from backend.db.models.meet import Meet
from backend.db.models.meet_entry import MeetEntry
from backend.db.models.meet_event import MeetEvent
from backend.db.models.relay_entry import RelayEntry

API_KEY = "dev-ingest-key"
HEADERS = {"X-API-Key": API_KEY}


@pytest_asyncio.fixture
async def meet_event_and_athlete(session: AsyncSession) -> tuple[int, int]:
    """Create a meet_event and an athlete, return (meet_event_id, athlete_id)."""
    event = Event(name="200 Yard IM", stroke="IM", distance=200, gender="M")
    session.add(event)
    await session.flush()

    meet = Meet(name="Ingestion Test Meet", start_date=date(2026, 4, 1), end_date=None)
    session.add(meet)
    await session.flush()

    me = MeetEvent(meet_id=meet.id, event_id=event.id, event_number=1)
    session.add(me)
    await session.flush()

    athlete = Athlete(
        first_name="Leon", last_name="Marchand", gender="M",
        team_display="ASU Sun Devils", team_key="ASU",
    )
    session.add(athlete)
    await session.flush()

    return me.id, athlete.id


# --- Auth tests ---


@pytest.mark.asyncio
async def test_missing_api_key_returns_401(client: AsyncClient):
    resp = await client.post("/internal/v1/athletes/upsert", json={
        "first_name": "Test", "last_name": "Swimmer",
        "gender": "M", "team_display": "Test U", "team_key": "TST",
    })
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_wrong_api_key_returns_401(client: AsyncClient):
    resp = await client.post(
        "/internal/v1/athletes/upsert",
        headers={"X-API-Key": "wrong-key"},
        json={
            "first_name": "Test", "last_name": "Swimmer",
            "gender": "M", "team_display": "Test U", "team_key": "TST",
        },
    )
    assert resp.status_code == 401


# --- Athlete upsert tests ---


@pytest.mark.asyncio
async def test_upsert_athlete_create_then_unchanged(client: AsyncClient):
    payload = {
        "first_name": "Uniquename", "last_name": "Testswimmer",
        "gender": "M", "team_display": "Test Gators", "team_key": "TSTUF",
    }

    resp1 = await client.post("/internal/v1/athletes/upsert", headers=HEADERS, json=payload)
    assert resp1.status_code == 200
    data1 = resp1.json()
    assert data1["created"] is True
    athlete_id = data1["id"]

    resp2 = await client.post("/internal/v1/athletes/upsert", headers=HEADERS, json=payload)
    assert resp2.status_code == 200
    data2 = resp2.json()
    assert data2["id"] == athlete_id
    assert data2["created"] is False


# --- Entry upsert tests ---


@pytest.mark.asyncio
async def test_upsert_entry_same_hash_unchanged(
    client: AsyncClient, meet_event_and_athlete: tuple[int, int]
):
    me_id, ath_id = meet_event_and_athlete
    payload = {
        "meet_event_id": me_id, "athlete_id": ath_id,
        "seed_time_cs": 9850, "entry_status": "entered",
        "source_hash": "hash_a",
    }

    resp1 = await client.post("/internal/v1/entries/upsert", headers=HEADERS, json=payload)
    assert resp1.status_code == 200
    assert resp1.json()["action"] == "created"

    resp2 = await client.post("/internal/v1/entries/upsert", headers=HEADERS, json=payload)
    assert resp2.status_code == 200
    assert resp2.json()["action"] == "unchanged"
    assert resp2.json()["id"] == resp1.json()["id"]


@pytest.mark.asyncio
async def test_upsert_entry_different_hash_updates(
    client: AsyncClient, meet_event_and_athlete: tuple[int, int]
):
    me_id, ath_id = meet_event_and_athlete
    payload_v1 = {
        "meet_event_id": me_id, "athlete_id": ath_id,
        "seed_time_cs": 9850, "entry_status": "entered",
        "source_hash": "hash_v1",
    }
    payload_v2 = {
        "meet_event_id": me_id, "athlete_id": ath_id,
        "seed_time_cs": 9720, "entry_status": "entered",
        "source_hash": "hash_v2",
    }

    resp1 = await client.post("/internal/v1/entries/upsert", headers=HEADERS, json=payload_v1)
    assert resp1.json()["action"] == "created"

    resp2 = await client.post("/internal/v1/entries/upsert", headers=HEADERS, json=payload_v2)
    assert resp2.status_code == 200
    assert resp2.json()["action"] == "updated"
    assert resp2.json()["id"] == resp1.json()["id"]


@pytest.mark.asyncio
async def test_batch_entry_changed_seed_updates(
    client: AsyncClient, meet_event_and_athlete: tuple[int, int], session: AsyncSession
):
    me_id, ath_id = meet_event_and_athlete
    entry = {
        "meet_event_id": me_id, "athlete_id": ath_id,
        "seed_time_cs": 9850, "entry_status": "entered", "source_hash": "seed_9850",
    }
    resp1 = await client.post("/internal/v1/entries/batch", headers=HEADERS, json={"entries": [entry]})
    assert resp1.json()["created"] == 1

    corrected = {**entry, "seed_time_cs": 9799, "source_hash": "seed_9799"}
    resp2 = await client.post("/internal/v1/entries/batch", headers=HEADERS, json={"entries": [corrected]})
    assert resp2.status_code == 200
    assert resp2.json()["updated"] == 1

    row = (await session.execute(
        select(MeetEntry).where(MeetEntry.meet_event_id == me_id, MeetEntry.athlete_id == ath_id)
    )).scalar_one()
    assert row.seed_time_cs == 9799


# --- Result batch test ---


@pytest.mark.asyncio
async def test_batch_results(
    client: AsyncClient, meet_event_and_athlete: tuple[int, int], session: AsyncSession
):
    me_id, ath_id = meet_event_and_athlete

    ath2 = Athlete(
        first_name="Ryan", last_name="Murphy", gender="M",
        team_display="Cal Bears", team_key="CAL",
    )
    ath3 = Athlete(
        first_name="Luke", last_name="Hobson", gender="M",
        team_display="Texas Longhorns", team_key="TEX",
    )
    session.add_all([ath2, ath3])
    await session.flush()

    payload = {
        "results": [
            {
                "meet_event_id": me_id, "athlete_id": ath_id,
                "final_time_cs": 9712, "place": 1,
                "result_status": "official", "source_type": "pdf",
                "source_uri": "s3://results/im200.pdf", "source_hash": "batch_a",
            },
            {
                "meet_event_id": me_id, "athlete_id": ath2.id,
                "final_time_cs": 9801, "place": 2,
                "result_status": "official", "source_type": "pdf",
                "source_uri": "s3://results/im200.pdf", "source_hash": "batch_b",
            },
            {
                "meet_event_id": me_id, "athlete_id": ath3.id,
                "final_time_cs": 9899, "place": 3,
                "result_status": "official", "source_type": "pdf",
                "source_uri": "s3://results/im200.pdf", "source_hash": "batch_c",
            },
        ]
    }

    resp = await client.post("/internal/v1/results/batch", headers=HEADERS, json=payload)
    assert resp.status_code == 200
    data = resp.json()
    assert data["created"] == 3
    assert data["updated"] == 0
    assert data["unchanged"] == 0
    assert data["total"] == 3


# --- Validation tests ---


@pytest.mark.asyncio
async def test_invalid_result_status_returns_422(
    client: AsyncClient, meet_event_and_athlete: tuple[int, int]
):
    me_id, ath_id = meet_event_and_athlete
    payload = {
        "meet_event_id": me_id, "athlete_id": ath_id,
        "final_time_cs": 5000, "place": 1,
        "result_status": "INVALID_STATUS", "source_type": "pdf",
        "source_uri": "s3://test.pdf", "source_hash": "val_hash",
    }
    resp = await client.post("/internal/v1/results/upsert", headers=HEADERS, json=payload)
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_negative_time_returns_422(
    client: AsyncClient, meet_event_and_athlete: tuple[int, int]
):
    me_id, ath_id = meet_event_and_athlete
    payload = {
        "meet_event_id": me_id, "athlete_id": ath_id,
        "seed_time_cs": -100, "entry_status": "entered",
        "source_hash": "neg_hash",
    }
    resp = await client.post("/internal/v1/entries/upsert", headers=HEADERS, json=payload)
    assert resp.status_code == 422


# --- Meet upsert tests ---


MEET_UPSERT_PAYLOAD = {
    "name": "Meet Upsert Test Meet",
    "gender": "M",
    "start_date": "2026-03-25",
    "end_date": "2026-03-28",
    "events": [
        {"event_number": 1, "name": "1650 Freestyle", "stroke": "freestyle", "distance": 1650},
        {"event_number": 5, "name": "400 Individual Medley", "stroke": "IM", "distance": 400},
    ],
}


@pytest.mark.asyncio
async def test_upsert_meet_creates_meet_and_events(
    client: AsyncClient, session: AsyncSession
):
    resp = await client.post(
        "/internal/v1/meets/upsert", headers=HEADERS, json=MEET_UPSERT_PAYLOAD
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["created"] is True
    assert [ev["event_number"] for ev in data["events"]] == [1, 5]

    meet = await session.get(Meet, data["meet_id"])
    assert meet is not None
    assert meet.start_date == date(2026, 3, 25)
    me = await session.get(MeetEvent, data["events"][1]["meet_event_id"])
    assert me.meet_id == data["meet_id"]
    event = await session.get(Event, me.event_id)
    assert (event.name, event.stroke, event.distance, event.gender) == (
        "400 Individual Medley", "IM", 400, "M",
    )


@pytest.mark.asyncio
async def test_upsert_meet_is_idempotent(client: AsyncClient):
    resp1 = await client.post(
        "/internal/v1/meets/upsert", headers=HEADERS, json=MEET_UPSERT_PAYLOAD
    )
    resp2 = await client.post(
        "/internal/v1/meets/upsert", headers=HEADERS, json=MEET_UPSERT_PAYLOAD
    )
    assert resp2.status_code == 200
    data1, data2 = resp1.json(), resp2.json()
    assert data2["created"] is False
    assert data2["meet_id"] == data1["meet_id"]
    assert data2["events"] == data1["events"]


@pytest.mark.asyncio
async def test_upsert_meet_bad_gender_returns_422(client: AsyncClient):
    payload = {**MEET_UPSERT_PAYLOAD, "gender": "X"}
    resp = await client.post("/internal/v1/meets/upsert", headers=HEADERS, json=payload)
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_upsert_meet_missing_api_key_returns_401(client: AsyncClient):
    resp = await client.post("/internal/v1/meets/upsert", json=MEET_UPSERT_PAYLOAD)
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_upsert_meet_bad_stroke_returns_422(client: AsyncClient):
    payload = {
        **MEET_UPSERT_PAYLOAD,
        "events": [
            {"event_number": 2, "name": "200 Sidestroke", "stroke": "sidestroke", "distance": 200},
        ],
    }
    resp = await client.post("/internal/v1/meets/upsert", headers=HEADERS, json=payload)
    assert resp.status_code == 422


# --- Partial batch failure tests ---


def _entry(me_id: int, ath_id: int, source_hash: str) -> dict:
    return {
        "meet_event_id": me_id, "athlete_id": ath_id,
        "seed_time_cs": 9850, "entry_status": "entered", "source_hash": source_hash,
    }


def _result(me_id: int, ath_id: int, source_hash: str) -> dict:
    return {
        "meet_event_id": me_id, "athlete_id": ath_id,
        "final_time_cs": 9712, "place": 1,
        "result_status": "official", "source_type": "pdf",
        "source_uri": "s3://results/im200.pdf", "source_hash": source_hash,
    }


async def _entry_count(session: AsyncSession, me_id: int) -> int:
    rows = await session.execute(select(MeetEntry.id).where(MeetEntry.meet_event_id == me_id))
    return len(rows.all())


@pytest.mark.asyncio
async def test_entry_batch_applies_good_rows_and_reports_bad_fk(
    client: AsyncClient, meet_event_and_athlete: tuple[int, int], session: AsyncSession
):
    me_id, ath_id = meet_event_and_athlete
    ath2 = Athlete(
        first_name="Ryan", last_name="Murphy", gender="M",
        team_display="Cal", team_key="CALIFORNIA",
    )
    session.add(ath2)
    await session.flush()

    payload = {"entries": [
        _entry(me_id, ath_id, "p_a"),
        _entry(999_999_999, ath_id, "p_bad"),
        _entry(me_id, ath2.id, "p_b"),
    ]}
    resp = await client.post("/internal/v1/entries/batch", headers=HEADERS, json=payload)

    assert resp.status_code == 200
    data = resp.json()
    assert data["created"] == 2
    assert data["total"] == 3
    assert [e["index"] for e in data["errors"]] == [1]
    assert "meet_event_id=999999999" in data["errors"][0]["detail"]
    assert await _entry_count(session, me_id) == 2


@pytest.mark.asyncio
async def test_entry_batch_all_bad_creates_nothing(
    client: AsyncClient, meet_event_and_athlete: tuple[int, int], session: AsyncSession
):
    me_id, ath_id = meet_event_and_athlete
    payload = {"entries": [
        _entry(999_999_998, ath_id, "ab_1"),
        _entry(999_999_999, ath_id, "ab_2"),
    ]}
    resp = await client.post("/internal/v1/entries/batch", headers=HEADERS, json=payload)

    assert resp.status_code == 200
    data = resp.json()
    assert data["created"] == 0
    assert [e["index"] for e in data["errors"]] == [0, 1]
    assert await _entry_count(session, me_id) == 0


@pytest.mark.asyncio
async def test_entry_batch_reports_unknown_athlete(
    client: AsyncClient, meet_event_and_athlete: tuple[int, int]
):
    me_id, _ = meet_event_and_athlete
    payload = {"entries": [_entry(me_id, 999_999_999, "ua_1")]}
    resp = await client.post("/internal/v1/entries/batch", headers=HEADERS, json=payload)

    assert resp.status_code == 200
    assert resp.json()["errors"] == [
        {"index": 0, "detail": "athlete_id=999999999 does not exist"}
    ]


@pytest.mark.asyncio
async def test_result_batch_applies_good_rows_and_reports_bad_fk(
    client: AsyncClient, meet_event_and_athlete: tuple[int, int]
):
    me_id, ath_id = meet_event_and_athlete
    payload = {"results": [
        _result(999_999_999, ath_id, "r_bad"),
        _result(me_id, ath_id, "r_good"),
    ]}
    resp = await client.post("/internal/v1/results/batch", headers=HEADERS, json=payload)

    assert resp.status_code == 200
    data = resp.json()
    assert data["created"] == 1
    assert [e["index"] for e in data["errors"]] == [0]


@pytest.mark.asyncio
async def test_entry_batch_invalid_payload_still_422(
    client: AsyncClient, meet_event_and_athlete: tuple[int, int]
):
    me_id, ath_id = meet_event_and_athlete
    bad = {**_entry(me_id, ath_id, "inv"), "entry_status": "bogus"}
    resp = await client.post("/internal/v1/entries/batch", headers=HEADERS, json={"entries": [bad]})
    assert resp.status_code == 422


# --- Relay entry batch tests ---


@pytest_asyncio.fixture
async def relay_meet_event(session: AsyncSession) -> int:
    event = Event(
        name="200 Medley Relay", stroke="medley", distance=200, gender="M", is_relay=True
    )
    meet = Meet(name="Relay Ingestion Meet", start_date=date(2026, 4, 1), end_date=None)
    session.add_all([event, meet])
    await session.flush()
    me = MeetEvent(meet_id=meet.id, event_id=event.id, event_number=2)
    session.add(me)
    await session.flush()
    return me.id


def _relay(me_id: int, team_key: str, seed_time_cs: int | None, source_hash: str) -> dict:
    return {
        "meet_event_id": me_id, "team_key": team_key, "team_display": team_key.title(),
        "seed_time_cs": seed_time_cs, "entry_status": "entered", "source_hash": source_hash,
    }


@pytest.mark.asyncio
async def test_relay_batch_creates_then_unchanged(
    client: AsyncClient, relay_meet_event: int, session: AsyncSession
):
    payload = {"relay_entries": [
        _relay(relay_meet_event, "FLORIDA", 8190, "rf_1"),
        _relay(relay_meet_event, "TEXAS", None, "rt_1"),
    ]}
    resp1 = await client.post("/internal/v1/relay-entries/batch", headers=HEADERS, json=payload)
    assert resp1.status_code == 200
    assert resp1.json() == {
        "created": 2, "updated": 0, "unchanged": 0, "total": 2, "errors": [],
    }

    resp2 = await client.post("/internal/v1/relay-entries/batch", headers=HEADERS, json=payload)
    assert resp2.json()["unchanged"] == 2
    assert resp2.json()["created"] == 0

    rows = (await session.execute(
        select(RelayEntry).where(RelayEntry.meet_event_id == relay_meet_event)
    )).scalars().all()
    assert {(r.team_key, r.seed_time_cs) for r in rows} == {("FLORIDA", 8190), ("TEXAS", None)}


@pytest.mark.asyncio
async def test_relay_batch_changed_hash_updates_seed(
    client: AsyncClient, relay_meet_event: int, session: AsyncSession
):
    await client.post("/internal/v1/relay-entries/batch", headers=HEADERS, json={
        "relay_entries": [_relay(relay_meet_event, "FLORIDA", 8190, "rf_1")],
    })
    resp = await client.post("/internal/v1/relay-entries/batch", headers=HEADERS, json={
        "relay_entries": [_relay(relay_meet_event, "FLORIDA", 8150, "rf_2")],
    })
    assert resp.json()["updated"] == 1

    row = (await session.execute(
        select(RelayEntry).where(RelayEntry.meet_event_id == relay_meet_event)
    )).scalar_one()
    assert row.seed_time_cs == 8150
    assert row.source_hash == "rf_2"


@pytest.mark.asyncio
async def test_relay_batch_reports_bad_meet_event_and_applies_good_rows(
    client: AsyncClient, relay_meet_event: int, session: AsyncSession
):
    resp = await client.post("/internal/v1/relay-entries/batch", headers=HEADERS, json={
        "relay_entries": [
            _relay(999_999_999, "FLORIDA", 8190, "bad"),
            _relay(relay_meet_event, "TEXAS", 8200, "good"),
        ],
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["created"] == 1
    assert data["errors"] == [{"index": 0, "detail": "meet_event_id=999999999 does not exist"}]
    rows = (await session.execute(
        select(RelayEntry.team_key).where(RelayEntry.meet_event_id == relay_meet_event)
    )).scalars().all()
    assert rows == ["TEXAS"]


@pytest.mark.asyncio
async def test_relay_batch_missing_api_key_returns_401(
    client: AsyncClient, relay_meet_event: int
):
    resp = await client.post("/internal/v1/relay-entries/batch", json={
        "relay_entries": [_relay(relay_meet_event, "FLORIDA", 8190, "rf_1")],
    })
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_relay_batch_negative_seed_returns_422(
    client: AsyncClient, relay_meet_event: int
):
    resp = await client.post("/internal/v1/relay-entries/batch", headers=HEADERS, json={
        "relay_entries": [_relay(relay_meet_event, "FLORIDA", -1, "neg")],
    })
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_upsert_meet_creates_relay_event(client: AsyncClient, session: AsyncSession):
    payload = {
        **MEET_UPSERT_PAYLOAD,
        "events": [
            {"event_number": 2, "name": "200 Medley Relay", "stroke": "medley",
             "distance": 200, "is_relay": True},
            {"event_number": 1, "name": "1650 Freestyle", "stroke": "freestyle", "distance": 1650},
        ],
    }
    resp = await client.post("/internal/v1/meets/upsert", headers=HEADERS, json=payload)
    assert resp.status_code == 200
    by_number = {ev["event_number"]: ev["meet_event_id"] for ev in resp.json()["events"]}

    relay_me = await session.get(MeetEvent, by_number[2])
    relay_event = await session.get(Event, relay_me.event_id)
    assert (relay_event.stroke, relay_event.distance, relay_event.is_relay) == ("medley", 200, True)
    swim_me = await session.get(MeetEvent, by_number[1])
    assert (await session.get(Event, swim_me.event_id)).is_relay is False
