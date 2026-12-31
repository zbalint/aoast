"""Printed agent guide for aoast."""

GUIDE = (
    "aoast: Git-backed long-term memory for this repository.\n"
    "\n"
    "Commands:\n"
    '  ./aoast store "<title>" --tags a,b --body "<text>"   save a note; --body - reads the text from stdin\n'
    "  ./aoast edit <id> [--title T] [--body TEXT|-] [--append TEXT|-] [--tags a,b] [--expiry WHEN|none]\n"
    "  ./aoast get <id>                                     show a note; <id> is any prefix of 8 or more hex digits\n"
    "  ./aoast archive <id> / ./aoast unarchive <id>        retire a note to memory/archive/ or restore it\n"
    '  ./aoast supersede <old> <new> --reason "<text>"      mark an old note as replaced by a newer one\n'
    '  ./aoast relate <from> <to> [--kind K] [--why "T"]    add or replace a relation (rationale, evidence, related)\n'
    "  ./aoast unrelate <from> <to>                         remove a relation between two notes\n"
    '  ./aoast search "<query>" [--tag t] [--limit N]       search notes; add --expired to include expired notes\n'
    "  ./aoast recent [--tag t] [--limit N]                 show recently updated notes\n"
    "  ./aoast task add|list|start|done|reopen ...          manage project tasks (planned, in-progress, done)\n"
    "  ./aoast check                                        publish pending changes, pull, rebuild index, report problems\n"
    "  ./aoast config set timezone <IANA name>              set the time zone once, e.g. Europe/Budapest\n"
    "  ./aoast usage on|off|status|show|clear|label|report  local usage log (the owner may run ./aoast usage on; off by default, local only, on until usage off)\n"
    "\n"
    "Notes are Markdown files in memory/. Link a note to another with [[<id>]] in the body.\n"
    "get shows what replaced a superseded note (and what a note supersedes), and search puts a matching replacement before the note it replaced.\n"
    "Relations are rationale, evidence, or symmetric related (up to 20 per note), and get shows both outgoing and incoming relations.\n"
    "Every clone and bridge folder must run this version before the first relate (an older copy reads a note with relations as unreadable).\n"
    "Link a task to its decision note with ./aoast relate <task> <note> --kind rationale.\n"
    "Every clone and bridge folder must run this version before the first task add (an older copy reads a task note with status as unreadable).\n"
    "Add --expiry <YYYY-MM-DD> to a note that is true only for a while (needs the time zone set).\n"
    "store, edit, archive, unarchive, supersede, relate, unrelate, task, get, search, recent, check and config set sync with the remote by themselves: never run git for memory yourself.\n"
    'The line "warning: saved locally but not pushed" (or "unpushed" in check) means a note is saved locally; the next write command or check pushes it.\n'
    'If "warning: could not sync with origin (rebase ... failed)" is followed by "diverged" in check, two agents edited the same note and an owner must resolve it.\n'
    "Hosts without git: the bridge runs the sync steps in docs/bridge-protocol.md after each write; ./aoast sync status shows what is still only local.\n"
    'search ignores common words and single letters, stems words, and when nothing matches all words shows notes that contain at least 2 of them under "No exact match"; phrase a query with the distinctive words of the note (names, nouns).\n'
    "search --event prints a handle; ./aoast usage label <handle> --useful <id> records which results helped (optional).\n"
)
