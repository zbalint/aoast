"""SQLite FTS5 search index cache and queries for aoast."""

from bisect import bisect_left
from collections import Counter
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
import json
from pathlib import Path
import re
import sqlite3
import stat
import unicodedata

from aoast import notes, queryterms, repo, sync, timeutil
from aoast.errors import AoastError

INDEX_PATH = ".aoast/index.db"
SCHEMA_VERSION = 5
MAX_LIMIT = 50
SNIPPET_CHARS = 160
SAME_TITLE_MAX = 3

_INDEX_SUFFIXES = ("", "-journal", "-wal", "-shm")
_CORRUPT_ERROR_CODES = frozenset({11, 26})
_CONTROL_CATEGORIES = frozenset({"Cc", "Zl", "Zp"})
_TAG_RE = re.compile(r"[a-z0-9-]{1,40}")
_BACKLINK_LENGTHS = range(8, 33)
_PARTIAL_CANDIDATE_CAP = 1000
_MIN_PARTIAL_MATCHES = 2
_MIN_PARTIAL_WORDS = 3

_SCHEMA_SQL = """
BEGIN;
CREATE TABLE listed (
    id TEXT PRIMARY KEY,
    compact TEXT NOT NULL
);
CREATE INDEX idx_listed_compact ON listed(compact);
CREATE TABLE note (
    id TEXT PRIMARY KEY,
    size INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL,
    title TEXT NOT NULL,
    title_key TEXT NOT NULL,
    tags TEXT NOT NULL,
    updated TEXT NOT NULL,
    expiry TEXT,
    superseded_by TEXT,
    status TEXT
);
CREATE INDEX idx_note_updated ON note(updated DESC, id DESC);
CREATE INDEX idx_note_superseded_by ON note(superseded_by);
CREATE INDEX idx_note_status ON note(status);
CREATE TABLE tag (
    note_id TEXT NOT NULL,
    tag TEXT NOT NULL
);
CREATE INDEX idx_tag_tag ON tag(tag);
CREATE TABLE link (
    src TEXT NOT NULL,
    target TEXT NOT NULL
);
CREATE INDEX idx_link_target ON link(target);
CREATE TABLE relation (
    src TEXT NOT NULL,
    target TEXT NOT NULL,
    kind TEXT NOT NULL,
    why TEXT
);
CREATE INDEX idx_relation_target ON relation(target);
CREATE VIRTUAL TABLE fts USING fts5(title, tags, body, tokenize='porter unicode61', prefix='1 2 3');
PRAGMA user_version = 5;
COMMIT;
"""

_SEARCH_SQL = """
SELECT note.id, note.title, note.tags, note.updated, snippet(fts, 2, '', '', '...', 32), note.superseded_by, note.status
FROM fts
JOIN note ON note.rowid = fts.rowid
WHERE fts MATCH :match
  AND (:tag IS NULL OR EXISTS (SELECT 1 FROM tag WHERE tag.note_id = note.id AND tag.tag = :tag))
  AND (:cutoff IS NULL OR note.expiry IS NULL OR note.expiry > :cutoff)
ORDER BY bm25(fts, 10.0, 5.0, 1.0) ASC, note.updated DESC, note.id ASC
LIMIT :limit
"""

_SEARCH_CHAIN_SQL = """
SELECT note.id, note.title, note.tags, note.updated, snippet(fts, 2, '', '', '...', 32), note.superseded_by, note.status
FROM fts
JOIN note ON note.rowid = fts.rowid
WHERE fts MATCH :match
  AND note.id IN (SELECT value FROM json_each(:chain_ids))
  AND (:tag IS NULL OR EXISTS (SELECT 1 FROM tag WHERE tag.note_id = note.id AND tag.tag = :tag))
  AND (:cutoff IS NULL OR note.expiry IS NULL OR note.expiry > :cutoff)
LIMIT :limit
"""

_PARTIAL_SEARCH_SQL = """
SELECT note.id, note.title, note.tags, note.updated, snippet(fts, 2, '', '', '...', 32), note.superseded_by, note.status
FROM fts
JOIN note ON note.rowid = fts.rowid
WHERE fts MATCH :match
  AND note.rowid IN (SELECT value FROM json_each(:ids))
  AND (:tag IS NULL OR EXISTS (SELECT 1 FROM tag WHERE tag.note_id = note.id AND tag.tag = :tag))
  AND (:cutoff IS NULL OR note.expiry IS NULL OR note.expiry > :cutoff)
ORDER BY bm25(fts, 10.0, 5.0, 1.0) ASC, note.updated DESC, note.id ASC
LIMIT :limit
"""

_PARTIAL_SEARCH_CHAIN_SQL = """
SELECT note.id, note.title, note.tags, note.updated, snippet(fts, 2, '', '', '...', 32), note.superseded_by, note.status
FROM fts
JOIN note ON note.rowid = fts.rowid
WHERE fts MATCH :match
  AND note.rowid IN (SELECT value FROM json_each(:ids))
  AND note.id IN (SELECT value FROM json_each(:chain_ids))
  AND (:tag IS NULL OR EXISTS (SELECT 1 FROM tag WHERE tag.note_id = note.id AND tag.tag = :tag))
  AND (:cutoff IS NULL OR note.expiry IS NULL OR note.expiry > :cutoff)
LIMIT :limit
"""

_RECENT_SQL = """
SELECT note.id, note.title, note.tags, note.updated, fts.body, note.superseded_by, note.status
FROM note
JOIN fts ON fts.rowid = note.rowid
WHERE (:tag IS NULL OR EXISTS (SELECT 1 FROM tag WHERE tag.note_id = note.id AND tag.tag = :tag))
  AND (:cutoff IS NULL OR note.expiry IS NULL OR note.expiry > :cutoff)
ORDER BY note.updated DESC, note.id DESC
LIMIT :limit
"""

_BACKLINKS_SQL = """
WITH prefixes(p) AS (
    VALUES (?), (?), (?), (?), (?), (?), (?), (?), (?), (?),
           (?), (?), (?), (?), (?), (?), (?), (?), (?), (?),
           (?), (?), (?), (?), (?)
),
resolving(p) AS (
    SELECT p FROM prefixes
    WHERE EXISTS (
        SELECT 1 FROM listed
        WHERE listed.compact >= p AND listed.compact < p || 'g' AND listed.id = ?
    )
    AND NOT EXISTS (
        SELECT 1 FROM listed
        WHERE listed.compact >= p AND listed.compact < p || 'g' AND listed.id != ?
    )
)
SELECT DISTINCT note.id, note.title, note.tags, note.updated, '', note.superseded_by, note.status
FROM link
JOIN resolving ON link.target = resolving.p
JOIN note ON note.id = link.src
WHERE link.src != ?
ORDER BY note.updated DESC, note.id DESC
"""

_PREDECESSORS_SQL = """
SELECT note.id, note.title, note.tags, note.updated, '', note.superseded_by, note.status
FROM note
WHERE note.superseded_by = ?
ORDER BY note.updated DESC, note.id DESC
"""

_RELATIONS_IN_SQL = """
SELECT note.id, note.title, relation.kind, relation.why
FROM relation
JOIN note ON note.id = relation.src
WHERE relation.target = ?
ORDER BY note.updated DESC, note.id DESC
"""

_SAME_TITLE_SQL = """
SELECT note.id, note.title, note.tags, note.updated, fts.body, note.superseded_by, note.status
FROM note
JOIN fts ON fts.rowid = note.rowid
WHERE note.title_key = ?
ORDER BY note.updated DESC, note.id DESC
LIMIT ?
"""


@dataclass(frozen=True)
class Filter:
    """Filter and limit parameters for index queries."""

    limit: int
    tag: str | None
    include_expired: bool
    now: datetime


@dataclass(frozen=True)
class Hit:
    """Cleaned search or listing result."""

    id: str
    short: str
    title: str
    tags: tuple[str, ...]
    updated: str
    snippet: str
    superseded_by: str | None
    status: str | None = None


@dataclass(frozen=True)
class TaskRow:
    """Indexed task summary row."""

    id: str
    short: str
    title: str
    status: str
    superseded_by: str | None = None


@dataclass(frozen=True)
class IncomingRelation:
    """Indexed incoming relation to a note."""

    short: str
    title: str
    kind: str
    why: str | None


@dataclass(frozen=True)
class CheckNote:
    """Indexed note metadata needed by repository health checks."""

    id: str
    title: str
    expiry: str | None
    superseded_by: str | None


type _HitRow = tuple[str, str, str, str, str, str | None, str | None]


@dataclass(frozen=True)
class CheckSnapshot:
    """Read-only index snapshot for repository health checks."""

    listed_ids: tuple[str, ...]
    notes: tuple[CheckNote, ...]
    links: tuple[tuple[str, str], ...]
    relations: tuple[tuple[str, str, str], ...] = ()


@dataclass(frozen=True)
class _NoteStat:
    id: str
    size: int
    mtime_ns: int


class _VersionMismatchError(Exception):
    """Raised when the on-disk schema version does not match `SCHEMA_VERSION`."""


def _db_path(root: Path) -> Path:
    return root / INDEX_PATH


def _unlink_non_regular_index_files(db_path: Path) -> None:
    for suffix in _INDEX_SUFFIXES:
        candidate = db_path.with_name(f"{db_path.name}{suffix}")
        try:
            st = candidate.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(st.st_mode):
            candidate.unlink()


def _remove_index_files(db_path: Path) -> None:
    for suffix in _INDEX_SUFFIXES:
        db_path.with_name(f"{db_path.name}{suffix}").unlink(missing_ok=True)


def _create_schema(conn: sqlite3.Connection) -> None:
    try:
        conn.executescript(_SCHEMA_SQL)
    except sqlite3.Error as exc:
        conn.rollback()
        if isinstance(exc, sqlite3.OperationalError) and "no such module: fts5" in str(exc).lower():
            raise AoastError("search index failed: this Python's SQLite has no FTS5") from exc
        raise


def _open_db(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            _create_schema(conn)
        elif version != SCHEMA_VERSION:
            raise _VersionMismatchError()
    except Exception:
        conn.close()
        raise
    return conn


def _replace_controls(text: str) -> str:
    return "".join(" " if unicodedata.category(ch) in _CONTROL_CATEGORIES else ch for ch in text)


def title_key(title: str) -> str:
    """Return the normalized, casefolded title key used for duplicate-title matching."""
    normalized = unicodedata.normalize("NFKC", _replace_controls(title)).casefold()
    return " ".join(normalized.split())


def _clean_snippet(text: str) -> str:
    collapsed = " ".join(_replace_controls(text).split())
    if len(collapsed) <= SNIPPET_CHARS:
        return collapsed
    return collapsed[: SNIPPET_CHARS - 3] + "..."


def _stat_notes(root: Path, note_ids: Sequence[str]) -> dict[str, _NoteStat]:
    stats: dict[str, _NoteStat] = {}
    memory_dir = root / "memory"
    for note_id in note_ids:
        try:
            st = (memory_dir / f"{note_id}.md").lstat()
        except FileNotFoundError:
            continue
        stats[note_id] = _NoteStat(id=note_id, size=st.st_size, mtime_ns=st.st_mtime_ns)
    return stats


def _sync_listed(conn: sqlite3.Connection, listed_ids: Sequence[str]) -> None:
    listed_set = set(listed_ids)
    db_listed = {row[0] for row in conn.execute("SELECT id FROM listed")}
    removed = [(nid,) for nid in db_listed - listed_set]
    if removed:
        conn.executemany("DELETE FROM listed WHERE id = ?", removed)
    added = [(nid, nid.replace("-", "")) for nid in listed_set - db_listed]
    if added:
        conn.executemany("INSERT INTO listed (id, compact) VALUES (?, ?)", added)


def _delete_note_rows(conn: sqlite3.Connection, note_id: str, rowid: int) -> None:
    conn.execute("DELETE FROM fts WHERE rowid = ?", (rowid,))
    conn.execute("DELETE FROM note WHERE id = ?", (note_id,))
    conn.execute("DELETE FROM tag WHERE note_id = ?", (note_id,))
    conn.execute("DELETE FROM link WHERE src = ?", (note_id,))
    conn.execute("DELETE FROM relation WHERE src = ?", (note_id,))


def _insert_note_rows(conn: sqlite3.Connection, note: notes.Note, meta: _NoteStat) -> None:
    clean_title = sync.clean_reason(note.title)
    expiry_text = timeutil.format_utc(note.expiry) if note.expiry is not None else None
    cursor = conn.execute(
        "INSERT INTO note "
        "(id, size, mtime_ns, title, title_key, tags, updated, expiry, superseded_by, status) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            note.id,
            meta.size,
            meta.mtime_ns,
            clean_title,
            title_key(note.title),
            ",".join(note.tags),
            timeutil.format_utc(note.updated),
            expiry_text,
            note.superseded_by,
            note.status,
        ),
    )
    rowid = cursor.lastrowid
    conn.execute(
        "INSERT INTO fts (rowid, title, tags, body) VALUES (?, ?, ?, ?)",
        (rowid, clean_title, " ".join(note.tags), note.body),
    )
    if note.tags:
        conn.executemany(
            "INSERT INTO tag (note_id, tag) VALUES (?, ?)",
            [(note.id, tag) for tag in note.tags],
        )
    targets = dict.fromkeys(
        m.group(1).replace("-", "") for m in notes.LINK_PATTERN.finditer(note.body)
    )
    if targets:
        conn.executemany(
            "INSERT INTO link (src, target) VALUES (?, ?)",
            [(note.id, target) for target in targets],
        )
    if note.relations:
        conn.executemany(
            "INSERT INTO relation (src, target, kind, why) VALUES (?, ?, ?, ?)",
            [(note.id, rel.target, rel.kind, rel.why) for rel in note.relations],
        )


def _index_one_note(
    conn: sqlite3.Connection, root: Path, meta: _NoteStat, old_rowid: int | None
) -> str | None:
    try:
        note = repo.load_note(root, meta.id)
    except AoastError as exc:
        if old_rowid is not None:
            _delete_note_rows(conn, meta.id, old_rowid)
        return f"warning: skipped unreadable note {meta.id} ({sync.clean_reason(str(exc))})"
    if old_rowid is not None:
        _delete_note_rows(conn, meta.id, old_rowid)
    _insert_note_rows(conn, note, meta)
    return None


def _delete_stale_rows(
    conn: sqlite3.Connection,
    db_rows: dict[str, tuple[int, int, int]],
    disk_stats: dict[str, _NoteStat],
) -> None:
    for note_id, (rowid, _, _) in db_rows.items():
        if note_id not in disk_stats:
            _delete_note_rows(conn, note_id, rowid)


def _sync_notes(conn: sqlite3.Connection, root: Path) -> list[str]:
    listed_ids = repo.list_note_ids(root, include_archived=True)
    _sync_listed(conn, listed_ids)
    active_ids = repo.list_note_ids(root)
    disk_stats = _stat_notes(root, active_ids)
    db_rows = {
        row[0]: (row[1], row[2], row[3])
        for row in conn.execute("SELECT id, rowid, size, mtime_ns FROM note")
    }
    _delete_stale_rows(conn, db_rows, disk_stats)

    warnings: list[str] = []
    for note_id, meta in disk_stats.items():
        existing = db_rows.get(note_id)
        if existing is not None and (existing[1], existing[2]) == (meta.size, meta.mtime_ns):
            continue
        old_rowid = existing[0] if existing is not None else None
        warning = _index_one_note(conn, root, meta, old_rowid)
        if warning is not None:
            warnings.append(warning)
    return warnings


def _run_refresh(db_path: Path, root: Path) -> list[str]:
    with closing(_open_db(db_path)) as conn, conn:
        return _sync_notes(conn, root)


def _rebuild_once(db_path: Path, root: Path) -> list[str]:
    _remove_index_files(db_path)
    try:
        return _run_refresh(db_path, root)
    except (sqlite3.Error, _VersionMismatchError) as exc:
        raise AoastError(f"search index failed: {exc}") from exc


def rebuild(root: Path) -> list[str]:
    """Remove existing index files and rebuild the index from disk."""
    _remove_index_files(_db_path(root))
    return refresh(root)


def refresh(root: Path) -> list[str]:
    """Synchronize the index cache with `memory/` and return any skipped-note warnings."""
    db_path = _db_path(root)
    _unlink_non_regular_index_files(db_path)
    try:
        return _run_refresh(db_path, root)
    except _VersionMismatchError:
        return _rebuild_once(db_path, root)
    except sqlite3.DatabaseError as exc:
        if getattr(exc, "sqlite_errorcode", None) in _CORRUPT_ERROR_CODES:
            return _rebuild_once(db_path, root)
        raise AoastError(f"search index failed: {exc}") from exc
    except sqlite3.Error as exc:
        raise AoastError(f"search index failed: {exc}") from exc


def _validate_filter(filt: Filter) -> None:
    if not 1 <= filt.limit <= MAX_LIMIT:
        raise AoastError(f"limit must be between 1 and {MAX_LIMIT}")
    if filt.tag is not None and _TAG_RE.fullmatch(filt.tag) is None:
        raise AoastError(
            f"invalid tag {filt.tag!r}: expected 1 to 40 lowercase letters, digits, or hyphens"
        )


def _match_expr(words: Sequence[str], joiner: str) -> str:
    return joiner.join(f'"{word}"*' for word in words)


def _short_from_sorted(note_id: str, sorted_ids: Sequence[str]) -> str:
    idx = bisect_left(sorted_ids, note_id)
    start = max(0, idx - 1)
    end = min(len(sorted_ids), idx + 2)
    return notes.short_id(note_id, sorted_ids[start:end])


def _rows_to_hits(rows: Sequence[_HitRow], sorted_ids: Sequence[str]) -> list[Hit]:
    hits: list[Hit] = []
    for note_id, title, raw_tags, updated, raw_snippet, raw_superseded_by, raw_status in rows:
        tags = tuple(raw_tags.split(",")) if raw_tags else ()
        sup_short = (
            _short_from_sorted(raw_superseded_by, sorted_ids)
            if raw_superseded_by is not None
            else None
        )
        hits.append(
            Hit(
                id=note_id,
                short=_short_from_sorted(note_id, sorted_ids),
                title=title,
                tags=tags,
                updated=updated,
                snippet=_clean_snippet(raw_snippet) if raw_snippet else "",
                superseded_by=sup_short,
                status=raw_status,
            )
        )
    return hits


def _sorted_listed_ids(conn: sqlite3.Connection) -> tuple[str, ...]:
    return tuple(row[0] for row in conn.execute("SELECT id FROM listed ORDER BY id"))


def _query_rows(root: Path, sql: str, params: dict[str, object] | Sequence[object]) -> list[Hit]:
    db_path = _db_path(root)
    try:
        with closing(sqlite3.connect(db_path)) as conn:
            rows = conn.execute(sql, params).fetchall()
            sorted_ids = _sorted_listed_ids(conn)
    except sqlite3.Error as exc:
        raise AoastError(f"search index failed: {exc}") from exc
    return _rows_to_hits(rows, sorted_ids)


def _lookup_successor(conn: sqlite3.Connection, note_id: str) -> str | None:
    row = conn.execute("SELECT superseded_by FROM note WHERE id = ?", (note_id,)).fetchone()
    return row[0] if row is not None else None


@dataclass(frozen=True)
class _ChainQuery:
    conn: sqlite3.Connection
    sql: str
    params: dict[str, object]


def _emit_with_successors(
    query: _ChainQuery,
    row: _HitRow,
    ordered: list[_HitRow],
    emitted: set[str],
) -> None:
    chain = notes.follow_successors(row[0], lambda nid: _lookup_successor(query.conn, nid))
    if chain.ids:
        params = {**query.params, "chain_ids": json.dumps(chain.ids), "limit": len(chain.ids)}
        matched = {r[0]: r for r in query.conn.execute(query.sql, params)}
        for cid in reversed(chain.ids):
            if cid in matched and cid not in emitted:
                ordered.append(matched[cid])
                emitted.add(cid)
    ordered.append(row)
    emitted.add(row[0])


def _order_search_rows(
    query: _ChainQuery,
    rows: list[_HitRow],
    limit: int,
) -> list[_HitRow]:
    if not any(row[5] is not None for row in rows):
        return rows[:limit]
    ordered: list[_HitRow] = []
    emitted: set[str] = set()
    for row in rows:
        if row[0] in emitted:
            continue
        if row[5] is None:
            ordered.append(row)
            emitted.add(row[0])
            continue
        _emit_with_successors(query, row, ordered, emitted)
    return ordered[:limit]


def search(root: Path, text: str, filt: Filter) -> list[Hit]:
    """Search indexed notes using BM25 over title, tags, and body."""
    _validate_filter(filt)
    words = queryterms.content_words(queryterms.parse_query(text))
    cutoff = None if filt.include_expired else timeutil.format_utc(filt.now)
    params: dict[str, object] = {
        "match": _match_expr(words, " "),
        "tag": filt.tag,
        "cutoff": cutoff,
    }
    db_path = _db_path(root)
    try:
        with closing(sqlite3.connect(db_path)) as conn:
            rows = conn.execute(_SEARCH_SQL, {**params, "limit": filt.limit}).fetchall()
            ordered = _order_search_rows(
                _ChainQuery(conn, _SEARCH_CHAIN_SQL, params), rows, filt.limit
            )
            sorted_ids = _sorted_listed_ids(conn)
    except sqlite3.Error as exc:
        raise AoastError(f"search index failed: {exc}") from exc
    return _rows_to_hits(ordered, sorted_ids)


def _partial_words(text: str) -> list[str]:
    parsed = queryterms.parse_query(text)
    if not any(len(w) > 1 and w not in queryterms.STOPWORDS for w in parsed):
        return []
    return queryterms.distinct_stems(queryterms.content_words(parsed))


def _partial_rowids(conn: sqlite3.Connection, words: Sequence[str]) -> list[int]:
    counts: Counter[int] = Counter()
    for word in words:
        rows = conn.execute("SELECT rowid FROM fts WHERE fts MATCH ?", (f'"{word}"*',))
        counts.update(row[0] for row in rows)
    qualified = [(rowid, count) for rowid, count in counts.items() if count >= _MIN_PARTIAL_MATCHES]
    if len(qualified) > _PARTIAL_CANDIDATE_CAP:
        # shortcut: 1,000-candidate cap before tag/expiry filtering; raise it, or join tag/expiry into lookups, if a store passes tens of thousands of notes
        qualified.sort(key=lambda item: (-item[1], item[0]))
        qualified = qualified[:_PARTIAL_CANDIDATE_CAP]
    return [rowid for rowid, _ in qualified]


def search_partial(root: Path, text: str, filt: Filter) -> list[Hit]:
    """Fallback partial-match search requiring at least 2 distinct content-word stems."""
    _validate_filter(filt)
    words = _partial_words(text)
    if len(words) < _MIN_PARTIAL_WORDS:
        return []
    cutoff = None if filt.include_expired else timeutil.format_utc(filt.now)
    db_path = _db_path(root)
    try:
        with closing(sqlite3.connect(db_path)) as conn:
            rowids = _partial_rowids(conn, words)
            if not rowids:
                return []
            params: dict[str, object] = {
                "match": _match_expr(words, " OR "),
                "ids": json.dumps(rowids),
                "tag": filt.tag,
                "cutoff": cutoff,
            }
            rows = conn.execute(_PARTIAL_SEARCH_SQL, {**params, "limit": filt.limit}).fetchall()
            ordered = _order_search_rows(
                _ChainQuery(conn, _PARTIAL_SEARCH_CHAIN_SQL, params), rows, filt.limit
            )
            sorted_ids = _sorted_listed_ids(conn)
    except sqlite3.Error as exc:
        raise AoastError(f"search index failed: {exc}") from exc
    return _rows_to_hits(ordered, sorted_ids)


def recent(root: Path, filt: Filter) -> list[Hit]:
    """Return the most recently updated indexed notes matching `filt`."""
    _validate_filter(filt)
    cutoff = None if filt.include_expired else timeutil.format_utc(filt.now)
    return _query_rows(
        root,
        _RECENT_SQL,
        {"tag": filt.tag, "cutoff": cutoff, "limit": filt.limit},
    )


def backlinks(root: Path, note_id: str) -> list[Hit]:
    """Return indexed notes that unambiguously link to `note_id`, ordered like `recent`."""
    compact = note_id.replace("-", "")
    prefixes = [compact[:length] for length in _BACKLINK_LENGTHS]
    return _query_rows(root, _BACKLINKS_SQL, (*prefixes, note_id, note_id, note_id))


def predecessors(root: Path, note_id: str) -> list[Hit]:
    """Return indexed notes whose `superseded_by` equals `note_id`, ordered like `backlinks`."""
    return _query_rows(root, _PREDECESSORS_SQL, (note_id,))


def relations_in(root: Path, note_id: str) -> list[IncomingRelation]:
    """Return all indexed incoming relations targeting `note_id`, ordered newest first."""
    db_path = _db_path(root)
    try:
        with closing(sqlite3.connect(db_path)) as conn:
            rows = conn.execute(_RELATIONS_IN_SQL, (note_id,)).fetchall()
            sorted_ids = _sorted_listed_ids(conn)
    except sqlite3.Error as exc:
        raise AoastError(f"search index failed: {exc}") from exc
    return [
        IncomingRelation(
            short=_short_from_sorted(src_id, sorted_ids),
            title=title,
            kind=kind,
            why=why,
        )
        for src_id, title, kind, why in rows
    ]


def same_title(root: Path, title: str) -> list[Hit]:
    """Return up to `SAME_TITLE_MAX` indexed notes with the same normalized title."""
    return _query_rows(root, _SAME_TITLE_SQL, (title_key(title), SAME_TITLE_MAX))


_TASKS_SQL = """
SELECT id, title, status, superseded_by
FROM note
WHERE status IN (SELECT value FROM json_each(:statuses))
ORDER BY CASE status WHEN 'in-progress' THEN 0 WHEN 'planned' THEN 1 ELSE 2 END, id ASC
LIMIT :limit
"""

_TASKS_COUNT_SQL = """
SELECT COUNT(*)
FROM note
WHERE status IN (SELECT value FROM json_each(:statuses))
"""


def tasks(root: Path, statuses: Sequence[str], limit: int) -> tuple[list[TaskRow], int]:
    """Return up to `limit` active tasks matching `statuses` and the total matching count."""
    if not 1 <= limit <= MAX_LIMIT:
        raise AoastError(f"limit must be between 1 and {MAX_LIMIT}")
    params = {"statuses": json.dumps(list(statuses)), "limit": limit}
    db_path = _db_path(root)
    try:
        with closing(sqlite3.connect(db_path)) as conn:
            rows = conn.execute(_TASKS_SQL, params).fetchall()
            total = int(conn.execute(_TASKS_COUNT_SQL, params).fetchone()[0])
            sorted_ids = _sorted_listed_ids(conn)
    except sqlite3.Error as exc:
        raise AoastError(f"search index failed: {exc}") from exc
    result = [
        TaskRow(
            id=note_id,
            short=_short_from_sorted(note_id, sorted_ids),
            title=title,
            status=status,
            superseded_by=(_short_from_sorted(sup_by, sorted_ids) if sup_by is not None else None),
        )
        for note_id, title, status, sup_by in rows
    ]
    return result, total


def read_check_snapshot(root: Path) -> CheckSnapshot:
    """Return listed ids, active note metadata, and link pairs from the index."""
    db_path = _db_path(root)
    try:
        with closing(sqlite3.connect(db_path)) as conn:
            listed_ids = _sorted_listed_ids(conn)
            note_rows = tuple(
                CheckNote(id=row[0], title=row[1], expiry=row[2], superseded_by=row[3])
                for row in conn.execute(
                    "SELECT id, title, expiry, superseded_by FROM note ORDER BY id"
                )
            )
            link_rows = tuple(
                (row[0], row[1])
                for row in conn.execute("SELECT src, target FROM link ORDER BY src, target")
            )
            relation_rows = tuple(
                (row[0], row[1], row[2])
                for row in conn.execute(
                    "SELECT src, target, kind FROM relation ORDER BY src, target"
                )
            )
    except sqlite3.Error as exc:
        raise AoastError(f"search index failed: {exc}") from exc
    return CheckSnapshot(
        listed_ids=listed_ids, notes=note_rows, links=link_rows, relations=relation_rows
    )
