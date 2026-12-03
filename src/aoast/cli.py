"""Command-line interface for aoast."""

import argparse
from collections.abc import Sequence
from pathlib import Path
import sys

from aoast.errors import AoastError
from aoast.guide import GUIDE
from aoast.scaffold import init_repo


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="aoast")
    subparsers = parser.add_subparsers(dest="command")
    init_parser = subparsers.add_parser("init", help="initialize a private aoast repository")
    init_parser.add_argument("path", help="path to the cloned private repository")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for the `aoast` CLI."""
    args = _build_parser().parse_args(argv)
    if args.command is None:
        sys.stdout.write(GUIDE)
        return 0

    try:
        target = Path(args.path)
        result = init_repo(target)
    except AoastError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 1

    sys.stdout.write(
        f"Created {len(result.created)} files in {target.resolve()}.\n"
        'Commit and push them: git add -A && git commit -m "Add aoast" && git push\n\n'
        f"{result.first_message}"
    )
    return 0
