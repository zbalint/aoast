# Spec 4b: Notes, `store`, `get` and `config`

## 0. Status

LOCKED (amendment 3: ASCII `\d` grammar, Sonar follow-ups; amendment 2: complexity limit 8; amendment 1: tag order, link-warning multiplicity, one shared atomic-write function with reported cleanup failures). Context id: `aoast-notes-2026-12-03`. Location: main checkout `/home/zbalint/workspace/aoast`,
branch `develop`. Assignee tier: senior developer (new product code, a hand-written file format, time
handling, file safety). Public test seams: `aoast.cli.main(argv: Sequence[str] | None = None, *, root: Path | None = None) -> int`
(the launcher calls `main()` with no arguments), `aoast.timeutil.utcnow()` and `aoast.repo.PACKAGE_DIR`; tests
monkeypatch them as module attributes. Precondition: this spec is committed and the tree is clean before
assignment.

**Scope.** May create: `src/aoast/notes.py`, `src/aoast/repo.py`, `src/aoast/config.py`,
`src/aoast/timeutil.py`, `src/aoast/commands.py`, `tests/test_notes.py`, `tests/test_repo.py`,
`tests/test_config.py`, `tests/test_commands.py`. May edit: `src/aoast/cli.py`, `src/aoast/guide.py`,
`src/aoast/scaffold.py` (to import `PACKAGE_DIR` from `aoast.repo` instead of defining it, section 2.1, and, as a Sonar S1192 follow-up, one named constant for the repeated `"README.md"` literal),
`tests/helpers.py` (one added helper, section 4), `README.md`, `docs/architecture.md`, `docs/getting-started.md`,
`docs/bootstrap.md`, `docs/how-this-is-built.md`. Does not touch: `src/aoast/gitsync.py`, `src/aoast/errors.py`,
`src/aoast/template/`, `pyproject.toml`, `uv.lock`, `AGENTS.md`, `docs/assumptions.md`, `docs/specs/`, `scripts/`,
`.github/`, `.semgrep/`, `sonar-project.properties`, `verify`, `tests/conftest.py`, `tests/test_cli.py`,
`tests/test_scaffold.py`, and every command not named here (`search`, `recent`, `edit`, `archive`, `check`,
`upgrade`).

## 1. Why

Spec 4a installs the tool into the private repository but the tool has no memory commands. The design
(architecture page, owner decisions of 2026-12-03) splits the memory commands into four steps so each spec stays
reviewable and each step ships something that works: this spec is the note format, the id, the configuration,
`store` and `get`, on local files only. Git pull, commit and push and the lock are spec 4c; the search index,
`search` and `recent` are spec 4d; `edit`, `archive` and `check` are spec 4e. Until 4c lands, a note written by
`store` is a file in `memory/` that the user commits by hand.

Alternatives rejected: one big spec for all commands (too many decisions to review and verify together); YAML
front matter through a library (no dependency allowed; the format is small and fixed); a short id of the first 8
characters (UUIDv7 puts the millisecond timestamp first, so 8 characters repeat for every note written within
about a minute); a whole-second clock for ids (a short id of 13 characters is the whole millisecond timestamp,
and a clock rounded to seconds would give every note of one second the same short id); reading stdin whenever
`--body` is absent (a harness that leaves stdin as an open pipe would hang `store`; stdin is read only for
`--body -`).

## 2. Design facts for this spec

### 2.1 The repository root and the one constant

`aoast.repo.PACKAGE_DIR` is `Path(__file__).resolve().parent` and is the single definition; `scaffold.py` imports
it (`from aoast.repo import PACKAGE_DIR`) and drops its own definition; `scaffold.PACKAGE_DIR` keeps working
as a name in the `scaffold` namespace, so the existing scaffold tests that patch it stay valid.
`repo.find_root() -> Path` returns `PACKAGE_DIR.parents[2]` when `<that>/.aoast/manifest.json` is a regular
file (in a private repository `PACKAGE_DIR` is `<root>/.aoast/tool/aoast`). Otherwise it raises
`AoastError("not inside an aoast repository: run ./aoast from the private repository")`. `cli.main` calls it once
per memory command unless `root` is passed. Every module except `scaffold.py` reads the clock and `PACKAGE_DIR`
through the module attribute (`timeutil.utcnow()`, `repo.PACKAGE_DIR`), never through `from ... import name`, so a test patch
works; `scaffold.py` uses the from-import on purpose, so the existing tests keep patching `scaffold.PACKAGE_DIR`.
File names under `memory/` come from `new_id()` or from a directory listing, never from a command-line string.

### 2.2 Ids

- `notes.new_id(now: datetime) -> str` returns a UUIDv7 as the canonical lowercase 36-character string, built
  from the standard library only (Python 3.12 has no `uuid.uuid7`): 48-bit Unix time in milliseconds taken from
  `now`, version nibble 7, variant bits `10`, the remaining bits from `os.urandom`.
- `now` has millisecond precision: `timeutil.utcnow() -> datetime` is `datetime.now(UTC)` with the microseconds
  truncated to whole milliseconds, and it is the only clock read in the package. `store_note` reads it once and
  uses that value for the id, for `created` and `updated` (truncated to whole seconds by `timeutil.truncate_seconds`),
  and for the expiry check.
- Short id: `notes.short_id(note_id, all_ids)` is the shortest prefix of `note_id` that no other id in `all_ids` shares,
  chosen from the lengths 13 (`xxxxxxxx-xxxx`, the whole millisecond timestamp), 16, 17, ... 36 (lengths 14 and 15 are
  the hyphen and the version nibble `7`, the same in every id, so they never disambiguate). Commands print the short
  form. Two processes in one millisecond can still collide in the first 13 characters; the longer prefix then
  disambiguates.
- Prefix normalization (one function, `notes.normalize_prefix(text: str) -> str`): remove all `-`, then
  `re.fullmatch(r"[0-9a-f]{8,32}", ...)` must match, else `AoastError` ("an id prefix is 8 to 32 hex digits, with
  or without hyphens"). Matching compares the normalized prefix with the id stem with hyphens removed
  (`startswith`). `fullmatch` is required everywhere (a trailing newline or a `/` never passes).
  `repo.resolve_id(ids: Sequence[str], prefix: str) -> str` returns the one matching full id, or raises
  `AoastError` (`no note starts with <prefix>`, or `<prefix> matches several notes: <full ids>`).
  A prefix is never joined into a path.
- `repo.list_note_ids(root) -> list[str]`: the stems of the regular files `memory/*.md` whose stem is a canonical id
  (`re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", stem)`), sorted; a missing
  `memory/` is an empty list; other names, directories, temporary files and symbolic links are ignored. `memory`
  itself being a symbolic link is an `AoastError`.

### 2.3 The note file

`memory/<full-id>.md`, UTF-8, `\n` line ends, exactly:

```
---
id: <full id>
title: <title>
tags: [<tag>, <tag>]
created: <UTC timestamp>
updated: <UTC timestamp>
expiry: <UTC timestamp>
---
<body>
```

- `expiry` is present only when set. `tags: []` when there are none. `render_note` writes this key order.
- A UTC timestamp is `YYYY-MM-DDTHH:MM:SSZ` (seconds, no fraction).
- The stored body has trailing whitespace removed and one final `\n`. `Note.body` is the body without that final `\n`;
  `render_note` adds it and `parse_note` removes exactly one trailing `\n` when there is one (a hand-edited file without it
  parses too); `get` prints the body followed by `\n`.
- `notes.render_note(note) -> str` and `notes.parse_note(text: str, source: str) -> Note` are inverse for every
  valid note. `parse_note` splits on `\n` only (never `str.splitlines`). It accepts: a first line `---`; the front
  matter ends at the first following line that is exactly `---`; each front-matter line is `key: value` split at the
  first `: ` (a key with an empty value is `key:`); the value is taken as written (no stripping); keys in any order.
  It raises `AoastError` naming `source` for: no leading or no closing `---`, an unknown key, a repeated key, a
  missing `id`, `title`, `tags`, `created` or `updated`, a bad timestamp, an `id` that is not a canonical id
  (section 2.2), or a malformed tag list. The caller (`repo.load_note`) also requires `id` to equal the file stem.
- The tag list is `[]` or `[` tags joined by `, ` `]`; parsing splits the inside on `,`, strips spaces, and every
  item must be a valid tag (section 2.4): `[a,,b]` and an empty item are errors.
- `Note` is a frozen dataclass: `id: str`, `title: str`, `tags: tuple[str, ...]`, `created: datetime`,
  `updated: datetime`, `expiry: datetime | None`, `body: str`; datetimes are timezone-aware UTC.
- Reading a note file (`repo.load_note(root, note_id) -> Note`) opens it with `os.open(..., O_RDONLY | O_NOFOLLOW)` (the
  one check that also covers a link swapped in after the listing), requires `os.fstat` to say regular file, reads at most 65,537
  bytes and refuses a longer file (`AoastError`), requires the front-matter `id` to equal the file stem, and maps `OSError` and
  `UnicodeDecodeError` to `AoastError` naming the file. `parse_note` does not apply the write-time rules of 2.4 (a hand-edited or
  pulled note with control characters prints as it is; spec 4e's `check` reports them).

### 2.4 Write-time rules (`notes.validate_new(title, tags, body)`)

`store` strips the title and the body's trailing whitespace first, then validates; each violation is an `AoastError`
whose message says what to change:
- the title is empty, longer than 120 characters, or contains a character whose `unicodedata.category` is `Cc`, `Zl` or `Zp`
  (one check, one message: it covers line breaks, every C0 and C1 control, DEL, `\x85`, `\u2028`, `\u2029`);
- more than 8 tags, a tag that is not `re.fullmatch(r"[a-z0-9-]{1,40}", tag)`, or two equal tags (an error, not merged);
- the body is empty after stripping, longer than 20,000 UTF-8 bytes, or contains a `Cc` character other than `\n` and `\t`
  (NUL and the C1 controls included); `\u2028` and `\u2029` are allowed in a body.

(The bounds add up: a note file is at most about 21 KB, far under the 65,537-byte read limit of 2.3.)

`commands.store_note` also rejects an expiry that is not later than the clock value of this call
(`expiry is in the past`). Two design items are deferred and not enforced here: the warning for a duplicate title and
the backlinks in `get` need the index (spec 4d).

### 2.5 Configuration

`.aoast/config.toml` is read with `tomllib`. Key here: `timezone` (a string, an IANA zone name).
- `config.load(root) -> dict[str, str]`: the file's keys; a missing file is `{}`; `tomllib.TOMLDecodeError`,
  `UnicodeDecodeError` and `OSError` are `AoastError`s naming the file; a value that is not a string is an
  `AoastError`. After `init` the file is the single line `# aoast settings, owned by you.` and loads as `{}`.
- `config.set_value(root, key, value) -> None`: `key` must be `timezone` (any other key is an `AoastError` that lists
  the valid keys, checked before the value); `value` must construct `zoneinfo.ZoneInfo(value)` (any `ValueError` or
  `ZoneInfoNotFoundError` is an `AoastError` saying it is not an IANA zone name, with `Europe/Budapest` as an
  example). It rewrites the file atomically through `repo.write_bytes_atomic` as the line
  `# aoast settings, owned by you.` and then one `<json.dumps(key)> = <json.dumps(value)>` line per key (keys sorted;
  other string keys already in the file are kept).
- `config.timezone(root) -> ZoneInfo | None`: `None` when `timezone` is unset; the configured `ZoneInfo`; an
  `AoastError` naming the file when the configured value is not a valid zone (a hand edit).
- `ZoneInfo` rejects `../etc/passwd`, `/etc/passwd`, `Europe/../x` and an empty name with `ValueError` (probed on
  Python 3.14.4, 2026-12-03), so a value cannot name a file outside the time-zone database.

### 2.6 Times and expiry (`aoast.timeutil`)

- Grammar, matched with `re.fullmatch` before any parsing, every pattern compiled with `re.ASCII` so `\d` means only
  `0-9` (Sonar rule S6353 asks for `\d`; without `re.ASCII` it would accept other scripts' digits):
  `STORED = \d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z`; `DATE = \d{4}-\d{2}-\d{2}`;
  `AWARE = \d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(Z|[+-]\d{2}:\d{2})`; `NAIVE = \d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}`.
  Fractions and other separators match none of them; a test shows `parse_utc` rejects Arabic-Indic digits.
- `utcnow()` (section 2.2); `truncate_seconds(dt)`; `format_utc(dt) -> str` (the `STORED` form of a UTC datetime);
  `parse_utc(text) -> datetime` (`STORED` only, else `AoastError`).
- `parse_expiry(text: str, tz: ZoneInfo | None) -> datetime` returns a UTC datetime:
  - `DATE`: the last second (`23:59:59`) of that day in `tz`; `NAIVE`: read in `tz`; with `tz` of `None` either is an
    `AoastError` whose text is the constant `timeutil.TIMEZONE_NOT_SET` = `time zone is not set: run ./aoast config set
    timezone <IANA name>, for example Europe/Budapest`;
  - `AWARE`: converted to UTC, no zone needed;
  - anything else: an `AoastError` that shows the three accepted forms.
  A nonexistent local time (a DST gap) and an ambiguous one (a fold) take the result of
  `datetime.replace(tzinfo=tz)` then `astimezone(UTC)` (that is `fold=0`); a `ValueError` or `OverflowError` from the
  datetime library (an impossible date such as `2026-02-30`, or `9999-12-31` pushed past the year range) is an
  `AoastError`, never a traceback.
- The command layer passes `config.timezone(root)` (possibly `None`) to `parse_expiry`; only a text that needs a zone
  fails when there is none, so an explicit-offset expiry works with no configured zone.

### 2.7 Commands

`./aoast store "<title>" [--tag <tag>]... [--tags a,b] [--body <text>|-] [--expiry <when>]`
- `--tag` may repeat and `--tags` is a comma list; the list is every `--tag` in order, then the `--tags` items in order (not interleaved by command-line position). `--body` is required: its value
  is the body, or `-`, which reads standard input as `sys.stdin.buffer.read(65537)` (more than 65,536 bytes is the
  over-limit error, never a partial note) decoded strictly as UTF-8 (`UnicodeDecodeError` becomes an `AoastError`). A
  missing `--body` is an `AoastError` saying to give `--body <text>` or `--body -`.
- `commands.store_note(root: Path, request: NewNote) -> StoreResult` (`NewNote` is a frozen dataclass: `title: str`,
  `tags: tuple[str, ...]`, `body: str`, `expiry_text: str | None`) reads the clock once, strips, validates (2.4, 2.6),
  builds the `Note` (`created == updated`), and writes it with `repo.write_note_file(root, note)`: creates `memory/`
  when it is missing (a symbolic link in its place is an `AoastError`), opens a temporary file `.<id>.tmp` in `memory/`
  with `os.open(..., O_WRONLY | O_CREAT | O_EXCL, 0o644)` (`O_EXCL` fails on any existing path, a dangling link included), writes, flushes and `os.fsync`s, then
  `os.replace`s it onto `<id>.md`; any failure removes the temporary file and raises `AoastError`, whose message also names a temporary file that could not be removed (a cleanup failure is never swallowed); the write-to-temp-then-replace code is one function in `repo.py` (`write_bytes_atomic(path, data)`, temporary name `.<final name>.tmp` in the same directory, opened with `O_EXCL`) that `config.set_value` uses too, so there is one copy; no partial note is
  ever visible under its final name. (A crash can leave a `.<id>.tmp`; `list_note_ids` ignores it.)
- A `LINK_PATTERN` match in the body (`\[\[([0-9a-f-]+)\]\]`) whose text does not normalize (2.2) or does not match
  exactly one existing note is a warning, not an error (one warning per distinct link text, in order of first appearance), with the exact text `warning: [[<text>]] does not match exactly
  one note`. `StoreResult` is a frozen dataclass: `note: Note`, `short: str`, `warnings: tuple[str, ...]`.
- `store_note` lists the ids once, before the write (`repo.list_note_ids`), and uses that list for the link warnings and,
  with the new id added, for `short_id`; the new note is never one of its own link targets.
- `store_note` calls `config.timezone(root)` only when an expiry text is given, so a bad configured zone does not break a plain `store`.
- Output, exactly: standard output `Stored <short id>: <title>\n`; standard error one warning line per warning;
  standard output `Next: ./aoast get <short id>\n`. Exit status 0.

`./aoast get <id-prefix>`
- `commands.get_note(root, prefix) -> str` returns the text to print: the lines `id: <full id>`, `title: <title>`,
  `tags: <a, b>` (`tags:` with nothing after it when empty), `created: <timestamp>`, `updated: <timestamp>`,
  `expiry: <timestamp>` or `expiry: <timestamp> (expired)` when `expiry <= utcnow()` (only when set), then one
  `links: <short id> <title>` line for each distinct link text in order of first appearance that resolves to one
  loadable note, `links: <text> (not found)` for a link text that is invalid, matches nothing or matches several, and
  `links: <text> (unreadable)` for a match whose file cannot be loaded; then the line `---`, then the body (ending with
  one newline). Times are UTC. The directory is listed once. A note in `memory/archive/` is out of scope (spec 4e).
- An unknown or ambiguous prefix is an `AoastError` (2.2). Exit status 0.

`./aoast config` prints `<key>: <value>\n` per configured key, sorted (`no settings\n` when none).
`./aoast config set <key> <value>` runs `config.set_value` and prints `Set <key> to <value>\n`.

`cli.main` writes to the standard streams and returns the exit status (0, or 1 after printing `error: <message>\n`
on standard error for an `AoastError`; argparse usage errors exit 2). Nothing but `AoastError` is caught.

### 2.8 The guide (`guide.GUIDE`, exact text, ends with one newline)

```
aoast: Git-backed long-term memory for this repository.

Commands:
  ./aoast store "<title>" --tags a,b --body "<text>"   save a note; --body - reads the text from stdin
  ./aoast get <id>                                     show a note; <id> is any prefix of 8 or more hex digits
  ./aoast config set timezone <IANA name>              set the time zone once, e.g. Europe/Budapest

Notes are Markdown files in memory/. Link a note to another with [[<id>]] in the body.
Add --expiry <YYYY-MM-DD> to a note that is true only for a while (needs the time zone set).
Search, edit and archive are not available in this version.
```

### 2.9 Modules

| Module | One responsibility | Public names |
| --- | --- | --- |
| `timeutil.py` | the clock and the time forms | `utcnow`, `truncate_seconds`, `format_utc`, `parse_utc`, `parse_expiry`, `TIMEZONE_NOT_SET` |
| `notes.py` | the note value, its text form, ids, write rules | `Note`, `new_id`, `short_id`, `normalize_prefix`, `render_note`, `parse_note`, `validate_new`, `LINK_PATTERN` |
| `repo.py` | locating the repository and note files | `PACKAGE_DIR`, `find_root`, `list_note_ids`, `resolve_id`, `load_note`, `write_note_file` |
| `config.py` | the settings file | `load`, `set_value`, `timezone` |
| `commands.py` | what each command does and the text it returns | `NewNote`, `StoreResult`, `store_note`, `get_note`, `config_text`, `set_config` |
| `cli.py` | argument parsing, standard streams, exit codes | `main` |

`commands.py` returns text or values; `cli.py` alone writes the standard streams. Every function has cyclomatic
complexity at most 8 (CodeScene flags 9 at its threshold of 9) and at most 4 parameters (a small dataclass carries more), and a module's mean stays at most 4:
these are CodeScene's thresholds, and the repository gate fails above them, so `parse_note` and `parse_expiry` are split
into per-key and per-form helpers. Standard library only; no network. No code for a later spec: nothing is stubbed for
`search`, `edit`, `archive` or sync.

## 3. Trust boundary (pre-lock gate step 13)

The commands take text from the agent, which is less trusted than the owner; note files can also arrive from another
machine in a later spec. Attack paths and dispositions; each abuse-case test asserts the specific message, not only
`AoastError`:

| Path | Disposition | Abuse-case test |
| --- | --- | --- |
| An id prefix steering a file path (`../x`, `/etc/passwd`, `abc/def12345`, a trailing newline) | Removed: `normalize_prefix` fullmatch; a prefix is only compared with listed names | `get` with each: the `an id prefix is 8 to 32 hex digits` message; `--------` and `0193abc-` too; nothing read outside `memory/` |
| A prefix that occurs inside an id but at no id's start | Constrained: `startswith` on the normalized stem | a prefix taken from the middle of a stored id: `no note starts with` |
| A symbolic link in `memory/` (or `memory` itself) leading elsewhere | Constrained: links are ignored by the listing, refused by `load_note` (`O_NOFOLLOW`, the race case), and `memory` as a link is refused | a link named like an id: not listed, `get` of its prefix prints `no note starts with`; `load_note` on a link directly: refused with the file name; `memory` as a link: `store` refuses; no file written outside the repo |
| A file named like an id whose front-matter id differs, or a non-canonical name | Constrained: names must be canonical ids and `id` must equal the stem | such a file: ignored by the listing / refused by `load_note` with the file name |
| A title with a line break or control character injecting front-matter keys | Constrained: rejected by the one `Cc`/`Zl`/`Zp` check; parsing splits on `\n` only | titles `x\nexpiry: 2000-01-01T00:00:00Z`, `x\ry`, `x\x0by`, `x\x85y`, `x\x9b[0m`, `x\u2028y`, `x\x1b[0m`: the same control-character message each time, no file |
| A body that holds `---` or `id:` lines | Constrained: the front matter ends at the first closing `---`; the body is never parsed | a body ending in `---` and holding `id: other` round-trips byte for byte |
| NUL or control characters in a body | Constrained: rejected except `\n` and `\t` | a NUL in `--body` and on stdin: `AoastError` |
| An oversized body, stdin or note file | Constrained: 20,000-byte body, 65,537-byte stdin read, 65,537-byte file read | 20,001 bytes (`--body` and stdin), 70,000 bytes of stdin with a recording stream (at most 65,537 bytes requested), a 70,000-byte note file on `get` |
| Invalid UTF-8 in stdin, a note file or the config file | Constrained: mapped to `AoastError` | each with `b"\xff"` content |
| A config value naming a file outside the zone database, or a bad key | Removed (`ZoneInfo`) and constrained (allow-list) | `config set timezone ../etc/passwd`, `/etc/passwd`: file unchanged; `config set foo Europe/Budapest`: the valid-keys message; file unchanged |
| A partial or corrupt note from a crash or a failed write | Constrained: temp file, `fsync`, atomic replace | patch `os.replace` to raise `OSError`: no note, no `.tmp` file |

## 4. Tests

New test files build repositories through `tests/helpers.py`: add one helper there,
`init_clone(path: Path) -> Path`, that calls `make_repo` then `aoast.scaffold.init_repo` (no other test file gains a copy of this
setup). Tests that need a clock patch `aoast.timeutil.utcnow`; tests of `find_root` patch `aoast.repo.PACKAGE_DIR`
to the installed copy under the initialised clone (the subprocess route is covered by acceptance 4, not here). Required
tests, named for behaviour:

`tests/test_notes.py`: `new_id` is 36 characters, lowercase, version nibble `7`, variant `10`; its first 12 hex digits equal the
patched clock's milliseconds; two ids from clocks one millisecond apart have different 13-character prefixes (a clock
with whole milliseconds, not whole seconds); 1,000 ids are unique; ids from increasing clocks sort in clock order;
`short_id` returns 13 characters when unique and 16 when two ids share 13 (never 14 or 15); `normalize_prefix` accepts
`0193abcd`, `0193abcd-1234`, rejects `--------`, `0193abc-`, a 7-digit, a 33-digit, uppercase, `abc/def12345`,
`abcdef12\n`; render then parse round-trips notes with and without expiry, with no tags, with a title containing `: `
and `[`, and a body ending in `---` and holding `id: other` lines; each parse failure of 2.3 (named case) raises an
`AoastError` naming the source: no leading `---`, no closing `---`, unknown key, repeated key, each required key
missing, bad timestamp, non-canonical id, `[a,,b]`, an invalid tag; keys in another order parse; `validate_new` passes at each
limit (title 120, 8 tags, body 20,000 bytes) and fails one past it with the specific message, a multibyte body is counted in bytes, a
a title containing each of `\n`, `\r`, `\x0b`, `\x85`, `\x9b`, `\u2028`, `\x1b` and DEL fails with the one control-character message, a tag of 40 characters passes and one of 41 fails, a body with NUL or `\x85` fails, `\t` and `\u2028` in a body pass and round-trip (this kills a `splitlines` parser).

`tests/test_repo.py`: `find_root` in an initialised clone and its error outside one; `list_note_ids` ignores a
directory, a symbolic link, a `.tmp` file, a non-canonical name, and returns `[]` for a missing `memory/`; `resolve_id` for a unique
prefix with and without hyphens, no match, a prefix from the middle of an id, several matches (message lists the full ids);
`load_note` called directly on a symbolic link, a directory, a 70,000-byte file, invalid UTF-8, a front-matter id that differs from the
stem, each with a message naming the file; `write_note_file` creates `memory/`, refuses a symbolic link as `memory`, leaves no
`.tmp` after success or after a patched `os.replace` failure, and the temporary file is opened exclusively (a pre-existing `.<id>.tmp`
is an error, not overwritten).

`tests/test_config.py`: `load` of a missing, comment-only (the file `init` writes), valid, invalid-TOML, invalid-UTF-8 and
non-string-value file; `set_value` writes the exact text of 2.5, keeps other string keys, leaves the file unchanged on every
rejection (`Nope/Zone`, `../etc/passwd`, `/etc/passwd`, empty, key `foo` with a valid zone, key `foo` with an invalid zone: the
key message comes first); `timezone` returns `None` when unset and an `AoastError` naming the file for a hand-edited bad zone.

`tests/test_commands.py`: `parse_expiry` for each form of 2.6 with and without a zone (a bare date in
Europe/Budapest in winter and in summer gives the right UTC second; `AWARE` with `tz=None` works; `DATE` and `NAIVE` with `tz=None`
raise `TIMEZONE_NOT_SET`; a DST-gap time such as `2026-03-29T02:30:00` in Europe/Budapest gives the `fold=0` value; `2026-02-30`
and `9999-12-31` in a western zone are `AoastError`; fractions, a space separator, `20261231`, `2026-1-1T1:1:1Z` and gibberish are
rejected); `store_note` then `get_note` round trip with the exact `get` text for: no tags, tags, an expiry not yet reached, an
expired expiry (clock patched), links (found, unresolved, ambiguous, unreadable); an expiry in the past is rejected; the dangling-link
warning text; two stores in the same patched second but different milliseconds print different short ids and the `Next:` line of the
first resolves to its note; through `cli.main` (stdin patched to an `io.TextIOWrapper` over `io.BytesIO`, with a `buffer` whose `read`
records the size requested): `--body -` reads stdin, missing `--body` is an `AoastError`, 70,000 bytes request at most 65,537, NUL and
invalid UTF-8 are rejected; a plain `store` works with a bad zone hand-edited into the config, and `store` and `get` each call `list_note_ids` exactly once (count by patching `repo.list_note_ids`); the `store`, `get` and `config` output equal the exact strings of 2.7 (captured, standard error
included); `config set` then `store --expiry 2999-01-01` works; every abuse case of section 3 not listed under another file.

Contract tests (they pass on the old code without a red phase): none; all behaviour is new. The existing `tests/test_cli.py` and
`tests/test_scaffold.py` compare against the imported `GUIDE`, so a changed guide needs no edit to them.

## 5. Docs

- `README.md`: the status line says `init`, `store`, `get` and `config` exist and `search`, `recent`, `edit`, `archive`, `check`
  and git sync do not yet.
- `docs/architecture.md`: the Notes and search section keeps its facts and says which parts exist now (ids, the file format of 2.3, expiry
  and the time zone, `store`, `get`, `config`) and which wait for specs 4c, 4d, 4e; add the short-id decision (13 characters or longer
  when needed, any unique prefix of 8 hex digits or more accepted, hyphens optional) and that a duplicate-title warning and backlinks wait for
  the index. The commands paragraph names which commands exist.
- `docs/getting-started.md`: add a short "First steps" section after the setup flow with the exact commands of the guide
  (`./aoast config set timezone ...`, `./aoast store ...`, `./aoast get ...`), run from the private repository.
- `docs/bootstrap.md`: the sentence "the printed guide text is decided in spec 4b" (lines 30-32) becomes: the printed guide lists the
  commands that exist.
- `docs/how-this-is-built.md`: the sentence "`init` and the placeholder printed guide exist, while the memory commands do not exist yet"
  (lines 21-22) becomes the facts of this spec (`init`, `store`, `get`, `config` and the printed guide exist; search, edit, archive
  and sync do not yet).
- Docs state only facts of this spec and promise no command that does not exist without saying so.

## 6. Out of scope

Git pull, commit, push and the lock (4c); the index, `search`, `recent`, duplicate-title warning, backlinks (4d); `edit`, `archive`,
`check`, archived notes (4e); `upgrade`; the Dots test; `pyproject.toml`; any change to the template or to `gitsync.py`; ignoring a
crash-orphaned `.<id>.tmp` in git (spec 4c's concern).

## 7. Acceptance

1. `./verify` exits 0 (ruff, format, mypy, bandit, pip-audit, deptry, pytest).
2. `.venv/bin/coverage run -m pytest -q tests/ && .venv/bin/coverage report -m` shows each new module at least 90% covered.
3. `scripts/prepush-fast.sh` exits 0 after the architect commits (CodeScene compares commits only).
4. End to end by the tester in a scratch directory: `init` a repository as in spec 4a, then with the installed copy
   (`env -i PATH="$PATH" python3 -I -S <repo>/aoast ...`): `config set timezone Europe/Budapest`; `store "Test" --tags a,b --body hi
   --expiry 2999-01-01`; `get <printed short id>` and `get` of the printed `Next:` command; `store` from a pipe with `--body -`; `get` of a
   prefix typed without hyphens; an ambiguous prefix; a hand edit that breaks the format of a note file (the error names the file);
   `store` with no `--body`.
5. `rg -n "subprocess|socket|urllib|http" src` finds `subprocess` only in `src/aoast/gitsync.py` and `http` only in the credential check of
   `scaffold.py`.
6. `git status --short` lists only the section 0 scope files.
7. Mutation check (scratch copy only; the tester names the failing test of each): id version nibble not 7; id timestamp truncated to
   seconds; `short_id` shorter than 13 or not extended on a shared prefix; `normalize_prefix` using `match` instead of `fullmatch`;
   normalization not removing hyphens; prefix matching with `in` instead of `startswith`; `O_NOFOLLOW` removed from `load_note`; the
   symbolic-link refusal removed for `memory`; the `id == stem` check removed; the title `Cc`/`Zl`/`Zp` check removed;
   the body control-character check removed; tag length limit removed; tag pattern widened; body byte limit counted in characters; atomic write
   replaced by a direct write; `O_EXCL` removed; expiry bare date at `00:00:00` instead of `23:59:59`; expiry date read in UTC instead
   of the zone; past-expiry check removed; `(expired)` marker removed; config key allow-list removed or checked after the value;
   config value validation removed; `parse_note` accepting an unknown key; `parse_note` using `splitlines`; round trip losing a trailing `---`
   body line; stdin read unbounded; stdin decoded with `errors="replace"`; the dangling-link warning removed; `get` listing the directory once
   per link, or `store` listing it more than once (tests that count `list_note_ids` calls); `store` calling `config.timezone` without an
   expiry (a test with a hand-edited bad zone and a plain `store`).
8. Docs: `rg -n "not decided yet" README.md docs -g '!docs/specs/**'` prints nothing; the architect reads the five docs and checks that no
   sentence promises a command that does not exist yet.

Known flaky tests: none. Pre-existing failures: none expected (tree clean at the commit that locks this spec).

## 8. Claims table

| Claim | Where | Verified |
| --- | --- | --- |
| `ZoneInfo` rejects `../etc/passwd`, `/etc/passwd`, `Europe/../x`, `""` and `zone.tab` with `ValueError`; unknown names raise `ZoneInfoNotFoundError`; `Europe/Budapest` resolves | probes on `.venv` Python 3.14.4 by the architect and the consultant, 2026-12-03 | probed |
| Python 3.12 has no `uuid.uuid7`; 3.14 has it (the local venv), so tests must not use it | Dots report (3.12.16); `hasattr(uuid, "uuid7")` is `True` locally | probed locally, reported for 3.12 |
| CI runs Python 3.12 | `.github/workflows/ci.yml` lines 38 and 75 | read |
| `cli.main(argv)` has no `root` parameter and handles only `init`; the launcher calls `main()` with no arguments | `src/aoast/cli.py` line 21, `src/aoast/template/launcher` | read |
| `scaffold.PACKAGE_DIR` is defined at `scaffold.py` line 13 and the existing tests patch it as `scaffold.PACKAGE_DIR`; a name imported into `scaffold` stays patchable there | `rg -n PACKAGE_DIR src tests` | grepped before lock |
| The private repository's copy sits at `<root>/.aoast/tool/aoast`, so `parents[2]` of the package directory is the root | spec 4a section 2.1, `scaffold.py` | read |
| The generated `.gitignore` lists `.aoast/index.db`, `-journal`, `-shm`, `-wal` and `.aoast/lock` | `src/aoast/template/gitignore` | read |
| `template/config.toml` is exactly `# aoast settings, owned by you.` | `src/aoast/template/config.toml` | read |
| `GUIDE` appears in `tests/test_cli.py:16` and `tests/test_scaffold.py:300` only as an import compared against | `rg -n GUIDE tests` | grepped |
| `str.splitlines` splits on `\r`, `\x0b`, `\x0c`, `\x1c`-`\x1e`, `\x85`, `\u2028`, `\u2029` | consultant probe on 3.14.4 | probed |
| `datetime.fromisoformat` and `strptime` accept more than the spec grammar (so the regexes of 2.6 are required) | consultant probe on 3.14.4 | probed |
| CodeScene limits: complexity 9, 4 arguments, module mean 4, duplicate test structure | spec 4a findings, `scripts/prepush-fast.sh` run | observed |
