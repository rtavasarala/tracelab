import argparse
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

from . import bench
from .policy import parse


def main() -> int:
    parser = argparse.ArgumentParser(prog="tracelab", description="Local SQLite trace analysis")
    commands = parser.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("demo", help="Create a synthetic SQLite source")
    demo.add_argument("path", type=Path)
    commands.add_parser("parse", help="Classify one request from standard input")
    scan = commands.add_parser("scan", help="Aggregate events from a read-only SQLite snapshot")
    scan.add_argument("path", type=Path)
    scan.add_argument("--catalog", type=Path)
    scan.add_argument("--table", default="events")
    for name, default in dict(
        session="session_id",
        position="position",
        role="role",
        text="content",
        call=None,
        tool=None,
        deleted=None,
    ).items():
        scan.add_argument("--" + name, default=default, metavar="COLUMN")
    validate = commands.add_parser("validate", help="Check structural ATIF projections in memory")
    validate.add_argument("catalog", type=Path)
    commands.add_parser("score", help="Score the baseline on synthetic examples")
    build = commands.add_parser("build", help="Generate synthetic Harbor tasks")
    build.add_argument("directory", type=Path)
    run = commands.add_parser("bench", help="Run synthetic Harbor trials")
    run.add_argument("--full", action="store_true")
    run.add_argument("--concurrency", type=int, choices=range(1, 5), default=2)
    run.add_argument("--env", choices=("docker", "apple-container"), default="docker")
    check = commands.add_parser("check", help="Reconcile a completed Harbor run")
    check.add_argument("run", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "score":
            result = bench.score()
        elif args.command == "parse":
            result = parse(sys.stdin.read())
        elif args.command == "demo":
            from .reader import demo_database

            demo_database(args.path)
            result = {"created": True}
        elif args.command == "scan":
            from .reader import Columns, scan_database

            fields = {k: getattr(args, k) for k in Columns.__annotations__}
            result = scan_database(args.path, Columns(**fields), args.catalog)
        elif args.command == "validate":
            from .atif import validate

            result = validate(args.catalog)
        elif args.command == "build":
            items = bench.cases()
            bench.build(args.directory, items)
            result = {"tasks": len(items)}
        else:
            from .trials import check_run, run_harbor

            if args.command == "bench":
                run_harbor(args.full, args.concurrency, args.env)
                return 0
            result = check_run(args.run)
        print(json.dumps(result, indent=2))
    except ImportError:
        parser.exit(1, "Install the Harbor extra for this command.\n")
    except FileExistsError:
        parser.exit(1, "Output already exists. Use a new destination.\n")
    except (OSError, sqlite3.Error, UnicodeError):
        parser.exit(1, "Check file access, database format and column types.\n")
    except (KeyError, TypeError, subprocess.CalledProcessError):
        parser.exit(1, "Invalid benchmark result or failed command. Inspect local logs.\n")
    except (ValueError, RuntimeError) as error:
        parser.exit(1, f"tracelab: {error}\n")
    return 0
