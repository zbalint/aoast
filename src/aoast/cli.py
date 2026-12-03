"""Command-line interface for aoast."""

import argparse
from collections.abc import Sequence
from pathlib import Path
import sys

from aoast import commands, lock, repo, sync
from aoast.errors import AoastError
from aoast.guide import GUIDE
from aoast.scaffold import init_repo

_MAX_STDIN_BYTES = 65_536


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="aoast")
    subparsers = parser.add_subparsers(dest="command")

    init_parser = subparsers.add_parser("init", help="initialize a private aoast repository")
    init_parser.add_argument("path", help="path to the cloned private repository")

    store_parser = subparsers.add_parser("store", help="store a new note")
    store_parser.add_argument("title", help="note title")
    store_parser.add_argument("--tag", action="append", default=[], help="add a tag (repeatable)")
    store_parser.add_argument("--tags", default=None, help="comma-separated tags")
    store_parser.add_argument("--body", default=None, help="note body, or - to read from stdin")
    store_parser.add_argument("--expiry", default=None, help="optional expiry timestamp or date")

    get_parser = subparsers.add_parser("get", help="show a note by id prefix")
    get_parser.add_argument("prefix", help="8 to 32 hex-digit id prefix")

    search_parser = subparsers.add_parser("search", help="search notes by text")
    search_parser.add_argument("query", help="search query")
    search_parser.add_argument("--limit", type=int, default=5, help="maximum hits (1..50)")
    search_parser.add_argument("--tag", default=None, help="filter by tag")
    search_parser.add_argument("--expired", action="store_true", help="include expired notes")

    recent_parser = subparsers.add_parser("recent", help="list recently updated notes")
    recent_parser.add_argument("--limit", type=int, default=10, help="maximum hits (1..50)")
    recent_parser.add_argument("--tag", default=None, help="filter by tag")

    config_parser = subparsers.add_parser("config", help="show or update settings")
    config_sub = config_parser.add_subparsers(dest="config_command")
    set_parser = config_sub.add_parser("set", help="set a configuration value")
    set_parser.add_argument("key", help="setting key")
    set_parser.add_argument("value", help="setting value")

    return parser


def _read_body(body_arg: str | None) -> str:
    if body_arg is None:
        raise AoastError("missing --body: pass --body <text> or --body -")
    if body_arg != "-":
        return body_arg
    raw = sys.stdin.buffer.read(_MAX_STDIN_BYTES + 1)
    if len(raw) > _MAX_STDIN_BYTES:
        raise AoastError(f"stdin body exceeds {_MAX_STDIN_BYTES} bytes")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise AoastError(f"stdin is not valid UTF-8: {exc}") from exc


def _collect_tags(args: argparse.Namespace) -> tuple[str, ...]:
    tags = list(args.tag)
    if args.tags is not None:
        tags.extend(args.tags.split(","))
    return tuple(tags)


def _run_init(args: argparse.Namespace) -> int:
    target = Path(args.path)
    result = init_repo(target)
    sys.stdout.write(
        f"Created {len(result.created)} files in {target.resolve()}.\n"
        'Commit and push them: git add -A && git commit -m "Add aoast" && git push\n\n'
        f"{result.first_message}"
    )
    return 0


def _emit_warning(warning: str | None) -> None:
    if warning is not None:
        sys.stderr.write(f"{warning}\n")


def _run_store(args: argparse.Namespace, root: Path) -> int:
    with lock.hold(root):
        _emit_warning(sync.pull(root))
        request = commands.NewNote(
            title=args.title,
            tags=_collect_tags(args),
            body=_read_body(args.body),
            expiry_text=args.expiry,
        )
        result = commands.store_note(root, request)
        sys.stdout.write(f"Stored {result.short}: {result.note.title}\n")
        for warning in result.warnings:
            sys.stderr.write(f"{warning}\n")
        _emit_warning(
            sync.publish(
                root,
                [f"memory/{result.note.id}.md"],
                f"Store {result.short}: {result.note.title}",
            )
        )
        sys.stdout.write(f"Next: ./aoast get {result.short}\n")
    return 0


def _emit_output(output: commands.Output) -> None:
    for warning in output.warnings:
        sys.stderr.write(f"{warning}\n")
    sys.stdout.write(output.text)


def _run_get(args: argparse.Namespace, root: Path) -> int:
    with lock.hold(root):
        _emit_warning(sync.pull(root))
        _emit_output(commands.get_note(root, args.prefix))
    return 0


def _run_search(args: argparse.Namespace, root: Path) -> int:
    with lock.hold(root):
        _emit_warning(sync.pull(root))
        options = commands.SearchOptions(
            limit=args.limit,
            tag=args.tag,
            include_expired=args.expired,
        )
        _emit_output(commands.search_notes(root, args.query, options))
    return 0


def _run_recent(args: argparse.Namespace, root: Path) -> int:
    with lock.hold(root):
        _emit_warning(sync.pull(root))
        _emit_output(commands.recent_notes(root, limit=args.limit, tag=args.tag))
    return 0


def _run_config(args: argparse.Namespace, root: Path) -> int:
    if args.config_command == "set":
        with lock.hold(root):
            _emit_warning(sync.pull(root))
            sys.stdout.write(commands.set_config(root, args.key, args.value))
            _emit_warning(
                sync.publish(
                    root,
                    [".aoast/config.toml"],
                    f"Set {args.key} to {args.value}",
                )
            )
    else:
        sys.stdout.write(commands.config_text(root))
    return 0


def _dispatch(args: argparse.Namespace, root: Path | None) -> int:
    if args.command == "init":
        return _run_init(args)
    resolved_root = root if root is not None else repo.find_root()
    handlers = {
        "store": _run_store,
        "get": _run_get,
        "search": _run_search,
        "recent": _run_recent,
        "config": _run_config,
    }
    return handlers[args.command](args, resolved_root)


def main(argv: Sequence[str] | None = None, *, root: Path | None = None) -> int:
    """Entry point for the `aoast` CLI."""
    args = _build_parser().parse_args(argv)
    if args.command is None:
        sys.stdout.write(GUIDE)
        return 0

    try:
        return _dispatch(args, root)
    except AoastError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 1
