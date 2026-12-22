# Personal API for Your Life (`personal-life-api`)

Project **#1** from *"F\*\*k Doomscrolling, Build These Projects Instead"* (Shade of Code): a unified, self-owned REST API + dark-mode personal feed dashboard.

**v1 ships with:**
- **Unified Event API (`/api/v1/*`)** backed by local SQLite (`data/life.db`) — zero external database required.
- **Real GitHub Commit Connector** — sync commits from any public GitHub profile (or add a Personal Access Token for private repos and 5,000 req/hr). Tokens are used in-memory per request and never written to SQLite.
- **Extensible Connector Protocol** (`connectors/base.py`) + generic **`POST /api/v1/events`** ingestion endpoint so you can plug in reading lists, workouts, sleep logs, or Project #4's screen-time tracker later without changing the core schema.
- **Interactive Dashboard** — KPI strip (events, current/longest streak, 7d/30d, active days), 16-week contribution heatmap, searchable/filterable feed, live API Explorer with `curl` snippets, and a one-click JSON export.
- **Offline Demo Mode** — load realistic sample commit history marked `is_demo: true` and clear it anytime without touching your real synced data.

## Quick Start

```powershell
cd C:\Users\ASUS\.gemini\antigravity\scratch\personal-life-api
python app.py
```

Open `http://127.0.0.1:5050` in your browser.

*(Dependencies `Flask`, `Flask-Cors`, `requests`, and `python-dotenv` are listed in `requirements.txt` if you run in a fresh virtualenv.)*

## Optional Configuration (`.env`)

Copy `.env.example` to `.env`:

| Variable | Default | Purpose |
| --- | --- | --- |
| `HOST` / `PORT` | `127.0.0.1` / `5050` | Bind address & port |
| `GITHUB_USERNAME` | *(empty)* | Default username for one-click sync |
| `GITHUB_TOKEN` | *(empty)* | Optional server-side token (never returned by API) |
| `LIFE_API_KEY` | *(empty)* | If set, write endpoints require `X-API-Key` header |
| `REQUIRE_KEY_FOR_READ` | `false` | Set `true` to protect `GET` endpoints too |
| `DATABASE_URL` | *(empty)* | Optional PostgreSQL URL (e.g. Neon Postgres) — switches automatically from SQLite to Postgres |
| `LIFE_DB_PATH` | `data/life.db` | Path to SQLite database file (when `DATABASE_URL` is unset) |

## Deploying Live (Vercel + Neon Postgres)

This repo includes [vercel.json](vercel.json) and automatic SQLite/PostgreSQL switching in `db.py`:

1. Import `Nihar10/personal-life-api` into **Vercel** (Python Flask runtime auto-detects `app` in `app.py`).
2. Add **Neon Postgres** from the Vercel Marketplace so `DATABASE_URL` is provisioned automatically (without `DATABASE_URL`, Vercel falls back to ephemeral `/tmp/life.db`).
3. Set `LIFE_API_KEY` in Vercel Environment Variables to keep the dashboard readable while protecting `POST`/`DELETE` routes (use the **Unlock Writes** button in the top bar).
4. Optionally set `GITHUB_USERNAME` / `GITHUB_TOKEN` in Vercel Environment Variables for one-click server-side syncs.

## Key API Endpoints

| Method | Endpoint | Description |
| --- | --- | --- |
| `GET` | `/api/v1/health` | Status, uptime, event counts, registered connectors |
| `GET` | `/api/v1/summary` | Streaks, 7d/30d counts, top repos, top languages |
| `GET` | `/api/v1/feed` | Paginated feed (`?source=`, `?type=`, `?repo=`, `?q=`, `?include_demo=`, `?limit=`, `?offset=`) |
| `GET` | `/api/v1/stats/heatmap` | Daily counts for the last N days (`?days=112`) |
| `POST` | `/api/v1/events` | Ingest any custom life event (idempotent when `external_id` is supplied) |
| `GET` / `DELETE` | `/api/v1/events/:id` | Read or delete a single event |
| `POST` | `/api/v1/github/sync` | Trigger live GitHub commit sync |
| `GET` | `/api/v1/connectors` | List connectors & last sync status |
| `GET` | `/api/v1/sync/history` | Recent sync run logs |
| `POST` / `DELETE` | `/api/v1/demo/seed`, `/api/v1/demo` | Load or clear demo commits |
| `GET` | `/api/v1/export` | Download full dataset as JSON |

## Running Tests

```powershell
python -m unittest discover -s tests -v
```

## Adding a Future Connector (Reading, Workouts, Sleep, etc.)

1. Subclass `BaseConnector` in `connectors/<name>.py`.
2. Return normalized event dicts (`external_id`, `source`, `event_type`, `title`, `summary`, `url`, `occurred_at`, `tags`, `metadata`).
3. Register it in `app.py` (or push events straight to `POST /api/v1/events` from any script/webhook).
