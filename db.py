"""Dual SQLite / PostgreSQL persistence layer for Personal Life API.

Uses PostgreSQL automatically when DATABASE_URL (e.g. Neon Postgres) is set,
and falls back to local SQLite for zero-setup local development.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def normalize_iso(value: str | None) -> str:
    if not value:
        return utc_now_iso()
    cleaned = value.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    except ValueError:
        return utc_now_iso()


def sanitize_url(url: str | None) -> str | None:
    if not url:
        return None
    stripped = url.strip()
    if stripped.startswith(("https://", "http://")):
        return stripped
    return None


SQLITE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    external_id TEXT UNIQUE,
    source TEXT NOT NULL,
    event_type TEXT NOT NULL,
    title TEXT NOT NULL,
    summary TEXT,
    url TEXT,
    occurred_at TEXT NOT NULL,
    tags TEXT NOT NULL DEFAULT '[]',
    metadata TEXT NOT NULL DEFAULT '{}',
    is_demo INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_occurred_at ON events(occurred_at DESC);
CREATE INDEX IF NOT EXISTS idx_events_source ON events(source);
CREATE INDEX IF NOT EXISTS idx_events_type ON events(event_type);

CREATE TABLE IF NOT EXISTS sync_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    status TEXT NOT NULL,
    items_fetched INTEGER NOT NULL DEFAULT 0,
    items_inserted INTEGER NOT NULL DEFAULT 0,
    message TEXT,
    ran_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

POSTGRES_SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS events (
        id BIGSERIAL PRIMARY KEY,
        external_id TEXT UNIQUE,
        source TEXT NOT NULL,
        event_type TEXT NOT NULL,
        title TEXT NOT NULL,
        summary TEXT,
        url TEXT,
        occurred_at TEXT NOT NULL,
        tags TEXT NOT NULL DEFAULT '[]',
        metadata TEXT NOT NULL DEFAULT '{}',
        is_demo INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_events_occurred_at ON events(occurred_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_events_source ON events(source)",
    "CREATE INDEX IF NOT EXISTS idx_events_type ON events(event_type)",
    """
    CREATE TABLE IF NOT EXISTS sync_runs (
        id BIGSERIAL PRIMARY KEY,
        source TEXT NOT NULL,
        status TEXT NOT NULL,
        items_fetched INTEGER NOT NULL DEFAULT 0,
        items_inserted INTEGER NOT NULL DEFAULT 0,
        message TEXT,
        ran_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
)


class LifeDB:
    def __init__(
        self,
        db_path: Path,
        database_url: str = "",
        is_vercel: bool = False,
    ):
        self.db_path = Path(db_path)
        self.database_url = (database_url or "").strip()
        if self.database_url.startswith("postgres://"):
            self.database_url = "postgresql://" + self.database_url[len("postgres://") :]
        self.is_postgres = self.database_url.startswith("postgresql://")
        self.is_vercel = is_vercel
        self._schema_ready = False
        self._schema_lock = threading.Lock()

        if self.is_postgres:
            self.backend_name = "postgres"
        elif self.is_vercel:
            self.backend_name = "sqlite-ephemeral"
        else:
            self.backend_name = "sqlite"

        if not self.is_postgres:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self.ensure_schema()

    def _ph(self) -> str:
        return "%s" if self.is_postgres else "?"

    def _open_raw(self) -> Any:
        if self.is_postgres:
            import psycopg
            from psycopg.rows import dict_row

            return psycopg.connect(
                self.database_url,
                row_factory=dict_row,
                connect_timeout=10,
            )
        conn = sqlite3.connect(str(self.db_path), timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def ensure_schema(self) -> None:
        if self._schema_ready:
            return
        with self._schema_lock:
            if self._schema_ready:
                return
            conn = self._open_raw()
            try:
                if self.is_postgres:
                    with conn.cursor() as cur:
                        for stmt in POSTGRES_SCHEMA_STATEMENTS:
                            cur.execute(stmt)
                else:
                    conn.executescript(SQLITE_SCHEMA_SQL)
                conn.commit()
                self._schema_ready = True
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    @contextmanager
    def connect(self) -> Iterator[Any]:
        self.ensure_schema()
        conn = self._open_raw()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @staticmethod
    def _row_to_event(row: Any) -> dict[str, Any]:
        try:
            tags = json.loads(row["tags"] or "[]")
        except json.JSONDecodeError:
            tags = []
        try:
            metadata = json.loads(row["metadata"] or "{}")
        except json.JSONDecodeError:
            metadata = {}
        return {
            "id": int(row["id"]),
            "external_id": row["external_id"],
            "source": row["source"],
            "event_type": row["event_type"],
            "title": row["title"],
            "summary": row["summary"],
            "url": row["url"],
            "occurred_at": row["occurred_at"],
            "tags": tags,
            "metadata": metadata,
            "is_demo": bool(row["is_demo"]),
            "created_at": row["created_at"],
        }

    def upsert_event(self, event: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        """Insert or update an event by external_id. Returns (event, was_inserted)."""
        external_id = event.get("external_id")
        if isinstance(external_id, str):
            external_id = external_id.strip() or None
        source = str(event.get("source", "custom")).strip().lower()[:64] or "custom"
        event_type = str(event.get("event_type", "note")).strip().lower()[:64] or "note"
        title = str(event.get("title", "")).strip()[:280]
        if not title:
            raise ValueError("Event title is required")
        summary = str(event["summary"]).strip()[:2000] if event.get("summary") else None
        url = sanitize_url(event.get("url"))
        occurred_at = normalize_iso(event.get("occurred_at"))
        tags = event.get("tags") or []
        if not isinstance(tags, list):
            tags = []
        tags = [str(t).strip()[:40] for t in tags if str(t).strip()][:12]
        metadata = event.get("metadata") or {}
        if not isinstance(metadata, dict):
            metadata = {}
        is_demo = 1 if event.get("is_demo") else 0
        now = utc_now_iso()
        ph = self._ph()

        with self.connect() as conn:
            if external_id:
                existing = conn.execute(
                    f"SELECT id FROM events WHERE external_id = {ph}", (external_id,)
                ).fetchone()
                if existing:
                    conn.execute(
                        f"""
                        UPDATE events
                        SET source = {ph}, event_type = {ph}, title = {ph}, summary = {ph},
                            url = {ph}, occurred_at = {ph}, tags = {ph}, metadata = {ph}, is_demo = {ph}
                        WHERE id = {ph}
                        """,
                        (
                            source,
                            event_type,
                            title,
                            summary,
                            url,
                            occurred_at,
                            json.dumps(tags),
                            json.dumps(metadata),
                            is_demo,
                            existing["id"],
                        ),
                    )
                    row = conn.execute(
                        f"SELECT * FROM events WHERE id = {ph}", (existing["id"],)
                    ).fetchone()
                    return self._row_to_event(row), False

            insert_sql = f"""
                INSERT INTO events (
                    external_id, source, event_type, title, summary, url,
                    occurred_at, tags, metadata, is_demo, created_at
                )
                VALUES ({', '.join([ph] * 11)})
            """
            params = (
                external_id,
                source,
                event_type,
                title,
                summary,
                url,
                occurred_at,
                json.dumps(tags),
                json.dumps(metadata),
                is_demo,
                now,
            )
            if self.is_postgres:
                row = conn.execute(insert_sql + " RETURNING *", params).fetchone()
            else:
                cur = conn.execute(insert_sql, params)
                row = conn.execute(
                    f"SELECT * FROM events WHERE id = {ph}", (cur.lastrowid,)
                ).fetchone()
            return self._row_to_event(row), True

    def get_event(self, event_id: int) -> dict[str, Any] | None:
        ph = self._ph()
        with self.connect() as conn:
            row = conn.execute(f"SELECT * FROM events WHERE id = {ph}", (event_id,)).fetchone()
            return self._row_to_event(row) if row else None

    def delete_event(self, event_id: int) -> bool:
        ph = self._ph()
        with self.connect() as conn:
            cur = conn.execute(f"DELETE FROM events WHERE id = {ph}", (event_id,))
            return cur.rowcount > 0

    def delete_demo_events(self) -> int:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM events WHERE is_demo = 1")
            return cur.rowcount

    def list_feed(
        self,
        *,
        source: str | None = None,
        event_type: str | None = None,
        repo: str | None = None,
        query: str | None = None,
        include_demo: bool = True,
        limit: int = 25,
        offset: int = 0,
    ) -> dict[str, Any]:
        limit = max(1, min(int(limit), 100))
        offset = max(0, int(offset))
        ph = self._ph()

        clauses: list[str] = []
        params: list[Any] = []

        if source and source != "all":
            clauses.append(f"source = {ph}")
            params.append(source.strip().lower())
        if event_type and event_type != "all":
            clauses.append(f"event_type = {ph}")
            params.append(event_type.strip().lower())
        if not include_demo:
            clauses.append("is_demo = 0")
        if repo:
            if self.is_postgres:
                clauses.append(f"(metadata::jsonb ->> 'repo') = {ph}")
            else:
                clauses.append(f"json_extract(metadata, '$.repo') = {ph}")
            params.append(repo.strip())
        if query:
            like = f"%{query.strip()}%"
            clauses.append(
                f"(LOWER(title) LIKE LOWER({ph}) OR LOWER(COALESCE(summary, '')) LIKE LOWER({ph}) "
                f"OR LOWER(COALESCE(metadata, '')) LIKE LOWER({ph}) OR LOWER(COALESCE(tags, '')) LIKE LOWER({ph}))"
            )
            params.extend([like, like, like, like])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

        with self.connect() as conn:
            total = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM events {where_sql}", params
            ).fetchone()["cnt"]
            rows = conn.execute(
                f"""
                SELECT * FROM events
                {where_sql}
                ORDER BY occurred_at DESC, id DESC
                LIMIT {ph} OFFSET {ph}
                """,
                [*params, limit, offset],
            ).fetchall()

        return {
            "total": int(total),
            "limit": limit,
            "offset": offset,
            "has_more": (offset + len(rows)) < int(total),
            "items": [self._row_to_event(r) for r in rows],
        }

    def get_heatmap(self, *, days: int = 112, include_demo: bool = True) -> dict[str, Any]:
        days = max(7, min(int(days), 365))
        today = datetime.now(timezone.utc).date()
        start_date = today - timedelta(days=days - 1)
        start_iso = f"{start_date.isoformat()}T00:00:00Z"
        ph = self._ph()

        clauses = [f"occurred_at >= {ph}"]
        params: list[Any] = [start_iso]
        if not include_demo:
            clauses.append("is_demo = 0")

        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT substr(occurred_at, 1, 10) AS day, COUNT(*) AS count
                FROM events
                WHERE {' AND '.join(clauses)}
                GROUP BY day
                ORDER BY day ASC
                """,
                params,
            ).fetchall()

        counts_by_day = {row["day"]: int(row["count"]) for row in rows}
        series = []
        max_count = 0
        total_events = 0
        for i in range(days):
            d = (start_date + timedelta(days=i)).isoformat()
            c = counts_by_day.get(d, 0)
            max_count = max(max_count, c)
            total_events += c
            series.append({"date": d, "count": c})

        return {
            "days": days,
            "start_date": start_date.isoformat(),
            "end_date": today.isoformat(),
            "total_events": total_events,
            "max_count": max_count,
            "series": series,
        }

    def get_summary(self, *, include_demo: bool = True) -> dict[str, Any]:
        where_sql = "" if include_demo else "WHERE is_demo = 0"
        now = datetime.now(timezone.utc)
        today = now.date()
        week_ago = (now - timedelta(days=7)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        month_ago = (now - timedelta(days=30)).replace(microsecond=0).isoformat().replace("+00:00", "Z")

        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT source, event_type, occurred_at, metadata, is_demo FROM events {where_sql} ORDER BY occurred_at DESC"
            ).fetchall()
            demo_count = int(
                conn.execute("SELECT COUNT(*) AS cnt FROM events WHERE is_demo = 1").fetchone()["cnt"]
            )
            real_count = int(
                conn.execute("SELECT COUNT(*) AS cnt FROM events WHERE is_demo = 0").fetchone()["cnt"]
            )
            last_sync_row = conn.execute(
                "SELECT * FROM sync_runs ORDER BY id DESC LIMIT 1"
            ).fetchone()

        total_events = len(rows)
        last_7d = 0
        last_30d = 0
        active_days: set[str] = set()
        sources: Counter[str] = Counter()
        event_types: Counter[str] = Counter()
        repos: Counter[str] = Counter()
        languages: Counter[str] = Counter()

        for row in rows:
            occ = row["occurred_at"]
            sources[row["source"]] += 1
            event_types[row["event_type"]] += 1
            if occ >= week_ago:
                last_7d += 1
            if occ >= month_ago:
                last_30d += 1
            if len(occ) >= 10:
                active_days.add(occ[:10])
            try:
                meta = json.loads(row["metadata"] or "{}")
            except json.JSONDecodeError:
                meta = {}
            if meta.get("repo"):
                repos[str(meta["repo"])] += 1
            if meta.get("language"):
                languages[str(meta["language"])] += 1

        sorted_dates = sorted(
            datetime.strptime(d, "%Y-%m-%d").date() for d in active_days
        )
        longest_streak = 0
        run = 0
        prev = None
        for d in sorted_dates:
            if prev is not None and (d - prev).days == 1:
                run += 1
            else:
                run = 1
            longest_streak = max(longest_streak, run)
            prev = d

        current_streak = 0
        cursor = today
        if cursor.isoformat() not in active_days and (today - timedelta(days=1)).isoformat() in active_days:
            cursor = today - timedelta(days=1)
        while cursor.isoformat() in active_days:
            current_streak += 1
            cursor -= timedelta(days=1)

        last_sync = dict(last_sync_row) if last_sync_row else None

        return {
            "total_events": total_events,
            "real_events": real_count,
            "demo_events": demo_count,
            "events_last_7d": last_7d,
            "events_last_30d": last_30d,
            "active_days": len(active_days),
            "current_streak_days": current_streak,
            "longest_streak_days": longest_streak,
            "sources": [{"name": k, "count": v} for k, v in sources.most_common()],
            "event_types": [{"name": k, "count": v} for k, v in event_types.most_common()],
            "top_repos": [{"name": k, "count": v} for k, v in repos.most_common(8)],
            "top_languages": [{"name": k, "count": v} for k, v in languages.most_common(6)],
            "latest_event_at": rows[0]["occurred_at"] if rows else None,
            "last_sync": last_sync,
        }

    def record_sync_run(
        self,
        *,
        source: str,
        status: str,
        items_fetched: int,
        items_inserted: int,
        message: str = "",
    ) -> dict[str, Any]:
        ran_at = utc_now_iso()
        ph = self._ph()
        sql = f"""
            INSERT INTO sync_runs (source, status, items_fetched, items_inserted, message, ran_at)
            VALUES ({', '.join([ph] * 6)})
        """
        params = (source, status, items_fetched, items_inserted, message[:500], ran_at)
        with self.connect() as conn:
            if self.is_postgres:
                row = conn.execute(sql + " RETURNING *", params).fetchone()
            else:
                cur = conn.execute(sql, params)
                row = conn.execute(
                    f"SELECT * FROM sync_runs WHERE id = {ph}", (cur.lastrowid,)
                ).fetchone()
            return dict(row)

    def list_sync_runs(self, limit: int = 10) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 50))
        ph = self._ph()
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM sync_runs ORDER BY id DESC LIMIT {ph}", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    def set_setting(self, key: str, value: str) -> None:
        now = utc_now_iso()
        ph = self._ph()
        with self.connect() as conn:
            conn.execute(
                f"""
                INSERT INTO settings (key, value, updated_at)
                VALUES ({ph}, {ph}, {ph})
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (key, value, now),
            )

    def get_setting(self, key: str, default: str = "") -> str:
        ph = self._ph()
        with self.connect() as conn:
            row = conn.execute(f"SELECT value FROM settings WHERE key = {ph}", (key,)).fetchone()
            return row["value"] if row else default

    def export_all(self) -> dict[str, Any]:
        with self.connect() as conn:
            event_rows = conn.execute(
                "SELECT * FROM events ORDER BY occurred_at DESC, id DESC"
            ).fetchall()
            sync_rows = conn.execute(
                "SELECT * FROM sync_runs ORDER BY id DESC"
            ).fetchall()
        return {
            "exported_at": utc_now_iso(),
            "storage": self.backend_name,
            "count": len(event_rows),
            "events": [self._row_to_event(r) for r in event_rows],
            "sync_runs": [dict(r) for r in sync_rows],
        }
