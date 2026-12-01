# Build Log

One section per task from `docs/agent-tasks.md`, written by the lead agent: the plan card, every change card, and where to look if it breaks.

---

## T1 — Psych-sheet ingestion that creates the meet

Branch `task/T1-psych-sheet`. Merged into `main` via PR #1 (`bb14b41`, slices 1–3) and PR #2 (`bce76fb`, slices 4–7).

### 📋 Plan card

```
📋 T1 plan — Psych-sheet ingestion that creates the meet
What we're building: The worker reads the real psych sheet PDF and creates the whole draftable
  meet (meet, events, athletes, entries) through a new upsert endpoint. Running it again changes
  nothing. Along the way it fixes team keys, makes seed-time corrections update entries, and
  stops one bad row from failing its whole batch.
Slices:
  1. Team key + names — workers/ingest_pdf.py, workers/parsers/ncaa_psych_sheet.py,
     new workers/tests/test_psych_sheet.py
  2. Event name parsing — ncaa_psych_sheet.py parse_event_name → (distance, stroke) or None
  3. Meet upsert endpoint — schemas/ingestion.py, services/ingestion_service.py,
     routers/internal_ingestion.py, dependencies/auth.py (missing key → 401)
  4. Worker CLI create mode — workers/ingest_pdf.py, workers/tests/test_ingest_pdf.py
  5. Hash fix — entry hash includes seed_time_cs; result hash unchanged
  6. Partial batch failure — errors[] per batch, savepoint per row, worker continues on 4xx
  7. Seed cleanup — backend/scripts/seed.py keeps the six users only
Copying patterns from: upsert_athlete/upsert_entry (ingestion_service.py), handle_entry_batch
  (internal_ingestion.py), schemas/ingestion.py, backend/tests/test_ingestion.py,
  FakeTransport in workers/tests/test_ingest_pdf.py
Decisions (Gunnar):
  • No meets.gender column. Gender only selects catalog Events by (name, gender); a meet is
    matched by name.
  • The alias dict starts with one entry, USC → SOUTHERNCALI (the PDF prints "Southern Cali").
Off vs. the doc:
  • dependencies/auth.py wasn't in T1's file list, but a 401 for a missing key needs it.
  • parse_psych_sheet was split into parse_psych_sheet_lines(lines) for synthetic-text tests.
  • "Log and skip unknown events" moved from slice 2 to slice 4, where the worker first uses it.
```

### 🔧 Slice 1/7 — Team key + names (`f6ba707`)

```
What changed
  workers/ingest_pdf.py — public derive_team_key() + team_display(); TEAM_KEY_ALIASES
  workers/parsers/ncaa_psych_sheet.py — parse_psych_sheet_lines(lines); ALL-CAPS names title-cased
  workers/tests/test_psych_sheet.py — new, 16 tests

How it works
  1. parse_psych_sheet(pdf) → parse_psych_sheet_lines(lines)
  2. _normalize_name: "JAOUADI" → "Jaouadi"; "McDonald" unchanged
  3. derive_team_key: strip " (M)"/" (W)" → upper → drop non-alphanumerics → alias lookup
  4. _upsert_athlete sends team_key + team_display ("Air Force (M)" → "Air Force")

Key code
  workers/ingest_pdf.py  team_display: GENDER_SUFFIX_RE.sub("", team).strip()
  workers/ingest_pdf.py  derive_team_key: NON_ALNUM_RE.sub("", team_display(team).upper()) → alias
  workers/parsers/ncaa_psych_sheet.py  _normalize_name: name.title() if name.isupper() else name

Why: the "Identity" rules in Shared decisions. Public so T4 can import instead of copying.

Tests: workers 42 passed, backend 32 passed.
  + Arizona St, U.S. Navy, Air Force (M), Texas A&M, Missouri St. (M), Loyola (MD), alias,
    (W) suffix, whitespace; ALL-CAPS and O'BRIEN-SMITH title-casing
  − "(MD)" kept, suffix only at end, mixed case kept, row before header ignored
  Real PDF: 560 rows, 66 team keys, longest key IUINDIANAPOLIS (14 chars; column is 128).

Concept: the old key was cut at 12 chars (IUINDIANAPOL). Keys are now full length, so athletes
  ingested under old keys won't match new ones.
```

### 🔧 Slice 2/7 — Event name parsing (`cfdae76`)

```
What changed
  workers/parsers/ncaa_psych_sheet.py — parse_event_name(name) -> (distance, stroke) | None
  workers/tests/test_psych_sheet.py — TestParseEventName (11 cases)

How it works
  EVENT_NAME_RE takes the leading distance and skips an optional "Yard(s)"; the rest is looked
  up in STROKES (freestyle|backstroke|breaststroke|butterfly, Individual Medley/IM → IM).
  Relays, diving and garbage return None. It's pure, with no logging; the caller decides.

Tests: workers 53 passed, backend 32 passed.
  + 1650 Freestyle, 400 Individual Medley, 100 Yard Butterfly, 200 IM, 100 Backstroke, 200 Breaststroke
  − 200 Medley Relay, 1 Meter Diving, "Freestyle", "", "not an event"
  Real PDF: all 13 events (1, 4–7, 10–13, 16–19) parse.
```

### 🔧 Slice 3/7 — Meet upsert endpoint (`d1b080b`)

```
What changed
  backend/schemas/ingestion.py — Stroke enum; MeetEventUpsert, MeetUpsertRequest, MeetUpsertResponse
  backend/services/ingestion_service.py — upsert_meet() (flush only)
  backend/routers/internal_ingestion.py — POST /internal/v1/meets/upsert (thin, commits)
  backend/dependencies/auth.py — Header(None): a missing X-API-Key → 401 (was 422)
  backend/tests/test_ingestion.py — 5 new tests

How it works
  1. verify_ingestion_api_key (missing/wrong → 401); Pydantic validation (→ 422)
  2. upsert_meet: SELECT meet by name or create it (created = True)
  3. One SELECT for catalog Events by (gender, name IN …); create the missing ones
  4. One SELECT for the meet's MeetEvents; create the missing event_numbers
  5. flush → {meet_id, created, events:[{event_number, meet_event_id}]}; the router commits

Tests: backend 37 passed, workers 53 passed.
  + creates meet and events; idempotent (same ids, created: false)
  − bad gender 422, missing API key 401, bad stroke 422
  Changed: the old missing-key test from `in (401, 422)` to `== 401`.

Concept: Header(...) means required, so FastAPI returned 422 before the key check ran.
  Header(None) lets the dependency return 401. This applies to every /internal/v1 endpoint.

Known limits (accepted): meets.name isn't unique, so duplicate names make the lookup raise (500);
  an existing event_number is reused even if the payload names a different event; an existing
  meet's dates are never updated.
```

### 🔧 Slices 4–7 (`423b2b0`, `073f205`, `7151730`, `06351fc`)

These four were committed back to back (10:11–10:13) without stopping for change cards, then
merged in PR #2. The lead reviewed them afterwards against the spec.

```
Slice 4 — worker create mode (423b2b0)
  workers/ingest_pdf.py: --meet-id / --meet-name in a required mutually exclusive group;
    --start-date (required with --meet-name), --end-date. _upsert_meet builds the event list
    from distinct (event_number, event_name), logs and skips names parse_event_name can't read,
    POSTs /internal/v1/meets/upsert and uses its event map. Mixed-gender PDFs abort before
    any request. --meet-id mode is unchanged.
  Tests: + create mode uses the upsert mapping; + rerun reports not created; − mixed genders
    abort; − unknown stroke skipped; argparse: both/neither flag, --meet-name without
    --start-date, bad date.

Slice 5 — hash fix (073f205)
  _compute_entry_hash(meet_id, event_number, first, last, seed_time_cs) for entries; results
    keep _compute_source_hash, so result hashes are unchanged.
  Tests: + changed seed changes the entry hash but not the result hash; + backend: a changed
    seed in a batch returns `updated`.

Slice 6 — partial batch failure (7151730)
  BatchUpsertResponse.errors: [{index, detail}]. batch_upsert_entries/results wrap each row in
    `async with session.begin_nested()` and catch ForeignKeyError; the good rows are applied.
    The batch routers no longer turn ForeignKeyError into a whole-batch 422 (single-row
    endpoints still do). Worker: a 4xx batch response is logged and counted in *_errors, and
    later batches still go out; 5xx/network still retry, then raise.
  Tests: + good rows applied and bad FK reported (entries, results); − all-bad batch creates
    nothing; − unknown athlete reported; − invalid payload still 422; worker: rejected batch
    skipped, row errors counted, clean run reports 0 errors, 5xx still raises.

Slice 7 — seed cleanup (06351fc)
  backend/scripts/seed.py creates the six users only; the fake meet/event/athlete/entry/result
  code is gone.
```

Review notes (no change made):
- If every event name in a PDF fails `parse_event_name`, `_upsert_meet` sends `events: []`.
  The schema needs at least one, so the 422 hits `raise_for_status()` and the run stops.
  It can't happen with the men's psych sheet.
- A 4xx on the single-row athlete upsert or the meet upsert still stops the run. The
  "continue on 4xx" rule covers batches only, as the spec says.

### ✅ Wrap-up verification (lead, on `main` at `bce76fb`)

```
pytest backend/tests -q → 43 passed
pytest workers/tests -q → 67 passed

Real PDF, fresh scratch database (migrated + seeded, then dropped):
  Run 1: meet_created=1, parsed=560, athletes_resolved=228, entries_created=560, errors=0
  Run 2: meet_created=0, entries_unchanged=560, entries_created=0, errors=0
  DB: meets=1, events=13, meet_events=13, athletes=228, meet_entries=560, team_keys=66
  GET /api/v1/meets/1/events → 13 events, entry_count sum = 560
  Spot check: Jaouadi (from JAOUADI), "Air Force" / AIRFORCE, "Loyola (MD)" / LOYOLAMD,
    "Southern Cali" / SOUTHERNCALI; 0 athletes with ALL-CAPS last names.
```

### What I'd look at if this breaks

- **Duplicate athletes after a re-ingest:** team keys changed in slice 1 (no 12-char cap, the
  suffix stripped, the alias). Old rows under the previous keys won't match. Check `derive_team_key` and
  `TEAM_KEY_ALIASES` in `workers/ingest_pdf.py`.
- **A new PDF spells a team differently** (e.g. "USC" vs "Southern Cali"): add an alias.
  The value must be the key already in the DB.
- **Create mode posts no events / 422 on `/meets/upsert`:** an event header `parse_event_name`
  doesn't know. Check the warning log `Skipping event N: cannot parse distance/stroke`.
- **A 500 on `/meets/upsert`:** two meets share the name (`meets.name` isn't unique).
- **Seed-time corrections not applied:** the entry hash must include `seed_time_cs`
  (`_compute_entry_hash`). Result hashes deliberately don't.
- **Rows silently missing:** read `entries_errors` / `results_errors` in the worker summary
  and the `Entry row N failed:` warnings. Bad rows are skipped, not fatal.
- **A 422 instead of 401 on internal endpoints:** `backend/dependencies/auth.py` must keep
  `Header(None, ...)`.

---

## T2 — Accounts and login

Branch `task/T2-auth`. Built in one run (Gunnar asked for no stops between slices).

### 📋 Plan card

```
📋 T2 plan — Accounts and login
What we're building: Real accounts (signup, login, logout, me) authenticated by a JWT in an
  httpOnly `session` cookie. The X-User-Id header is gone.
Slices:
  1. Model + migration + settings + hashing — requirements.txt, db/models/user.py, migration
     c4e8d2a1f6b3, config.py, services/auth_service.py, scripts/seed.py, test User fixtures
  2. Signup / login / logout — routers/auth.py, services/auth_service.py, schemas/auth.py, main.py
  3. Cookie dependency + /me + test migration (doc slices 3 and 4) — dependencies/user.py,
     tests/conftest.py auth_headers fixture, test_leagues.py, test_draft.py
  4. reset_password script — scripts/reset_password.py
Copying patterns from: routers/leagues.py + services/league_service.py + schemas/leagues.py,
  schemas/ingestion.py (field_validator), a7c3e91f4b2d_league_draft_state.py, dependencies/auth.py
Off vs. the doc:
  • Doc slices 3 and 4 shipped as one commit: removing X-User-Id breaks every league/draft test.
  • Seed password moved to slice 1: the NOT NULL column breaks seed.py otherwise.
  • New AuthError(status, detail) in services/errors.py, same shape as LeagueError.
  • Passwords capped at 72 bytes (422): bcrypt 5 raises on longer input instead of truncating.
  • /me moved from slice 2 to slice 3, where the cookie dependency exists.
```

### 🔧 Slice 1/4 — Model, migration, settings, hashing (`dac26f3`)

```
What changed
  requirements.txt — bcrypt==5.0.0, PyJWT==2.15.1, email-validator==2.4.0
  db/models/user.py — password_hash String(128) NOT NULL
  alembic/versions/c4e8d2a1f6b3_user_password_hash.py — adds column, backfills "!" (unusable)
  config.py — jwt_secret, jwt_expire_hours=720, cookie_secure=False
  services/auth_service.py — hash_password / verify_password (ValueError → False)
  scripts/seed.py — six users get password123 on every run
Tests: 4 hashing tests (1 positive, 3 negative: wrong pw, unusable hash, >72 bytes) → 114 passed
```

### 🔧 Slice 2/4 — Signup, login, logout (`851e403`)

```
How it works
  1. POST /api/v1/auth/signup → SignupRequest validates (username 3–32 [A-Za-z0-9_], EmailStr,
     password 8+ chars and ≤72 bytes)
  2. → auth_service.signup lowercases email, 409 on username/email taken, adds User, flush()
  3. router commits, then _set_session_cookie: session=<HS256 JWT {sub, iat, exp}>,
     HttpOnly, SameSite=lax, Path=/, Secure=cookie_secure, Max-Age=jwt_expire_hours
  4. POST /login matches username exactly OR lowercased email; any failure → generic 401
  5. POST /logout always 204 + delete_cookie (no session required)
Tests: signup (201+cookie, dup username 409, dup email 409, 5× invalid 422),
  login (username + email 200, wrong pw 401, unknown 401, 3× missing fields 422), logout → 130 passed
```

### 🔧 Slice 3/4 — Cookie dependency, /me, test migration (`fb76498`)

```
How it works
  1. get_current_user reads Cookie(alias="session"); missing → 401 "Not authenticated"
  2. → auth_service.get_user_from_token: jwt.decode (requires exp+sub), int(sub), session.get
     Bad signature / expired / garbage / unknown user → None → 401 "Invalid or expired session"
  3. GET /api/v1/auth/me returns {id, username, email}
  4. conftest auth_headers(user) → {"Cookie": "session=<token>"}; tests use it instead of _headers
Tests: me (valid 200, no cookie, garbage, expired, wrong secret → 401), signup→me→logout→401,
  league 401 tests rewritten for cookies → 136 passed
```

### 🔧 Slice 4/4 — reset_password script (`d0531a4`)

```
python -m backend.scripts.reset_password <username> → secrets.token_urlsafe(12), stores hash,
  prints it; unknown user → stderr + exit 1
Tests: works, unknown user, old password stops working, two resets differ → 140 passed
```

### ✅ Wrap-up verification (on `task/T2-auth`)

```
pytest backend/tests workers/tests -q → 140 passed
alembic upgrade → downgrade -1 → upgrade: clean
curl against uvicorn: signup 201 + Set-Cookie → me 200 → logout 204 (Max-Age=0) → me 401;
  seeded alice/password123 login 200; X-User-Id header alone → 401;
  reset_password frank → temp password logs in, password123 → 401; reseed restores it
grep X-User-Id in code → none (only the task spec in docs/agent-tasks.md)
```

### What I'd look at if this breaks

- **Everyone gets 401 after deploy:** `JWT_SECRET` changed (all old cookies are invalid) or the
  cookie isn't sent. In production `cookie_secure=True` needs HTTPS.
- **Existing users can't log in after migrating:** they were backfilled with `"!"`. Run
  `python -m backend.scripts.reset_password <username>` or the seed.
- **500 on signup under a race:** two simultaneous signups with the same name pass the
  pre-check and the second hits the unique constraint (IntegrityError). Not handled.
- **422 on a long password:** passwords over 72 bytes are rejected on purpose (bcrypt limit).
- **Tests 401 everywhere:** use the `auth_headers` fixture from `backend/tests/conftest.py`.
  The tests share the dev DB, so run `alembic upgrade head` first: `create_all` won't add
  `password_hash` to an existing `users` table.
