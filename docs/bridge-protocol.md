# Bridge sync protocol

Hosts without `git clone` or `git push` (such as Codex Dots) sync through a thin bridge outside `aoast`. When the workspace has no `.git` directory, `aoast` enters bridge mode automatically: it never runs `git`, owns the local files and FTS5 index, and prints the exact state and plans for the bridge to execute.

## Scope and caps

`aoast` syncs only three path patterns:

- `memory/<canonical-id>.md`
- `memory/archive/<canonical-id>.md`
- `.aoast/config.toml`

Enforced caps:

- Tree file: regular file, `O_NOFOLLOW | O_NONBLOCK`, max 8 MiB, max 100,000 entries.
- State file (`.aoast/sync-state.json`): regular file, `O_NOFOLLOW | O_NONBLOCK`, max 1 MiB.
- Blobs (local and remote): regular file (`mode == "100644"`), max 65,536 bytes.

Remote in-scope entries with another mode or size over 65,536 bytes are skipped (`skipped <path>: <reason>` on stderr) and recorded as `held` until an owner fixes them.

## Tree file format

The bridge writes the remote tree snapshot as JSON:

```json
{
  "commit": "<40 lowercase hex>",
  "entries": [
    {"path": "memory/...", "mode": "100644", "sha": "<40 lowercase hex>", "size": 123}
  ]
}
```

## Bootstrap

For an empty or partial folder:

1. Fetch the remote tree.
2. Write only out-of-scope files (`aoast` with mode `0755`, `.aoast/tool/aoast/`, `.aoast/manifest.json`, `README.md`, `.gitignore`).
3. Run the pull order below so in-scope files (`memory/`, `.aoast/config.toml`) go through `need` and `apply`. Existing local notes are compared, not overwritten: equal ones agree, differing ones become held conflicts, and local-only notes wait for `plan`.

## Pull order

1. Fetch the remote tree and write `<tree-file>`.
2. Run `./aoast sync need <tree-file>`. It prints `{"commit": "...", "fetch": ["<sha>", ...]}`.
3. Fetch each listed blob by SHA into `<staging-dir>/<sha>` (regular file, named by its 40-hex SHA).
4. Run `./aoast sync apply <tree-file> <staging-dir>`.

`apply` verifies every staged blob against its SHA before writing anything; a missing or corrupt blob fails closed with nothing written.

## Push order

1. Run `./aoast sync plan`. It prints:

   ```json
   {
     "base": "<40 hex>",
     "message": "Sync <count> changes",
     "changes": [
       {"op": "put", "path": "...", "sha": "...", "size": 123, "mode": "100644"},
       {"op": "delete", "path": "..."}
     ]
   }
   ```

   If `changes` is empty, stop.
2. For each `put`, read the local file and compare its git blob SHA-1 to `sha`. If it differs (the file changed after `plan`), abort the push and run `./aoast sync plan` again.
3. Create blobs via the connector.
4. Create a tree using `base` as `base_tree` with the `put` and `delete` entries.
5. Create a commit with `base` as its parent and `message` as the commit message.
6. Update the remote branch ref **without force** (expecting `base`).
7. Run `./aoast sync done <new-commit>`.

## Stale head

Never force-update the remote ref. If the ref update is rejected because the remote moved ahead, do **not** call `done`. Start over with a fresh pull (`need`, fetch, `apply`) and then a new `plan`.

## Conflicts and `resolve`

When both local and remote changed a note (or one archived while the other edited), `apply` keeps the local version, holds the conflict unit (`memory/<id>.md` and `memory/archive/<id>.md` together), and excludes it from `plan`.

- `./aoast check` reports `conflict <path>: changed locally and on the remote (./aoast sync resolve <path> keeps your version)`.
- Running `./aoast sync resolve <path>` resolves the whole unit in favor of the local version so the next `plan` pushes it (the remote version remains in git history).

## Status

Run `./aoast sync status` to inspect what is still only local. It is read-only and safe to run at any time (unlike `plan`, which stores the pending plan in the state file).

- If never synced: `Never synced with the remote: run the pull steps in docs/bridge-protocol.md.`
- Otherwise:
  - `Remote commit last confirmed: <commit>` (the commit advances only after `apply` or `done`)
  - `Waiting for the bridge: <n> new, <e> edited, <r> removed.`
  - `Push planned, not confirmed: <count> changes (confirmed by ./aoast sync done <commit>).` when a plan is pending on the confirmed commit, or `(stale: run ./aoast sync plan again).` if a pull moved the confirmed commit since `plan` (a bridge confirms a push by calling `done`, so the planned line stays until then)
  - `Held back locally: <count> (not sendable or in a held unit; ./aoast check lists the invalid ones).` when local changes are blocked or invalid
  - `Conflicts: <count> (./aoast check lists them).` when conflicts exist
  - `Held: <count> (./aoast check lists them).` when remote-skipped entries exist

## Bridge responsibilities

Authentication, connector API calls, retries, and scheduling when to run the sync steps belong to the bridge outside `aoast`.
