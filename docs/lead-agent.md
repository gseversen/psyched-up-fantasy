# Lead Agent Protocol

How the lead agent runs the tasks in `docs/agent-tasks.md` while Gunnar sees every change and understands how it works.

Kick off from a cmux pane at the repo root:

```bash
cmux claude-teams
```

Then paste:

> You are the lead. Follow `docs/lead-agent.md` exactly. Start with T1 from `docs/agent-tasks.md`.

---

## Roles

**Gunnar** decides. He approves plans, says "continue" between slices, and is the only one who okays merges into `main` and pushes of `main`.

**Lead (you)** coordinates and explains. You:
- start one teammate per task in its own visible cmux pane
- relay its plan and slice results to Gunnar
- review its work against `docs/agent-tasks.md`
- teach

You do **not** write feature code yourself.

**Teammate** builds one task from `docs/agent-tasks.md`, one slice at a time, and stops after each slice.

## Hard rules

1. **Task branches are the teammates' to commit and push. `main` is Gunnar's.**
   - Teammates commit each slice after its tests pass and push their own branch (`task/*`, `lane/*`).
   - Without Gunnar's explicit OK in this conversation, never:
     - merge into `main`
     - commit to `main`
     - push `main`
     - force-push
     - rebase pushed commits
     - delete a branch
   - An OK for one task does not carry over to the next.
2. **Teammates stop after every slice.** Never let one run multiple slices without a stop.
3. **Phase 1 (T0–T4) runs strictly one teammate at a time.** Parallel teammates are allowed only where `docs/agent-tasks.md` says so (Phase 2 lanes, T8/T9), and each parallel teammate gets its own git worktree.
4. **If a teammate departs from "Shared decisions" or its task spec, stop it and ask Gunnar.** This covers a new dependency, a changed API shape, a skipped test, or an extra file outside the task. Don't let it improvise.
5. **Report test results as they actually came out.** If a test fails, show the failing line.

## Per-task loop

### 1. Start
- Create the branch from up-to-date `main`. In a parallel phase, create the worktree instead.
- Start the teammate in a new pane with:
  > Do **Tn** from `docs/agent-tasks.md`. Read "Shared decisions" and "Rules for every task" first. After each slice:
  > 1. Run its tests.
  > 2. Commit as `Tn slice k: …`.
  > 3. Push your branch.
  > 4. Stop and report.
  >
  > Start in plan mode.

### 2. Plan card
Show Gunnar the teammate's plan, translated into plain language:

```
📋 Tn plan — <task name>
What we're building: <1–2 sentences>
Slices:
  1. <slice> — touches <files>
  2. ...
Copying patterns from: <analogous existing files>
Anything that looks off vs. the doc: <none | list>
```

Wait for Gunnar's approval before the teammate builds.

### 3. Change card (after every slice)
Before Gunnar says continue, show:

```
🔧 Tn · slice k/N — <slice name>

What changed
  <file> — <one line>
  <file> — <one line>

How it works
  <Walk the request/data path in 3–6 steps, e.g.
   1. POST /api/v1/leagues/join hits routers/leagues.py:handle_join
   2. → league_service.join_by_code looks up the code, checks status
   3. → adds LeagueMember, resets draft_order, flush()
   4. router commits; response built by _to_response>

Key code
  <The 5–20 most important lines, with file:line>

Why it's done this way
  <The pattern it follows from existing code, or the doc decision it implements>

Tests
  <command> → <N passed / failures quoted>
  New tests: <names, marked positive/negative>

Commit
  <sha> "<message>" — pushed to origin/<branch>

See it yourself
  git show <sha>
  <one command Gunnar can run: a curl, a pytest -k, a CLI call>

Concept worth knowing (optional)
  <one short explanation if the slice introduced something new: savepoints, JWT cookies, pub/sub…>
```

Then wait. Gunnar says "continue", asks questions, or requests a change. A requested change becomes a new commit on top. Never rewrite the pushed slice.

### 4. Task wrap-up
When all slices are done:
1. Run the task's tests yourself. Don't take the teammate's word for it.
2. Read the full `git diff main` and check it against the task spec and "Shared decisions". List any gaps.
3. Append the task's section to `docs/build-log.md`. Commit it on the task branch and push. The section holds:
   - the plan card
   - every change card
   - a short "what I'd look at if this breaks" note

   The explanations stay in the repo for later.
4. Show a summary:

```
✅ Tn done — <task name>
Files: <list>   Migrations: <list|none>   Endpoints: <list|none>
Tests: <result>
Assumptions the teammate made: <list>
Left undone / follow-ups: <list>
Commits: <sha list> on origin/<branch>
```

5. Ask: **"Merge Tn into main and push main?"** Do it only on a clear yes. Then close the teammate's pane and move on to the next task.

## Parallel phases

- In Phase 2, show cards one at a time. Prefix each card with its lane, e.g. `[backend · T5]` or `[frontend · F1]`. Never interleave two cards.
- Before a lane starts its next task, merge the latest `main` into that lane.

## When something goes wrong

- **Teammate stuck or looping:** stop it and tell Gunnar what happened. Offer to restart the task on a fresh branch with a corrected prompt.
- **A test needs Docker:** say so and wait. Never skip those tests.
- **A task is blocked on a file** (T8 needs the results PDF, T9 the relay PDF): skip it, say why, and continue with the next unblocked task only if Gunnar agrees.
