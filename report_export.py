"""Shared CSV/JSON export helpers for CLI and web."""

from __future__ import annotations

import csv
import io
import json
from datetime import datetime
from pathlib import Path
from typing import Any

import config
from jenkins_api import format_duration, pipeline_label, pipeline_url


def join_readable(parts: list[str]) -> str:
    return " | ".join(part for part in parts if part)


def format_parameters(parameters: list[dict[str, Any]]) -> str:
    return join_readable(f"{item['name']}={item['value']}" for item in parameters)


def format_stages(stages: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for stage in stages:
        name = stage.get("name") or "stage"
        status = stage.get("status") or "-"
        duration = format_duration(stage.get("durationMillis"))
        text = f"{name}: {status} ({duration})"
        if stage.get("error"):
            text += f" — {stage['error']}"
        parts.append(text)
    return join_readable(parts)


def blank_row(pipeline: str, requested_run: str) -> dict[str, str]:
    row = {column: "" for column in config.CSV_COLUMNS}
    row["Pipeline"] = pipeline
    row["Requested run"] = requested_run
    return row


def report_rows(report: dict[str, Any], requested_run: str) -> list[dict[str, str]]:
    tests = report.get("tests") or {}
    test_cases = tests.get("cases") or []
    duration = report.get("duration") or ""
    if report.get("building"):
        duration = f"{duration} so far (estimate {report.get('estimatedDuration') or '-'})"

    base = blank_row(str(report.get("job") or report.get("label") or ""), requested_run)
    base.update(
        {
            "Build": str(report.get("displayName") or report.get("number") or ""),
            "Status": str(report.get("status") or ""),
            "Started": str(report.get("startedAt") or ""),
            "Duration": duration,
            "Triggered by": join_readable(report.get("triggeredBy") or []),
            "Parameters": format_parameters(report.get("parameters") or []),
            "Stages": format_stages(report.get("stages") or []),
            "Passed": "" if tests.get("passed") is None else str(tests.get("passed")),
            "Failed": "" if tests.get("failed") is None else str(tests.get("failed")),
            "Skipped": "" if tests.get("skipped") is None else str(tests.get("skipped")),
            "Total": "" if tests.get("total") is None else str(tests.get("total")),
            "Build URL": str(report.get("url") or ""),
        }
    )
    if not tests:
        base["Test"] = "(no test report)"
        return [base]
    if not test_cases:
        base["Test"] = "(no test cases in report)"
        return [base]

    rows: list[dict[str, str]] = []
    for test in test_cases:
        row = dict(base)
        status = str(test.get("status") or "")
        row["Test"] = str(test.get("name") or "")
        row["Suite"] = str(test.get("suite") or "")
        row["Test status"] = status
        age = test.get("age")
        row["Failing for (builds)"] = (
            "" if status not in {"FAILED", "REGRESSION"} or age is None else str(age)
        )
        duration_seconds = test.get("durationSeconds")
        row["Test duration (seconds)"] = "" if duration_seconds is None else str(duration_seconds)
        row["Error"] = str(test.get("error") or "")
        row["Stack trace"] = str(test.get("stackTrace") or "")
        rows.append(row)
    return rows


def error_row(pipeline: str, requested_run: str, message: str) -> dict[str, str]:
    row = blank_row(pipeline_label(pipeline), requested_run)
    row["Status"] = "ERROR"
    row["Error"] = message
    row["Build URL"] = pipeline_url(pipeline)
    return row


def rows_from_payload(payload: dict[str, Any]) -> list[dict[str, str]]:
    requested_run = str(payload.get("requestedRun") or "report")
    rows: list[dict[str, str]] = []
    for item in payload.get("errors") or []:
        if isinstance(item, dict):
            rows.append(
                error_row(
                    str(item.get("pipeline") or "pipeline"),
                    requested_run,
                    str(item.get("error") or ""),
                )
            )
    for report in payload.get("reports") or []:
        if isinstance(report, dict):
            rows.extend(report_rows(report, requested_run))
    return rows


def csv_text(rows: list[dict[str, str]]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=config.CSV_COLUMNS, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=config.CSV_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def default_output_path(prefix: str = "jenkins_run_details") -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return config.REPORT_DIR / f"{prefix}_{stamp}.csv"


def download_filename(fmt: str) -> str:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    if fmt == "json":
        return f"jenkins_run_details_{stamp}.json"
    return f"jenkins_run_details_{stamp}.csv"


def export_payload(payload: dict[str, Any], fmt: str) -> tuple[str, str, str]:
    """Return (filename, mime_type, body)."""
    fmt = (fmt or "csv").lower()
    if fmt == "json":
        body = json.dumps(
            {
                "requestedRun": payload.get("requestedRun"),
                "reports": payload.get("reports") or [],
                "errors": payload.get("errors") or [],
            },
            indent=2,
        )
        return download_filename("json"), "application/json; charset=utf-8", body

    rows = rows_from_payload(payload)
    if not rows:
        raise ValueError("Nothing to download. Load a report first.")
    body = "\ufeff" + csv_text(rows)
    return download_filename("csv"), "text/csv; charset=utf-8", body
