"""Printed agent guide for aoast."""

GUIDE = (
    "aoast: Git-backed long-term memory for this repository.\n"
    "\n"
    "Commands:\n"
    '  ./aoast store "<title>" --tags a,b --body "<text>"   save a note; --body - reads the text from stdin\n'
    "  ./aoast get <id>                                     show a note; <id> is any prefix of 8 or more hex digits\n"
    '  ./aoast search "<query>" [--tag t] [--limit N]       search notes; add --expired to include expired notes\n'
    "  ./aoast recent [--tag t] [--limit N]                 show recently updated notes\n"
    "  ./aoast config set timezone <IANA name>              set the time zone once, e.g. Europe/Budapest\n"
    "\n"
    "Notes are Markdown files in memory/. Link a note to another with [[<id>]] in the body.\n"
    "Add --expiry <YYYY-MM-DD> to a note that is true only for a while (needs the time zone set).\n"
    "store, get, search, recent and config set sync with the remote by themselves: never run git for memory yourself.\n"
    'The line "warning: saved locally but not pushed" means a note is saved but not pushed yet; the next store or config set pushes it.\n'
    "Edit and archive are not available in this version.\n"
)
