"""Jenkins API calls for pipeline build and test-report details."""

from __future__ import annotations

import base64
import html
import json
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any

from config import BUILD_TREE, FAILED_STATUSES, JENKINS_BASE, TEST_TREE, TEXT_LIMIT
from logging_setup import get_logger

log = get_logger("pps.jenkins")


class JenkinsError(Exception):
    """A Jenkins request failed for one pipeline."""


def _safe_url(url: str) -> str:
    """Keep URLs readable in logs without query noise when possible."""
    return url


def _auth_header(user: str | None, token: str | None) -> str | None:
    if not user and not token:
        return None
    if not user or not token:
        raise JenkinsError("Provide both a username and an API token.")
    raw = f"{user}:{token}".encode()
    return "Basic " + base64.b64encode(raw).decode("ascii")


def pipeline_url(name_or_url: str) -> str:
    value = name_or_url.strip().rstrip("/")
    if value.startswith("http://") or value.startswith("https://"):
        return value
    return f"{JENKINS_BASE}/job/{urllib.parse.quote(value)}"


def pipeline_label(name_or_url: str) -> str:
    value = name_or_url.strip().rstrip("/")
    if value.startswith("http://") or value.startswith("https://"):
        return urllib.parse.unquote(value.rsplit("/", 1)[-1])
    return value


def ssl_context(insecure: bool) -> ssl.SSLContext:
    if not insecure:
        return ssl.create_default_context()
    context = ssl._create_unverified_context()
    return context


def fetch_bytes(
    url: str,
    *,
    user: str | None,
    token: str | None,
    timeout: float,
    context: ssl.SSLContext,
    required: bool,
    accept: str = "*/*",
) -> tuple[str, str] | None:
    """Return (body, content_type). Optional requests return None on failure."""
    auth_state = "auth" if user and token else "no-auth"
    log.info("GET %s (%s, required=%s, timeout=%s)", _safe_url(url), auth_state, required, timeout)
    request = urllib.request.Request(url, headers={"Accept": accept})
    authorization = _auth_header(user, token)
    if authorization:
        request.add_header("Authorization", authorization)

    try:
        with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
            body = response.read().decode("utf-8", errors="replace")
            content_type = response.headers.get("Content-Type", "")
            status = getattr(response, "status", 200)
            log.info(
                "OK %s status=%s content_type=%s bytes=%s",
                _safe_url(url),
                status,
                content_type,
                len(body),
            )
            return body, content_type
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace").strip()
        snippet = " ".join(detail[:500].split())
        log.error(
            "HTTP %s for %s required=%s body=%s",
            exc.code,
            _safe_url(url),
            required,
            snippet or "(empty)",
        )
        if not required:
            return None
        if exc.code in (401, 403):
            raise JenkinsError(
                "Jenkins rejected the request "
                f"({exc.code}). Use your Jenkins username and an API token "
                "(user → Configure → API Token), not your password."
            ) from exc
        if exc.code == 404:
            raise JenkinsError(
                "Jenkins returned 404. The job URL may be wrong, or this account cannot see it."
            ) from exc
        raise JenkinsError(f"Jenkins request failed ({exc.code}). {snippet}") from exc
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        hint = ""
        if "CERTIFICATE_VERIFY_FAILED" in str(reason):
            hint = "\nThe TLS certificate was not trusted. Re-run with --insecure if this Jenkins uses a private CA."
        log.error("URL error for %s: %s", _safe_url(url), reason)
        raise JenkinsError(f"Could not reach Jenkins: {reason}{hint}") from exc
    except Exception as exc:
        log.exception("Unexpected error fetching %s", _safe_url(url))
        raise JenkinsError(f"Unexpected Jenkins request error: {exc}") from exc


def fetch_json(
    url: str,
    *,
    user: str | None,
    token: str | None,
    timeout: float,
    context: ssl.SSLContext,
    required: bool,
) -> Any | None:
    result = fetch_bytes(
        url,
        user=user,
        token=token,
        timeout=timeout,
        context=context,
        required=required,
        accept="application/json",
    )
    if result is None:
        return None
    body, content_type = result

    if "json" not in content_type.lower():
        log.error(
            "Non-JSON response for %s content_type=%s preview=%s",
            _safe_url(url),
            content_type,
            " ".join(body[:300].split()),
        )
        if not required:
            return None
        raise JenkinsError(
            "Jenkins did not return JSON. The job URL may be wrong, or the server sent a login page."
        )

    try:
        return json.loads(body)
    except json.JSONDecodeError as exc:
        log.error(
            "Invalid JSON for %s preview=%s",
            _safe_url(url),
            " ".join(body[:300].split()),
        )
        if not required:
            return None
        raise JenkinsError(f"Jenkins returned invalid JSON from {url}") from exc


def parameter_value(parameters: list[dict[str, Any]], name: str) -> str | None:
    for item in parameters:
        if str(item.get("name") or "") == name:
            value = item.get("value")
            return None if value is None else str(value)
    return None


def config_file_page_url(config_id: str) -> str:
    return f"{JENKINS_BASE.rstrip('/')}/configfiles/show?id={urllib.parse.quote(config_id)}"


def config_file_edit_url(config_id: str) -> str:
    return f"{JENKINS_BASE.rstrip('/')}/configfiles/editConfig?id={urllib.parse.quote(config_id)}"


def _extract_html_block(body: str, tag: str) -> str | None:
    pattern = re.compile(
        rf"<{tag}\b[^>]*>(.*?)</{tag}>",
        re.IGNORECASE | re.DOTALL,
    )
    matches = pattern.findall(body)
    if not matches:
        return None
    # Prefer the longest block; config content is usually the largest textarea/pre.
    raw = max(matches, key=len)
    text = html.unescape(raw).strip()
    return text or None


def _parse_config_show_html(body: str) -> tuple[str | None, str | None]:
    name = None
    name_match = re.search(
        r'name=["\']name["\'][^>]*value=["\']([^"\']+)["\']',
        body,
        re.IGNORECASE,
    )
    if name_match:
        name = html.unescape(name_match.group(1)).strip() or None
    if not name:
        title_match = re.search(r"<title>(.*?)</title>", body, re.IGNORECASE | re.DOTALL)
        if title_match:
            title = re.sub(r"\s+", " ", html.unescape(title_match.group(1))).strip()
            if title and "Jenkins" not in title:
                name = title

    content = _extract_html_block(body, "textarea")
    if not content:
        content = _extract_html_block(body, "pre")
    return name, content


def _config_from_api_list(payload: Any, config_id: str) -> dict[str, Any] | None:
    if not isinstance(payload, dict):
        return None
    configs = payload.get("configs")
    if not isinstance(configs, list):
        return None
    for item in configs:
        if not isinstance(item, dict):
            continue
        if str(item.get("id") or "") != config_id:
            continue
        content = item.get("content")
        if content is None:
            return None
        return {
            "id": config_id,
            "name": item.get("name") or item.get("comment") or config_id,
            "comment": item.get("comment"),
            "content": str(content),
            "url": config_file_page_url(config_id),
            "editUrl": config_file_edit_url(config_id),
            "source": "api",
        }
    return None


def fetch_config_file(config_id: str, common: dict[str, Any]) -> dict[str, Any]:
    """Load a Jenkins Config File Provider entry by CONFIG_FILE_ID."""
    config_id = config_id.strip()
    page_url = config_file_page_url(config_id)
    result: dict[str, Any] = {
        "id": config_id,
        "name": None,
        "comment": None,
        "content": None,
        "url": page_url,
        "editUrl": config_file_edit_url(config_id),
        "source": None,
        "error": None,
    }
    if not config_id:
        result["error"] = "CONFIG_FILE_ID was empty."
        return result

    log.info("Fetching config file id=%s", config_id)
    api_url = (
        f"{JENKINS_BASE.rstrip('/')}/configfiles/api/json?"
        + urllib.parse.urlencode(
            {"tree": "configs[id,name,comment,content]", "depth": "1"}
        )
    )
    try:
        payload = fetch_json(api_url, required=False, **common)
        matched = _config_from_api_list(payload, config_id)
        if matched and matched.get("content") is not None:
            log.info(
                "Config file id=%s loaded from API name=%s bytes=%s",
                config_id,
                matched.get("name"),
                len(str(matched.get("content") or "")),
            )
            return matched
    except JenkinsError as exc:
        log.error("Config file API lookup failed id=%s: %s", config_id, exc)
        result["error"] = str(exc)

    try:
        fetched = fetch_bytes(
            page_url,
            required=False,
            accept="text/html,application/xhtml+xml,application/json,*/*",
            **common,
        )
    except JenkinsError as exc:
        log.error("Config file page fetch failed id=%s: %s", config_id, exc)
        result["error"] = str(exc)
        return result

    if not fetched:
        result["error"] = result["error"] or (
            "Could not load the config file. Check permissions for Managed files / configfiles."
        )
        return result

    body, content_type = fetched
    if "json" in content_type.lower():
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            payload = None
        matched = _config_from_api_list(payload, config_id) if payload else None
        if matched:
            return matched

    if "login" in body.lower() and "password" in body.lower() and "config" not in body.lower()[:500]:
        result["error"] = "Jenkins returned a login page for the config file. Check credentials."
        return result

    name, content = _parse_config_show_html(body)
    if content:
        result["name"] = name or config_id
        result["content"] = content
        result["source"] = "show-page"
        result["error"] = None
        log.info(
            "Config file id=%s loaded from show page name=%s bytes=%s",
            config_id,
            result["name"],
            len(content),
        )
        return result

    result["error"] = (
        "Config file page loaded, but content could not be parsed. "
        f"Open it in Jenkins: {page_url}"
    )
    log.error("Config file parse failed id=%s", config_id)
    return result


def attach_config_file(report: dict[str, Any], common: dict[str, Any]) -> dict[str, Any]:
    config_id = parameter_value(report.get("parameters") or [], "CONFIG_FILE_ID")
    if not config_id:
        return report
    report["configFile"] = fetch_config_file(config_id, common)
    return report


def format_millis(epoch_ms: int | float | None) -> str:
    if not epoch_ms:
        return "-"
    moment = datetime.fromtimestamp(epoch_ms / 1000, tz=timezone.utc).astimezone()
    return moment.strftime("%Y-%m-%d %H:%M:%S %Z")


def format_duration(millis: int | float | None) -> str:
    if millis is None:
        return "-"
    total_seconds = int(millis // 1000)
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}h {minutes}m {seconds}s"
    if minutes:
        return f"{minutes}m {seconds}s"
    return f"{seconds}s"


def causes_and_parameters(build: dict[str, Any]) -> tuple[list[str], list[tuple[str, Any]]]:
    triggers: list[str] = []
    parameters: list[tuple[str, Any]] = []
    for action in build.get("actions") or []:
        if not isinstance(action, dict):
            continue
        for cause in action.get("causes") or []:
            if isinstance(cause, dict) and cause.get("shortDescription"):
                triggers.append(str(cause["shortDescription"]))
        for param in action.get("parameters") or []:
            if isinstance(param, dict) and "name" in param:
                parameters.append((str(param["name"]), param.get("value")))
    return triggers, parameters


def status_label(build: dict[str, Any]) -> str:
    if build.get("building"):
        return "IN PROGRESS"
    return str(build.get("result") or "UNKNOWN")


def stage_rows(workflow: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not workflow:
        return []
    rows: list[dict[str, Any]] = []
    for stage in workflow.get("stages") or []:
        if not isinstance(stage, dict):
            continue
        error = stage.get("error") or {}
        message = error.get("message") if isinstance(error, dict) else None
        rows.append(
            {
                "name": stage.get("name"),
                "status": stage.get("status"),
                "durationMillis": stage.get("durationMillis"),
                "startTimeMillis": stage.get("startTimeMillis"),
                "error": message,
            }
        )
    return rows


def clean_text(value: Any, limit: int = TEXT_LIMIT) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if len(text) > limit:
        return text[:limit] + "\n... (truncated)"
    return text


_LOCATION_LINE = re.compile(r"^.+:\d+:\s+\S+")


def _strip_captured_output(lines: list[str]) -> list[str]:
    for index, line in enumerate(lines):
        if line.startswith("Captured ") or line.startswith("-----"):
            return lines[:index]
    return lines


def _is_pytest_dump(text: str) -> bool:
    compact = " ".join(text.split())
    if len(compact) > 240:
        return True
    return compact.startswith("+ where") or compact.startswith("+  where")


def _pytest_message(lines: list[str]) -> str | None:
    messages: list[str] = []
    for line in lines:
        if not (line.startswith("E ") or line.startswith("E\t")):
            continue
        text = line[2:].strip()
        if text and not _is_pytest_dump(text):
            messages.append(text)
    if not messages:
        return None
    return "\n".join(messages)


def relevant_failure(error: str | None, stack: str | None) -> tuple[str | None, str | None]:
    """Keep the assertion message and the failing line, not the whole test body."""
    stack_lines = _strip_captured_output(stack.splitlines()) if stack else []
    error_lines = error.splitlines() if error else []
    message = _pytest_message(stack_lines) or _pytest_message(error_lines)
    if not message and error:
        message = error if len(error) <= 500 else error.splitlines()[0][:500]

    snippet = _failure_snippet(stack_lines)
    if snippet and message and snippet.strip() == message.strip():
        snippet = None
    return message, snippet


def _failure_snippet(lines: list[str]) -> str | None:
    if not lines:
        return None
    markers = [index for index, line in enumerate(lines) if line.startswith(">")]
    if markers:
        start = markers[-1]
        snippet = [line for line in lines[start:] if not (line.startswith("E ") and _is_pytest_dump(line[2:]))]
        while snippet and not snippet[-1].strip():
            snippet.pop()
        text = "\n".join(snippet).strip()
        return text or None

    message = _pytest_message(lines)
    location = next((line.strip() for line in reversed(lines) if _LOCATION_LINE.match(line.strip())), None)
    parts = [part for part in (message, location) if part]
    if parts:
        return "\n".join(parts)
    if len(lines) <= 12:
        return "\n".join(lines).strip() or None
    tail = [line for line in lines if line.strip()][-8:]
    return "\n".join(tail).strip() or None


def collect_tests(tests: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Walk suites and nested pipeline child reports for every test case."""
    if not tests:
        return []
    found: list[dict[str, Any]] = []

    def walk(node: Any, report_name: str | None = None) -> None:
        if not isinstance(node, dict):
            return
        for suite in node.get("suites") or []:
            if not isinstance(suite, dict):
                continue
            suite_name = suite.get("name") or ""
            for case in suite.get("cases") or []:
                if not isinstance(case, dict):
                    continue
                status = str(case.get("status") or "").upper()
                if not status and case.get("skipped"):
                    status = "SKIPPED"
                error = None
                stack = None
                if status in FAILED_STATUSES:
                    error = clean_text(case.get("errorDetails"))
                    stack = clean_text(case.get("errorStackTrace"))
                    if not error:
                        error = clean_text(case.get("stderr")) or clean_text(case.get("stdout"))
                    error, stack = relevant_failure(error, stack)
                elif status == "SKIPPED":
                    error = clean_text(case.get("skippedMessage"))
                class_name = str(case.get("className") or "")
                test_name = str(case.get("name") or "")
                full_name = ".".join(part for part in (class_name, test_name) if part)
                found.append(
                    {
                        "name": full_name or test_name or class_name or "(unnamed test)",
                        "className": class_name or None,
                        "testName": test_name or None,
                        "suite": suite_name or None,
                        "status": status or "UNKNOWN",
                        "age": case.get("age"),
                        "durationSeconds": case.get("duration"),
                        "report": report_name,
                        "error": error,
                        "stackTrace": stack,
                    }
                )
        for child in node.get("childReports") or []:
            if not isinstance(child, dict):
                continue
            info = child.get("child") if isinstance(child.get("child"), dict) else {}
            child_name = info.get("fullDisplayName") or info.get("url")
            walk(child.get("result"), str(child_name) if child_name else report_name)

    walk(tests)
    return found


def child_test_report_urls(node: Any, seen: set[str] | None = None) -> list[str]:
    seen = seen if seen is not None else set()
    urls: list[str] = []
    if not isinstance(node, dict):
        return urls
    for child in node.get("childReports") or []:
        if not isinstance(child, dict):
            continue
        info = child.get("child") if isinstance(child.get("child"), dict) else {}
        raw = info.get("url")
        if isinstance(raw, str) and raw not in seen:
            seen.add(raw)
            urls.append(raw.rstrip("/") + "/testReport/api/json?tree=" + urllib.parse.quote(TEST_TREE, safe=",[]"))
        urls.extend(child_test_report_urls(child.get("result"), seen))
    return urls


def dedupe_tests(tests: list[dict[str, Any]]) -> list[dict[str, Any]]:
    unique: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()
    for test in tests:
        key = (test.get("name"), test.get("suite"), test.get("status"))
        if key in seen:
            continue
        seen.add(key)
        unique.append(test)
    return unique


def load_tests(tests: dict[str, Any] | None, fetch) -> list[dict[str, Any]]:
    found = collect_tests(tests)
    reported = 0
    if isinstance(tests, dict) and isinstance(tests.get("totalCount"), int):
        reported = tests["totalCount"]
    if not tests or len(found) >= reported:
        return dedupe_tests(found)

    fetched: set[str] = set()
    pending = child_test_report_urls(tests)
    while pending and len(dedupe_tests(found)) < reported and len(fetched) < 30:
        url = pending.pop(0)
        if url in fetched:
            continue
        fetched.add(url)
        extra = fetch(url)
        if not isinstance(extra, dict):
            continue
        found.extend(collect_tests(extra))
        pending.extend(child_test_report_urls(extra))
    return dedupe_tests(found)


def build_report(
    job_url: str,
    build: dict[str, Any],
    workflow: dict[str, Any] | None,
    tests: dict[str, Any] | None,
    test_cases: list[dict[str, Any]],
) -> dict[str, Any]:
    triggers, parameters = causes_and_parameters(build)
    job_name = urllib.parse.unquote(job_url.rstrip("/").rsplit("/", 1)[-1])
    report: dict[str, Any] = {
        "job": job_name,
        "fullDisplayName": build.get("fullDisplayName"),
        "number": build.get("number"),
        "displayName": build.get("displayName"),
        "status": status_label(build),
        "building": bool(build.get("building")),
        "description": build.get("description"),
        "startedAt": format_millis(build.get("timestamp")),
        "startedAtMillis": build.get("timestamp"),
        "duration": format_duration(build.get("duration")),
        "durationMillis": build.get("duration"),
        "estimatedDuration": format_duration(build.get("estimatedDuration")),
        "url": build.get("url"),
        "triggeredBy": triggers,
        "parameters": [{"name": name, "value": value} for name, value in parameters],
        "stages": stage_rows(workflow),
    }
    if tests:
        report["tests"] = {
            "total": tests.get("totalCount"),
            "passed": tests.get("passCount"),
            "failed": tests.get("failCount"),
            "skipped": tests.get("skipCount"),
            "cases": test_cases,
            "failedTests": [test for test in test_cases if test.get("status") in FAILED_STATUSES],
        }
    return report


def fetch_pipeline_report(job_url: str, selector: str, common: dict[str, Any]) -> dict[str, Any]:
    log.info(
        "Fetching pipeline report job=%s selector=%s user=%s",
        job_url,
        selector,
        common.get("user") or "(none)",
    )
    build_url = f"{job_url}/{selector}/api/json?tree={urllib.parse.quote(BUILD_TREE, safe=',[]')}"
    workflow_url = f"{job_url}/{selector}/wfapi/describe"
    test_tree = urllib.parse.quote(TEST_TREE, safe=",[]")
    test_url = f"{job_url}/{selector}/testReport/api/json?tree={test_tree}"

    try:
        build = fetch_json(build_url, required=True, **common)
        if not isinstance(build, dict):
            raise JenkinsError("Jenkins returned an unexpected build payload.")

        workflow = fetch_json(workflow_url, required=False, **common)
        tests = fetch_json(test_url, required=False, **common)
        if not isinstance(workflow, dict):
            workflow = None
        if not isinstance(tests, dict):
            tests = None

        def fetch_optional(url: str) -> Any | None:
            payload = fetch_json(url, required=False, **common)
            return payload if isinstance(payload, dict) else None

        test_cases = load_tests(tests, fetch_optional)
        report = build_report(job_url, build, workflow, tests, test_cases)
        log.info(
            "Report ready job=%s build=%s status=%s tests=%s",
            report.get("job"),
            report.get("displayName") or report.get("number"),
            report.get("status"),
            (report.get("tests") or {}).get("total"),
        )
        return report
    except JenkinsError:
        log.error("Pipeline report failed job=%s selector=%s", job_url, selector)
        raise
