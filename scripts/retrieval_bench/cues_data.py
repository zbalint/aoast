"""Input loading and validation for the spec 16 cue and multiquery experiment."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from retrieval_bench import data, queries

from aoast import notes
from aoast.errors import AoastError

EXPERIMENT_CLASSES: tuple[str, ...] = (
    "paraphrase",
    "implicit",
    "multi-note",
    "current",
    "history",
    "cross-project",
    "no-answer",
)
MANIFEST_FILES: tuple[str, ...] = ("notes.json", "questions.json", "cues.json", "rewrites.json")

_CLASS_SET = frozenset(EXPERIMENT_CLASSES)
_MANIFEST_KEYS = frozenset(MANIFEST_FILES)
_QUESTION_KEYS = frozenset({"id", "class", "text", "required", "secondary"})
_CUE_KEYS = frozenset({"note", "cues"})
_REWRITE_KEYS = frozenset({"id", "rewrites", "retry"})
_MAX_QUESTIONS = 2000
_MAX_GOLD_KEYS = 5
_MAX_CUES = 6
_MAX_CUE_WORDS = 8
_MAX_CUE_CHARS = 80


@dataclass(frozen=True)
class Question:
    """Validated experiment question entry."""

    id: str
    query_class: str
    text: str
    required: tuple[str, ...]
    secondary: tuple[str, ...]


@dataclass(frozen=True)
class RewriteEntry:
    """Validated rewrites and retry query for one question."""

    id: str
    rewrites: tuple[str, str]
    retry: str


@dataclass(frozen=True)
class ExperimentData:
    """Validated inputs loaded from an experiment directory."""

    corpus: tuple[data.CorpusNote, ...]
    cues: dict[str, tuple[str, ...]]
    questions: tuple[Question, ...]
    rewrites: dict[str, RewriteEntry]
    sha256: dict[str, str]


def note_with_cues(note: data.CorpusNote, note_cues: Sequence[str]) -> data.CorpusNote:
    """Return a copy of `note` with its cues appended to the body after a blank line."""
    appended = f"{note.body}\n\n" + "\n".join(note_cues)
    return replace(note, body=appended)


def _load_manifest(data_dir: Path) -> dict[str, object]:
    raw = data.load_json_checked(data_dir / "manifest.json")
    return data.require_entry_keys(
        raw, _MANIFEST_KEYS, _MANIFEST_KEYS, data.EntryRef("manifest.json", 0)
    )


def _validate_manifest_hashes(data_dir: Path, expected: dict[str, object]) -> dict[str, str]:
    actual: dict[str, str] = {}
    for name in MANIFEST_FILES:
        digest = data.sha256_file(data_dir / name)
        if digest != expected[name]:
            raise data.DataError("manifest.json", f"sha256 mismatch for {name!r}")
        actual[name] = digest
    return actual


def _check_note(
    note: data.CorpusNote, by_key: dict[str, data.CorpusNote], ref: data.EntryRef
) -> None:
    ref.require(not note.archived, "experiment notes must not be archived")
    ref.require(note.expiry is None, "experiment notes must not have expiry")
    sup = by_key[note.superseded_by] if note.superseded_by is not None else None
    ref.require(
        sup is None or sup.superseded_by is None,
        "superseding note must not itself be superseded",
    )


def _load_notes(notes_path: Path) -> list[data.CorpusNote]:
    corpus = data.load_corpus(notes_path)
    if not corpus:
        raise data.DataError(notes_path.name, "notes file must not be empty")
    by_key = {note.key: note for note in corpus}
    for idx, note in enumerate(corpus):
        _check_note(note, by_key, data.EntryRef(notes_path.name, idx))
    return corpus


def _parse_cue_item(item: object, ref: data.EntryRef) -> str:
    ref.require(isinstance(item, str) and bool(item.strip()), "each cue must be a non-empty string")
    assert isinstance(item, str)
    ref.require(len(item) <= _MAX_CUE_CHARS, f"cue exceeds {_MAX_CUE_CHARS} characters")
    ref.require(len(item.split()) <= _MAX_CUE_WORDS, f"cue exceeds {_MAX_CUE_WORDS} words")
    return item


def _parse_cue_list(raw: object, ref: data.EntryRef) -> tuple[str, ...]:
    ref.require(
        isinstance(raw, list) and 1 <= len(raw) <= _MAX_CUES,
        f"'cues' must be a list of 1 to {_MAX_CUES} strings",
    )
    assert isinstance(raw, list)
    return tuple(_parse_cue_item(item, ref) for item in raw)


def _validate_body_store_note(
    note: data.CorpusNote, note_cues: Sequence[str], ref: data.EntryRef
) -> None:
    merged = note_with_cues(note, note_cues)
    try:
        notes.validate_new(merged.title, merged.tags, merged.body)
    except AoastError as exc:
        raise ref.fail(f"body-store note invalid: {exc}") from exc
    sample_id = notes.new_id(note.updated, rand=b"\x00" * 10)
    superseded = sample_id if note.superseded_by else None
    rendered = data.render_corpus_note(merged, sample_id, superseded)
    ref.require(
        len(rendered.encode("utf-8")) <= data.MAX_NOTE_BYTES,
        f"body-store note exceeds {data.MAX_NOTE_BYTES} bytes",
    )


def _parse_cue_entry(
    entry: object, by_key: dict[str, data.CorpusNote], ref: data.EntryRef
) -> tuple[str, tuple[str, ...]]:
    obj = data.require_entry_keys(entry, _CUE_KEYS, _CUE_KEYS, ref)
    note_key = data.require_str(obj, "note", ref)
    ref.require(note_key in by_key, "unknown note key in cues")
    parsed = _parse_cue_list(obj["cues"], ref)
    _validate_body_store_note(by_key[note_key], parsed, ref)
    return note_key, parsed


def _require_exact_coverage(found: set[str], expected: set[str], filename: str, label: str) -> None:
    if found != expected:
        raise data.DataError(filename, f"{label} must cover every entry exactly once")


def _load_cues(cues_path: Path, corpus: Sequence[data.CorpusNote]) -> dict[str, tuple[str, ...]]:
    raw = data.load_json_list(cues_path, data.MAX_NOTES, "cues", allow_empty=False)
    by_key = {note.key: note for note in corpus}
    cues: dict[str, tuple[str, ...]] = {}
    seen_notes: set[str] = set()
    for idx, entry in enumerate(raw):
        ref = data.EntryRef(cues_path.name, idx)
        note_key, parsed = _parse_cue_entry(entry, by_key, ref)
        data.register_unique(seen_notes, note_key, "note key in cues", ref)
        cues[note_key] = parsed
    _require_exact_coverage(seen_notes, set(by_key), cues_path.name, "cues")
    return cues


def _parse_key_list(
    raw: object, field: str, valid_keys: frozenset[str], ref: data.EntryRef
) -> tuple[str, ...]:
    ref.require(isinstance(raw, list), f"{field!r} must be a list of strings")
    assert isinstance(raw, list)
    seen: set[str] = set()
    for item in raw:
        ref.require(isinstance(item, str), f"{field!r} must be a list of strings")
        assert isinstance(item, str)
        data.register_unique(seen, item, field, ref)
        ref.require(item in valid_keys, f"{field!r} contains unknown note key")
    return tuple(raw)


def _validate_question_gold(question: Question, ref: data.EntryRef) -> None:
    ref.require(
        not (set(question.required) & set(question.secondary)),
        "keys must not repeat across required and secondary",
    )
    ref.require(
        len(question.required) + len(question.secondary) <= _MAX_GOLD_KEYS,
        f"at most {_MAX_GOLD_KEYS} gold keys allowed",
    )
    if question.query_class == "no-answer":
        ref.require(
            not question.required and not question.secondary,
            "no-answer question must have empty required and secondary",
        )
        return
    min_required = 2 if question.query_class == "multi-note" else 1
    ref.require(
        len(question.required) >= min_required,
        "multi-note question must have at least 2 required keys"
        if min_required == 2
        else "answerable question must have non-empty required",
    )


def _parse_question(entry: object, valid_keys: frozenset[str], ref: data.EntryRef) -> Question:
    obj = data.require_entry_keys(entry, _QUESTION_KEYS, _QUESTION_KEYS, ref)
    qid = queries.require_nonempty_str(obj, "id", ref)
    query_class = data.require_str(obj, "class", ref)
    ref.require(query_class in _CLASS_SET, f"unknown query class {query_class!r}")
    text = queries.check_query_text(data.require_str(obj, "text", ref), "text", ref)
    required = _parse_key_list(obj["required"], "required", valid_keys, ref)
    secondary = _parse_key_list(obj["secondary"], "secondary", valid_keys, ref)
    question = Question(qid, query_class, text, required, secondary)
    _validate_question_gold(question, ref)
    return question


def _load_questions(questions_path: Path, valid_keys: frozenset[str]) -> list[Question]:
    raw = data.load_json_list(questions_path, _MAX_QUESTIONS, "question", allow_empty=False)
    questions: list[Question] = []
    seen_ids: set[str] = set()
    seen_required: set[str] = set()
    for idx, entry in enumerate(raw):
        ref = data.EntryRef(questions_path.name, idx)
        question = _parse_question(entry, valid_keys, ref)
        data.register_unique(seen_ids, question.id, "question id", ref)
        for key in question.required:
            data.register_unique(seen_required, key, "required note key", ref)
        questions.append(question)
    return questions


def _require_query_item(raw: object, field: str, ref: data.EntryRef) -> str:
    ref.require(isinstance(raw, str), f"{field!r} entries must be strings")
    assert isinstance(raw, str)
    return queries.check_query_text(raw, field, ref)


def _parse_rewrites_pair(raw: object, question_text: str, ref: data.EntryRef) -> tuple[str, str]:
    ref.require(
        isinstance(raw, list) and len(raw) == 2,
        "'rewrites' must be a list of exactly 2 strings",
    )
    assert isinstance(raw, list)
    first = _require_query_item(raw[0], "rewrite", ref)
    second = _require_query_item(raw[1], "rewrite", ref)
    normed = {
        queries.normalize_query_text(question_text),
        queries.normalize_query_text(first),
        queries.normalize_query_text(second),
    }
    ref.require(len(normed) == 3, "question and both rewrites must differ after normalization")
    return (first, second)


def _parse_rewrite_entry(
    entry: object, by_id: dict[str, Question], ref: data.EntryRef
) -> RewriteEntry:
    obj = data.require_entry_keys(entry, _REWRITE_KEYS, _REWRITE_KEYS, ref)
    qid = data.require_str(obj, "id", ref)
    ref.require(qid in by_id, "unknown question id in rewrites")
    pair = _parse_rewrites_pair(obj["rewrites"], by_id[qid].text, ref)
    retry = queries.check_query_text(data.require_str(obj, "retry", ref), "retry", ref)
    ref.require(len(retry.split()) in (1, 2), "'retry' must have 1 or 2 words")
    return RewriteEntry(qid, pair, retry)


def _load_rewrites(rewrites_path: Path, questions: Sequence[Question]) -> dict[str, RewriteEntry]:
    raw = data.load_json_list(rewrites_path, _MAX_QUESTIONS, "rewrites", allow_empty=False)
    by_id = {q.id: q for q in questions}
    rewrites: dict[str, RewriteEntry] = {}
    seen_ids: set[str] = set()
    for idx, entry in enumerate(raw):
        ref = data.EntryRef(rewrites_path.name, idx)
        item = _parse_rewrite_entry(entry, by_id, ref)
        data.register_unique(seen_ids, item.id, "question id in rewrites", ref)
        rewrites[item.id] = item
    _require_exact_coverage(seen_ids, set(by_id), rewrites_path.name, "rewrites")
    return rewrites


def load_experiment(data_dir: Path) -> ExperimentData:
    """Load and validate all spec 16 input files before building any store."""
    expected_hashes = _load_manifest(data_dir)
    corpus = _load_notes(data_dir / "notes.json")
    valid_keys = frozenset(note.key for note in corpus)
    cues = _load_cues(data_dir / "cues.json", corpus)
    questions = _load_questions(data_dir / "questions.json", valid_keys)
    rewrites = _load_rewrites(data_dir / "rewrites.json", questions)
    sha256 = _validate_manifest_hashes(data_dir, expected_hashes)
    return ExperimentData(
        corpus=tuple(corpus),
        cues=cues,
        questions=tuple(questions),
        rewrites=rewrites,
        sha256=sha256,
    )
