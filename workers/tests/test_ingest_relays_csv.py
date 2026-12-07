"""Tests for the manual relay CSV worker, using a mocked HTTP transport."""

import json
from pathlib import Path

import httpx
import pytest

from workers.ingest_relays_csv import (
    ingest_relays_csv,
    parse_relay_event_name,
    read_relay_csv,
)

FIXTURE_PATH = Path(__file__).parent.parent / "fixtures" / "relays_example.csv"

MEET = {
    "id": 7, "name": "2026 NCAA D1 Men", "start_date": "2026-03-25",
    "end_date": "2026-03-28", "event_count": 13,
}
MEET_EVENTS = [
    {"event_number": 1, "event_name": "1650 Freestyle", "gender": "M", "entry_count": 30},
    {"event_number": 4, "event_name": "100 Butterfly", "gender": "M", "entry_count": 40},
]


class FakeTransport(httpx.AsyncBaseTransport):
    """Records requests and answers like the backend would."""

    def __init__(
        self, *, first_run: bool = True, meet_events: list[dict] | None = None,
        reject_batches: bool = False,
    ):
        self.requests: list[tuple[str, str, dict | None]] = []
        self._first_run = first_run
        self._meet_events = MEET_EVENTS if meet_events is None else meet_events
        self._reject_batches = reject_batches

    def bodies(self, path: str) -> list[dict]:
        return [body for _m, url, body in self.requests if path in url]

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        body = json.loads(request.content) if request.content else None
        self.requests.append((request.method, url, body))

        if request.method == "GET" and url.endswith("/api/v1/meets/7"):
            return httpx.Response(200, json=MEET)
        if request.method == "GET" and url.endswith("/api/v1/meets/7/events"):
            return httpx.Response(200, json=self._meet_events)
        if request.method == "POST" and url.endswith("/internal/v1/meets/upsert"):
            return httpx.Response(200, json={
                "meet_id": 7,
                "created": False,
                "events": [
                    {"event_number": ev["event_number"], "meet_event_id": 700 + ev["event_number"]}
                    for ev in body["events"]
                ],
            })
        if request.method == "POST" and url.endswith("/internal/v1/relay-entries/batch"):
            if self._reject_batches:
                return httpx.Response(422, json={"detail": "bad batch"})
            total = len(body["relay_entries"])
            key = "created" if self._first_run else "unchanged"
            counts = {"created": 0, "updated": 0, "unchanged": 0, key: total}
            return httpx.Response(200, json={**counts, "total": total, "errors": []})
        return httpx.Response(404, json={"detail": "Not found"})


async def _run(transport: FakeTransport, csv_path: Path = FIXTURE_PATH) -> dict[str, int]:
    async with httpx.AsyncClient(transport=transport) as client:
        return await ingest_relays_csv(
            csv_path, 7, "http://test", "key", _client=client
        )


def test_parse_relay_event_name():
    assert parse_relay_event_name("200 Medley Relay") == (200, "medley")
    assert parse_relay_event_name("800 Freestyle Relay") == (800, "freestyle")
    assert parse_relay_event_name("100 Butterfly") is None
    assert parse_relay_event_name("200 Backstroke Relay") is None


def test_read_relay_csv_parses_times_and_blank_seed():
    rows = read_relay_csv(FIXTURE_PATH)
    assert len(rows) == 15
    assert rows[0].event_number == 2
    assert rows[0].seed_time_cs == 8190
    assert rows[-1].team == "California"
    assert rows[-1].seed_time_cs is None


@pytest.mark.asyncio
async def test_first_run_creates_relay_events_and_entries():
    transport = FakeTransport(first_run=True)
    summary = await _run(transport)

    assert summary["relay_events"] == 5
    assert summary["relay_entries_created"] == 15
    assert summary["relay_entries_errors"] == 0

    [meet_payload] = transport.bodies("/internal/v1/meets/upsert")
    assert (meet_payload["name"], meet_payload["gender"]) == ("2026 NCAA D1 Men", "M")
    assert meet_payload["start_date"] == "2026-03-25"
    assert meet_payload["events"][0] == {
        "event_number": 2, "name": "200 Medley Relay", "stroke": "medley",
        "distance": 200, "is_relay": True,
    }
    assert {ev["stroke"] for ev in meet_payload["events"]} == {"medley", "freestyle"}

    [batch] = transport.bodies("/relay-entries/batch")
    entries = batch["relay_entries"]
    assert entries[0]["meet_event_id"] == 702
    assert entries[0]["team_key"] == "FLORIDA"
    assert entries[0]["seed_time_cs"] == 8190
    assert {e["team_key"] for e in entries} >= {"ARIZONAST", "TEXASAM"}
    assert next(e for e in entries if e["team_key"] == "TEXASAM")["team_display"] == "Texas A&M"


@pytest.mark.asyncio
async def test_rerun_sends_same_hashes_and_reports_unchanged():
    first, second = FakeTransport(first_run=True), FakeTransport(first_run=False)
    await _run(first)
    summary = await _run(second)

    assert summary["relay_entries_unchanged"] == 15
    assert summary["relay_entries_created"] == 0
    assert _hashes(first) == _hashes(second)


def _hashes(transport: FakeTransport) -> list[str]:
    [batch] = transport.bodies("/relay-entries/batch")
    return [e["source_hash"] for e in batch["relay_entries"]]


@pytest.mark.asyncio
async def test_unknown_relay_name_is_skipped(tmp_path: Path):
    csv_path = tmp_path / "relays.csv"
    csv_path.write_text(
        "event_number,event_name,team,seed_time\n"
        "2,200 Medley Relay,Florida,1:21.90\n"
        "3,1 Meter Diving,Florida,350.00\n"
    )
    transport = FakeTransport()
    summary = await _run(transport, csv_path)

    [meet_payload] = transport.bodies("/internal/v1/meets/upsert")
    assert [ev["event_number"] for ev in meet_payload["events"]] == [2]
    assert summary["skipped_no_event"] == 1
    assert summary["relay_entries_created"] == 1


@pytest.mark.asyncio
async def test_meet_without_events_aborts_before_writing():
    transport = FakeTransport(meet_events=[])
    summary = await _run(transport)

    assert summary == {"parsed": 15, "relay_entries": 0}
    assert transport.bodies("/internal/v1/meets/upsert") == []
    assert transport.bodies("/relay-entries/batch") == []


@pytest.mark.asyncio
async def test_rejected_batch_is_counted_without_crash():
    transport = FakeTransport(reject_batches=True)
    summary = await _run(transport)

    assert summary["relay_entries_errors"] == 15
    assert summary["relay_entries_created"] == 0
