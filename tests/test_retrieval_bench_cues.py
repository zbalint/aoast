"""Tests for spec 16 cue and multiquery retrieval experiment harness."""

import json
from pathlib import Path
import shutil

import pytest
from retrieval_bench import cues, cues_data, cues_report, data, scratch
from retrieval_bench_fixtures import write_json

from aoast import commands, index


def _note(key: str, title: str | None = None, **extra: object) -> dict[str, object]:
    base: dict[str, object] = {
        "key": key,
        "title": f"Note title {key}" if title is None else title,
        "tags": ["proj", "ops"],
        "body": f"Body content for {key}.",
        "updated": "2026-08-01T10:00:00Z",
    }
    base.update(extra)
    return base


def _write_manifest(data_dir: Path) -> None:
    manifest = {name: data.sha256_file(data_dir / name) for name in cues_data.MANIFEST_FILES}
    write_json(data_dir / "manifest.json", manifest)


def _make_experiment(tmp_path: Path) -> Path:
    data_dir = tmp_path / "exp"
    data_dir.mkdir(exist_ok=True)
    notes = [
        _note("n-a", title="Turbine gate trim", body="Francis wicket gate holds sixty percent."),
        _note("n-b", title="Pump seal check", body="Check bronze shaft seals every Friday."),
        _note("n-c", title="Boiler flue draft", body="Set flue baffle open during startup."),
    ]
    cues_list = [
        {"note": "n-a", "cues": ["zephyrcue", "cobaltsecond"]},
        {"note": "n-b", "cues": ["quartzseal"]},
        {"note": "n-c", "cues": ["emberdraft"]},
    ]
    questions = [
        {
            "id": "q1",
            "class": "paraphrase",
            "text": "zephyrcue",
            "required": ["n-a"],
            "secondary": ["n-b"],
        },
        {
            "id": "q2",
            "class": "current",
            "text": "bronze shaft seals",
            "required": ["n-b"],
            "secondary": [],
        },
        {
            "id": "q3",
            "class": "no-answer",
            "text": "unmatched submarines",
            "required": [],
            "secondary": [],
        },
    ]
    rewrites = [
        {"id": "q1", "rewrites": ["turbine trim", "wicket setting"], "retry": "turbine"},
        {"id": "q2", "rewrites": ["friday pump check", "pump seal inspection"], "retry": "pump"},
        {"id": "q3", "rewrites": ["deep ocean vessel", "ballast tank depth"], "retry": "ocean"},
    ]
    write_json(data_dir / "notes.json", notes)
    write_json(data_dir / "cues.json", cues_list)
    write_json(data_dir / "questions.json", questions)
    write_json(data_dir / "rewrites.json", rewrites)
    _write_manifest(data_dir)
    return data_dir


def _base_arm(success: int = 8, **overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "answerable": 20,
        "success": success,
        "rank1": 6,
        "seen": 10,
        "graded_p5": 0.5,
        "per_class_recall": {
            "current": {"found": 2, "total": 5},
            "history": {"found": 2, "total": 5},
        },
        "no_answer_any": 2,
        "calls": 20,
        "output_bytes": 100,
    }
    base.update(overrides)
    return base


def _base_verdict_inputs() -> tuple[
    dict[str, dict[str, object]], dict[str, dict[str, int | float]]
]:
    arms = {
        "A1": _base_arm(success=8),
        "B": _base_arm(success=15),
        "C": _base_arm(success=15),
        "D": _base_arm(success=15),
        "Bb": _base_arm(success=15),
    }
    comps = {
        arm: {
            "wins": 7,
            "losses": 0,
            "p": cues_report.sign_test_p(7, 0),
            "newly_false": 0,
            "newly_silent": 0,
        }
        for arm in ("B", "C", "D", "Bb")
    }
    return arms, comps


def test_patch_cues_field_restores_on_exit_and_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    orig_schema = index._SCHEMA_SQL
    orig_insert = index._insert_note_rows
    with cues.patch_cues_field({}):
        assert "cues" in index._SCHEMA_SQL
        assert index._insert_note_rows is not orig_insert
    assert index._SCHEMA_SQL is orig_schema
    assert index._insert_note_rows is orig_insert

    with pytest.raises(RuntimeError, match="boom"):
        with cues.patch_cues_field({}):
            raise RuntimeError("boom")
    assert index._SCHEMA_SQL is orig_schema
    assert index._insert_note_rows is orig_insert

    monkeypatch.setattr(index, "_SCHEMA_SQL", "CREATE TABLE broken (id TEXT);")
    with pytest.raises(ValueError, match="marker"):
        with cues.patch_cues_field({}):
            pass

    monkeypatch.setattr(index, "_SCHEMA_SQL", orig_schema + "\n" + orig_schema)
    with pytest.raises(ValueError, match="marker"):
        with cues.patch_cues_field({}):
            pass


def test_cue_only_word_and_parity_and_a0_matches_direct(tmp_path: Path) -> None:
    data_dir = _make_experiment(tmp_path)
    exp = cues_data.load_experiment(data_dir)
    plain_dir = scratch.create_scratch_dir()
    field_dir = scratch.create_scratch_dir()
    body_dir = scratch.create_scratch_dir()
    try:
        plain_clone, id_to_key = scratch.build_public_store(plain_dir, exp.corpus)
        key_to_id = {k: v for v, k in id_to_key.items()}
        cues_by_id = {key_to_id[k]: v for k, v in exp.cues.items()}

        opts = commands.SearchOptions(limit=5, include_expired=False)
        assert commands.search_notes(plain_clone, "zephyrcue", opts).ids == ()
        direct_seal = commands.search_notes(plain_clone, "bronze shaft seals", opts)

        with cues.patch_cues_field(cues_by_id):
            field_clone, _ = scratch.build_public_store(field_dir, exp.corpus)
            field_cue = commands.search_notes(field_clone, "zephyrcue", opts)
            field_second = commands.search_notes(field_clone, "cobaltsecond", opts)
            field_seal = commands.search_notes(field_clone, "bronze shaft seals", opts)
        assert field_cue.ids == (key_to_id["n-a"],)
        assert field_second.ids == (key_to_id["n-a"],)
        assert "zephyrcue" not in field_cue.text
        assert "cobaltsecond" not in field_second.text
        assert set(field_seal.ids) == set(direct_seal.ids)

        body_clone, _ = scratch.build_public_store(body_dir, cues.build_body_corpus(exp))
        assert commands.search_notes(body_clone, "zephyrcue", opts).ids == (key_to_id["n-a"],)

        a0_spec = cues.ARM_SPECS[0]
        ctx = cues.StoreContext(id_to_key=id_to_key, id_superseded_by={})
        for q in exp.questions:
            direct_ids = commands.search_notes(plain_clone, q.text, opts).ids
            a0_out = cues._run_arm_question(plain_clone, ctx, a0_spec, (q, exp.rewrites[q.id]))
            assert a0_out.calls[0].ids == direct_ids
            assert a0_out.top5_keys == tuple(id_to_key[nid] for nid in direct_ids)
    finally:
        for d in (plain_dir, field_dir, body_dir):
            if d.exists():
                shutil.rmtree(d)


def _call_with_ranks(placements: dict[str, int], prefix: str) -> tuple[list[str], bool]:
    size = max(placements.values())
    ranked = [f"{prefix}{i}" for i in range(1, size + 1)]
    for nid, rank in placements.items():
        ranked[rank - 1] = nid
    return ranked, False


def test_fusion_tiers_ties_supersession_and_limit() -> None:
    # Exact tier beats higher partial RRF score.
    assert cues.fuse_rankings([(["a", "b"], True), (["a"], True), (["c"], False)], {}) == (
        "c",
        "a",
        "b",
    )
    # Equal score tie breaks by note id.
    assert cues.fuse_rankings([(["z", "a"], False), (["a", "z"], False)], {}) == ("a", "z")

    # Equal Fraction score (1/62 + 1/217 == 1/70 + 1/155 == 9/434) breaks by best rank.
    call1 = _call_with_ranks({"z": 2, "a": 10}, "p")
    call2 = _call_with_ranks({"a": 95, "z": 157}, "q")
    assert cues.fuse_rankings([call1, call2], {})[:2] == ("z", "a")

    # Rank starts at 1: (1,3,10,10) loses to (5,6,6,6) from rank 1, wins from rank 0.
    rank_calls = [
        _call_with_ranks({"a": 1, "b": 5}, "r1_"),
        _call_with_ranks({"a": 3, "b": 6}, "r2_"),
        _call_with_ranks({"b": 6, "a": 10}, "r3_"),
        _call_with_ranks({"b": 6, "a": 10}, "r4_"),
    ]
    ranked = cues.fuse_rankings(rank_calls, {}, limit=10)
    assert ranked.index("b") < ranked.index("a")

    # Fraction not float: (1,2,1) vs (1,1,2) must tie and break by id (float flips order).
    frac_calls = [
        (["a"], False),
        (["z"], False),
        (["a"], False),
        (["x", "z"], False),
        (["z"], False),
        (["y", "a"], False),
    ]
    assert cues.fuse_rankings(frac_calls, {})[:2] == ("a", "z")

    # Supersession emits superseding note before superseded note, even beyond cut to 5.
    sup = cues.fuse_rankings(
        [(["n1", "n2", "n3", "n4", "old", "new"], False), (["n1"], False)],
        {"old": "new"},
    )
    assert sup == ("n1", "n2", "n3", "n4", "new")

    # One call is not reordered by supersession.
    assert cues.fuse_rankings([(["old", "new"], False)], {"old": "new"}) == ("old", "new")

    # Cut to 5.
    cut = cues.fuse_rankings([(["n1", "n2", "n3", "n4", "n5", "n6"], False), (["n1"], False)], {})
    assert cut == ("n1", "n2", "n3", "n4", "n5")


def test_sign_test_and_holm_stop_at_first_failure() -> None:
    assert cues_report.sign_test_p(7, 0) == pytest.approx(0.015625)
    assert cues_report.sign_test_p(8, 2) == pytest.approx(0.109375)
    assert cues_report.sign_test_p(0, 0) == 1.0

    # First <= 0.05/3 passes; second > 0.05/2 fails and stops even though third <= 0.05.
    assert cues_report.holm_passes({"B": 0.01, "C": 0.03, "D": 0.04}) == {
        "B": True,
        "C": False,
        "D": False,
    }


def test_verdict_rules_and_inconclusive() -> None:
    # Inconclusive boundary: misses == 11 inconclusive, misses == 12 active.
    arms, comps = _base_verdict_inputs()
    arms["A1"]["success"] = 9
    assert cues_report.evaluate_verdicts(arms, comps)[2] == dict.fromkeys(
        ("B", "C", "D", "Bb"), "inconclusive"
    )

    arms, comps = _base_verdict_inputs()
    misses, threshold, verdicts = cues_report.evaluate_verdicts(arms, comps)
    assert (misses, threshold) == (12, 6)
    assert verdicts == dict.fromkeys(("B", "C", "D", "Bb"), "helps")

    # Threshold formula above 6: misses == 19 -> ceil(19/3) == 7.
    arms, comps = _base_verdict_inputs()
    arms["A1"]["success"] = 1
    assert cues_report.evaluate_verdicts(arms, comps)[:2] == (19, 7)

    # Rule 1 boundary: margin == threshold passes; threshold - 1 fails.
    arms, comps = _base_verdict_inputs()
    comps["B"] = {**comps["B"], "wins": 6, "losses": 0}
    assert cues_report.evaluate_verdicts(arms, comps)[2]["B"] == "helps"
    comps["B"] = {**comps["B"], "wins": 5, "losses": 0}
    assert cues_report.evaluate_verdicts(arms, comps)[2]["B"] == "does-not-help"

    # Rule 2: Holm failure inside evaluate_verdicts and Bb exact p == 0.05 boundary.
    arms, comps = _base_verdict_inputs()
    comps["B"] = {**comps["B"], "p": 0.01}
    comps["C"] = {**comps["C"], "p": 0.03}
    comps["D"] = {**comps["D"], "p": 0.04}
    comps["Bb"] = {**comps["Bb"], "p": 0.05}
    assert cues_report.evaluate_verdicts(arms, comps)[2] == {
        "B": "helps",
        "C": "does-not-help",
        "D": "does-not-help",
        "Bb": "helps",
    }
    comps["Bb"] = {**comps["Bb"], "p": 0.06}
    assert cues_report.evaluate_verdicts(arms, comps)[2]["Bb"] == "does-not-help"

    # Rule 3: no_answer_any higher than A1 fails.
    arms, comps = _base_verdict_inputs()
    arms["B"]["no_answer_any"] = 3
    assert cues_report.evaluate_verdicts(arms, comps)[2]["B"] == "does-not-help"

    # Rule 4: current-only and history-only recall loss each fail.
    arms, comps = _base_verdict_inputs()
    arms["C"]["per_class_recall"] = {
        "current": {"found": 1, "total": 5},
        "history": {"found": 2, "total": 5},
    }
    arms["D"]["per_class_recall"] = {
        "current": {"found": 2, "total": 5},
        "history": {"found": 1, "total": 5},
    }
    res = cues_report.evaluate_verdicts(arms, comps)[2]
    assert res["C"] == "does-not-help"
    assert res["D"] == "does-not-help"

    # Rule 5 boundary: rank1 == A1 - 2 passes, A1 - 3 fails.
    arms, comps = _base_verdict_inputs()
    arms["D"]["rank1"] = 4
    assert cues_report.evaluate_verdicts(arms, comps)[2]["D"] == "helps"
    arms["D"]["rank1"] = 3
    assert cues_report.evaluate_verdicts(arms, comps)[2]["D"] == "does-not-help"

    # Rule 6 boundary: graded_p5 == A1 - 0.03 passes, below fails; null handling.
    arms, comps = _base_verdict_inputs()
    arms["B"]["graded_p5"] = 0.47
    assert cues_report.evaluate_verdicts(arms, comps)[2]["B"] == "helps"
    arms["B"]["graded_p5"] = 0.469
    assert cues_report.evaluate_verdicts(arms, comps)[2]["B"] == "does-not-help"
    arms["B"]["graded_p5"] = None
    assert cues_report.evaluate_verdicts(arms, comps)[2]["B"] == "does-not-help"
    arms["A1"]["graded_p5"] = None
    assert cues_report.evaluate_verdicts(arms, comps)[2]["B"] == "helps"


def test_cli_determinism_and_no_text_leak(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data_dir = _make_experiment(tmp_path)
    assert cues.main(["--data", str(data_dir), "--json"]) == 0
    out1 = capsys.readouterr().out
    assert cues.main(["--data", str(data_dir), "--json"]) == 0
    assert out1 == capsys.readouterr().out

    payload = json.loads(out1)
    assert set(payload) == {
        "notes",
        "sha256",
        "arms",
        "comparisons",
        "misses",
        "threshold",
        "verdicts",
        "triggers",
        "a0_exact_irrelevant",
        "a0_partial_useful",
        "index_bytes",
        "cue_chars_per_note",
        "latency_ms",
    }
    assert payload["latency_ms"] is None
    assert set(payload["verdicts"]) == {"B", "C", "D", "Bb"}

    assert cues.main(["--data", str(data_dir), "--latency"]) == 0
    text_out = capsys.readouterr().out
    for secret in ("zephyrcue", "bronze shaft seals", "turbine trim", "Francis wicket"):
        assert secret not in out1
        assert secret not in text_out

    for name, digest in payload["sha256"].items():
        assert f"{name}={digest}" in text_out
    assert "per_class_recall" in text_out
    assert " ans " in text_out
    for arm_name, arm_metrics in payload["arms"].items():
        assert f"(n={len(payload['arms'][arm_name]['per_class_recall']) + 1})" in text_out
        for cls_name, bucket in arm_metrics["per_class_recall"].items():
            assert cls_name in text_out
            assert f"{bucket['found']}/{bucket['total']}" in text_out
        assert arm_name in text_out


def test_validation_accepts_boundaries(tmp_path: Path) -> None:
    data_dir = _make_experiment(tmp_path)
    max_cues = ["a" * 80, "one two three four five six seven eight", "c3", "c4", "c5", "c6"]
    _patch_json(data_dir, "cues.json", lambda c: _set_item(c, 0, "cues", max_cues))
    _patch_json(data_dir, "rewrites.json", lambda r: _set_item(r, 0, "retry", "one two"))
    exp = cues_data.load_experiment(data_dir)
    assert len(exp.cues["n-a"]) == 6
    assert exp.rewrites["q1"].retry == "one two"


def _patch_json(data_dir: Path, filename: str, transform: object, *, rehash: bool = True) -> None:
    path = data_dir / filename
    obj = json.loads(path.read_text(encoding="utf-8"))
    assert callable(transform)
    write_json(path, transform(obj))
    if rehash:
        _write_manifest(data_dir)


def _too_many_gold(data_dir: Path) -> None:
    ns = [_note(f"n-{i}") for i in range(6)]
    write_json(data_dir / "notes.json", ns)
    write_json(data_dir / "cues.json", [{"note": f"n-{i}", "cues": [f"cue{i}"]} for i in range(6)])
    qs = [
        {
            "id": "q1",
            "class": "multi-note",
            "text": "note content",
            "required": ["n-0", "n-1", "n-2"],
            "secondary": ["n-3", "n-4", "n-5"],
        }
    ]
    write_json(data_dir / "questions.json", qs)
    write_json(
        data_dir / "rewrites.json",
        [{"id": "q1", "rewrites": ["alt one", "alt two"], "retry": "note"}],
    )
    _write_manifest(data_dir)


def _set_item(
    items: list[dict[str, object]], idx: int, key: str, value: object
) -> list[dict[str, object]]:
    items[idx][key] = value
    return items


def _set_chained(notes_list: list[dict[str, object]]) -> list[dict[str, object]]:
    notes_list[0]["superseded_by"] = "n-b"
    notes_list[1]["superseded_by"] = "n-c"
    return notes_list


_VALIDATION_CASES: list[tuple[str, object, str]] = [
    (
        "manifest_extra",
        lambda d: _patch_json(d, "manifest.json", lambda m: {**m, "extra.json": "a"}, rehash=False),
        "manifest.json",
    ),
    (
        "manifest_missing",
        lambda d: _patch_json(
            d,
            "manifest.json",
            lambda m: {k: v for k, v in m.items() if k != "notes.json"},
            rehash=False,
        ),
        "manifest.json",
    ),
    (
        "manifest_non_string",
        lambda d: _patch_json(d, "manifest.json", lambda m: {**m, "notes.json": 123}, rehash=False),
        "sha256 mismatch",
    ),
    (
        "manifest_mismatch",
        lambda d: _patch_json(
            d, "manifest.json", lambda m: {**m, "notes.json": "0" * 64}, rehash=False
        ),
        "sha256 mismatch",
    ),
    (
        "empty_notes",
        lambda d: _patch_json(d, "notes.json", lambda _n: []),
        "notes file must not be empty",
    ),
    (
        "archived_note",
        lambda d: _patch_json(d, "notes.json", lambda n: _set_item(n, 0, "archived", True)),
        "archived",
    ),
    (
        "expiry_note",
        lambda d: _patch_json(
            d, "notes.json", lambda n: _set_item(n, 0, "expiry", "2105-01-01T00:00:00Z")
        ),
        "expiry",
    ),
    (
        "chained_supersession",
        lambda d: _patch_json(d, "notes.json", _set_chained),
        "itself be superseded",
    ),
    ("cue_missing_note", lambda d: _patch_json(d, "cues.json", lambda c: c[:-1]), "every entry"),
    (
        "cue_empty_list",
        lambda d: _patch_json(d, "cues.json", lambda c: _set_item(c, 0, "cues", [])),
        "1 to 6",
    ),
    (
        "cue_empty_string",
        lambda d: _patch_json(d, "cues.json", lambda c: _set_item(c, 0, "cues", ["   "])),
        "non-empty",
    ),
    (
        "cue_too_many_entries",
        lambda d: _patch_json(
            d, "cues.json", lambda c: _set_item(c, 0, "cues", [f"c{i}" for i in range(7)])
        ),
        "1 to 6",
    ),
    (
        "cue_unknown_note",
        lambda d: _patch_json(d, "cues.json", lambda c: _set_item(c, 2, "note", "n-missing")),
        "unknown note key",
    ),
    (
        "cue_duplicate_note",
        lambda d: _patch_json(d, "cues.json", lambda c: _set_item(c, 2, "note", "n-a")),
        "duplicate note key in cues",
    ),
    (
        "cue_body_invalid",
        lambda d: _patch_json(d, "cues.json", lambda c: _set_item(c, 0, "cues", ["bad\x00cue"])),
        "body-store note invalid",
    ),
    (
        "cue_too_many_words",
        lambda d: _patch_json(
            d,
            "cues.json",
            lambda c: _set_item(c, 0, "cues", ["one two three four five six seven eight nine"]),
        ),
        "words",
    ),
    (
        "cue_too_long",
        lambda d: _patch_json(d, "cues.json", lambda c: _set_item(c, 0, "cues", ["a" * 81])),
        "characters",
    ),
    (
        "question_bad_class",
        lambda d: _patch_json(d, "questions.json", lambda q: _set_item(q, 0, "class", "direct")),
        "unknown query class",
    ),
    (
        "question_invalid_text",
        lambda d: _patch_json(
            d, "questions.json", lambda q: _set_item(q, 0, "text", "bad\x00text")
        ),
        "NUL",
    ),
    (
        "question_unknown_gold",
        lambda d: _patch_json(
            d, "questions.json", lambda q: _set_item(q, 0, "required", ["n-missing"])
        ),
        "unknown note key",
    ),
    (
        "question_empty_required",
        lambda d: _patch_json(d, "questions.json", lambda q: _set_item(q, 0, "required", [])),
        "non-empty required",
    ),
    (
        "question_gold_overlap",
        lambda d: _patch_json(d, "questions.json", lambda q: _set_item(q, 0, "secondary", ["n-a"])),
        "must not repeat across",
    ),
    (
        "question_no_answer_gold",
        lambda d: _patch_json(d, "questions.json", lambda q: _set_item(q, 2, "secondary", ["n-c"])),
        "no-answer",
    ),
    (
        "question_no_answer_required",
        lambda d: _patch_json(d, "questions.json", lambda q: _set_item(q, 2, "required", ["n-c"])),
        "no-answer",
    ),
    (
        "question_multi_one_req",
        lambda d: _patch_json(
            d, "questions.json", lambda q: _set_item(q, 0, "class", "multi-note")
        ),
        "multi-note",
    ),
    (
        "question_dup_id",
        lambda d: _patch_json(d, "questions.json", lambda q: _set_item(q, 1, "id", "q1")),
        "duplicate question id",
    ),
    (
        "question_dup_required",
        lambda d: _patch_json(d, "questions.json", lambda q: _set_item(q, 1, "required", ["n-a"])),
        "duplicate required note key",
    ),
    ("question_too_many_gold", _too_many_gold, "at most 5"),
    (
        "rewrite_len_1",
        lambda d: _patch_json(d, "rewrites.json", lambda r: _set_item(r, 0, "rewrites", ["only"])),
        "exactly 2",
    ),
    (
        "rewrite_dup_text",
        lambda d: _patch_json(
            d, "rewrites.json", lambda r: _set_item(r, 0, "rewrites", ["  ZEPHYRCUE  ", "wicket"])
        ),
        "differ",
    ),
    (
        "rewrite_dup_pair",
        lambda d: _patch_json(
            d,
            "rewrites.json",
            lambda r: _set_item(r, 0, "rewrites", ["turbine trim", "TURBINE   trim"]),
        ),
        "differ",
    ),
    (
        "rewrite_unknown_qid",
        lambda d: _patch_json(d, "rewrites.json", lambda r: _set_item(r, 0, "id", "q-missing")),
        "unknown question id",
    ),
    (
        "rewrite_missing_qid",
        lambda d: _patch_json(d, "rewrites.json", lambda r: r[:-1]),
        "every entry",
    ),
    (
        "rewrite_dup_qid",
        lambda d: _patch_json(d, "rewrites.json", lambda r: _set_item(r, 1, "id", "q1")),
        "duplicate question id in rewrites",
    ),
    (
        "rewrite_invalid_retry",
        lambda d: _patch_json(d, "rewrites.json", lambda r: _set_item(r, 0, "retry", "bad\x00x")),
        "NUL",
    ),
    (
        "rewrite_retry_3words",
        lambda d: _patch_json(
            d, "rewrites.json", lambda r: _set_item(r, 0, "retry", "one two three")
        ),
        "1 or 2 words",
    ),
]


@pytest.mark.parametrize(("name", "mutator", "match"), _VALIDATION_CASES)
def test_validation_rules_reject(tmp_path: Path, name: str, mutator: object, match: str) -> None:
    del name
    data_dir = _make_experiment(tmp_path)
    assert callable(mutator)
    mutator(data_dir)
    with pytest.raises(data.DataError, match=match):
        cues_data.load_experiment(data_dir)


def test_cli_manifest_mismatch_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data_dir = _make_experiment(tmp_path)
    m = json.loads((data_dir / "manifest.json").read_text())
    m["notes.json"] = "0" * 64
    write_json(data_dir / "manifest.json", m)
    assert cues.main(["--data", str(data_dir), "--json"]) == 2
    assert capsys.readouterr().err.startswith("error:")


def _make_arm_wiring_experiment(tmp_path: Path) -> Path:
    data_dir = tmp_path / "wiring"
    data_dir.mkdir(exist_ok=True)
    notes = [
        _note("n-a", title="alpha commonword", body="commonword commonword commonword alpha."),
        _note("n-b", title="bravo commonword", body="commonword commonword bravo."),
        _note("n-c", title="charlie commonword", body="commonword commonword charlie."),
        _note("n-d", title="delta commonword", body="commonword commonword delta."),
        _note("n-e", title="echo commonword", body="commonword commonword echo."),
        _note("n-f", title="foxtrot", body="commonword foxtrot."),
        _note("n-cue", title="granite", body="basalt ledger."),
        _note("n-rew2", title="harbor", body="quay mooring."),
    ]
    cues_list = [
        {"note": "n-a", "cues": ["zalpha"]},
        {"note": "n-b", "cues": ["zbravo"]},
        {"note": "n-c", "cues": ["zcharlie"]},
        {"note": "n-d", "cues": ["zdelta"]},
        {"note": "n-e", "cues": ["zecho"]},
        {"note": "n-f", "cues": ["zfoxtrot"]},
        {"note": "n-cue", "cues": ["xcueonly"]},
        {"note": "n-rew2", "cues": ["xharbor"]},
    ]
    questions = [
        {
            "id": "q1",
            "class": "paraphrase",
            "text": "commonword",
            "required": ["n-f"],
            "secondary": [],
        },
        {
            "id": "q2",
            "class": "paraphrase",
            "text": "xcueonly",
            "required": ["n-cue"],
            "secondary": [],
        },
        {
            "id": "q3",
            "class": "current",
            "text": "alpha commonword unmatchedzzz",
            "required": ["n-rew2"],
            "secondary": [],
        },
        {
            "id": "q4",
            "class": "no-answer",
            "text": "nowheretoken",
            "required": [],
            "secondary": [],
        },
    ]
    rewrites = [
        {"id": "q1", "rewrites": ["unmatchedone", "unmatchedtwo"], "retry": "unmatchedr"},
        {"id": "q2", "rewrites": ["granite", "unmatchedc"], "retry": "unmatchedr"},
        {"id": "q3", "rewrites": ["unmatchedp", "quay"], "retry": "unmatchedr"},
        {"id": "q4", "rewrites": ["nowherealt1", "nowherealt2"], "retry": "nowherer"},
    ]
    write_json(data_dir / "notes.json", notes)
    write_json(data_dir / "cues.json", cues_list)
    write_json(data_dir / "questions.json", questions)
    write_json(data_dir / "rewrites.json", rewrites)
    _write_manifest(data_dir)
    return data_dir


def test_run_experiment_arm_wiring_and_counts(tmp_path: Path) -> None:
    exp = cues_data.load_experiment(_make_arm_wiring_experiment(tmp_path))
    report = cues.run_experiment(exp)
    arms = report["arms"]
    assert isinstance(arms, dict)

    # Hand-derived per-arm (success, seen, calls, no_answer_any) across q1..q4:
    # q1: commonword returns n-f at rank 6 (outside first 5) -> all miss, seen=0.
    # q2: xcueonly hits n-cue in field/body (no retry); plain retries empty; C/C2/D hit via granite.
    # q3: alpha commonword unmatchedzzz is partial non-empty [n-a..n-e] (no n-rew2); C/D hit quay.
    # q4: nowheretoken matches nothing in every arm.
    expected = {
        "A0": (0, 0, 4, 0),
        "A1": (0, 0, 7, 0),
        "B": (1, 1, 6, 0),
        "C": (2, 2, 12, 0),
        "D": (2, 2, 12, 0),
        "Bb": (1, 1, 6, 0),
        "C2": (1, 1, 8, 0),
    }
    for arm, (ok, seen, calls, na) in expected.items():
        m = arms[arm]
        assert (m["success"], m["seen"], m["calls"], m["no_answer_any"]) == (ok, seen, calls, na)

    assert report["triggers"] == {"A1": 3, "B": 2}
    assert report["a0_exact_irrelevant"] == 1
    assert report["a0_partial_useful"] == 0
    assert report["cue_chars_per_note"] == pytest.approx(54 / 8)

    comps = report["comparisons"]
    assert isinstance(comps, dict)
    assert comps["D_vs_C"] == {"wins": 0, "losses": 0}
    assert comps["D_vs_B"] == {"wins": 1, "losses": 0}
    assert comps["B"]["newly_silent"] == 0
    assert comps["C"]["newly_silent"] == 0
    assert comps["C2"]["wins"] == 1
    assert comps["C2"]["losses"] == 0
