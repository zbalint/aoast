This page lists the design assumptions and a proposed way to check each one in a real Codex Dots test.

| # | Assumption | Status | Real-Dots check |
| --- | --- | --- | --- |
| 1 | Python 3.12+ and SQLite FTS5 with BM25 are available on the agent VM | Verified on Codex Dots (Python 3.12.16, SQLite 3.53.1, BM25 score returned) | Run the Python version probe and an FTS5 table/query that returns a BM25 score on the target VM; compare the result with this verified baseline. |
| 2 | The global instruction limit is about 5000 characters, shared with user text | Unverified, official docs do not state it | Fill the global instruction around the suspected boundary, measure acceptance and remaining user-text capacity, and record the observed limit. |
| 3 | The global instruction survives a VM wipe | Unknown | Record the instruction, perform the platform's supported VM-wipe/restart test, and check whether the same instruction remains. |
| 4 | Dots reads `AGENTS.md` and skill files on demand when told to | Unknown | Put a distinctive harmless rule in each file, point Dots at them, and ask it to demonstrate both rules in a fresh session. |
| 5 | Dots follows a routing table in the global instruction reliably | Unknown | Run several fresh sessions with distinct routing triggers and record whether each trigger reaches the named skill file. |
| 6 | Dots can edit only a marked block of her own global instruction | Unknown | Ask Dots to update a marked block while placing sentinel text outside it; compare the before and after instruction byte-for-byte outside the block. |
| 7 | GitHub clone and push work from the platform | Taken as given | Connect a test GitHub account, clone a private repository from the platform, make a harmless documented change, and push it; credentials remain the platform's concern. |
| 8 | Other platforms are out of scope for v1 | Decision | Check the v1 acceptance checklist and documentation for Codex Dots-only scope; do not treat another platform's behavior as a v1 requirement. |

The [bootstrap](bootstrap.md) page explains how these assumptions affect the 5000- and 1500-character
budgets and the marked block. The [architecture](architecture.md) page describes the files being tested.
