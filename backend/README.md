# Events backend

Django + DRF API for the Event Attendance Hub, deployed standalone at
https://events.kentbusinesscollege.net and connected to the Communication Centre.

- **Nobody signs in to Events.** The Communication Centre's button links to
  `/api/v1/auth/enter/?pass=...` with a one-time pass (60 seconds, single use)
  that carries the person's Communication Centre id, email, name and role.
  There are no passwords, sign-up or password reset. See `accounts/entry.py`.
- **Roles:** `director` (everything, allocation, reports) and `agent` (only the
  events allocated to them whose calling window is open). See `api_events/scope.py`.
  Directors allocate events on the Communication Centre's Director page (Event
  allocation tab); an event allocated to nobody is hidden from every agent.
- **Data in:** n8n writes Eventbrite rows to `eventbrite_events` and
  `eventbrite_attendees` (see `N8N_DATABASE_HANDOVER.md`). Every cycle (about
  every five minutes) the Communication Centre's `callcentre-worker` calls
  `integration/sync/`, which refreshes the agent list and turns new rows into
  events, people and bookings. Events runs no worker of its own. See
  `api_events/intake.py`.
- **Calling windows:** confirmation calls open 2 days before (weekends and
  holidays move it back, so Monday events open on Friday) and close at the start;
  optional feedback calls (1–5 rating + comment) run for 7 days after the event.
  See `api_events/windows.py`.

Older documents (`INTEGRATION_PLAN.md`, `SCHEMA_REVIEW.md`,
`MIGRATION_EXECUTION.md`, `MIGRATION_PLAN.txt`, `WORKFLOW_DATABASE.md`)
describe the previous Supabase/Google Sheets plan and are kept for history only.

## Database changes are SQL, not migrations

Schema changes are hand-written files in `sql/`, run in order in the Neon SQL
editor. Django migrations are not used; `manage.py` blocks `migrate` against
Neon. Tests build their tables straight from the models
(`config/test_runner.py`), so a model change also needs a matching SQL file.

| File | What it does |
| --- | --- |
| `sql/001_eventbrite_intake.sql` | The two tables n8n writes |
| `sql/002_entry_allocation_feedback.sql` | Entry passes, director/agent users, allocation, feedback calls |
| `sql/003_event_calls.sql` | Zoom calls: each agent's line, and one row per press of Call with its matched result, recordings and transcript |

## Running

```powershell
.\.venv\Scripts\python.exe manage.py test --settings=config.test_settings   # SQLite, never touches Neon
.\.venv\Scripts\python.exe manage.py runserver 8000
.\.venv\Scripts\python.exe manage.py make_entry_pass --cc-user-id 1 --email you@example.com --name "You" --role director
```

`make_entry_pass` prints a one-minute link that does what the Communication
Centre's button will do, for testing before that side exists.

## Configuration

Copy `.env.example` to `.env` and fill it in. Secrets live only in `.env` or
the server environment, never in the repository.

## API overview (paths under /api/v1/)

| Path | Who | Purpose |
| --- | --- | --- |
| `auth/enter/?pass=` | anyone with a pass | Signs in and redirects into the app |
| `auth/me/`, `auth/logout/`, `auth/csrf/`, `auth/config/` | signed in / public | Session helpers; `config` returns the Communication Centre sign-in URL |
| `my/calls/` | director, agent | Open confirmation (required) and feedback (optional) work, and `numbers`: the person's own calls, outcomes and feedback today, this week and last week |
| `events/`, `people/`, `registrations/` | director writes, agent reads in scope | Records; agents only see their open events |
| `events/{id}/allocation/` | director | GET / PUT `{"all_agents": bool, "agent_ids": [...]}` |
| `registrations/{id}/intent|attendance|undo/`, `bulk-intent/`, `bulk-attendance/` | director, agent | Call outcomes, with `expected_version` (409 on conflict) |
| `registrations/{id}/dial/` | director, agent | Call through Zoom Phone: records the press, returns `zoomphonecall://<number>?callerid=<agent line>` |
| `calls/?booking_id=` | director, agent (scoped) | Zoom calls with result, length, recordings (Communication Centre player links) and transcript |
| `registrations/{id}/feedback/` | director, agent | `{"outcome": "answered|no_answer|declined", "rating": 1-5, "comment": ""}`, after the event |
| `notes/`, `follow-ups/`, `activities/`, `attendance/`, `feedback/` | director, agent (scoped) | Notes, call-backs, history |
| `users/` | director, agent | Staff list (call-back owners, allocation); read-only |
| `dashboard/`, `reports/`, `sync-runs/` | director | Figures and intake history |
| `stats/?range=&event_id=` | director | Calls, outcomes and feedback for the events in the range, in total and per person, plus the feedback ratings and latest comments. See `api_events/stats.py` |
| `integration/sync/` | Communication Centre worker (`X-Integration-Key`) | POST `{"agents": [{"id": 12, "email": "...", "name": "...", "zoom_phone_number": "+44..."}]}`: applies the active specialists, imports new n8n rows, and returns the Zoom `dials` to match |
| `integration/calls/` | Communication Centre worker (`X-Integration-Key`) | POST `{"calls": [...]}`: each dial's matched Zoom call (or `unmatched`), recordings and transcript |
| `integration/agent-tasks/?cc_user_id=`, `integration/summary/` | Communication Centre server (`X-Integration-Key`) | Today-page tasks and director panel |
| `integration/allocations/` | Communication Centre server (`X-Integration-Key`) | The Communication Centre Director page's **Event allocation** tab. GET `?days=60`: events still to call about, who has each, agents, recent changes. POST `{"actor": {...}, "reason": "", "changes": [{"event_id", "all_agents", "agent_ids", "expected"}]}`: all or nothing, 409 if an event changed since the page loaded. Agents are Communication Centre ids. See `api_events/allocation.py` |

`id` is the Communication Centre `auth_user` id, the same id its entry passes carry.
