"""Automated test suite for Personal Life API."""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from app import create_app
from config import Config
from connectors.github import GitHubConnector, normalize_commit_event


def _make_config(db_path: Path, api_key: str = "", require_read: bool = False):
    class TestConfig(Config):
        DB_PATH = db_path
        API_KEY = api_key
        REQUIRE_KEY_FOR_READ = require_read
        GITHUB_USERNAME = ""
        GITHUB_TOKEN = ""

    return TestConfig


class PersonalLifeAPITests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "test_life.db"
        self.app = create_app(_make_config(self.db_path))
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_health_and_dashboard_serve(self) -> None:
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Life API", page.data)
        page.close()

        resp = self.client.get("/api/v1/health")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["storage"], "sqlite")
        self.assertEqual(data["total_events"], 0)
        self.assertIn("github", data["connectors"])

    def test_event_crud_upsert_and_url_sanitization(self) -> None:
        now = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        payload = {
            "external_id": "custom:1",
            "source": "custom",
            "event_type": "milestone",
            "title": "First personal event",
            "summary": "Testing ingestion",
            "url": "javascript:alert(1)",
            "occurred_at": now,
            "tags": ["test", "v1"],
            "metadata": {"repo": "me/life-api", "language": "Python"},
        }
        r1 = self.client.post("/api/v1/events", json=payload)
        self.assertEqual(r1.status_code, 201)
        ev = r1.get_json()["event"]
        self.assertTrue(r1.get_json()["inserted"])
        self.assertIsNone(ev["url"])  # unsafe scheme stripped

        # Idempotent upsert with same external_id
        payload["title"] = "Updated personal event"
        payload["url"] = "https://github.com/me/life-api"
        r2 = self.client.post("/api/v1/events", json=payload)
        self.assertEqual(r2.status_code, 200)
        self.assertFalse(r2.get_json()["inserted"])
        self.assertEqual(r2.get_json()["event"]["title"], "Updated personal event")
        self.assertEqual(r2.get_json()["event"]["url"], "https://github.com/me/life-api")

        # Get & delete
        ev_id = ev["id"]
        g = self.client.get(f"/api/v1/events/{ev_id}")
        self.assertEqual(g.status_code, 200)
        d = self.client.delete(f"/api/v1/events/{ev_id}")
        self.assertEqual(d.status_code, 200)
        self.assertEqual(self.client.get(f"/api/v1/events/{ev_id}").status_code, 404)

    def test_demo_seed_filter_summary_and_clear(self) -> None:
        # Insert 1 real event first
        self.client.post(
            "/api/v1/events",
            json={
                "external_id": "real:1",
                "source": "github",
                "event_type": "commit",
                "title": "Real commit stays after demo clear",
                "metadata": {"repo": "alice/real-app", "language": "Python"},
            },
        )
        seed = self.client.post("/api/v1/demo/seed")
        self.assertEqual(seed.status_code, 200)
        self.assertGreater(seed.get_json()["inserted"], 50)

        summary = self.client.get("/api/v1/summary?include_demo=true").get_json()
        self.assertGreaterEqual(summary["current_streak_days"], 6)
        self.assertEqual(summary["real_events"], 1)
        self.assertGreater(summary["demo_events"], 50)

        filtered = self.client.get("/api/v1/feed?repo=alice/real-app&include_demo=false").get_json()
        self.assertEqual(filtered["total"], 1)

        hm = self.client.get("/api/v1/stats/heatmap?days=30").get_json()
        self.assertEqual(len(hm["series"]), 30)

        # Clear demo preserves real event
        cleared = self.client.delete("/api/v1/demo")
        self.assertEqual(cleared.status_code, 200)
        after = self.client.get("/api/v1/summary").get_json()
        self.assertEqual(after["demo_events"], 0)
        self.assertEqual(after["real_events"], 1)

        # Export works
        export_resp = self.client.get("/api/v1/export")
        self.assertEqual(export_resp.status_code, 200)
        self.assertEqual(export_resp.get_json()["count"], 1)

    def test_postgres_url_detection_and_ephemeral_mode(self) -> None:
        from db import LifeDB

        pg_db = LifeDB(self.db_path, database_url="postgres://user:pass@localhost:5432/life")
        self.assertTrue(pg_db.is_postgres)
        self.assertEqual(pg_db.backend_name, "postgres")
        self.assertTrue(pg_db.database_url.startswith("postgresql://"))
        self.assertEqual(pg_db._ph(), "%s")

        eph_db = LifeDB(self.db_path, is_vercel=True)
        self.assertFalse(eph_db.is_postgres)
        self.assertEqual(eph_db.backend_name, "sqlite-ephemeral")
        self.assertEqual(eph_db._ph(), "?")

    def test_api_key_protection(self) -> None:
        protected_app = create_app(_make_config(self.db_path, api_key="secret123", require_read=False))
        client = protected_app.test_client()

        self.assertEqual(client.get("/api/v1/health").status_code, 200)
        self.assertEqual(
            client.post("/api/v1/events", json={"title": "blocked"}).status_code,
            401,
        )
        self.assertEqual(
            client.post(
                "/api/v1/events",
                json={"title": "allowed"},
                headers={"X-API-Key": "secret123"},
            ).status_code,
            201,
        )

    def test_github_commit_normalization_and_mocked_sync(self) -> None:
        repo = {
            "full_name": "octocat/hello-world",
            "name": "hello-world",
            "language": "Python",
            "fork": False,
            "stargazers_count": 42,
            "owner": {"login": "octocat"},
            "html_url": "https://github.com/octocat/hello-world",
        }
        commit_date = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat().replace("+00:00", "Z")
        commit_obj = {
            "sha": "abcdef1234567890abcdef1234567890abcdef12",
            "html_url": "https://github.com/octocat/hello-world/commit/abcdef1234",
            "author": {"login": "octocat"},
            "commit": {
                "message": "feat: ship unified feed\n\nAdds clean pagination.",
                "author": {"name": "The Octocat", "date": commit_date},
            },
        }
        normalized = normalize_commit_event(repo, commit_obj, "octocat")
        self.assertIsNotNone(normalized)
        self.assertEqual(normalized["external_id"], "github:commit:abcdef1234567890abcdef1234567890abcdef12")
        self.assertEqual(normalized["title"], "feat: ship unified feed")
        self.assertEqual(normalized["metadata"]["short_sha"], "abcdef1")

        # Mock requests.Session.get for GitHubConnector
        def fake_get(url, headers=None, params=None, timeout=12):
            resp = MagicMock()
            resp.headers = {"X-RateLimit-Remaining": "57", "X-RateLimit-Limit": "60"}
            if url.endswith("/users/octocat"):
                resp.status_code = 200
                resp.json.return_value = {"login": "octocat", "public_repos": 2, "followers": 10}
            elif url.endswith("/users/octocat/repos"):
                resp.status_code = 200
                resp.json.return_value = [
                    repo,
                    {**repo, "full_name": "octocat/empty-repo", "name": "empty-repo"},
                ]
            elif "empty-repo/commits" in url:
                resp.status_code = 409
                resp.json.return_value = {}
            elif "hello-world/commits" in url:
                resp.status_code = 200
                resp.json.return_value = [commit_obj]
            else:
                resp.status_code = 404
            return resp

        fake_session = MagicMock()
        fake_session.get.side_effect = fake_get
        connector = GitHubConnector(session=fake_session)
        result = connector.fetch(username="octocat", max_repos=5)
        self.assertEqual(result.status, "success")
        self.assertEqual(len(result.items), 1)
        self.assertEqual(result.meta["rate_limit"]["remaining"], 57)

        # Also verify the Flask endpoint path does not persist tokens
        with patch("connectors.github.requests.Session.get", side_effect=fake_get):
            sync_resp = self.client.post(
                "/api/v1/github/sync",
                json={"username": "octocat", "token": "ghp_should_not_persist"},
            )
            self.assertEqual(sync_resp.status_code, 200)
            body = sync_resp.get_json()
            self.assertEqual(body["inserted"], 1)
            self.assertNotIn("ghp_should_not_persist", str(body))
            db = self.app.config["LIFE_DB"]
            self.assertEqual(db.get_setting("github_username"), "octocat")
            export_text = self.client.get("/api/v1/export").get_data(as_text=True)
            self.assertNotIn("ghp_should_not_persist", export_text)


if __name__ == "__main__":
    unittest.main()
