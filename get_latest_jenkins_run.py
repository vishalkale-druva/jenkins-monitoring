#!/usr/bin/env python3
"""Interactive command-line tool for Jenkins pipeline run details.

Asks which pipeline to check (or all of them) and which run, then writes a
CSV of the build and every failed test. After a report it returns to the
menu. Choose Exit to quit.

Pipeline names are read from pipelines.txt next to this script, one name per line.
A line can be a Jenkins job name or a full job URL. Blank lines are ignored.
Jenkins settings live in config.py. HTTP calls live in jenkins_api.py.

Credentials (API token, not the account password):
  set JENKINS_USER and JENKINS_API_TOKEN
  or the tool will ask for them when you run it

Examples:
  python get_latest_jenkins_run.py
  python get_latest_jenkins_run.py --all --completed
  python get_latest_jenkins_run.py --pipeline CO_DEP0_PROD_RUNBOOKS_SANITY_VMWARE --build 142
"""

from __future__ import annotations

import argparse
import os
import sys
from getpass import getpass
from pathlib import Path
from typing import Any

import config
from jenkins_api import JenkinsError, fetch_pipeline_report, format_duration, pipeline_label, pipeline_url, ssl_context
from report_export import default_output_path, error_row, report_rows, write_csv


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Check a Jenkins pipeline run and save the details to CSV."
    )
    parser.add_argument(
        "--pipeline",
        help="Job name, menu number, or full job URL. Omit this to choose from the menu.",
    )
    parser.add_argument(
        "--pipelines-file",
        default=str(config.PIPELINES_FILE),
        help=f"Text file with one pipeline name per line (default: {config.PIPELINES_FILE}).",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Check every pipeline in the list, then exit.",
    )
    parser.add_argument(
        "--user",
        default=os.environ.get("JENKINS_USER"),
        help="Jenkins username (or set JENKINS_USER). Asked on the command line when omitted.",
    )
    parser.add_argument(
        "--token",
        default=os.environ.get("JENKINS_API_TOKEN") or os.environ.get("JENKINS_TOKEN"),
        help="Jenkins API token (or set JENKINS_API_TOKEN). Asked on the command line when omitted.",
    )
    parser.add_argument(
        "--build",
        type=int,
        help="Specific build number.",
    )
    parser.add_argument(
        "--completed",
        action="store_true",
        help="Use the latest completed run.",
    )
    parser.add_argument(
        "--latest",
        action="store_true",
        help="Use the latest run, including one that is still in progress.",
    )
    parser.add_argument(
        "--output",
        help="CSV file path. Default is reports/jenkins_run_details_<timestamp>.csv next to this script.",
    )
    parser.add_argument(
        "--insecure",
        action="store_true",
        help="Skip TLS certificate verification (corporate Jenkins with a private CA).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=config.DEFAULT_TIMEOUT,
        help=f"HTTP timeout in seconds (default: {config.DEFAULT_TIMEOUT}).",
    )
    return parser.parse_args()


def prompt(text: str) -> str:
    try:
        return input(text).strip()
    except EOFError as exc:
        raise SystemExit("Input closed before a choice was entered.") from exc


def clear_screen() -> None:
    os.system("cls" if os.name == "nt" else "clear")


def pipelines_file_from_args(args: argparse.Namespace) -> Path:
    path = Path(args.pipelines_file).expanduser()
    if not path.is_absolute():
        path = (Path.cwd() / path).resolve()
    args.pipelines_file = str(path)
    return path


def choose_pipelines(args: argparse.Namespace, pipelines: list[str], *, interactive: bool) -> list[str] | None:
    if not interactive:
        if args.all and args.pipeline:
            raise SystemExit("Use either --pipeline or --all, not both.")
        if args.all:
            return list(pipelines)
        if args.pipeline:
            return [resolve_pipeline_choice(args.pipeline, pipelines)]
        raise SystemExit("Pass --pipeline NAME or --all when stdin is not a terminal.")

    print(f"Jenkins server: {config.JENKINS_BASE}")
    print(f"\nPipelines from {args.pipelines_file}")
    for index, name in enumerate(pipelines, start=1):
        print(f"  {index}. {name}")
    all_choice = len(pipelines) + 1
    exit_choice = len(pipelines) + 2
    print(f"  {all_choice}. All pipelines")
    print(f"  {exit_choice}. Exit")
    print("  Or type a job name or a full Jenkins job URL.")

    while True:
        choice = prompt("\nWhich pipeline do you want to check? ")
        if not choice:
            print("Enter a number, 'all', a job name, or 'exit'.")
            continue
        if choice.lower() in {"exit", "quit", "q"} or choice == str(exit_choice):
            return None
        if choice.lower() == "all" or choice == str(all_choice):
            return list(pipelines)
        try:
            return [resolve_pipeline_choice(choice, pipelines)]
        except SystemExit as exc:
            print(exc)


def resolve_pipeline_choice(choice: str, pipelines: list[str]) -> str:
    if choice.isdigit():
        index = int(choice)
        if 1 <= index <= len(pipelines):
            return pipelines[index - 1]
        raise SystemExit(f"There is no pipeline number {choice}.")
    return choice


def choose_run(args: argparse.Namespace, *, interactive: bool) -> tuple[str, str]:
    selected = sum(bool(flag) for flag in (args.build is not None, args.completed, args.latest))
    if selected > 1:
        raise SystemExit("Use only one of --build, --completed, or --latest.")
    if not interactive:
        if args.build is not None:
            return f"build {args.build}", str(args.build)
        if args.completed:
            return "latest completed run", "lastCompletedBuild"
        return "latest run", "lastBuild"

    print("\nWhich run?")
    print("  1. Latest run (including a run still in progress)")
    print("  2. Latest completed run")
    print("  3. Specific build number")
    while True:
        choice = prompt("Select a run: ")
        if choice == "1":
            return "latest run", "lastBuild"
        if choice == "2":
            return "latest completed run", "lastCompletedBuild"
        if choice == "3":
            number = prompt("Build number: ")
            if number.isdigit() and int(number) > 0:
                return f"build {number}", number
            print("Enter a positive build number.")
            continue
        print("Enter 1, 2, or 3.")


def resolve_auth(args: argparse.Namespace) -> tuple[str | None, str | None]:
    user = args.user
    token = args.token
    if user and token:
        return user, token
    if not sys.stdin.isatty():
        return user, token
    if not user:
        user = prompt("Jenkins username (press Enter to try without login): ") or None
    if user and not token:
        token = getpass("Jenkins API token: ").strip() or None
    if token and not user:
        raise SystemExit("A token was provided without a username.")
    return user, token


def print_report(report: dict[str, Any]) -> None:
    print(f"Job:        {report['job']}")
    print(f"Build:      {report.get('displayName') or report.get('number')}")
    print(f"Status:     {report['status']}")
    print(f"Started:    {report['startedAt']}")
    duration = report["duration"]
    if report["building"]:
        duration = f"{duration} so far (estimate {report['estimatedDuration']})"
    print(f"Duration:   {duration}")
    print(f"URL:        {report.get('url') or '-'}")
    if report.get("description"):
        print(f"Description: {report['description']}")

    print("\nTriggered by:")
    triggers = report["triggeredBy"] or ["-"]
    for trigger in triggers:
        print(f"  - {trigger}")

    print("\nParameters:")
    if report["parameters"]:
        width = max(len(item["name"]) for item in report["parameters"])
        for item in report["parameters"]:
            print(f"  {item['name']:<{width}}  {item['value']}")
    else:
        print("  -")

    print("\nStages:")
    if report["stages"]:
        width = max(len(str(stage["name"])) for stage in report["stages"])
        for stage in report["stages"]:
            name = str(stage["name"])
            status = stage.get("status") or "-"
            duration = format_duration(stage.get("durationMillis"))
            print(f"  {name:<{width}}  {status:<12}  {duration}")
            if stage.get("error"):
                print(f"    {stage['error']}")
    else:
        print("  -")

    tests = report.get("tests")
    if tests:
        print(
            "\nTests:      "
            f"{tests['passed']} passed, {tests['failed']} failed, "
            f"{tests['skipped']} skipped ({tests['total']} total)"
        )
        print_tests(tests.get("cases") or [], reported_total=tests.get("total"))


def print_tests(test_cases: list[dict[str, Any]], reported_total: Any) -> None:
    print(f"\nTest results ({len(test_cases)}):")
    if not test_cases:
        if reported_total:
            print(f"  Jenkins reported {reported_total} test(s), but the test report did not include case details.")
        else:
            print("  none")
        return

    for index, test in enumerate(test_cases, start=1):
        print(f"\n{index}. {test['name']}")
        print(f"   Status:   {test.get('status') or '-'}")
        if test.get("suite"):
            print(f"   Suite:    {test['suite']}")
        if test.get("status") in {"FAILED", "REGRESSION"}:
            age = test.get("age")
            if age:
                label = "build" if age == 1 else "builds"
                print(f"   Age:      failing for {age} {label}")
            print_text_block("Error", test.get("error"))
            print_text_block("Stack trace", test.get("stackTrace"))


def print_text_block(label: str, text: str | None) -> None:
    if not text:
        return
    print(f"   {label}:")
    for line in text.splitlines():
        print(f"     {line}")


def output_path(args: argparse.Namespace) -> Path:
    output = Path(args.output).expanduser() if args.output else default_output_path()
    if not output.is_absolute():
        output = (Path.cwd() / output).resolve()
    return output


def collect_reports(
    names: list[str],
    requested_run: str,
    selector: str,
    common: dict[str, Any],
) -> tuple[list[dict[str, str]], int]:
    rows: list[dict[str, str]] = []
    failures = 0
    print()
    for name in names:
        label = pipeline_label(name)
        print(f"Fetching {label} ({requested_run})...")
        try:
            report = fetch_pipeline_report(pipeline_url(name), selector, common)
        except JenkinsError as exc:
            failures += 1
            print(f"  {exc}")
            rows.append(error_row(name, requested_run, str(exc)))
            continue

        if len(names) == 1:
            print()
            print_report(report)
            print()
        else:
            tests = report.get("tests") or {}
            failed_count = tests.get("failed")
            failed_text = f", {failed_count} failed tests" if failed_count is not None else ""
            print(f"  {report.get('displayName') or report.get('number')}  {report.get('status')}{failed_text}")
        rows.extend(report_rows(report, requested_run))
    return rows, failures


def run_selection(
    args: argparse.Namespace,
    names: list[str],
    requested_run: str,
    selector: str,
    *,
    user: str | None,
    token: str | None,
) -> int:
    common = {
        "user": user,
        "token": token,
        "timeout": args.timeout,
        "context": ssl_context(args.insecure),
    }
    rows, failures = collect_reports(names, requested_run, selector, common)
    path = output_path(args)
    write_csv(path, rows)
    print(f"Saved {len(rows)} row(s) to {path}")
    return 1 if failures else 0


def interactive_loop(args: argparse.Namespace) -> None:
    user: str | None = None
    token: str | None = None
    asked = False
    while True:
        clear_screen()
        try:
            catalog = config.load_pipelines(pipelines_file_from_args(args))
        except (FileNotFoundError, ValueError) as exc:
            raise SystemExit(str(exc)) from exc
        names = choose_pipelines(args, catalog, interactive=True)
        if names is None:
            print("Bye.")
            return
        requested_run, selector = choose_run(args, interactive=True)
        if not asked:
            user, token = resolve_auth(args)
            asked = True
        run_selection(
            args,
            names,
            requested_run,
            selector,
            user=user,
            token=token,
        )
        print("\nPress Enter to return to the menu, or type exit to quit.")
        if prompt("").lower() in {"exit", "quit", "q"}:
            print("Bye.")
            return


def main() -> None:
    args = parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    one_shot = bool(args.pipeline or args.all or not sys.stdin.isatty())
    if one_shot:
        try:
            catalog = config.load_pipelines(pipelines_file_from_args(args))
        except (FileNotFoundError, ValueError) as exc:
            raise SystemExit(str(exc)) from exc
        names = choose_pipelines(args, catalog, interactive=False)
        if not names:
            raise SystemExit("No pipelines selected.")
        requested_run, selector = choose_run(args, interactive=False)
        user, token = resolve_auth(args)
        code = run_selection(args, names, requested_run, selector, user=user, token=token)
        raise SystemExit(code)

    interactive_loop(args)


if __name__ == "__main__":
    main()
