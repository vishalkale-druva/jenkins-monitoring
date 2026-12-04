#!/usr/bin/env python3
"""Web UI for Jenkins pipeline run details.

Reuses config.py and jenkins_api.py. The CLI tool is unchanged.

Run:
  pip install -r requirements.txt
  python web_app.py

Then open http://127.0.0.1:5050
"""

from __future__ import annotations

import os
from typing import Any

from flask import Flask, Response, jsonify, render_template, request

import config
from jenkins_api import (
    JenkinsError,
    attach_config_file,
    fetch_pipeline_report,
    pipeline_label,
    pipeline_url,
    ssl_context,
)
from logging_setup import get_logger
from report_export import export_payload, write_csv
from report_export import rows_from_payload

app = Flask(__name__)
log = get_logger("pps.web")


def _pipelines() -> list[dict[str, str]]:
    names = config.load_pipelines(config.PIPELINES_FILE)
    return [
        {
            "name": name,
            "label": pipeline_label(name),
            "url": pipeline_url(name),
        }
        for name in names
    ]


def _auth_from_request(payload: dict[str, Any]) -> tuple[str | None, str | None]:
    user = (payload.get("user") or os.environ.get("JENKINS_USER") or "").strip() or None
    token = (
        payload.get("token")
        or os.environ.get("JENKINS_API_TOKEN")
        or os.environ.get("JENKINS_TOKEN")
        or ""
    ).strip() or None
    return user, token


def _selected_pipelines(payload: dict[str, Any]) -> list[str]:
    if payload.get("all"):
        return [item["name"] for item in _pipelines()]

    raw = payload.get("pipelines")
    if isinstance(raw, list):
        names = [str(item).strip() for item in raw if str(item).strip()]
        if names:
            return names

    name = (payload.get("pipeline") or "").strip()
    if name:
        return [name]
    return []


def _run_selector(payload: dict[str, Any], *, pipeline_count: int) -> tuple[str, str]:
    mode = str(payload.get("run") or "completed").lower()
    if pipeline_count > 1 and mode == "build":
        raise ValueError("Specific build number is only available when one pipeline is selected.")
    if mode == "latest":
        return "latest run", "lastBuild"
    if mode == "build":
        number = payload.get("build")
        if not str(number).isdigit() or int(number) <= 0:
            raise ValueError("Enter a positive build number.")
        return f"build {number}", str(int(number))
    return "latest completed run", "lastCompletedBuild"


def _fetch_one(name: str, selector: str, common: dict[str, Any]) -> dict[str, Any]:
    job = pipeline_url(name)
    report = fetch_pipeline_report(job, selector, common)
    report = attach_config_file(report, common)
    report["requestedPipeline"] = name
    report["label"] = pipeline_label(name)
    report["pipelineUrl"] = job
    return report


@app.get("/")
def index() -> str:
    return render_template(
        "index.html",
        jenkins_base=config.JENKINS_BASE,
        pipelines_file=str(config.PIPELINES_FILE),
        has_env_user=bool(os.environ.get("JENKINS_USER")),
        has_env_token=bool(
            os.environ.get("JENKINS_API_TOKEN") or os.environ.get("JENKINS_TOKEN")
        ),
    )


@app.get("/api/pipelines")
def api_pipelines():
    log.info("API /api/pipelines")
    try:
        pipelines = _pipelines()
        log.info("Loaded %s pipelines", len(pipelines))
        return jsonify({"pipelines": pipelines, "jenkinsBase": config.JENKINS_BASE})
    except (FileNotFoundError, ValueError) as exc:
        log.error("Failed to load pipelines: %s", exc)
        return jsonify({"error": str(exc)}), 400


@app.post("/api/report")
def api_report():
    payload = request.get_json(silent=True) or {}
    try:
        names = _selected_pipelines(payload)
        if not names:
            log.error("API /api/report missing pipeline")
            return jsonify({"error": "Select at least one pipeline."}), 400

        requested_run, selector = _run_selector(payload, pipeline_count=len(names))
        user, token = _auth_from_request(payload)
        insecure = bool(payload.get("insecure"))
        log.info(
            "API /api/report pipelines=%s count=%s all=%s run=%s selector=%s user=%s token=%s insecure=%s",
            names,
            len(names),
            bool(payload.get("all")),
            payload.get("run"),
            selector,
            user or "(none)",
            "set" if token else "missing",
            insecure,
        )
        common = {
            "user": user,
            "token": token,
            "timeout": float(payload.get("timeout") or config.DEFAULT_TIMEOUT),
            "context": ssl_context(insecure),
        }

        reports: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []
        for name in names:
            try:
                reports.append(_fetch_one(name, selector, common))
            except JenkinsError as exc:
                log.error("Pipeline fetch failed for %s: %s", name, exc)
                errors.append({"pipeline": pipeline_label(name), "error": str(exc)})

        log.info(
            "API /api/report done requested_run=%s reports=%s errors=%s",
            requested_run,
            len(reports),
            len(errors),
        )
        return jsonify(
            {
                "requestedRun": requested_run,
                "reports": reports,
                "errors": errors,
            }
        )
    except (FileNotFoundError, ValueError) as exc:
        log.error("API /api/report bad request: %s", exc)
        return jsonify({"error": str(exc)}), 400
    except JenkinsError as exc:
        log.error("API /api/report Jenkins error: %s", exc)
        return jsonify({"error": str(exc)}), 502
    except Exception:
        log.exception("API /api/report unexpected failure")
        return jsonify({"error": "Unexpected server error. Check log.txt."}), 500


@app.post("/api/download")
def api_download():
    payload = request.get_json(silent=True) or {}
    fmt = str(payload.get("format") or "csv").lower()
    log.info(
        "API /api/download format=%s reports=%s errors=%s",
        fmt,
        len(payload.get("reports") or []),
        len(payload.get("errors") or []),
    )
    try:
        filename, mime_type, body = export_payload(payload, fmt)
        if fmt == "csv":
            rows = rows_from_payload(payload)
            saved = config.REPORT_DIR / filename
            write_csv(saved, rows)
            log.info("Saved download copy to %s (%s rows)", saved, len(rows))
        return Response(
            body,
            mimetype=mime_type,
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "X-Saved-Path": str(config.REPORT_DIR / filename) if fmt == "csv" else "",
            },
        )
    except ValueError as exc:
        log.error("API /api/download bad request: %s", exc)
        return jsonify({"error": str(exc)}), 400
    except Exception:
        log.exception("API /api/download unexpected failure")
        return jsonify({"error": "Download failed. Check log.txt."}), 500


def main() -> None:
    host = os.environ.get("PPS_WEB_HOST", "127.0.0.1")
    port = int(os.environ.get("PPS_WEB_PORT", "5050"))
    debug = os.environ.get("PPS_WEB_DEBUG", "").lower() in {"1", "true", "yes"}
    log.info("Starting web UI on http://%s:%s", host, port)
    print(f"PPS Monitoring web UI: http://{host}:{port}")
    print(f"Logs: {config.LOG_FILE}")
    app.run(host=host, port=port, debug=debug)


if __name__ == "__main__":
    main()
