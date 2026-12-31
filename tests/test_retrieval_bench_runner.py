"""Runner, latency, git-isolation, cleanup, and private-mode tests for retrieval_bench."""

from datetime import UTC, datetime
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest
from retrieval_bench import __main__ as bench_main
from retrieval_bench import data, scratch
from retrieval_bench_fixtures import (
    assert_no_markers,
    make_fixture,
    make_private_clone,
    sample_queries,
    snapshot_tree_bytes,
    write_json,
)

from aoast import notes


def test_abbreviated_flag_rejected_without_echo(capsys: pytest.CaptureFixture[str]) -> None:
    rc = bench_main.main(["--spli", "SENTINEL_FLAG_VALUE"])
    captured = capsys.readouterr()
    assert rc == 2
    assert captured.out == ""
    assert "SENTINEL_FLAG_VALUE" not in captured.err
    assert captured.err == bench_main._USAGE_LINE + "\n"


def test_public_fixture_run_and_determinism(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data_dir = make_fixture(tmp_path)
    assert bench_main.main(["--data", str(data_dir), "--json"]) == 0
    out1 = capsys.readouterr().out
    assert bench_main.main(["--data", str(data_dir), "--json"]) == 0
    out2 = capsys.readouterr().out
    assert out1 == out2
    payload = json.loads(out1)
    assert payload["split"] == "tuning"
    assert payload["notes"] == 6
    assert payload["overall"]["top1"] == 1.0
    assert payload["overall"]["false_match"] == 0.0
    assert payload["latency_ms"] is None


def test_latency_and_dash_prefixed_query(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data_dir = make_fixture(tmp_path)
    qlist = sample_queries()
    qlist.append(
        {
            "id": "q-dash",
            "class": "direct",
            "family": "fam-dash",
            "text": "-dash-prefixed calibration",
            "gold": {"alpha-dash": 2},
        }
    )
    write_json(data_dir / "tuning.json", qlist)
    assert bench_main.main(["--data", str(data_dir), "--latency", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["latency_ms"]["n"] == 3


def test_superseded_and_archived_load_without_warning(tmp_path: Path) -> None:
    data_dir = make_fixture(tmp_path)
    corpus = data.load_corpus(data_dir / "corpus.json")
    sdir = scratch.create_scratch_dir()
    try:
        with scratch.isolated_git_env():
            clone, id_to_key = scratch.build_public_store(sdir, corpus)
        assert len(id_to_key) == 6
        assert (clone / "memory" / "archive").is_dir()
    finally:
        shutil.rmtree(sdir)


def test_inherited_git_env_leaves_other_repo_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    other = scratch.make_repo(tmp_path / "other", origin=None)
    marker = other / "tracked.txt"
    marker.write_text("unchanged\n", encoding="utf-8")
    subprocess.run(["git", "add", "tracked.txt"], cwd=other, check=True)
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "init"],
        cwd=other,
        check=True,
    )
    before = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=other, capture_output=True, text=True, check=True
    ).stdout.strip()

    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(other))
    data_dir = make_fixture(tmp_path)
    assert bench_main.main(["--data", str(data_dir), "--json"]) == 0
    capsys.readouterr()

    after = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=other, capture_output=True, text=True, check=True
    ).stdout.strip()
    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=other, capture_output=True, text=True, check=True
    ).stdout
    assert after == before
    assert status == ""


def test_private_mode_success_no_leaks_and_source_unchanged(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clone, ids, markers = make_private_clone(tmp_path)
    before = snapshot_tree_bytes(clone)
    qpath = write_json(
        tmp_path / "private_queries.json",
        [
            {
                "id": f"pq-{markers['query']}",
                "class": "direct",
                "family": "pf1",
                "text": markers["query"],
                "gold": {ids[0][:13]: 2},
            }
        ],
    )
    rc = bench_main.main(["--snapshot", str(clone), "--queries", str(qpath), "--json"])
    captured = capsys.readouterr()
    assert rc == 0
    assert_no_markers(captured.out + captured.err, markers, ids)
    payload = json.loads(captured.out)
    assert payload["split"] == "private"
    assert payload["sha256"] == {}
    assert payload["notes"] == 1
    assert payload["skipped_notes"] == 0
    assert snapshot_tree_bytes(clone) == before


def test_private_mode_invalid_queries_and_bad_flag_no_leaks(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clone, ids, markers = make_private_clone(tmp_path)
    qpath = write_json(
        tmp_path / "private_queries.json",
        [
            {
                "id": markers["query"],
                "class": "bad-class",
                "family": "pf1",
                "text": markers["query"],
                "gold": {ids[0]: 2},
            }
        ],
    )
    rc = bench_main.main(["--snapshot", str(clone), "--queries", str(qpath)])
    captured = capsys.readouterr()
    assert rc == 2
    assert "index 0" in captured.err
    assert_no_markers(captured.out + captured.err, markers, ids)

    rc_flag = bench_main.main(["--bogus", markers["query"]])
    cap_flag = capsys.readouterr()
    assert rc_flag == 2
    assert_no_markers(cap_flag.out + cap_flag.err, markers, ids)

    rc_lat = bench_main.main(["--snapshot", str(clone), "--queries", str(qpath), "--latency"])
    assert rc_lat == 2


def test_private_mode_valid_queries_rejects_latency_and_split(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clone, ids, markers = make_private_clone(tmp_path)
    qpath = write_json(
        tmp_path / "valid_private_queries.json",
        [
            {
                "id": "pq-valid",
                "class": "direct",
                "family": "pf-valid",
                "text": markers["query"],
                "gold": {ids[0]: 2},
            }
        ],
    )
    for extra in (["--latency"], ["--split", "tuning"]):
        rc = bench_main.main(["--snapshot", str(clone), "--queries", str(qpath), *extra])
        captured = capsys.readouterr()
        assert rc == 2
        assert captured.out == ""
        assert captured.err == bench_main._USAGE_LINE + "\n"
        assert_no_markers(captured.out + captured.err, markers, ids)


def test_private_mode_corrupt_note_and_symlink_skipped(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clone, ids, markers = make_private_clone(tmp_path)
    corrupt_id = notes.new_id(datetime(2026, 6, 1, tzinfo=UTC), rand=b"\x22" * 10)
    (clone / "memory" / f"{corrupt_id}.md").write_text("not front matter\n", encoding="utf-8")

    sym_target = tmp_path / "outside.md"
    sym_target.write_text("outside secret\n", encoding="utf-8")
    sym_id = notes.new_id(datetime(2026, 6, 2, tzinfo=UTC), rand=b"\x33" * 10)
    (clone / "memory" / f"{sym_id}.md").symlink_to(sym_target)

    qpath = write_json(
        tmp_path / "private_queries.json",
        [
            {
                "id": "pq-1",
                "class": "direct",
                "family": "pf1",
                "text": markers["query"],
                "gold": {ids[0]: 2},
            }
        ],
    )
    before = snapshot_tree_bytes(clone)
    rc = bench_main.main(["--snapshot", str(clone), "--queries", str(qpath), "--json"])
    captured = capsys.readouterr()
    assert rc == 0
    assert_no_markers(captured.out + captured.err, markers, [*ids, corrupt_id, sym_id])
    payload = json.loads(captured.out)
    assert payload["notes"] == 1
    assert payload["skipped_notes"] == 1
    assert snapshot_tree_bytes(clone) == before


def test_private_mode_missing_source_and_symlink_scratch_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    qpath = write_json(tmp_path / "q.json", sample_queries())
    missing = tmp_path / "does-not-exist"
    assert bench_main.main(["--snapshot", str(missing), "--queries", str(qpath)]) == 2
    assert "snapshot" in capsys.readouterr().err

    fake_root = tmp_path / "fake_repo"
    (fake_root / ".tmp").mkdir(parents=True)
    target = tmp_path / "real_scratch"
    target.mkdir()
    parent = fake_root / ".tmp" / "retrieval-bench"
    parent.symlink_to(target)
    monkeypatch.setattr(scratch, "REPO_ROOT", fake_root)
    monkeypatch.setattr(scratch, "SCRATCH_PARENT", parent)

    clone, _, _ = make_private_clone(tmp_path)
    assert bench_main.main(["--snapshot", str(clone), "--queries", str(qpath)]) == 2
    assert "scratch" in capsys.readouterr().err


def test_private_mode_source_overlaps_scratch_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_root = tmp_path / "repo"
    parent = fake_root / ".tmp" / "retrieval-bench"
    inside = parent / "snap"
    (inside / "memory").mkdir(parents=True)
    (fake_root / "memory").mkdir(parents=True)
    monkeypatch.setattr(scratch, "REPO_ROOT", fake_root)
    monkeypatch.setattr(scratch, "SCRATCH_PARENT", parent)

    qpath = write_json(tmp_path / "q.json", sample_queries())
    for source in (inside, fake_root):
        rc = bench_main.main(["--snapshot", str(source), "--queries", str(qpath)])
        captured = capsys.readouterr()
        assert rc == 2
        assert "scratch" in captured.err


def test_private_mode_failing_cleanup_no_leak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    clone, ids, markers = make_private_clone(tmp_path)
    qpath = write_json(
        tmp_path / "q.json",
        [
            {
                "id": "pq-1",
                "class": "direct",
                "family": "pf1",
                "text": markers["query"],
                "gold": {ids[0]: 2},
            }
        ],
    )

    def _boom(_path: Path) -> None:
        raise OSError(f"boom {markers['body']}")

    monkeypatch.setattr(bench_main.shutil, "rmtree", _boom)
    # The failing removal leaves the scratch directory behind, so keep it inside tmp_path.
    monkeypatch.setattr(scratch, "SCRATCH_PARENT", tmp_path / "bench-scratch")
    rc = bench_main.main(["--snapshot", str(clone), "--queries", str(qpath), "--json"])
    captured = capsys.readouterr()
    assert rc == 2
    assert "scratch" in captured.err
    assert_no_markers(captured.out + captured.err, markers, ids)


def test_scratch_removed_on_success_and_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = make_fixture(tmp_path)
    created: list[Path] = []
    real_create = scratch.create_scratch_dir

    def _tracking_create(source: Path | None = None) -> Path:
        path = real_create(source)
        created.append(path)
        return path

    monkeypatch.setattr(scratch, "create_scratch_dir", _tracking_create)
    assert bench_main.main(["--data", str(data_dir), "--json"]) == 0
    assert created
    assert not created[-1].exists()

    def _fail_build(*_args: object, **_kwargs: object) -> tuple[Path, dict[str, str]]:
        raise RuntimeError("boom")

    monkeypatch.setattr(scratch, "build_public_store", _fail_build)
    assert bench_main.main(["--data", str(data_dir), "--json"]) == 2
    assert len(created) == 2
    assert not created[-1].exists()


def _assert_corrupt_query_rejected(
    tmp_path: Path,
    corrupt_id: str,
    gold_key: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    clone, ids, markers = make_private_clone(tmp_path)
    (clone / "memory" / f"{corrupt_id}.md").write_text("not front matter\n", encoding="utf-8")
    qpath = write_json(
        tmp_path / "q.json",
        [
            {
                "id": "pq-bad",
                "class": "direct",
                "family": "pf-bad",
                "text": markers["query"],
                "gold": {gold_key: 2},
            }
        ],
    )
    rc = bench_main.main(["--snapshot", str(clone), "--queries", str(qpath)])
    captured = capsys.readouterr()
    assert rc == 2
    assert captured.err == "error: invalid queries entry at index 0\n"
    assert_no_markers(captured.out + captured.err, markers, [*ids, corrupt_id])


def test_private_mode_gold_pointing_to_corrupt_note_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    corrupt_id = notes.new_id(datetime(2026, 6, 1, tzinfo=UTC), rand=b"\x22" * 10)
    _assert_corrupt_query_rejected(tmp_path, corrupt_id, corrupt_id, capsys)


def test_private_mode_ambiguous_prefix_with_corrupt_note_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ts = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)
    good_id = notes.new_id(ts, rand=b"\x11" * 10)
    corrupt_id = notes.new_id(ts, rand=b"\x11" * 9 + b"\x99")
    shared_prefix = good_id[:13]
    assert corrupt_id.startswith(shared_prefix)
    _assert_corrupt_query_rejected(tmp_path, corrupt_id, shared_prefix, capsys)


def test_isolated_git_env_sets_and_restores_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_DIR", "/some/dir")
    monkeypatch.setenv("GIT_WORK_TREE", "/some/tree")
    for var in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM", "GIT_ALLOW_PROTOCOL"):
        monkeypatch.delenv(var, raising=False)

    with scratch.isolated_git_env():
        assert "GIT_DIR" not in os.environ
        assert "GIT_WORK_TREE" not in os.environ
        assert os.environ["GIT_CONFIG_GLOBAL"] == "/dev/null"
        assert os.environ["GIT_CONFIG_NOSYSTEM"] == "1"
        assert os.environ["GIT_ALLOW_PROTOCOL"] == "file"

    assert os.environ["GIT_DIR"] == "/some/dir"
    assert os.environ["GIT_WORK_TREE"] == "/some/tree"
    for var in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM", "GIT_ALLOW_PROTOCOL"):
        assert var not in os.environ
