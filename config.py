"""Settings for the Jenkins pipeline report tool.

Pipeline names live in pipelines.txt (one job name or job URL per line).
"""

from __future__ import annotations

from pathlib import Path

JENKINS_BASE = "https://realize-jenkins.druva.org:8443"
DEFAULT_TIMEOUT = 60

SCRIPT_DIR = Path(__file__).resolve().parent
REPORT_DIR = SCRIPT_DIR / "reports"
PIPELINES_FILE = SCRIPT_DIR / "pipelines.txt"
LOG_FILE = SCRIPT_DIR / "log.txt"

CSV_COLUMNS = [
    "Pipeline",
    "Requested run",
    "Build",
    "Status",
    "Started",
    "Duration",
    "Triggered by",
    "Parameters",
    "Stages",
    "Passed",
    "Failed",
    "Skipped",
    "Total",
    "Test",
    "Suite",
    "Test status",
    "Failing for (builds)",
    "Test duration (seconds)",
    "Error",
    "Stack trace",
    "Build URL",
]

BUILD_TREE = ",".join(
    [
        "number",
        "displayName",
        "fullDisplayName",
        "result",
        "building",
        "description",
        "timestamp",
        "duration",
        "estimatedDuration",
        "url",
        "actions[causes[shortDescription,userId,userName],parameters[name,value]]",
    ]
)

CASE_FIELDS = ",".join(
    [
        "className",
        "name",
        "status",
        "errorDetails",
        "errorStackTrace",
        "duration",
        "age",
        "skipped",
        "skippedMessage",
        "stderr",
        "stdout",
    ]
)
SUITE_FIELDS = f"name,cases[{CASE_FIELDS}]"
# Pipeline jobs often nest results under childReports (parallel stages, downstream builds).
NESTED_RESULT = f"failCount,suites[{SUITE_FIELDS}]"
TEST_TREE = ",".join(
    [
        "failCount",
        "skipCount",
        "passCount",
        "totalCount",
        f"suites[{SUITE_FIELDS}]",
        (
            "childReports[child[url,fullDisplayName],"
            f"result[{NESTED_RESULT},childReports[child[url,fullDisplayName],result[{NESTED_RESULT}]]]]"
        ),
    ]
)
FAILED_STATUSES = {"FAILED", "REGRESSION"}
TEXT_LIMIT = 20000


def load_pipelines(path: Path) -> list[str]:
    if not path.is_file():
        raise FileNotFoundError(
            f"Pipeline list not found: {path}. "
            "Create that file with one Jenkins job name or job URL per line."
        )
    names: list[str] = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        name = line.strip()
        if name:
            names.append(name)
    if not names:
        raise ValueError(f"No pipeline names in {path}. Add one job name per line.")
    return names
