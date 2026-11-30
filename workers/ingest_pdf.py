"""PDF meet-results ingestion worker.

Standalone CLI worker that parses an NCAA-style meet results PDF and posts
structured data to the internal ingestion API. Communicates with the backend
exclusively over HTTP — no direct database access.

Usage:
    # Existing meet
    python -m workers.ingest_pdf \
        --pdf workers/fixtures/sample.pdf \
        --meet-id 1 \
        --api-base http://localhost:8000 \
        --api-key dev-ingest-key

    # Create (or reuse) the meet and its events from a psych sheet
    python -m workers.ingest_pdf \
        --pdf workers/fixtures/local/2026ncaaD1men.pdf \
        --meet-name "2026 NCAA D1 Men" \
        --start-date 2026-03-25 --end-date 2026-03-28

Environment variables (override CLI flags):
    INGESTION_API_KEY   - API key for internal endpoints
    API_BASE_URL        - Base URL for the FastAPI backend

Supported PDF format:
    NCAA Division I psych sheet / results (text-extractable).
    See workers/parsers/ncaa_results.py for format documentation.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import logging
import os
import re
import sys
from datetime import date
from pathlib import Path

import httpx

from workers.parsers.models import ParsedRow
from workers.parsers.ncaa_psych_sheet import parse_event_name
from workers.parsers.ncaa_results import parse_pdf_file

logger = logging.getLogger("workers.ingest_pdf")

MAX_RETRIES = 4
BACKOFF_BASE = 0.5
BATCH_SIZE = 100


def _compute_source_hash(
    meet_id: int, event_number: int, first_name: str, last_name: str,
    final_time_cs: int | None, place: int | None,
) -> str:
    """Stable hash from row identity fields for idempotent ingestion."""
    payload = f"{meet_id}:{event_number}:{first_name.lower()}:{last_name.lower()}:{final_time_cs}:{place}"
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def _compute_entry_hash(
    meet_id: int, event_number: int, first_name: str, last_name: str,
    seed_time_cs: int | None,
) -> str:
    """Entry hash includes the seed time so a corrected psych sheet updates it."""
    payload = f"entry:{meet_id}:{event_number}:{first_name.lower()}:{last_name.lower()}:{seed_time_cs}"
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


async def _request_with_retry(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    **kwargs,
) -> httpx.Response:
    """HTTP request with exponential backoff on 5xx / network errors."""
    last_exc: Exception | None = None
    for attempt in range(MAX_RETRIES + 1):
        try:
            resp = await client.request(method, url, **kwargs)
            if resp.status_code < 500:
                return resp
            last_exc = httpx.HTTPStatusError(
                f"Server error {resp.status_code}",
                request=resp.request,
                response=resp,
            )
        except (httpx.ConnectError, httpx.ReadTimeout, httpx.WriteTimeout) as exc:
            last_exc = exc

        if attempt < MAX_RETRIES:
            delay = BACKOFF_BASE * (2 ** attempt)
            logger.warning(
                "Retry %d/%d after %.1fs (error: %s)",
                attempt + 1, MAX_RETRIES, delay, last_exc,
            )
            await asyncio.sleep(delay)

    raise RuntimeError(f"All retries exhausted: {last_exc}") from last_exc


async def _fetch_event_mapping(
    client: httpx.AsyncClient, api_base: str, meet_id: int
) -> dict[int, int]:
    """Fetch event_number → meet_event_id mapping in one request."""
    resp = await _request_with_retry(
        client, "GET", f"{api_base}/internal/v1/meets/{meet_id}/events"
    )
    resp.raise_for_status()
    data = resp.json()
    return {ev["event_number"]: ev["meet_event_id"] for ev in data["events"]}


async def _upsert_meet(
    client: httpx.AsyncClient,
    api_base: str,
    rows: list[ParsedRow],
    gender: str,
    meet_name: str,
    start_date: date,
    end_date: date | None,
) -> tuple[int, bool, dict[int, int]]:
    """Create or reuse the meet and its events. Returns (meet_id, created, event map)."""
    event_names: dict[int, str] = {}
    for row in rows:
        event_names.setdefault(row.event_number, row.event_name)

    events: list[dict] = []
    for event_number, name in sorted(event_names.items()):
        parsed = parse_event_name(name)
        if parsed is None:
            logger.warning(
                "Skipping event %d: cannot parse distance/stroke from %r",
                event_number, name,
            )
            continue
        distance, stroke = parsed
        events.append({
            "event_number": event_number,
            "name": name,
            "stroke": stroke,
            "distance": distance,
        })

    payload = {
        "name": meet_name,
        "gender": gender,
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat() if end_date else None,
        "events": events,
    }
    resp = await _request_with_retry(
        client, "POST", f"{api_base}/internal/v1/meets/upsert", json=payload
    )
    resp.raise_for_status()
    data = resp.json()
    event_map = {ev["event_number"]: ev["meet_event_id"] for ev in data["events"]}
    return data["meet_id"], data["created"], event_map


async def _upsert_athlete(
    client: httpx.AsyncClient, api_base: str, row: ParsedRow, team_key: str,
) -> int:
    """Upsert a single athlete and return their ID."""
    payload = {
        "first_name": row.athlete_first_name,
        "last_name": row.athlete_last_name,
        "gender": row.gender,
        "team_display": team_display(row.team),
        "team_key": team_key,
    }
    resp = await _request_with_retry(
        client, "POST", f"{api_base}/internal/v1/athletes/upsert", json=payload
    )
    resp.raise_for_status()
    return resp.json()["id"]


GENDER_SUFFIX_RE = re.compile(r"\s*\((?:M|W)\)\s*$")
NON_ALNUM_RE = re.compile(r"[^A-Z0-9]")

# Normalized spelling variant -> canonical team_key.
TEAM_KEY_ALIASES: dict[str, str] = {
    "USC": "SOUTHERNCALI",
}


def team_display(team: str) -> str:
    """Printed team name without the (M)/(W) suffix."""
    return GENDER_SUFFIX_RE.sub("", team).strip()


def derive_team_key(team: str) -> str:
    """Normalize a printed team name to a stable key: `Arizona St` -> `ARIZONAST`."""
    key = NON_ALNUM_RE.sub("", team_display(team).upper())
    return TEAM_KEY_ALIASES.get(key, key)


async def ingest_pdf(
    pdf_path: Path,
    meet_id: int | None,
    api_base: str,
    api_key: str,
    *,
    meet_name: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    _client: httpx.AsyncClient | None = None,
) -> dict[str, int]:
    """Main ingestion orchestration. Returns counts dict.

    With `meet_name` (create mode) the meet and its events are created from the
    PDF; otherwise rows are loaded into the existing `meet_id`.
    """
    rows = parse_pdf_file(pdf_path)
    if not rows:
        logger.warning("No rows parsed from %s", pdf_path)
        return {"parsed": 0, "skipped_no_event": 0, "entries": 0, "results": 0}

    logger.info("Parsed %d rows from %s", len(rows), pdf_path)

    genders = {row.gender for row in rows}
    if meet_name is not None and len(genders) != 1:
        logger.error(
            "Create mode needs a single-gender PDF; found genders %s in %s",
            sorted(genders), pdf_path,
        )
        return {"parsed": len(rows), "skipped_no_event": 0, "entries": 0, "results": 0}

    headers = {"X-API-Key": api_key}
    source_uri = str(pdf_path.resolve())

    async def _run(client: httpx.AsyncClient) -> dict[str, int]:
        meet_info: dict[str, int] = {}
        if meet_name is not None:
            resolved_meet_id, created, event_map = await _upsert_meet(
                client, api_base, rows, genders.pop(), meet_name, start_date, end_date,
            )
            meet_info = {"meet_id": resolved_meet_id, "meet_created": int(created)}
            logger.info(
                "Meet %r -> meet_id=%d (created=%s, %d events)",
                meet_name, resolved_meet_id, created, len(event_map),
            )
        else:
            resolved_meet_id = meet_id
            event_map = await _fetch_event_mapping(client, api_base, meet_id)
            logger.info("Loaded %d event mappings for meet_id=%d", len(event_map), meet_id)

        athlete_cache: dict[tuple[str, str, str], int] = {}
        skipped_no_event = 0

        entry_payloads: list[dict] = []
        result_payloads: list[dict] = []

        for row in rows:
            meet_event_id = event_map.get(row.event_number)
            if meet_event_id is None:
                logger.debug(
                    "Skipping row: event_number=%d not in meet_id=%d",
                    row.event_number, resolved_meet_id,
                )
                skipped_no_event += 1
                continue

            team_key = derive_team_key(row.team)
            cache_key = (
                row.athlete_first_name.lower(),
                row.athlete_last_name.lower(),
                team_key,
            )

            if cache_key not in athlete_cache:
                athlete_id = await _upsert_athlete(client, api_base, row, team_key)
                athlete_cache[cache_key] = athlete_id
            else:
                athlete_id = athlete_cache[cache_key]

            source_hash = _compute_source_hash(
                resolved_meet_id, row.event_number,
                row.athlete_first_name, row.athlete_last_name,
                row.final_time_cs, row.place,
            )

            if row.seed_time_cs is not None:
                entry_payloads.append({
                    "meet_event_id": meet_event_id,
                    "athlete_id": athlete_id,
                    "seed_time_cs": row.seed_time_cs,
                    "entry_status": "entered",
                    "source_hash": _compute_entry_hash(
                        resolved_meet_id, row.event_number,
                        row.athlete_first_name, row.athlete_last_name,
                        row.seed_time_cs,
                    ),
                })

            if row.final_time_cs is not None or row.result_status != "official":
                result_payloads.append({
                    "meet_event_id": meet_event_id,
                    "athlete_id": athlete_id,
                    "final_time_cs": row.final_time_cs,
                    "place": row.place,
                    "result_status": row.result_status,
                    "source_type": "pdf",
                    "source_uri": source_uri,
                    "source_hash": source_hash,
                })

        entry_counts = {"created": 0, "updated": 0, "unchanged": 0, "errors": 0}
        for i in range(0, len(entry_payloads), BATCH_SIZE):
            batch = entry_payloads[i : i + BATCH_SIZE]
            resp = await _request_with_retry(
                client, "POST",
                f"{api_base}/internal/v1/entries/batch",
                json={"entries": batch},
            )
            if resp.is_client_error:
                logger.error(
                    "Entry batch at offset %d rejected (%d), skipping %d rows: %s",
                    i, resp.status_code, len(batch), resp.text[:500],
                )
                entry_counts["errors"] += len(batch)
                continue
            resp.raise_for_status()
            data = resp.json()
            for key in ("created", "updated", "unchanged"):
                entry_counts[key] += data[key]
            for err in data["errors"]:
                logger.warning(
                    "Entry row %d failed: %s", i + err["index"], err["detail"]
                )
            entry_counts["errors"] += len(data["errors"])

        result_counts = {"created": 0, "updated": 0, "unchanged": 0, "errors": 0}
        for i in range(0, len(result_payloads), BATCH_SIZE):
            batch = result_payloads[i : i + BATCH_SIZE]
            resp = await _request_with_retry(
                client, "POST",
                f"{api_base}/internal/v1/results/batch",
                json={"results": batch},
            )
            if resp.is_client_error:
                logger.error(
                    "Result batch at offset %d rejected (%d), skipping %d rows: %s",
                    i, resp.status_code, len(batch), resp.text[:500],
                )
                result_counts["errors"] += len(batch)
                continue
            resp.raise_for_status()
            data = resp.json()
            for key in ("created", "updated", "unchanged"):
                result_counts[key] += data[key]
            for err in data["errors"]:
                logger.warning(
                    "Result row %d failed: %s", i + err["index"], err["detail"]
                )
            result_counts["errors"] += len(data["errors"])

        return {
            **meet_info,
            "parsed": len(rows),
            "skipped_no_event": skipped_no_event,
            "athletes_resolved": len(athlete_cache),
            "entries_created": entry_counts["created"],
            "entries_updated": entry_counts["updated"],
            "entries_unchanged": entry_counts["unchanged"],
            "entries_errors": entry_counts["errors"],
            "results_created": result_counts["created"],
            "results_updated": result_counts["updated"],
            "results_unchanged": result_counts["unchanged"],
            "results_errors": result_counts["errors"],
        }

    if _client is not None:
        return await _run(_client)

    async with httpx.AsyncClient(headers=headers, timeout=30.0) as client:
        return await _run(client)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Ingest NCAA meet results from a PDF into the fantasy swimming API."
    )
    parser.add_argument(
        "--pdf", type=Path, required=True, help="Path to the PDF file to parse"
    )
    meet_group = parser.add_mutually_exclusive_group(required=True)
    meet_group.add_argument(
        "--meet-id", type=int, help="Existing meet ID to load rows into"
    )
    meet_group.add_argument(
        "--meet-name", help="Create (or reuse) a meet with this name from the PDF"
    )
    parser.add_argument(
        "--start-date", type=date.fromisoformat,
        help="Meet start date, YYYY-MM-DD (required with --meet-name)",
    )
    parser.add_argument(
        "--end-date", type=date.fromisoformat,
        help="Meet end date, YYYY-MM-DD (optional, with --meet-name)",
    )
    parser.add_argument(
        "--api-base",
        default=os.environ.get("API_BASE_URL", "http://localhost:8000"),
        help="Base URL of the ingestion API (default: $API_BASE_URL or localhost:8000)",
    )
    parser.add_argument(
        "--api-key",
        default=os.environ.get("INGESTION_API_KEY", "dev-ingest-key"),
        help="API key for internal endpoints (default: $INGESTION_API_KEY)",
    )
    parser.add_argument(
        "--verbose", "-v", action="store_true", help="Enable debug logging"
    )
    args = parser.parse_args(argv)
    if args.meet_name is not None and args.start_date is None:
        parser.error("--start-date is required with --meet-name")
    return args


async def main(args: argparse.Namespace) -> None:
    if not args.pdf.exists():
        logger.error("PDF file not found: %s", args.pdf)
        sys.exit(1)

    summary = await ingest_pdf(
        args.pdf, args.meet_id, args.api_base, args.api_key,
        meet_name=args.meet_name,
        start_date=args.start_date,
        end_date=args.end_date,
    )

    print("\n=== Ingestion Summary ===")
    for key, value in summary.items():
        print(f"  {key}: {value}")


if __name__ == "__main__":
    args = parse_args()
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    asyncio.run(main(args))
