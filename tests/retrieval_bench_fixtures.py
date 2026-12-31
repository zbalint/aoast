"""Shared fixture builders for retrieval benchmark tests."""

from datetime import UTC, datetime
import json
from pathlib import Path

from retrieval_bench import scratch

from aoast import notes, repo

REPO_ROOT = Path(__file__).resolve().parents[1]
BENCH_DIR = REPO_ROOT / "benchmarks" / "retrieval"
EXPECTED_FILES = (
    "corpus.json",
    "tuning.json",
    "holdout.json",
    "diagnostic-notes.json",
    "diagnostic.json",
)


def write_json(path: Path, payload: object) -> Path:
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def sample_corpus() -> list[dict[str, object]]:
    return [
        {
            "key": "alpha-current",
            "title": "Alpha beacon timing active setup",
            "tags": ["alpha", "beacon"],
            "body": "Active timing rotates every twelve seconds with amber flash.",
            "updated": "2026-08-01T10:00:00Z",
        },
        {
            "key": "alpha-old",
            "title": "Alpha beacon timing old draft",
            "tags": ["alpha", "beacon", "history"],
            "body": "Historical draft plan for beacon rotation timing.",
            "updated": "2023-01-01T10:00:00Z",
        },
        {
            "key": "alpha-chain-1",
            "title": "Alpha firmware v1",
            "tags": ["alpha", "firmware"],
            "body": "Legacy serial flash procedure.",
            "updated": "2021-01-01T10:00:00Z",
            "superseded_by": "alpha-chain-2",
        },
        {
            "key": "alpha-chain-2",
            "title": "Alpha firmware v2",
            "tags": ["alpha", "firmware"],
            "body": "Signed card flash procedure.",
            "updated": "2024-01-01T10:00:00Z",
        },
        {
            "key": "alpha-archived",
            "title": "Alpha retired brass vane",
            "tags": ["alpha", "legacy"],
            "body": "Archived mechanical vane notes.",
            "updated": "2020-02-02T10:00:00Z",
            "archived": True,
        },
        {
            "key": "alpha-dash",
            "title": "Alpha dash-prefixed search token",
            "tags": ["alpha", "cli"],
            "body": "Covers quirky calibration tokens for launcher testing.",
            "updated": "2026-05-05T10:00:00Z",
        },
    ]


def sample_queries() -> list[dict[str, object]]:
    return [
        {
            "id": "q-1",
            "class": "direct",
            "family": "fam-1",
            "text": "amber flash timing",
            "gold": {"alpha-current": 2},
        },
        {
            "id": "q-2",
            "class": "no-answer",
            "family": "fam-2",
            "text": "submarine ballast pressure",
            "gold": {},
        },
    ]


def make_fixture(tmp_path: Path) -> Path:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    write_json(data_dir / "corpus.json", sample_corpus())
    write_json(data_dir / "tuning.json", sample_queries())
    return data_dir


def snapshot_tree_bytes(root: Path) -> dict[str, bytes]:
    snapshot: dict[str, bytes] = {}
    for path in sorted(root.rglob("*")):
        rel = str(path.relative_to(root))
        if path.is_symlink():
            snapshot[rel] = f"SYMLINK:{path.readlink()}".encode("utf-8")
        elif path.is_file():
            snapshot[rel] = path.read_bytes()
    return snapshot


def make_private_clone(tmp_path: Path) -> tuple[Path, list[str], dict[str, str]]:
    clone = scratch.init_clone(tmp_path / "private_src")
    markers = {
        "title": "SENTINEL_TITLE_XQ91",
        "body": "SENTINEL_BODY_ZR42",
        "tag": "sentinel-tag-77",
        "query": "SENTINEL_QUERY_LM88",
    }
    ts = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)
    nid = notes.new_id(ts, rand=b"\x11" * 10)
    note = notes.Note(
        id=nid,
        title=f"Private note {markers['title']}",
        tags=(markers["tag"], "alpha"),
        created=ts,
        updated=ts,
        expiry=None,
        body=f"Contains secret phrase {markers['body']} and {markers['query']}.",
    )
    repo.write_note_bytes(clone, nid, notes.render_note(note).encode("utf-8"))
    return clone, [nid], markers


def assert_no_markers(text: str, markers: dict[str, str], ids: list[str]) -> None:
    for val in markers.values():
        assert val not in text
    for nid in ids:
        assert nid not in text
        assert nid[:8] not in text
