import argparse
import json
import sys
from pathlib import Path

from dotenv import load_dotenv
from pydantic import ValidationError

from ..application.jobs import JobConfig, resume_job, retry_parser_failures, run_job


def parser():
    p = argparse.ArgumentParser(prog="yahoojpnews-scraper")
    sub = p.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run")
    run.add_argument("--source", required=True, choices=["integrated-search", "direct-post"])
    run.add_argument("--keyword")
    run.add_argument("--url", action="append")
    resume = sub.add_parser("resume")
    retry = sub.add_parser("retry-parser-failures")
    retry.add_argument("--failure-path", type=Path, required=True)
    retry.add_argument("--existing-success-path", type=Path)
    export = sub.add_parser("export")
    export.add_argument("--format", choices=["jsonl", "parquet"], default="jsonl")
    for cmd in (run, resume, retry, export):
        cmd.add_argument("--output-path", type=Path, default=Path("."))
        cmd.add_argument("--job-id", required=cmd is export)
    for cmd in (run, retry):
        cmd.add_argument("--download-delay", type=float, default=1.0)
    return p


def execute(args, store=None):
    base = args.output_path
    if args.command == "export":
        from ..processor import export

        return export(base, args.job_id, args.format, store)
    if args.command == "resume":
        return resume_job(args.job_id, base, store=store)
    opts = {"download_delay": args.download_delay, "storage": "s3_compatible" if store else "local"}
    if args.job_id is not None:
        opts["job_id"] = args.job_id
    if args.command == "retry-parser-failures":
        return retry_parser_failures(
            args.failure_path, args.existing_success_path, base, store=store, **opts
        )
    if (args.source == "integrated-search") != bool(args.keyword):
        raise ValueError("source and keyword/URL do not match")
    return run_job(JobConfig(keyword=args.keyword, urls=args.url or [], **opts), base, store=store)


def main(argv=None, container=False):
    load_dotenv(Path.cwd() / ".env")
    args = parser().parse_args(argv)
    try:
        if container:
            from .container import run

            report = run(args)
        else:
            report = execute(args)
        print(json.dumps(report, ensure_ascii=False))
        return 0 if report.get("status") != "stopped" else 1
    except ValidationError as exc:
        print(exc.errors(include_input=False, include_context=False), file=sys.stderr)
        return 2
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - do not print provider exceptions containing secrets
        print(f"runtime error: {type(exc).__name__}", file=sys.stderr)
        return 1
