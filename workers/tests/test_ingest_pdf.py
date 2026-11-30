"""Integration tests for the PDF ingestion worker.

Tests the full worker flow with mocked HTTP responses to verify:
- Correct API call sequence (event lookup → athlete upserts → batch calls)
- Payload structure matches ingestion API schemas
- Idempotent re-run produces unchanged counts
"""

import json
from datetime import date
from pathlib import Path

import httpx
import pytest

from workers.ingest_pdf import ingest_pdf, parse_args
from workers.parsers.models import ParsedRow

FIXTURE_PATH = Path(__file__).parent.parent / "fixtures" / "sample.pdf"

MEET_EVENTS_RESPONSE = {
    "meet_id": 1,
    "events": [
        {"event_number": i, "meet_event_id": 100 + i}
        for i in range(1, 21)
    ],
}


def _make_batch_response(
    total: int, created: int = 0, updated: int = 0, unchanged: int = 0,
    errors: list[dict] | None = None,
):
    return {
        "total": total, "created": created, "updated": updated, "unchanged": unchanged,
        "errors": errors or [],
    }


class FakeTransport(httpx.AsyncBaseTransport):
    """Mock transport that records requests and returns canned responses."""

    def __init__(self, *, first_run: bool = True):
        self.requests: list[tuple[str, str, dict | None]] = []
        self._athlete_counter = 0
        self._first_run = first_run

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        method = request.method

        body = None
        if request.content:
            body = json.loads(request.content)

        self.requests.append((method, url, body))

        if "/meets/upsert" in url and method == "POST":
            return httpx.Response(200, json={
                "meet_id": 7,
                "created": self._first_run,
                "events": [
                    {"event_number": ev["event_number"], "meet_event_id": 700 + ev["event_number"]}
                    for ev in body["events"]
                ],
            })

        if "/meets/" in url and "/events" in url and method == "GET":
            return httpx.Response(200, json=MEET_EVENTS_RESPONSE)

        if "/athletes/upsert" in url and method == "POST":
            self._athlete_counter += 1
            return httpx.Response(
                200,
                json={"id": self._athlete_counter, "created": self._first_run},
            )

        if "/entries/batch" in url and method == "POST":
            total = len(body["entries"])
            if self._first_run:
                return httpx.Response(200, json=_make_batch_response(total, created=total))
            return httpx.Response(200, json=_make_batch_response(total, unchanged=total))

        if "/results/batch" in url and method == "POST":
            total = len(body["results"])
            if self._first_run:
                return httpx.Response(200, json=_make_batch_response(total, created=total))
            return httpx.Response(200, json=_make_batch_response(total, unchanged=total))

        return httpx.Response(404, json={"detail": "Not found"})


@pytest.fixture
def first_run_transport():
    return FakeTransport(first_run=True)


@pytest.fixture
def second_run_transport():
    return FakeTransport(first_run=False)


@pytest.mark.asyncio
async def test_first_run_creates_entries_and_results(first_run_transport):
    client = httpx.AsyncClient(transport=first_run_transport)
    summary = await ingest_pdf(
        pdf_path=FIXTURE_PATH,
        meet_id=1,
        api_base="http://test",
        api_key="test-key",
        _client=client,
    )

    assert summary["parsed"] == 22
    assert summary["entries_created"] == 22
    assert summary["results_created"] == 22
    assert summary["entries_unchanged"] == 0
    assert summary["results_unchanged"] == 0
    assert summary["skipped_no_event"] == 0
    assert summary["athletes_resolved"] > 0


@pytest.mark.asyncio
async def test_second_run_all_unchanged(second_run_transport):
    client = httpx.AsyncClient(transport=second_run_transport)
    summary = await ingest_pdf(
        pdf_path=FIXTURE_PATH,
        meet_id=1,
        api_base="http://test",
        api_key="test-key",
        _client=client,
    )

    assert summary["parsed"] == 22
    assert summary["entries_created"] == 0
    assert summary["results_created"] == 0
    assert summary["entries_unchanged"] == 22
    assert summary["results_unchanged"] == 22


@pytest.mark.asyncio
async def test_event_lookup_called_once(first_run_transport):
    client = httpx.AsyncClient(transport=first_run_transport)
    await ingest_pdf(
        pdf_path=FIXTURE_PATH,
        meet_id=1,
        api_base="http://test",
        api_key="test-key",
        _client=client,
    )

    event_lookups = [r for r in first_run_transport.requests if "/events" in r[1] and r[0] == "GET"]
    assert len(event_lookups) == 1


@pytest.mark.asyncio
async def test_batch_payloads_have_correct_structure(first_run_transport):
    client = httpx.AsyncClient(transport=first_run_transport)
    await ingest_pdf(
        pdf_path=FIXTURE_PATH,
        meet_id=1,
        api_base="http://test",
        api_key="test-key",
        _client=client,
    )

    entry_batches = [r for r in first_run_transport.requests if "/entries/batch" in r[1]]
    assert len(entry_batches) >= 1
    entry_payload = entry_batches[0][2]
    assert "entries" in entry_payload
    first_entry = entry_payload["entries"][0]
    assert "meet_event_id" in first_entry
    assert "athlete_id" in first_entry
    assert "seed_time_cs" in first_entry
    assert "entry_status" in first_entry
    assert "source_hash" in first_entry

    result_batches = [r for r in first_run_transport.requests if "/results/batch" in r[1]]
    assert len(result_batches) >= 1
    result_payload = result_batches[0][2]
    assert "results" in result_payload
    first_result = result_payload["results"][0]
    assert "meet_event_id" in first_result
    assert "athlete_id" in first_result
    assert "final_time_cs" in first_result
    assert "result_status" in first_result
    assert "source_type" in first_result
    assert "source_uri" in first_result
    assert "source_hash" in first_result


@pytest.mark.asyncio
async def test_source_hash_is_stable():
    """Same input produces same hashes across runs; a changed time changes them."""
    from workers.ingest_pdf import _compute_entry_hash, _compute_source_hash

    h1 = _compute_source_hash(1, 1, "Caeleb", "Dressel", 1847, 1)
    h2 = _compute_source_hash(1, 1, "Caeleb", "Dressel", 1847, 1)
    h3 = _compute_source_hash(1, 1, "Caeleb", "Dressel", 1850, 1)

    assert h1 == h2
    assert h1 != h3

    e1 = _compute_entry_hash(1, 1, "Caeleb", "Dressel", 1860)
    e2 = _compute_entry_hash(1, 1, "Caeleb", "Dressel", 1860)
    e3 = _compute_entry_hash(1, 1, "Caeleb", "Dressel", 1870)

    assert e1 == e2
    assert e1 != e3


@pytest.mark.asyncio
async def test_changed_seed_changes_entry_hash_but_not_result_hash(monkeypatch):
    def _row(seed_cs: int) -> ParsedRow:
        return ParsedRow(
            event_number=1, event_name="50 Yard Freestyle",
            athlete_first_name="Caeleb", athlete_last_name="Dressel",
            team="Florida", gender="M",
            seed_time_cs=seed_cs, final_time_cs=1847, place=1,
        )

    async def _run(seed_cs: int) -> tuple[str, str]:
        transport = FakeTransport(first_run=True)
        monkeypatch.setattr("workers.ingest_pdf.parse_pdf_file", lambda path: [_row(seed_cs)])
        await ingest_pdf(
            pdf_path=FIXTURE_PATH, meet_id=1, api_base="http://test", api_key="test-key",
            _client=httpx.AsyncClient(transport=transport),
        )
        entry = next(r[2] for r in transport.requests if "/entries/batch" in r[1])["entries"][0]
        result = next(r[2] for r in transport.requests if "/results/batch" in r[1])["results"][0]
        return entry["source_hash"], result["source_hash"]

    entry_a, result_a = await _run(1860)
    entry_b, result_b = await _run(1855)

    assert entry_a != entry_b
    assert result_a == result_b


# --- Create mode (--meet-name) ---


def _psych_row(event_number: int, event_name: str, last: str, seed_cs: int, gender: str = "M") -> ParsedRow:
    return ParsedRow(
        event_number=event_number,
        event_name=event_name,
        athlete_first_name="Test",
        athlete_last_name=last,
        team="Air Force (M)",
        gender=gender,
        seed_time_cs=seed_cs,
    )


PSYCH_ROWS = [
    _psych_row(1, "1650 Freestyle", "Alpha", 87000),
    _psych_row(1, "1650 Freestyle", "Bravo", 87100),
    _psych_row(5, "400 Individual Medley", "Alpha", 22000),
]


async def _ingest_create(monkeypatch, transport, rows):
    monkeypatch.setattr("workers.ingest_pdf.parse_pdf_file", lambda path: rows)
    client = httpx.AsyncClient(transport=transport)
    return await ingest_pdf(
        pdf_path=FIXTURE_PATH,
        meet_id=None,
        api_base="http://test",
        api_key="test-key",
        meet_name="Test Meet",
        start_date=date(2026, 3, 25),
        end_date=date(2026, 3, 28),
        _client=client,
    )


@pytest.mark.asyncio
async def test_create_mode_upserts_meet_and_uses_its_mapping(monkeypatch, first_run_transport):
    summary = await _ingest_create(monkeypatch, first_run_transport, PSYCH_ROWS)

    upserts = [r for r in first_run_transport.requests if "/meets/upsert" in r[1]]
    assert len(upserts) == 1
    body = upserts[0][2]
    assert body["name"] == "Test Meet"
    assert body["gender"] == "M"
    assert body["start_date"] == "2026-03-25"
    assert body["events"] == [
        {"event_number": 1, "name": "1650 Freestyle", "stroke": "freestyle", "distance": 1650},
        {"event_number": 5, "name": "400 Individual Medley", "stroke": "IM", "distance": 400},
    ]
    assert not [r for r in first_run_transport.requests if r[0] == "GET"]

    entries = [e for r in first_run_transport.requests if "/entries/batch" in r[1] for e in r[2]["entries"]]
    assert {e["meet_event_id"] for e in entries} == {701, 705}

    athlete = next(r[2] for r in first_run_transport.requests if "/athletes/upsert" in r[1])
    assert athlete["team_key"] == "AIRFORCE"
    assert athlete["team_display"] == "Air Force"

    assert summary["meet_id"] == 7
    assert summary["meet_created"] == 1
    assert summary["entries_created"] == 3


@pytest.mark.asyncio
async def test_create_mode_mixed_genders_aborts(monkeypatch, first_run_transport):
    rows = PSYCH_ROWS + [_psych_row(1, "1650 Freestyle", "Charlie", 90000, gender="F")]
    summary = await _ingest_create(monkeypatch, first_run_transport, rows)

    assert first_run_transport.requests == []
    assert summary["entries"] == 0


@pytest.mark.asyncio
async def test_create_mode_skips_unknown_stroke(monkeypatch, first_run_transport):
    rows = PSYCH_ROWS + [_psych_row(2, "200 Medley Relay", "Delta", 8000)]
    summary = await _ingest_create(monkeypatch, first_run_transport, rows)

    body = next(r[2] for r in first_run_transport.requests if "/meets/upsert" in r[1])
    assert [ev["event_number"] for ev in body["events"]] == [1, 5]
    assert summary["skipped_no_event"] == 1
    assert summary["entries_created"] == 3


@pytest.mark.asyncio
async def test_create_mode_rerun_reports_not_created(monkeypatch, second_run_transport):
    summary = await _ingest_create(monkeypatch, second_run_transport, PSYCH_ROWS)

    assert summary["meet_created"] == 0
    assert summary["entries_unchanged"] == 3


class TestParseArgs:
    def test_meet_name_with_dates(self):
        args = parse_args([
            "--pdf", "x.pdf", "--meet-name", "M", "--start-date", "2026-03-25", "--end-date", "2026-03-28",
        ])
        assert args.meet_name == "M"
        assert args.meet_id is None
        assert args.start_date == date(2026, 3, 25)
        assert args.end_date == date(2026, 3, 28)

    def test_requires_meet_name_or_id(self):
        with pytest.raises(SystemExit):
            parse_args(["--pdf", "x.pdf"])

    def test_rejects_both_meet_name_and_id(self):
        with pytest.raises(SystemExit):
            parse_args(["--pdf", "x.pdf", "--meet-id", "1", "--meet-name", "M", "--start-date", "2026-03-25"])

    def test_meet_name_requires_start_date(self):
        with pytest.raises(SystemExit):
            parse_args(["--pdf", "x.pdf", "--meet-name", "M"])

    def test_bad_date_rejected(self):
        with pytest.raises(SystemExit):
            parse_args(["--pdf", "x.pdf", "--meet-name", "M", "--start-date", "March 25"])


# --- Partial batch failure ---


class RejectingTransport(FakeTransport):
    """Rejects the first entry batch with 422 and reports one row error in the next."""

    def __init__(self):
        super().__init__(first_run=True)
        self.entry_batches = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if "/entries/batch" not in str(request.url):
            return await super().handle_async_request(request)
        body = json.loads(request.content)
        self.requests.append((request.method, str(request.url), body))
        self.entry_batches += 1
        total = len(body["entries"])
        if self.entry_batches == 1:
            return httpx.Response(422, json={"detail": "bad batch"})
        return httpx.Response(200, json=_make_batch_response(
            total, created=total - 1,
            errors=[{"index": 0, "detail": "meet_event_id=1 does not exist"}],
        ))


def _many_rows(n: int) -> list[ParsedRow]:
    return [_psych_row(1, "1650 Freestyle", f"Swimmer{i}", 87000 + i) for i in range(n)]


@pytest.mark.asyncio
async def test_rejected_batch_is_skipped_and_later_batches_sent(monkeypatch):
    transport = RejectingTransport()
    monkeypatch.setattr("workers.ingest_pdf.parse_pdf_file", lambda path: _many_rows(150))
    summary = await ingest_pdf(
        pdf_path=FIXTURE_PATH, meet_id=1, api_base="http://test", api_key="test-key",
        _client=httpx.AsyncClient(transport=transport),
    )

    assert transport.entry_batches == 2
    assert summary["entries_created"] == 49
    assert summary["entries_errors"] == 100 + 1


@pytest.mark.asyncio
async def test_row_errors_counted_without_crash(monkeypatch):
    transport = RejectingTransport()
    transport.entry_batches = 1  # skip the 422 path
    monkeypatch.setattr("workers.ingest_pdf.parse_pdf_file", lambda path: _many_rows(3))
    summary = await ingest_pdf(
        pdf_path=FIXTURE_PATH, meet_id=1, api_base="http://test", api_key="test-key",
        _client=httpx.AsyncClient(transport=transport),
    )

    assert summary["entries_created"] == 2
    assert summary["entries_errors"] == 1


@pytest.mark.asyncio
async def test_clean_run_reports_zero_errors(first_run_transport):
    summary = await ingest_pdf(
        pdf_path=FIXTURE_PATH, meet_id=1, api_base="http://test", api_key="test-key",
        _client=httpx.AsyncClient(transport=first_run_transport),
    )

    assert summary["entries_errors"] == 0
    assert summary["results_errors"] == 0


@pytest.mark.asyncio
async def test_server_error_still_raises_after_retries(monkeypatch):
    class ServerErrorTransport(FakeTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            if "/entries/batch" in str(request.url):
                return httpx.Response(503)
            return await super().handle_async_request(request)

    monkeypatch.setattr("workers.ingest_pdf.BACKOFF_BASE", 0)
    monkeypatch.setattr("workers.ingest_pdf.parse_pdf_file", lambda path: _many_rows(1))
    with pytest.raises(RuntimeError, match="retries exhausted"):
        await ingest_pdf(
            pdf_path=FIXTURE_PATH, meet_id=1, api_base="http://test", api_key="test-key",
            _client=httpx.AsyncClient(transport=ServerErrorTransport()),
        )
