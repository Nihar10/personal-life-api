"""Personal API for Your Life — Flask server & unified REST API v1."""

from __future__ import annotations

import hmac
import time
from pathlib import Path
from typing import Any

from flask import Flask, Response, jsonify, request, send_from_directory
from flask_cors import CORS

from config import Config
from connectors import GitHubConnector
from db import LifeDB, utc_now_iso
from sample_data import build_demo_events

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"


def _parse_bool(value: str | None, default: bool = True) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def create_app(config: type[Config] | None = None) -> Flask:
    cfg = config or Config
    app = Flask(__name__, static_folder=str(STATIC_DIR), static_url_path="/static")
    CORS(app, resources={r"/api/*": {"origins": "*"}})

    db = LifeDB(
        cfg.DB_PATH,
        database_url=cfg.DATABASE_URL,
        is_vercel=cfg.IS_VERCEL,
    )
    github_connector = GitHubConnector()
    connectors = {
        github_connector.name: github_connector,
    }
    started_at = time.time()

    app.config["LIFE_DB"] = db
    app.config["LIFE_CFG"] = cfg

    def check_api_key(*, is_write: bool) -> Response | None:
        required_key = cfg.API_KEY
        if not required_key:
            return None
        if not is_write and not cfg.REQUIRE_KEY_FOR_READ:
            return None
        provided = (
            request.headers.get("X-API-Key")
            or request.args.get("api_key")
            or ""
        )
        if not hmac.compare_digest(provided, required_key):
            return jsonify({"error": "Unauthorized. Provide a valid X-API-Key header."}), 401
        return None

    # ---- Frontend ----
    @app.get("/")
    def index() -> Response:
        return send_from_directory(str(STATIC_DIR), "index.html")

    # ---- System & Metadata ----
    @app.get("/api/v1/health")
    def health() -> Response:
        auth_err = check_api_key(is_write=False)
        if auth_err:
            return auth_err
        summary = db.get_summary(include_demo=True)
        return jsonify(
            {
                "status": "ok",
                "version": cfg.APP_VERSION,
                "storage": db.backend_name,
                "uptime_seconds": round(time.time() - started_at, 1),
                "server_time": utc_now_iso(),
                "total_events": summary["total_events"],
                "real_events": summary["real_events"],
                "demo_events": summary["demo_events"],
                "api_key_enabled": bool(cfg.API_KEY),
                "github_token_configured": bool(cfg.GITHUB_TOKEN),
                "default_github_username": db.get_setting("github_username", cfg.GITHUB_USERNAME),
                "connectors": list(connectors.keys()),
            }
        )

    @app.get("/api/v1/connectors")
    def list_connectors() -> Response:
        auth_err = check_api_key(is_write=False)
        if auth_err:
            return auth_err
        sync_runs = db.list_sync_runs(limit=20)
        latest_by_source: dict[str, dict[str, Any]] = {}
        for run in sync_runs:
            latest_by_source.setdefault(run["source"], run)

        items = []
        for name, conn in connectors.items():
            desc = conn.describe()
            desc["last_sync"] = latest_by_source.get(name)
            items.append(desc)
        return jsonify({"connectors": items})

    @app.get("/api/v1/sync/history")
    def sync_history() -> Response:
        auth_err = check_api_key(is_write=False)
        if auth_err:
            return auth_err
        limit = request.args.get("limit", default=10, type=int)
        return jsonify({"runs": db.list_sync_runs(limit=limit)})

    # ---- Unified Life Feed & Analytics ----
    @app.get("/api/v1/summary")
    def summary() -> Response:
        auth_err = check_api_key(is_write=False)
        if auth_err:
            return auth_err
        include_demo = _parse_bool(request.args.get("include_demo"), default=True)
        data = db.get_summary(include_demo=include_demo)
        data["github_username"] = db.get_setting("github_username", cfg.GITHUB_USERNAME)
        data["github_token_configured"] = bool(cfg.GITHUB_TOKEN)
        return jsonify(data)

    @app.get("/api/v1/feed")
    def feed() -> Response:
        auth_err = check_api_key(is_write=False)
        if auth_err:
            return auth_err
        include_demo = _parse_bool(request.args.get("include_demo"), default=True)
        result = db.list_feed(
            source=request.args.get("source"),
            event_type=request.args.get("type"),
            repo=request.args.get("repo"),
            query=request.args.get("q"),
            include_demo=include_demo,
            limit=request.args.get("limit", default=20, type=int),
            offset=request.args.get("offset", default=0, type=int),
        )
        return jsonify(result)

    @app.get("/api/v1/stats/heatmap")
    def heatmap() -> Response:
        auth_err = check_api_key(is_write=False)
        if auth_err:
            return auth_err
        days = request.args.get("days", default=112, type=int)
        include_demo = _parse_bool(request.args.get("include_demo"), default=True)
        return jsonify(db.get_heatmap(days=days, include_demo=include_demo))

    # ---- Event CRUD / Ingestion Endpoint ----
    @app.get("/api/v1/events/<int:event_id>")
    def get_event(event_id: int) -> Response:
        auth_err = check_api_key(is_write=False)
        if auth_err:
            return auth_err
        event = db.get_event(event_id)
        if not event:
            return jsonify({"error": "Event not found"}), 404
        return jsonify(event)

    @app.post("/api/v1/events")
    def create_event() -> Response:
        auth_err = check_api_key(is_write=True)
        if auth_err:
            return auth_err
        payload = request.get_json(silent=True) or {}
        if not isinstance(payload, dict):
            return jsonify({"error": "JSON object expected"}), 400
        try:
            event, inserted = db.upsert_event(payload)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        status = 201 if inserted else 200
        return jsonify({"inserted": inserted, "event": event}), status

    @app.delete("/api/v1/events/<int:event_id>")
    def delete_event(event_id: int) -> Response:
        auth_err = check_api_key(is_write=True)
        if auth_err:
            return auth_err
        deleted = db.delete_event(event_id)
        if not deleted:
            return jsonify({"error": "Event not found"}), 404
        return jsonify({"deleted": True, "id": event_id})

    # ---- GitHub Connector Sync ----
    @app.post("/api/v1/github/sync")
    def sync_github() -> Response:
        auth_err = check_api_key(is_write=True)
        if auth_err:
            return auth_err
        payload = request.get_json(silent=True) or {}
        username = str(
            payload.get("username")
            or db.get_setting("github_username")
            or cfg.GITHUB_USERNAME
            or ""
        ).strip()
        # Token is used in-memory for this request only and NEVER persisted in SQLite.
        token = str(payload.get("token") or cfg.GITHUB_TOKEN or "").strip()
        max_repos = payload.get("max_repos", 8)
        commits_per_repo = payload.get("commits_per_repo", 20)
        include_forks = bool(payload.get("include_forks", False))
        save_username = bool(payload.get("save_username", True))

        try:
            max_repos_int = max(1, min(int(max_repos), 30))
            commits_int = max(1, min(int(commits_per_repo), 100))
        except (TypeError, ValueError):
            return jsonify({"error": "max_repos and commits_per_repo must be integers."}), 400

        result = github_connector.fetch(
            username=username,
            token=token,
            max_repos=max_repos_int,
            commits_per_repo=commits_int,
            include_forks=include_forks,
        )

        inserted = 0
        for ev in result.items:
            _, was_new = db.upsert_event(ev)
            if was_new:
                inserted += 1

        if result.status in ("success", "partial") and save_username and username:
            db.set_setting("github_username", username)

        run = db.record_sync_run(
            source="github",
            status=result.status,
            items_fetched=len(result.items),
            items_inserted=inserted,
            message=result.message,
        )

        http_status = 200 if result.status in ("success", "partial") else int(
            result.meta.get("status_code", 400)
        )
        return (
            jsonify(
                {
                    "status": result.status,
                    "message": result.message,
                    "fetched": len(result.items),
                    "inserted": inserted,
                    "updated": max(0, len(result.items) - inserted),
                    "meta": result.meta,
                    "sync_run": run,
                }
            ),
            http_status,
        )

    # ---- Demo Data & Export ----
    @app.post("/api/v1/demo/seed")
    def seed_demo() -> Response:
        auth_err = check_api_key(is_write=True)
        if auth_err:
            return auth_err
        demo_events = build_demo_events(days=84)
        inserted = 0
        for ev in demo_events:
            _, was_new = db.upsert_event(ev)
            if was_new:
                inserted += 1
        return jsonify(
            {
                "status": "ok",
                "total_demo_templates": len(demo_events),
                "inserted": inserted,
                "message": f"Loaded {inserted} new demo commit(s) (marked is_demo=true).",
            }
        )

    @app.delete("/api/v1/demo")
    def clear_demo() -> Response:
        auth_err = check_api_key(is_write=True)
        if auth_err:
            return auth_err
        removed = db.delete_demo_events()
        return jsonify(
            {
                "status": "ok",
                "removed": removed,
                "message": f"Removed {removed} demo event(s).",
            }
        )

    @app.get("/api/v1/export")
    def export_data() -> Response:
        auth_err = check_api_key(is_write=False)
        if auth_err:
            return auth_err
        payload = db.export_all()
        resp = jsonify(payload)
        resp.headers["Content-Disposition"] = 'attachment; filename="personal-life-api-export.json"'
        return resp

    return app


app = create_app()


if __name__ == "__main__":
    print(
        f"Personal Life API running at http://{Config.HOST}:{Config.PORT} "
        f"(storage={app.config['LIFE_DB'].backend_name})"
    )
    app.run(host=Config.HOST, port=Config.PORT, debug=Config.DEBUG)
