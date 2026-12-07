"""Manual relay-entry ingestion from a CSV.

Stand-in until the relay psych-sheet PDF parser exists (T9). Loads relay
entries into an existing meet, creating any missing relay events first.
Communicates with the backend exclusively over HTTP.

Usage:
    python -m workers.ingest_relays_csv \
        --csv workers/fixtures/relays_example.csv \
        --meet-id 1

CSV columns (header row required):
    event_number,event_name,team,seed_time
    2,200 Medley Relay,Florida,1:21.90

`event_name` must look like `200 Medley Relay` or `800 Freestyle Relay`.
A blank or non-time `seed_time` (NT) is stored as no seed.
The event numbers and seed times in workers/fixtures/relays_example.csv are
illustrative; check event numbers against the real meet program before
loading real data.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import logging
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import httpx

from workers.ingest_pdf import (
    BATCH_SIZE,
    _request_with_retry,
    derive_team_key,
    team_display,
)
from workers.parsers.ncaa_results import time_to_centiseconds

logger = logging.getLogger("workers.ingest_relays_csv")

RELAY_EVENT_NAME_RE = re.compile(r"^(\d+)\s+(Medley|Freestyle)\s+Relay$", re.IGNORECASE)


@dataclass(frozen=True)
class RelayRow:
    event_number: int
    event_name: str
    team: str
    seed_time_cs: int | None


def parse_relay_event_name(name: str) -> tuple[int, str] | None:
    """Parse `400 Medley Relay` -> (400, "medley"). None if it is not a relay name."""
    match = RELAY_EVENT_NAME_RE.match(name.strip())
    if match is None:
        return None
    return int(match.group(1)), match.group(2).lower()


def read_relay_csv(csv_path: Path) -> list[RelayRow]:
    rows: list[RelayRow] = []
    with csv_path.open(newline="") as f:
        for line_number, raw in enumerate(csv.DictReader(f), start=2):
            try:
                event_number = int(raw["event_number"])
            except (TypeError, ValueError):
                logger.warning(
                    "Skipping line %d: bad event_number %r", line_number, raw["event_number"]
                )
                continue
            seed_time = (raw["seed_time"] or "").strip()
            rows.append(RelayRow(
                event_number=event_number,
                event_name=raw["event_name"].strip(),
                team=raw["team"].strip(),
                seed_time_cs=time_to_centiseconds(seed_time) if seed_time else None,
            ))
    return rows


def _compute_relay_hash(
    meet_id: int, event_number: int, team_key: str, seed_time_cs: int | None,
) -> str:
    payload = f"relay:{meet_id}:{event_number}:{team_key}:{seed_time_cs}"
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


async def _upsert_relay_events(
    client: httpx.AsyncClient, api_base: str, meet_id: int, rows: list[RelayRow],
) -> dict[int, int] | None:
    """Create missing relay events in the meet. Returns event_number -> meet_event_id."""
    resp = await _request_with_retry(client, "GET", f"{api_base}/api/v1/meets/{meet_id}")
    if resp.status_code == 404:
        logger.error("Meet %d not found", meet_id)
        return None
    resp.raise_for_status()
    meet = resp.json()

    resp = await _request_with_retry(
        client, "GET", f"{api_base}/api/v1/meets/{meet_id}/events"
    )
    resp.raise_for_status()
    genders = {ev["gender"] for ev in resp.json()}
    if len(genders) != 1:
        logger.error(
            "Cannot tell meet %d's gender from its events (found %s); "
            "load the psych sheet first",
            meet_id, sorted(genders),
        )
        return None

    event_names: dict[int, str] = {}
    for row in rows:
        event_names.setdefault(row.event_number, row.event_name)

    events: list[dict] = []
    for event_number, name in sorted(event_names.items()):
        parsed = parse_relay_event_name(name)
        if parsed is None:
            logger.warning(
                "Skipping event %d: %r is not a medley/freestyle relay name",
                event_number, name,
            )
            continue
        distance, stroke = parsed
        events.append({
            "event_number": event_number,
            "name": name,
            "stroke": stroke,
            "distance": distance,
            "is_relay": True,
        })
    if not events:
        logger.error("No relay events to load")
        return None

    resp = await _request_with_retry(
        client, "POST", f"{api_base}/internal/v1/meets/upsert",
        json={
            "name": meet["name"],
            "gender": genders.pop(),
            "start_date": meet["start_date"],
            "end_date": meet["end_date"],
            "events": events,
        },
    )
    resp.raise_for_status()
    return {ev["event_number"]: ev["meet_event_id"] for ev in resp.json()["events"]}


async def ingest_relays_csv(
    csv_path: Path,
    meet_id: int,
    api_base: str,
    api_key: str,
    *,
    _client: httpx.AsyncClient | None = None,
) -> dict[str, int]:
    """Main ingestion orchestration. Returns counts dict."""
    rows = read_relay_csv(csv_path)
    if not rows:
        logger.warning("No rows read from %s", csv_path)
        return {"parsed": 0, "relay_entries": 0}

    logger.info("Read %d relay rows from %s", len(rows), csv_path)

    async def _run(client: httpx.AsyncClient) -> dict[str, int]:
        event_map = await _upsert_relay_events(client, api_base, meet_id, rows)
        if event_map is None:
            return {"parsed": len(rows), "relay_entries": 0}

        skipped_no_event = 0
        payloads: list[dict] = []
        for row in rows:
            meet_event_id = event_map.get(row.event_number)
            if meet_event_id is None:
                skipped_no_event += 1
                continue
            team_key = derive_team_key(row.team)
            payloads.append({
                "meet_event_id": meet_event_id,
                "team_key": team_key,
                "team_display": team_display(row.team),
                "seed_time_cs": row.seed_time_cs,
                "entry_status": "entered",
                "source_hash": _compute_relay_hash(
                    meet_id, row.event_number, team_key, row.seed_time_cs,
                ),
            })

        counts = {"created": 0, "updated": 0, "unchanged": 0, "errors": 0}
        for i in range(0, len(payloads), BATCH_SIZE):
            batch = payloads[i : i + BATCH_SIZE]
            resp = await _request_with_retry(
                client, "POST",
                f"{api_base}/internal/v1/relay-entries/batch",
                json={"relay_entries": batch},
            )
            if resp.is_client_error:
                logger.error(
                    "Relay batch at offset %d rejected (%d), skipping %d rows: %s",
                    i, resp.status_code, len(batch), resp.text[:500],
                )
                counts["errors"] += len(batch)
                continue
            resp.raise_for_status()
            data = resp.json()
            for key in ("created", "updated", "unchanged"):
                counts[key] += data[key]
            for err in data["errors"]:
                logger.warning("Relay row %d failed: %s", i + err["index"], err["detail"])
            counts["errors"] += len(data["errors"])

        return {
            "parsed": len(rows),
            "relay_events": len(event_map),
            "skipped_no_event": skipped_no_event,
            "relay_entries_created": counts["created"],
            "relay_entries_updated": counts["updated"],
            "relay_entries_unchanged": counts["unchanged"],
            "relay_entries_errors": counts["errors"],
        }

    if _client is not None:
        return await _run(_client)

    async with httpx.AsyncClient(headers={"X-API-Key": api_key}, timeout=30.0) as client:
        return await _run(client)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Load relay entries from a CSV into an existing meet."
    )
    parser.add_argument("--csv", type=Path, required=True, help="Path to the relay CSV")
    parser.add_argument("--meet-id", type=int, required=True, help="Existing meet ID")
    parser.add_argument(
        "--api-base",
        default=os.environ.get("API_BASE_URL", "http://localhost:8000"),
        help="Base URL of the API (default: $API_BASE_URL or localhost:8000)",
    )
    parser.add_argument(
        "--api-key",
        default=os.environ.get("INGESTION_API_KEY", "dev-ingest-key"),
        help="API key for internal endpoints (default: $INGESTION_API_KEY)",
    )
    parser.add_argument(
        "--verbose", "-v", action="store_true", help="Enable debug logging"
    )
    return parser.parse_args(argv)


async def main(args: argparse.Namespace) -> None:
    if not args.csv.exists():
        logger.error("CSV file not found: %s", args.csv)
        sys.exit(1)

    summary = await ingest_relays_csv(args.csv, args.meet_id, args.api_base, args.api_key)

    print("\n=== Relay Ingestion Summary ===")
    for key, value in summary.items():
        print(f"  {key}: {value}")


if __name__ == "__main__":
    args = parse_args()
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    asyncio.run(main(args))
