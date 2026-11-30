# Agent Tasks — Proof-of-Concept Build

One self-contained task per agent session. Start a session with:

> Do **T3** from `docs/agent-tasks.md`. Read the "Shared decisions" and "Rules for every task" sections first. Start in plan mode.

---

## How to run these (cmux)

**Preferred:** let a lead agent run them and explain every change. See `docs/lead-agent.md`. The manual steps below are the fallback.

| Phase | Tasks | Where | cmux panes |
|---|---|---|---|
| 1. Foundation | T0 → T1 → T2 → T3 → T4, strictly in order | main checkout | 1 |
| 2. Lanes | Backend: T5 → T6 → T7. Frontend: F1 | two git worktrees | 2 |
| 3. Draft room | F2 (needs T7 **and** F1 merged) | main checkout or a worktree | 1 |
| 4. Data | T8, T9 (when you have the PDFs). Merge T8 first. | worktrees | 1–2 |
| 5. Ship | T10 | main checkout | 1 |

### Phase 1 — one pane, one task at a time

```bash
cd /Users/gseversen/code/psyched-up-fantasy
git checkout main && git pull
git checkout -b task/T1-psych-sheet
claude
```

Paste: `Do T1 from docs/agent-tasks.md. Read "Shared decisions" and "Rules for every task" first. Start in plan mode.`

Review the plan → let it build → read `git diff main` → run tests → merge into `main` → close the pane → next task.

### Phase 2 — two panes, two worktrees (only after T4 is merged)

```bash
cd /Users/gseversen/code/psyched-up-fantasy
git worktree add ../psyched-backend -b lane/backend main
git worktree add ../psyched-frontend -b lane/frontend main
```

- Pane A: `cd ../psyched-backend && claude` → run T5, then T6, then T7 (merge each into `main`, then `git merge main` into the lane before the next).
- Pane B: `cd ../psyched-frontend && npm --prefix frontend install && claude` → run F1.

Worktrees do **not** contain gitignored files. Both lanes use the main checkout's virtualenv and fixtures by absolute path:
- Python: `/Users/gseversen/code/psyched-up-fantasy/backend/.venv/bin/python`
- Real PDFs: `/Users/gseversen/code/psyched-up-fantasy/workers/fixtures/local/`

Only the backend lane writes Alembic migrations, so the lanes never conflict on schema.

When done: `git worktree remove ../psyched-backend` (after merging).

### Per-pane checklist

1. Fresh session per task. Never reuse a session for the next task.
2. Plan mode first. Read the plan. Push back on anything that contradicts this doc.
3. After it builds: read `git diff main`, run the tests yourself, ask "what did you assume?"
4. Merge into `main`, close the pane.
5. If a session goes sideways, delete the branch and rerun the prompt with a correction.

---

## Shared decisions (every task must respect these)

**Domain**
- One meet = one gender (men's NCAAs and women's NCAAs are separate `meets` rows). A league belongs to one meet.
- Draftable things are **swimmers** (athletes entered in the meet) and **relays** (a team's entry in a relay event). On each turn a user picks exactly one swimmer *or* one relay. Picking a team's relay does not block picking that team's swimmers, and vice versa. Swimmers earn **individual points only**; relay legs give swimmers nothing.
- Always a snake draft. Default order is join order; the owner may set it manually or randomize it during `setup`. Any join resets a set order to null. Order locks at draft start.
- Roster size: owner-configurable, 1–32, default 8. No composition rules.

**Identity**
- `team_key` is derived from the team abbreviation printed in the PDF: strip a trailing `(M)`/`(W)`, uppercase, remove all non-alphanumerics. `Arizona St` → `ARIZONAST`, `U.S. Navy` → `USNAVY`, `Air Force (M)` → `AIRFORCE`. A small alias dict maps known spelling variants to one key. `team_display` is the printed name with the `(M)`/`(W)` suffix removed.
- Athlete identity: `(team_key, lower(last_name), lower(first_name), gender)`. Names printed in ALL CAPS are converted to title case for storage/display; mixed-case names are kept as printed.

**Scoring (NCAA format)**
- Individual: places 1–16 score `20,17,16,15,14,13,12,11,9,7,6,5,4,3,2,1`.
- Relays score double: `40,34,32,30,28,26,24,22,18,14,12,10,8,6,4,2`.
- Points come from **finals places only** (A final 1–8, B final 9–16). Prelims-only, DQ, DNS, SCR = 0. Diving excluded.
- Ties split the combined points of the tied places (two tied for 3rd each get `(16+15)/2 = 15.5`).
- **Projection** = the same table applied to **seed rank** within each event (rank by `seed_time_cs` ascending, nulls excluded), summed over a swimmer's events. Relays the same, doubled. Ties in seed time share rank and split points.
- A fantasy team's score = sum of its picks' points. Computed on read from stored results.

**Live draft**
- Picks and all draft commands go over REST. Each command runs under the existing `SELECT … FOR UPDATE` league lock.
- After the DB **commit**, the server publishes to Redis channel `league:{league_id}:draft`. Every API process subscribed to that channel pushes the **full** draft state over the league's WebSocket as `{"type": "draft_state", "state": {...}}`. No deltas.
- Clients reconnect automatically and re-fetch `GET /draft/state` on reconnect.
- Pick clock: `pick_seconds` per league (15–600, default 90), owner-editable in `setup`. Owner can pause/resume during the draft. The current deadline is stored in the DB. One background loop in the API process checks every second and autopicks when a deadline passes.
- Each member has an `auto_draft` switch (only they can flip it). If on, they are autopicked immediately when their turn starts.
- Autopick = available option with the highest projection; tiebreak by better (lower) seed time, then lowest id.

**Auth**
- Username + email + password at signup (all required; username and email unique). Passwords hashed with `bcrypt`. A JWT in an httpOnly cookie named `session` authenticates both HTTP and the WebSocket. Open signup; leagues are protected by invite codes.
- No email sending in this build. Password reset is an admin script.

**Hosting**
- Railway: API + Postgres + Redis. The FastAPI app also serves the built frontend so everything is one origin (cookies just work, no CORS).
- The ingestion worker runs from Gunnar's laptop against the deployed API using `--api-base` and the ingestion API key.

---

## Rules for every task

- Follow `CLAUDE.md` and everything it imports (the `.cursor/rules/*.mdc` files and the incremental-implementation skill).
- Existing code is the template. Before writing, name the analogous files you are copying patterns from. Routers stay thin (call one service, `commit()`, map errors); services hold logic and only `flush()`; Pydantic v2 schemas in `backend/schemas/`; domain errors via `LeagueError(status, detail)` for league/draft code, `ForeignKeyError` for ingestion.
- Schema changes go in a new Alembic migration in `backend/alembic/versions/` (copy the style of `a7c3e91f4b2d_league_draft_state.py`) **and** in the SQLAlchemy models. Tests build tables with `Base.metadata.create_all`, so the models must be complete on their own.
- Work in thin slices. Each new behavior gets **1 positive + 3 negative tests**.
- At each slice boundary:
  1. Run the slice's tests.
  2. Commit on your task branch as `Tn slice k: <imperative summary>`.
  3. Push with `git push -u origin <branch>`.
  4. Stop and summarize what changed, including the commit sha.

  Never commit to, push, or merge into `main`. Never force-push. Never rebase pushed commits.
- No drive-by refactors outside the task. Don't add dependencies the task doesn't list; if you think one is needed, ask.
- Test commands (Postgres must be running: `docker compose up -d`):
  - `backend/.venv/bin/python -m pytest backend/tests -q`
  - `backend/.venv/bin/python -m pytest workers/tests -q`
  - In a worktree, use the absolute path `/Users/gseversen/code/psyched-up-fantasy/backend/.venv/bin/python`.
- Finish by listing: files changed, migrations added, new endpoints, assumptions made, anything left undone.

---

## T0 — Repo `CLAUDE.md`

**Branch:** `task/T0-claude-md`

**Goal:** Every future Claude Code session automatically follows this repo's conventions. Claude Code does not read `.cursor/rules/` on its own.

**Do:**
1. Create `CLAUDE.md` at the repo root containing:
   - 3–5 line project summary (fantasy NCAA swimming PoC; FastAPI + Postgres + Redis backend, standalone HTTP-only ingestion workers, React frontend).
   - Imports (Claude Code `@path` syntax) of: `.cursor/rules/project-context.mdc`, `.cursor/rules/backend.mdc`, `.cursor/rules/frontend.mdc`, `.cursor/rules/workers.mdc`, `.cursor/skills/incremental-implementation/SKILL.md`, and `docs/agent-tasks.md` (Shared decisions + Rules sections are what matter).
   - Layout map: `backend/{routers,services,schemas,db/models,dependencies,scripts,tests}`, `workers/{parsers,tests,fixtures}`, `frontend/`.
   - How to run: `docker compose up -d`; `cd backend && .venv/bin/alembic upgrade head`; `backend/.venv/bin/python -m backend.scripts.seed`; `backend/.venv/bin/uvicorn backend.main:app --reload`; the two pytest commands above.
   - Conventions: times are integer centiseconds (`*_cs`); routers commit, services flush; `workers/` never imports from `backend/` and never touches the DB.
   - "Do not commit unless Gunnar asks."
2. Do **not** import `.cursor/skills/caveman/SKILL.md`.

**Done when:** `CLAUDE.md` exists, every imported path exists, and the run commands work as written (verify each one).

**Tests:** none (docs only). Verify the commands by running them.

---

## T1 — Psych-sheet ingestion that creates the meet

**Branch:** `task/T1-psych-sheet`

**Goal:** `python -m workers.ingest_pdf --pdf <psych sheet> --meet-name "2026 NCAA D1 Men" --start-date 2026-03-25 --end-date 2026-03-28` produces a fully draftable meet (meet, events, athletes, entries) from the real PDF, idempotently.

**Context:**
- Real PDF: `workers/fixtures/local/2026ncaaD1men.pdf` (gitignored). Currently parses to 560 entries, 228 unique swimmers, 66 teams, 13 individual events (event numbers 1, 4, 5, 6, 7, 10, 11, 12, 13, 16, 17, 18, 19). Header looks like `Event 4 Men 100 Butterfly`; rows like `2 JAOUADI, Ahmed FR Florida QS 14:25.14`.
- Parser: `workers/parsers/ncaa_psych_sheet.py`. Worker: `workers/ingest_pdf.py`. Ingestion API: `backend/routers/internal_ingestion.py`, `backend/services/ingestion_service.py`, `backend/schemas/ingestion.py`.

**Slices:**
1. **Team key + names.** Replace `_derive_team_key` in `workers/ingest_pdf.py` with the normalization in Shared decisions (strip `(M)`/`(W)`, uppercase, drop non-alphanumerics, alias dict). Strip the suffix from `team_display`. Title-case ALL-CAPS first/last names in the parser output. Tests on the function: `Arizona St`, `U.S. Navy`, `Air Force (M)`, `Texas A&M`, an alias hit.
2. **Event name parsing.** From headers like `1650 Freestyle`, `400 Individual Medley`, `100 Butterfly`, derive `distance` (int) and `stroke` (`freestyle|backstroke|breaststroke|butterfly|IM`). Unknown strokes are logged and the event skipped, not crashed.
3. **Meet upsert endpoint.** `POST /internal/v1/meets/upsert` with `{name, gender: "M"|"F", start_date, end_date, events: [{event_number, name, stroke, distance}]}`. Get-or-create the meet by name; get-or-create each catalog `Event` by `(name, gender)`; get-or-create `MeetEvent` by `(meet_id, event_number)`. Returns `{meet_id, created, events: [{event_number, meet_event_id}]}` (reuse `MeetEventMapping`). Idempotent: second call returns the same ids with `created: false`. Copy the router/service/schema style of the existing upsert endpoints.
4. **Worker CLI.** `ingest_pdf` gains `--meet-name`, `--start-date`, `--end-date` (create mode, uses the new endpoint and takes the event mapping from its response) while keeping `--meet-id` (existing-meet mode, current behavior). Exactly one of `--meet-name` / `--meet-id` is required. Gender comes from the PDF headers.
5. **Hash fix.** Entry `source_hash` must include `seed_time_cs` so a corrected psych sheet updates seed times. Keep result hashes stable for results rows. Update `test_source_hash_is_stable` accordingly and add a test that a changed seed time yields `updated`.
6. **Partial batch failure.** A row with a bad FK must not fail its whole batch. Batch endpoints return per-batch counts plus `errors: [{index, detail}]` and still apply the good rows (use a SAVEPOINT per row via `session.begin_nested()`). The worker logs errors and continues; it never crashes on a 4xx from one batch — it logs the batch and moves on. Retries on 5xx/network stay as they are.
7. **Seed cleanup.** `backend/scripts/seed.py` creates **users only** (keep the six users). Delete the fake events/meets/athletes/entries/results code. Meets now come from PDFs.

**Done when:**
- Running the CLI twice against the real PDF: first run creates 1 meet, 13 events, ~228 athletes, ~560 entries; second run reports everything `unchanged` and 0 created.
- `GET /api/v1/meets/{id}/events` shows 13 events with entry counts summing to ~560.
- All tests pass.

**Tests:** normalization, event-name parsing, meet upsert (create, idempotent, bad gender 422, missing API key 401), partial batch (good rows applied + errors reported), worker create mode via `httpx.MockTransport` (copy `workers/tests/test_ingest_pdf.py`). Use the text fixture or synthetic text for unit tests; the real PDF is only for the manual check (it is gitignored).

**Out of scope:** relays (T4/T9), results (T8), auth.

---

## T2 — Accounts and login

**Branch:** `task/T2-auth`

**Goal:** Replace the `X-User-Id` header with real accounts: signup, login, logout, current user, via an httpOnly JWT cookie.

**Context:** Current auth is `backend/dependencies/user.py::get_current_user` reading `X-User-Id`. Tests in `backend/tests/test_leagues.py` and `test_draft.py` send that header. `users` already has unique `username` and `email`.

**Add dependencies** (pin exact versions in `backend/requirements.txt`): `bcrypt`, `PyJWT`, `email-validator` (for Pydantic `EmailStr`).

**Slices:**
1. **Model + migration.** `users.password_hash` (String(128), not null — migration may backfill existing rows with an unusable hash). Settings: `jwt_secret` (dev default), `jwt_expire_hours` (default 720), `cookie_secure` (default False).
2. **Service + endpoints** in `backend/routers/auth.py` / `backend/services/auth_service.py` / `backend/schemas/auth.py`:
   - `POST /api/v1/auth/signup {username, email, password}` → 201, sets cookie. Username 3–32 chars `[A-Za-z0-9_]`; email via `EmailStr`, stored lowercased; password ≥ 8 chars. Duplicate username/email → 409.
   - `POST /api/v1/auth/login {username_or_email, password}` → 200, sets cookie. Bad credentials → 401 with a generic message.
   - `POST /api/v1/auth/logout` → clears cookie.
   - `GET /api/v1/auth/me` → `{id, username, email}`.
   - Cookie: name `session`, httpOnly, `SameSite=Lax`, `Secure` from settings, path `/`.
3. **Swap the dependency.** `get_current_user` reads and verifies the `session` cookie (expired/invalid/unknown user → 401). Remove `X-User-Id` support entirely. Add a helper the WebSocket task can reuse: `get_user_from_token(session, token) -> User | None`.
4. **Tests migrate.** Add a fixture in `backend/tests/conftest.py` that, given a `User`, returns headers/cookies with a valid token (no HTTP login round-trip needed). Update existing league/draft tests to use it.
5. **Scripts.** `backend/scripts/seed.py` gives the six dev users the password `password123` (document it in the file's docstring). New `backend/scripts/reset_password.py`: `python -m backend.scripts.reset_password <username>` generates a random temporary password, stores its hash, and prints it.

**Done when:** All existing tests pass using cookies; no code references `X-User-Id`; signup → me → logout works via curl.

**Tests:** signup (success, duplicate username, duplicate email, weak password), login (success, wrong password, unknown user, missing fields), protected route (valid cookie, no cookie, garbage token, expired token).

**Out of scope:** email sending, password reset via email, rate limiting.

---

## T3 — League setup: invite codes, my leagues, draft order, settings

**Branch:** `task/T3-league-setup`

**Goal:** Everything a league owner needs before the draft starts.

**Context:** `backend/routers/leagues.py`, `backend/services/league_service.py`, `backend/services/draft_service.py`, `backend/schemas/leagues.py`. `leagues.draft_order` (JSONB, nullable) already exists; `start_draft` currently always sets join order.

**Slices:**
1. **Invite code.** `leagues.invite_code` (String(12), unique, not null), generated at creation with `secrets` (8 chars, URL-safe, unambiguous). Included in `LeagueResponse` (members only can see it since only members can GET a league).
2. **Join by code.** `POST /api/v1/leagues/join {invite_code}` replaces `POST /{league_id}/join`. Unknown code → 404; not in `setup` → 409; already a member → 409. Joining sets `draft_order = null`. Update tests.
3. **My leagues.** `GET /api/v1/leagues` → leagues the current user is a member of (avoid N+1: one query with `selectinload`).
4. **Settings.** `leagues.pick_seconds` (SmallInteger, default 90). `PATCH /api/v1/leagues/{id} {name?, roster_size?, pick_seconds?}` — owner only (403), `setup` only (409), ranges validated (422). Include `pick_seconds` in responses.
5. **Draft order.** `PUT /api/v1/leagues/{id}/draft/order {user_ids: [...]}` — owner only, `setup` only, list must be a permutation of current member user ids (422 otherwise). `POST /api/v1/leagues/{id}/draft/order/randomize` — owner only, `setup` only, uses `random.SystemRandom().shuffle`. `GET /draft/state` already returns `draft_order`; in `setup` it shows the set order or, if null, join order.
6. **Start uses the order.** `start_draft` uses `draft_order` if set, else join order. Order locks once status is `drafting`.

**Done when:** Owner can create, share code, friends join by code, owner sets or randomizes order and pick clock, starts the draft, and the first pick goes to the first user in the chosen order.

**Tests:** 1 positive + 3 negative per endpoint above (e.g. order: valid permutation / non-owner / missing member / not in setup).

**Out of scope:** clock behavior (T7), WebSocket (T6).

---

## T4 — Relays in the data model and draft

**Branch:** `task/T4-relays`

**Goal:** Relays exist as draftable objects, a pick is a swimmer or a relay, and relay entries can be loaded by hand until the relay PDF parser exists (T9).

**Context:** `backend/db/models/{event,meet_entry,roster_pick}.py`, `backend/services/{ingestion_service,draft_service}.py`, `backend/schemas/{ingestion,leagues}.py`. The five men's relays are 200/400 Medley and 200/400/800 Freestyle; NCAA event numbers for men's relays/diving are 2, 3, 8, 9, 14, 15, 20, 21 (diving is excluded).

**Slices:**
1. **Schema.**
   - `events.is_relay` (Boolean, server default false). Relay events use `stroke` = `medley` or `freestyle`, `distance` = total yards.
   - New `relay_entries`: `id`, `meet_event_id` (FK), `team_key`, `team_display`, `seed_time_cs` (nullable), `entry_status`, `source_hash`, `ingested_at`; unique `(meet_event_id, team_key)`. Model in `backend/db/models/relay_entry.py`, registered in `models/__init__.py`. Copy `MeetEntry`'s style.
   - `roster_picks.athlete_id` becomes nullable; add nullable `relay_entry_id` (FK); add a CHECK constraint that exactly one is non-null (`num_nonnulls(athlete_id, relay_entry_id) = 1`); add unique `(league_member_id, relay_entry_id)`.
2. **Ingestion.** `POST /internal/v1/relay-entries/batch` (same idempotent hash/upsert behavior and per-row error reporting as entries after T1). Extend `POST /internal/v1/meets/upsert` so events can carry `is_relay`.
3. **Manual relay CLI.** `workers/ingest_relays_csv.py`: `python -m workers.ingest_relays_csv --csv path.csv --meet-id N`. CSV columns: `event_number,event_name,team,seed_time` (e.g. `2,200 Medley Relay,Florida,1:21.90`). Uses the same team-key normalization as T1 (import it from the same module — don't duplicate it). Creates missing relay events via meets upsert, then batch-upserts relay entries. Add a tiny committed example CSV in `workers/fixtures/`.
4. **Draft.** `DraftPickRequest` = exactly one of `athlete_id` / `relay_entry_id` (422 otherwise). Relay pool = relay entries in the league's meet. "Already picked in this league" applies per relay too. Roster size counts swimmers and relays together. `available_athletes` in draft state becomes `available_count` (swimmers + relays). `GET /roster` returns each pick with either `athlete` or `relay` (`RelaySummary {id, event_name, team_display, seed_time_cs}`).

**Done when:** Loading the example CSV creates relay events and entries idempotently; a draft can mix swimmers and relays; the DB rejects a pick row with both or neither set.

**Tests:** CHECK constraint (both/neither rejected), relay pick (success, already picked, not in pool, both ids sent), relay batch upsert (create, unchanged, updated, bad meet_event), CSV worker via `MockTransport`.

**Out of scope:** relay PDF parsing (T9), relay scoring (T5/T8).

---

## T5 — Projections, available pool, projected leaderboard (backend lane)

**Branch:** `lane/backend` (worktree `../psyched-backend`)

**Goal:** The numbers the draft room and autopick need.

**Slices:**
1. **Scoring module.** `backend/services/scoring.py` with pure functions: the two points tables, `points_for_place(place, is_relay)`, and tie-splitting given a list of `(id, rank_or_place)`. Pure-function tests cover: 1st, 16th, 17th (0), tie at 3rd (15.5 each), relay doubling, three-way tie crossing the 16 boundary.
2. **Projections.** `projected_points_for_meet(session, meet_id) -> {("athlete", id): float, ("relay", id): float}` — ranks by `seed_time_cs` per meet event (nulls excluded, ties split), sums per athlete across events. One or two queries total, no N+1.
3. **Available pool.** `GET /api/v1/leagues/{id}/draft/available?kind=swimmer|relay&event_number=&team_key=&q=` (members only). Each item: `kind`, `id`, display name/team, `projected_points`, and for swimmers their events `[{event_number, event_name, seed_time_cs, seed_rank}]`, for relays `{event_number, event_name, seed_time_cs, seed_rank}`. Excludes already-picked items. Sorted by projection desc.
4. **Autopick choice.** `choose_autopick(session, league) -> ("athlete"|"relay", id)` using Shared decisions tiebreaks. (Not wired to anything yet; T7 uses it.)
5. **Leaderboard.** `GET /api/v1/leagues/{id}/leaderboard` → members with `projected_points` and `actual_points` (0 until T8), sorted by actual then projected. Roster response gains `projected_points` per pick.

**Tests:** scoring pure functions; projections on a small fixture (ties, null seeds, relay double); available (filters, excludes picked, non-member 403, unknown league 404); autopick tiebreaks; leaderboard ordering.

---

## T6 — Live draft over WebSocket + Redis (backend lane)

**Branch:** `lane/backend`, after T5 is merged.

**Goal:** Every connected client sees each draft change within a second.

**Context:** `redis[hiredis]` is already a dependency (`redis.asyncio`). Redis runs in `docker-compose.yml` on 6379.

**Slices:**
1. **Full state.** Expand `DraftStateResponse` to include everything a client needs to render the room without other calls: `picks` (pick_number, user_id, kind, id, display name, team, projected_points), `members` (user_id, username, auto_draft — field present now, defaults false until T7). Keep existing fields.
2. **Redis wiring.** Settings `redis_url` (default `redis://localhost:6379/0`). Create/close one `redis.asyncio` client in the FastAPI lifespan (copy how `init_engine`/`dispose_engine` work). `backend/services/draft_events.py`: `publish_draft_changed(league_id)`.
3. **Publish after commit.** Every router that changes draft state (start, pick, order set/randomize, settings, join) calls `publish_draft_changed` **after** `session.commit()`. Never before commit.
4. **WebSocket.** `GET /api/v1/leagues/{id}/draft/ws`. Authenticate from the `session` cookie with T2's `get_user_from_token`; close with code 4401 if unauthenticated, 4403 if not a member. On connect send the current state. Subscribe to `league:{id}:draft`; on each message, load fresh state from the DB and send `{"type": "draft_state", "state": ...}`. Clean up the subscription on disconnect. Never let one socket's error crash the loop.
5. **Vite proxy.** Add `ws: true` to the `/api` proxy in `frontend/vite.config.ts` (only this line in frontend/).

**Tests:** publish called after commit for a pick (stub the publisher); WebSocket: initial state on connect, rejected without cookie, rejected for non-member, receives an update after a pick. If an in-memory Redis is needed for tests, propose adding `fakeredis` and ask first.

---

## T7 — Pick clock, autopick, auto-draft, dev draft script (backend lane)

**Branch:** `lane/backend`, after T6 is merged.

**Slices:**
1. **Schema.** `leagues.pick_deadline` (timestamptz, nullable), `leagues.paused_remaining_ms` (Integer, nullable), `league_members.auto_draft` (Boolean, default false).
2. **Deadlines.** Starting the draft and every pick set `pick_deadline = now + pick_seconds`. Draft completion clears it. Draft state includes `pick_deadline` (ISO UTC), `paused` (bool), and per-member `auto_draft`.
3. **Pause/resume.** `POST /api/v1/leagues/{id}/draft/pause` and `/resume` — owner only, `drafting` only. Pause stores remaining ms and nulls the deadline; resume restores `now + remaining`. Picks while paused → 409.
4. **Auto-draft toggle.** `PUT /api/v1/leagues/{id}/me/auto-draft {enabled}` — sets only the caller's flag.
5. **Clock loop.** `backend/services/draft_clock.py`: `async def tick(session, now) -> list[int]` (league ids it autopicked in) and a loop started in lifespan that calls `tick` every second with its own session, commits, and publishes for each changed league. A league needs an autopick when `drafting`, not paused, and (`pick_deadline <= now` **or** the current drafter has `auto_draft`). Use the same lock + validation path as `make_pick` (refactor `make_pick` minimally so the pick-insertion core is shared — don't duplicate it). Exceptions are logged per league and never stop the loop. Setting `draft_clock_enabled` (default True); tests set it False and call `tick` directly with a fixed `now`.
6. **Dev draft script.** `backend/scripts/dev_draft.py --meet-id N`: creates users `dev1`–`dev4` (password `password123`), a league owned by `dev1` with `pick_seconds=20`, joins the rest, sets `auto_draft` on `dev2`–`dev4`, prints the invite code and login. Idempotent on rerun (reuse users; create a new league each run is fine).

**Tests:** deadline set on start/pick; pause/resume math; pick while paused 409; tick autopicks on expiry; tick autopicks immediately for auto-draft member; tick ignores paused/complete/setup leagues; tick survives one league raising; non-owner cannot pause.

---

## F1 — Frontend shell, auth, leagues, lobby (frontend lane)

**Branch:** `lane/frontend` (worktree `../psyched-frontend`). Start after T4 is merged. Touch only `frontend/`.

**Add dependencies** (pin exact current stable versions): `@mantine/core`, `@mantine/hooks`, `@mantine/notifications`, `@tanstack/react-query`, `react-router-dom`; dev: `vitest`, `@testing-library/react`, `jsdom`, and whatever Mantine's Vite setup guide requires (PostCSS preset).

**Structure:**
- `src/api/client.ts` — `fetch` wrapper, `credentials: "include"`, JSON, throws a typed `ApiError {status, detail}`.
- `src/api/types.ts` — TypeScript types mirroring the backend Pydantic schemas exactly (read `backend/schemas/*.py`). No `any`.
- `src/hooks/` — one hook per resource using TanStack Query (`useMe`, `useLeagues`, `useLeague`, `useDraftState`, mutations for create/join/order/settings/start). Components never call `fetch` directly.
- `src/pages/` — `LoginPage`, `SignupPage`, `LeaguesPage` (list + create + join by code), `LobbyPage` (members, copyable invite code, owner-only: settings form, order editor with up/down or drag, randomize button, start button).
- `src/App.tsx` — Mantine provider (light/dark auto), Notifications, QueryClient, router, a guard that redirects to `/login` on 401.

**Requirements:** responsive for phones and laptops (Mantine `AppShell`, test at 375px wide). Error states and loading states on every page.

**Done when:** `npm run build` and `npm run lint` pass; against a local backend you can sign up, create a league, see the invite code, join from a second browser profile, reorder/randomize, change settings, and start the draft.

**Tests (Vitest):** `client.ts` (ok response, 401 → ApiError, non-JSON error body, network failure) and the order-editor permutation logic.

---

## F2 — Draft room, rosters, leaderboard

**Branch:** `task/F2-draft-room`. Start after **T7 and F1** are merged into `main`.

**Slices:**
1. **`useDraftSocket(leagueId)`** — opens `ws(s)://<host>/api/v1/leagues/{id}/draft/ws`, writes each `draft_state` message into the TanStack Query cache for `useDraftState`, reconnects with exponential backoff (cap ~10s), re-fetches state on reconnect, exposes `connected` status. Cleans up on unmount.
2. **`useCountdown(deadlineIso, paused)`** — local countdown from the server deadline; no server ticks.
3. **Draft room page** — on-the-clock banner with countdown (highlight when it's you), pick board (rounds × members grid, snake order visible), available list from `/draft/available` with tabs Swimmers/Relays, filters (event, team, search), sort by projection, a Pick button enabled only on your turn, your auto-draft switch, owner pause/resume, connection indicator. Phone layout: tabs for Board / Available / My Team.
4. **Rosters page** and **Leaderboard page** (projected and actual columns; actual shows 0 until T8 ships).

**Tests (Vitest):** `useCountdown` (counts down, paused freezes, past deadline shows 0, null deadline), socket reconnect/backoff logic with a fake WebSocket.

**Done when:** With `backend/scripts/dev_draft.py` running a league, logging in as `dev1` shows bots picking live, the countdown resets each pick, and two browsers stay in sync.

---

## T8 — Results PDF, real scoring, leaderboard actuals

**Blocked until:** Gunnar puts the 2026 NCAA results PDF in `workers/fixtures/local/`.

**Branch:** `task/T8-results`

**Slices:**
1. **Inspect the PDF first.** Extract text with pdfplumber, report the format (finals vs prelims sections, relay sections, columns), and propose the parser shape **before** writing it. `workers/parsers/ncaa_results.py` exists for a simple text format and may or may not fit.
2. **Individual finals.** Parse finals places/times/status per event (A and B finals); ignore prelims. Upsert into `results` via the existing batch endpoint (`source_type: "pdf"`).
3. **Relay results.** New `relay_results` table mirroring `results` but keyed by unique `relay_entry_id`; batch upsert endpoint; parse relay finals.
4. **Actual points.** `actual_points` in leaderboard and roster responses computed with `backend/services/scoring.py` from finals places (ties split, DQ/DNS/SCR 0, relays double).
5. Worker CLI: `python -m workers.ingest_results --pdf ... --meet-id N`, idempotent; rerunning after later sessions only updates changed rows.

**Tests:** parser on a small synthetic text sample shaped like the real PDF (committed), scoring end-to-end on a fixture league, idempotent rerun.

---

## T9 — Relay-entries PDF parser

**Blocked until:** Gunnar puts the 2026 relay entries/psych PDF in `workers/fixtures/local/`. If T8 is in flight, merge T8 first, then rebase this branch and fix the migration `down_revision` if both added one.

**Branch:** `task/T9-relay-pdf`

**Do:** Inspect the PDF and report its format first. Then add `workers/parsers/ncaa_relay_psych.py` producing the same rows the T4 CSV worker sends, and let `workers/ingest_relays_csv.py` (or a sibling `ingest_relays_pdf.py`) accept the PDF. Reuse T1's team-key normalization.

**Tests:** parser on a committed synthetic text sample; idempotent rerun via `MockTransport`.

---

## T10 — Deploy to Railway

**Branch:** `task/T10-deploy`

**Do (check Railway's current docs and pricing while doing this — don't rely on memory):**
1. FastAPI serves `frontend/dist` (built during deploy) at `/`, with SPA fallback to `index.html` for non-`/api`, non-`/internal`, non-`/health` paths.
2. Settings accept Railway's `DATABASE_URL` (`postgresql://…`) and convert it to `postgresql+asyncpg://…`; `REDIS_URL` from Railway's Redis. `cookie_secure=True`, strong `JWT_SECRET` and `INGESTION_API_KEY` from env.
3. Release step runs `alembic upgrade head`. Start command runs uvicorn on `$PORT`. Exactly **one** instance (the clock loop assumes one).
4. A `docs/deploy.md` with the exact Railway steps, env vars, and how to run the workers from the laptop: `python -m workers.ingest_pdf --api-base https://<app>.up.railway.app --api-key $INGESTION_API_KEY ...`.

**Done when:** A friend's phone can sign up, join by code, and draft live against the deployed URL.
