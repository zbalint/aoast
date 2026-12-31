"""Command-line interface for aoast."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
import sys

from aoast import (
    bridge,
    commands,
    lock,
    maintain,
    notes,
    relations,
    repo,
    sync,
    tasks,
    timeutil,
    usage,
    usage_labels,
)
from aoast.errors import AoastError
from aoast.guide import GUIDE
from aoast.scaffold import init_repo

_MAX_STDIN_BYTES = 65_536
_PREFIX_HELP = "8 to 32 hex-digit id prefix"
_TAG_HELP = "add a tag (repeatable)"


def _add_init_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    init_parser = subparsers.add_parser("init", help="initialize a private aoast repository")
    init_parser.add_argument("path", help="path to the cloned private repository")


def _add_store_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    store_parser = subparsers.add_parser("store", help="store a new note")
    store_parser.add_argument("title", help="note title")
    store_parser.add_argument("--tag", action="append", default=[], help=_TAG_HELP)
    store_parser.add_argument("--tags", default=None, help="comma-separated tags")
    store_parser.add_argument("--body", default=None, help="note body, or - to read from stdin")
    store_parser.add_argument("--expiry", default=None, help="optional expiry timestamp or date")


def _add_edit_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    edit_parser = subparsers.add_parser("edit", help="edit an existing active note")
    edit_parser.add_argument("prefix", help=_PREFIX_HELP)
    edit_parser.add_argument("--title", default=None, help="new note title")
    body_group = edit_parser.add_mutually_exclusive_group()
    body_group.add_argument("--body", default=None, help="replace body, or - to read from stdin")
    body_group.add_argument(
        "--append", default=None, help="append to body, or - to read from stdin"
    )
    edit_parser.add_argument("--tag", action="append", default=[], help=_TAG_HELP)
    edit_parser.add_argument("--tags", default=None, help='comma-separated tags ("" clears)')
    edit_parser.add_argument("--expiry", default=None, help="new expiry or 'none' to clear")


def _add_get_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    get_parser = subparsers.add_parser("get", help="show a note by id prefix")
    get_parser.add_argument("prefix", help=_PREFIX_HELP)


def _add_archive_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    archive_parser = subparsers.add_parser("archive", help="move a note to memory/archive/")
    archive_parser.add_argument("prefix", help=_PREFIX_HELP)


def _add_unarchive_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    unarchive_parser = subparsers.add_parser(
        "unarchive", help="restore an archived note to memory/"
    )
    unarchive_parser.add_argument("prefix", help=_PREFIX_HELP)


def _add_supersede_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    supersede_parser = subparsers.add_parser(
        "supersede", help="mark an old note as superseded by a newer one"
    )
    supersede_parser.add_argument("old", help=_PREFIX_HELP)
    supersede_parser.add_argument("new", help=_PREFIX_HELP)
    supersede_parser.add_argument("--reason", required=True, help="one-line reason")


def _add_relate_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    relate_parser = subparsers.add_parser("relate", help="relate two notes")
    relate_parser.add_argument("from_prefix", metavar="from", help=_PREFIX_HELP)
    relate_parser.add_argument("to_prefix", metavar="to", help=_PREFIX_HELP)
    relate_parser.add_argument(
        "--kind",
        choices=notes.RELATION_KINDS,
        default="related",
        help="relation kind (default: related)",
    )
    relate_parser.add_argument("--why", default=None, help="optional one-line explanation")


def _add_unrelate_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    unrelate_parser = subparsers.add_parser("unrelate", help="remove a relation between two notes")
    unrelate_parser.add_argument("from_prefix", metavar="from", help=_PREFIX_HELP)
    unrelate_parser.add_argument("to_prefix", metavar="to", help=_PREFIX_HELP)


def _add_search_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    search_parser = subparsers.add_parser("search", help="search notes by text")
    search_parser.add_argument("query", help="search query")
    search_parser.add_argument("--limit", type=int, default=5, help="maximum hits (1..50)")
    search_parser.add_argument("--tag", default=None, help="filter by tag")
    search_parser.add_argument("--expired", action="store_true", help="include expired notes")
    search_parser.add_argument(
        "--event", action="store_true", help="print a usage event handle for optional labelling"
    )


def _add_recent_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    recent_parser = subparsers.add_parser("recent", help="list recently updated notes")
    recent_parser.add_argument("--limit", type=int, default=10, help="maximum hits (1..50)")
    recent_parser.add_argument("--tag", default=None, help="filter by tag")


def _add_check_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    subparsers.add_parser("check", help="check repository health and rebuild the index")


def _add_config_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    config_parser = subparsers.add_parser("config", help="show or update settings")
    config_sub = config_parser.add_subparsers(dest="config_command")
    set_parser = config_sub.add_parser("set", help="set a configuration value")
    set_parser.add_argument("key", help="setting key")
    set_parser.add_argument("value", help="setting value")


def _add_sync_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    sync_parser = subparsers.add_parser("sync", help="bridge sync commands for hosts without git")
    sync_sub = sync_parser.add_subparsers(dest="sync_command", required=True)
    need_p = sync_sub.add_parser("need", help="list blob shas needed from remote tree")
    need_p.add_argument("tree_file", help="path to remote tree JSON file")
    apply_p = sync_sub.add_parser("apply", help="apply staged remote changes")
    apply_p.add_argument("tree_file", help="path to remote tree JSON file")
    apply_p.add_argument("staging_dir", help="path to directory of staged blobs")
    sync_sub.add_parser("plan", help="generate push plan for waiting local changes")
    sync_sub.add_parser("status", help="show what is waiting for the bridge, read-only")
    done_p = sync_sub.add_parser("done", help="record completed push commit")
    done_p.add_argument("commit", help="40-hex commit sha")
    resolve_p = sync_sub.add_parser(
        "resolve", help="resolve a conflicted path keeping local version"
    )
    resolve_p.add_argument("path", help="repository-relative path in conflict")


def _add_task_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    task_parser = subparsers.add_parser("task", help="manage project tasks")
    task_sub = task_parser.add_subparsers(dest="task_command", required=True)
    add_p = task_sub.add_parser("add", help="create a new planned task")
    add_p.add_argument("title", help="task title")
    add_p.add_argument("--tag", action="append", default=[], help=_TAG_HELP)
    add_p.add_argument("--tags", default=None, help="comma-separated tags")
    add_p.add_argument("--body", default=None, help="task body, or - to read from stdin")
    list_p = task_sub.add_parser("list", help="list tasks")
    list_p.add_argument(
        "--status",
        choices=("open", "all", *notes.TASK_STATUSES),
        default="open",
        help="status filter (default: open)",
    )
    list_p.add_argument("--limit", type=int, default=20, help="maximum tasks (1..50)")
    for verb, help_text in (
        ("start", "mark a planned task in-progress"),
        ("done", "mark a task done"),
        ("reopen", "reopen an in-progress or done task as planned"),
    ):
        verb_p = task_sub.add_parser(verb, help=help_text)
        verb_p.add_argument("prefix", help=_PREFIX_HELP)


def _add_usage_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    usage_parser = subparsers.add_parser("usage", help="manage local retrieval usage logging")
    usage_sub = usage_parser.add_subparsers(dest="usage_command", required=True)
    on_p = usage_sub.add_parser("on", help="enable local usage logging")
    on_p.add_argument(
        "--days",
        default=None,
        help="end logging after N days (default: on until usage off)",
    )
    usage_sub.add_parser("off", help="disable local usage logging")
    usage_sub.add_parser("status", help="show usage logging status")
    show_p = usage_sub.add_parser("show", help="show recent usage events")
    show_p.add_argument("--limit", type=int, default=20, help="maximum events (1..50)")
    usage_sub.add_parser("clear", help="delete the local usage log")
    label_p = usage_sub.add_parser("label", help="label outcomes for a logged search event")
    label_p.add_argument("eid", help="16-hex-digit usage event handle")
    label_p.add_argument("--useful", action="append", default=[], help="useful result id prefix")
    label_p.add_argument(
        "--irrelevant", action="append", default=[], help="irrelevant result id prefix"
    )
    label_p.add_argument("--missed", action="append", default=[], help="missed note id prefix")
    label_p.add_argument("--no-answer", action="store_true", help="query had no answer in memory")
    usage_sub.add_parser("report", help="summarize logged searches and outcome labels")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="aoast")
    subparsers = parser.add_subparsers(dest="command")
    for builder in (
        _add_init_parser,
        _add_store_parser,
        _add_edit_parser,
        _add_get_parser,
        _add_archive_parser,
        _add_unarchive_parser,
        _add_supersede_parser,
        _add_relate_parser,
        _add_unrelate_parser,
        _add_search_parser,
        _add_recent_parser,
        _add_check_parser,
        _add_config_parser,
        _add_sync_parser,
        _add_task_parser,
        _add_usage_parser,
    ):
        builder(subparsers)
    return parser


def _read_stdin() -> str:
    raw = sys.stdin.buffer.read(_MAX_STDIN_BYTES + 1)
    if len(raw) > _MAX_STDIN_BYTES:
        raise AoastError(f"stdin body exceeds {_MAX_STDIN_BYTES} bytes")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise AoastError(f"stdin is not valid UTF-8: {exc}") from exc


def _read_optional_body(body_arg: str | None) -> str | None:
    if body_arg is None:
        return None
    if body_arg == "-":
        return _read_stdin()
    return body_arg


def _read_body(body_arg: str | None) -> str:
    body = _read_optional_body(body_arg)
    if body is None:
        raise AoastError("missing --body: pass --body <text> or --body -")
    return body


def _collect_tags(args: argparse.Namespace) -> tuple[str, ...]:
    tags = list(args.tag)
    if args.tags:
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
        safe_title = commands.clean_title(result.note.title)
        sys.stdout.write(f"Stored {result.short}: {safe_title}\n")
        for warning in result.warnings:
            sys.stderr.write(f"{warning}\n")
        _emit_warning(
            sync.publish(
                root,
                [f"memory/{result.note.id}.md"],
                f"Store {result.short}: {safe_title}",
            )
        )
        sys.stdout.write(f"Next: ./aoast get {result.short}\n")
    return 0


def _emit_output(output: commands.Output) -> None:
    for warning in output.warnings:
        sys.stderr.write(f"{warning}\n")
    sys.stdout.write(output.text)


def _run_edit(args: argparse.Namespace, root: Path) -> int:
    with lock.hold(root):
        _emit_warning(sync.pull(root))
        tags_given = bool(args.tag) or args.tags is not None
        request = commands.EditRequest(
            title=args.title,
            body=_read_optional_body(args.body),
            append=_read_optional_body(args.append),
            tags=_collect_tags(args) if tags_given else None,
            expiry_text=args.expiry,
        )
        result = commands.edit_note(root, args.prefix, request)
        safe_title = commands.clean_title(result.note.title)
        sys.stdout.write(f"Edited {result.short}: {safe_title}\n")
        for warning in result.warnings:
            sys.stderr.write(f"{warning}\n")
        _emit_warning(
            sync.publish(
                root,
                [f"memory/{result.note.id}.md"],
                f"Edit {result.short}: {safe_title}",
            )
        )
        sys.stdout.write(f"Next: ./aoast get {result.short}\n")
    return 0


def _run_archive_toggle(args: argparse.Namespace, root: Path, *, archive: bool) -> int:
    verb = "Archive" if archive else "Unarchive"
    past = "Archived" if archive else "Unarchived"
    next_cmd = "./aoast recent" if archive else None
    with lock.hold(root):
        _emit_warning(sync.pull(root))
        result = commands.archive_note(root, args.prefix, archive=archive)
        safe_title = commands.clean_title(result.note.title)
        sys.stdout.write(f"{past} {result.short}: {safe_title}\n")
        paths = [f"memory/{result.note.id}.md", f"memory/archive/{result.note.id}.md"]
        _emit_warning(sync.publish(root, paths, f"{verb} {result.short}: {safe_title}"))
        target = next_cmd if next_cmd is not None else f"./aoast get {result.short}"
        sys.stdout.write(f"Next: {target}\n")
    return 0


def _run_archive(args: argparse.Namespace, root: Path) -> int:
    return _run_archive_toggle(args, root, archive=True)


def _run_unarchive(args: argparse.Namespace, root: Path) -> int:
    return _run_archive_toggle(args, root, archive=False)


def _run_supersede(args: argparse.Namespace, root: Path) -> int:
    with lock.hold(root):
        _emit_warning(sync.pull(root))
        result = commands.supersede_note(root, args.old, args.new, args.reason)
        safe_title = commands.clean_title(result.note.title)
        new_short = result.successor_short or ""
        sys.stdout.write(f"Superseded {result.short} by {new_short}: {safe_title}\n")
        _emit_warning(
            sync.publish(
                root,
                [f"memory/{result.note.id}.md"],
                f"Supersede {result.short} by {new_short}",
            )
        )
        sys.stdout.write(f"Next: ./aoast get {new_short}\n")
    return 0


def _run_relate(args: argparse.Namespace, root: Path) -> int:
    with lock.hold(root):
        _emit_warning(sync.pull(root))
        request = relations.RelateRequest(
            from_prefix=args.from_prefix,
            to_prefix=args.to_prefix,
            kind=args.kind,
            why=args.why,
        )
        result = relations.relate_notes(root, request)
        to_short = result.target_short or ""
        if not result.written:
            sys.stdout.write(f"Already related: {result.short} and {to_short}\n")
        else:
            verb = "Updated" if result.replaced else "Related"
            safe_title = commands.clean_title(result.note.title)
            sys.stdout.write(f"{verb} {result.short} -> {to_short} ({args.kind}): {safe_title}\n")
            _emit_warning(
                sync.publish(
                    root,
                    [f"memory/{nid}.md" for nid in result.written],
                    f"Relate {result.short} to {to_short}",
                )
            )
        sys.stdout.write(f"Next: ./aoast get {result.short}\n")
    return 0


def _run_unrelate(args: argparse.Namespace, root: Path) -> int:
    with lock.hold(root):
        _emit_warning(sync.pull(root))
        result = relations.unrelate_notes(root, args.from_prefix, args.to_prefix)
        to_short = result.target_short or ""
        sys.stdout.write(f"Unrelated {result.short} and {to_short}\n")
        _emit_warning(
            sync.publish(
                root,
                [f"memory/{nid}.md" for nid in result.written],
                f"Unrelate {result.short} and {to_short}",
            )
        )
        sys.stdout.write(f"Next: ./aoast get {result.short}\n")
    return 0


def _run_check(_args: argparse.Namespace, root: Path) -> int:
    with lock.hold(root):
        _emit_output(maintain.check_repository(root, timeutil.utcnow()))
    return 0


def _record_usage(root: Path, output: commands.Output, event: usage.UsageEvent) -> None:
    recorded = replace(event, ids=output.ids, partial=output.partial)
    _emit_warning(usage.record(root, recorded, timeutil.utcnow()))


def _run_get(args: argparse.Namespace, root: Path) -> int:
    with lock.hold(root):
        _emit_warning(sync.pull(root))
        output = commands.get_note(root, args.prefix)
        _emit_output(output)
        _record_usage(root, output, usage.UsageEvent(kind="get", ids=()))
    return 0


def _run_search(args: argparse.Namespace, root: Path) -> int:
    with lock.hold(root):
        _emit_warning(sync.pull(root))
        options = commands.SearchOptions(
            limit=args.limit,
            tag=args.tag,
            include_expired=args.expired,
        )
        output = commands.search_notes(root, args.query, options)
        _emit_output(output)
        event = usage.UsageEvent(
            kind="search",
            ids=(),
            query=args.query,
            tag=args.tag,
            limit=args.limit,
            expired=args.expired,
        )
        if args.event:
            eid, warning = usage.record_search_event(
                root,
                replace(event, ids=output.ids, partial=output.partial),
                timeutil.utcnow(),
            )
            _emit_warning(warning)
            if eid is not None:
                sys.stdout.write(f"Usage event: {eid}\n")
        else:
            _record_usage(root, output, event)
    return 0


def _run_recent(args: argparse.Namespace, root: Path) -> int:
    with lock.hold(root):
        _emit_warning(sync.pull(root))
        output = commands.recent_notes(root, limit=args.limit, tag=args.tag)
        _emit_output(output)
        _record_usage(
            root,
            output,
            usage.UsageEvent(kind="recent", ids=(), tag=args.tag, limit=args.limit),
        )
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


def _run_sync(args: argparse.Namespace, root: Path) -> int:
    with lock.hold(root):
        if not bridge.is_bridge(root):
            raise AoastError("sync commands are for hosts without git; this clone syncs by itself")
        dispatch: dict[str, Callable[[], str]] = {
            "need": lambda: bridge.need(root, Path(args.tree_file)),
            "apply": lambda: bridge.apply(root, Path(args.tree_file), Path(args.staging_dir)),
            "plan": lambda: bridge.plan(root),
            "status": lambda: bridge.status(root),
            "done": lambda: bridge.done(root, args.commit),
            "resolve": lambda: bridge.resolve(root, args.path),
        }
        out = dispatch[args.sync_command]()
        sys.stdout.write(out if out.endswith("\n") else f"{out}\n")
    return 0


_TASK_PAST = {"start": "Started", "done": "Finished", "reopen": "Reopened"}


def _run_task_add(args: argparse.Namespace, root: Path) -> int:
    with lock.hold(root):
        _emit_warning(sync.pull(root))
        result = tasks.add_task(
            root,
            args.title,
            _collect_tags(args),
            _read_optional_body(args.body),
        )
        safe_title = commands.clean_title(result.note.title)
        sys.stdout.write(f"Added {result.short}: {safe_title}\n")
        for warning in result.warnings:
            sys.stderr.write(f"{warning}\n")
        _emit_warning(
            sync.publish(
                root,
                [f"memory/{result.note.id}.md"],
                f"Task add {result.short}: {safe_title}",
            )
        )
        sys.stdout.write(f"Next: ./aoast get {result.short}\n")
    return 0


def _run_task_list(args: argparse.Namespace, root: Path) -> int:
    with lock.hold(root):
        _emit_warning(sync.pull(root))
        _emit_output(tasks.list_tasks(root, args.status, args.limit))
    return 0


def _run_task_status(args: argparse.Namespace, root: Path) -> int:
    verb = args.task_command
    with lock.hold(root):
        _emit_warning(sync.pull(root))
        result = tasks.change_status(root, args.prefix, verb)
        if not result.written:
            sys.stdout.write(f"Already {result.note.status}: {result.short}\n")
        else:
            safe_title = commands.clean_title(result.note.title)
            sys.stdout.write(f"{_TASK_PAST[verb]} {result.short}: {safe_title}\n")
            _emit_warning(
                sync.publish(
                    root,
                    [f"memory/{result.note.id}.md"],
                    f"Task {verb} {result.short}",
                )
            )
        sys.stdout.write(f"Next: ./aoast get {result.short}\n")
    return 0


def _run_task(args: argparse.Namespace, root: Path) -> int:
    handlers: dict[str, Callable[[argparse.Namespace, Path], int]] = {
        "add": _run_task_add,
        "list": _run_task_list,
        "start": _run_task_status,
        "done": _run_task_status,
        "reopen": _run_task_status,
    }
    return handlers[args.task_command](args, root)


def _run_usage(args: argparse.Namespace, root: Path) -> int:
    handlers: dict[str, Callable[[argparse.Namespace], str]] = {
        "on": lambda a: usage.enable(root, a.days, timeutil.utcnow()),
        "off": lambda _a: usage.disable(root),
        "status": lambda _a: usage.status(root, timeutil.utcnow()),
        "show": lambda a: usage.show(root, a.limit),
        "clear": lambda _a: usage.clear(root),
        "label": lambda a: usage_labels.label(
            root,
            usage_labels.LabelRequest(
                eid=a.eid,
                useful=tuple(a.useful),
                irrelevant=tuple(a.irrelevant),
                missed=tuple(a.missed),
                no_answer=a.no_answer,
            ),
            timeutil.utcnow(),
        ),
        "report": lambda _a: usage_labels.report(root),
    }
    with lock.hold(root):
        sys.stdout.write(handlers[args.usage_command](args))
    return 0


def _dispatch(args: argparse.Namespace, root: Path | None) -> int:
    if args.command == "init":
        return _run_init(args)
    resolved_root = root if root is not None else repo.find_root()
    handlers = {
        "store": _run_store,
        "edit": _run_edit,
        "get": _run_get,
        "archive": _run_archive,
        "unarchive": _run_unarchive,
        "supersede": _run_supersede,
        "relate": _run_relate,
        "unrelate": _run_unrelate,
        "search": _run_search,
        "recent": _run_recent,
        "check": _run_check,
        "config": _run_config,
        "sync": _run_sync,
        "task": _run_task,
        "usage": _run_usage,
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
