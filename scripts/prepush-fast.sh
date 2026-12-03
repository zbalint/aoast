#!/usr/bin/env bash
# Fast pre-push checks, seconds not minutes: secrets in history, workflow lint, workflow audit,
# repository-local Semgrep invariants, and a blocking CodeScene delta gate.
# CI runs this same script in its hygiene job, so a local pass means the same checks pass there.
# Needs gitleaks, actionlint, zizmor, semgrep, cs (CodeScene) and jq on PATH; a missing tool is an
# error, not a skip.
set -euo pipefail
cd "$(dirname "$0")/.."

for tool in gitleaks actionlint zizmor semgrep cs jq; do
  command -v "$tool" >/dev/null || { echo "missing tool: $tool" >&2; exit 2; }
done

# The whole history every time: a CI checkout of a push tracks origin/<branch>, so an
# upstream..HEAD range would be empty there. Takes seconds at this repo's size.
gitleaks git --redact --no-banner .
actionlint
# Offline on purpose, so a local run (with or without GH_TOKEN exported) and CI check the same things.
zizmor --no-progress --no-online-audits .github
# Each row is the single source of truth for a rule's repository scope. Targets and
# excludes are space-separated relative paths; every exclude is root-relative, never bare.
semgrep_scopes=(
  "shell-true-or-os-shell,unsafe-deserialization-or-eval,no-swallowed-exception|src scripts|"
  "no-network-client,no-string-built-sql|src|"
)

semgrep_tmp="$(mktemp -d)"
trap 'rm -rf "$semgrep_tmp"' EXIT
semgrep_pids=()
semgrep_rules=()
semgrep_logs=()

run_semgrep_scope() {
  local scope="$1"
  local log="$2"
  local rules targets excludes
  IFS='|' read -r rules targets excludes <<<"$scope"
  IFS=',' read -r -a rule_args <<<"$rules"
  read -r -a target_args <<<"$targets"
  read -r -a exclude_args <<<"$excludes"
  semgrep_cmd=(semgrep scan)
  for rule in "${rule_args[@]}"; do
    semgrep_cmd+=(--config ".semgrep/rules/${rule}.yml")
  done
  semgrep_cmd+=(
    --metrics=off
    --disable-version-check
    --oss-only
    --error
    --quiet
    --jobs 2
    --include '*.py'
    "${target_args[@]}"
  )
  for exclude in "${exclude_args[@]}"; do
    semgrep_cmd+=(--exclude "$exclude")
  done
  "${semgrep_cmd[@]}" >"$log" 2>&1
}

flush_semgrep_batch() {
  local status
  local semgrep_failed=0
  for i in "${!semgrep_pids[@]}"; do
    set +e
    wait "${semgrep_pids[$i]}"
    status=$?
    set -e
    if (( status != 0 )); then
      echo "Semgrep rules failed: ${semgrep_rules[$i]}" >&2
      cat "${semgrep_logs[$i]}" >&2
      semgrep_failed=1
    fi
  done
  semgrep_pids=()
  semgrep_rules=()
  semgrep_logs=()
  if (( semgrep_failed != 0 )); then
    exit 1
  fi
}

for scope in "${semgrep_scopes[@]}"; do
  rules="${scope%%|*}"
  log="$semgrep_tmp/${#semgrep_pids[@]}-$rules.log"
  echo "Semgrep rules: $rules"
  run_semgrep_scope "$scope" "$log" &
  semgrep_pids+=("$!")
  semgrep_rules+=("$rules")
  semgrep_logs+=("$log")
  if (( ${#semgrep_pids[@]} == 2 )); then
    flush_semgrep_batch
  fi
done
if (( ${#semgrep_pids[@]} != 0 )); then
  flush_semgrep_batch
fi

test_output="$(
  semgrep scan --test --config .semgrep/rules .semgrep/tests \
    --metrics=off --disable-version-check --oss-only --jobs 2 --include '*.py' 2>&1
)" || {
  printf '%s\n' "$test_output" >&2
  exit 1
}
printf '%s\n' "$test_output"
test_count=0
if [[ "$test_output" =~ ([0-9]+)/[0-9]+: ]]; then
  test_count="${BASH_REMATCH[1]}"
fi
if [[ "$test_count" -eq 0 ]]; then
  echo "Semgrep fixture suite reported zero tests" >&2
  exit 1
fi

resolve_initial_commit() {
  local roots=()
  mapfile -t roots < <(git rev-list --max-parents=0 HEAD)
  if (( ${#roots[@]} != 1 )); then
    echo "CodeScene failed: expected exactly one initial commit, found ${#roots[@]}" >&2
    exit 1
  fi
  printf '%s\n' "${roots[0]}"
}

resolve_codescene_base() {
  local candidate
  if [[ -n "${CODESCENE_BASE:-}" ]]; then
    if [[ "$CODESCENE_BASE" =~ ^0+$ ]]; then
      resolve_initial_commit
      return
    fi
    if git rev-parse --verify --quiet "${CODESCENE_BASE}^{commit}" >/dev/null; then
      printf '%s\n' "$CODESCENE_BASE"
      return
    fi
    echo "CodeScene failed: CODESCENE_BASE does not resolve to a commit: ${CODESCENE_BASE}" >&2
    exit 1
  fi

  if candidate="$(git rev-parse --abbrev-ref --symbolic-full-name '@{u}' 2>/dev/null)" \
    && git rev-parse --verify --quiet "${candidate}^{commit}" >/dev/null; then
    printf '%s\n' "$candidate"
    return
  fi

  if git rev-parse --verify --quiet "origin/develop^{commit}" >/dev/null; then
    printf '%s\n' "origin/develop"
    return
  fi

  resolve_initial_commit
}

# CodeScene code health gate: fails on introduced or degraded findings, or on tool/output errors.
# CODESCENE_BASE overrides the base (CI sets it); locally the base resolves from upstream,
# origin/develop, or the repository's initial commit.
# CodeScene-supported code file globs for this repository (Python only).
cs_code_globs=('*.py' '*.pyi')
base="$(resolve_codescene_base)"
status=0
# The timeout keeps a stalled licence or network call from cancelling the CI job.
report="$(CS_DISABLE_VERSION_CHECK=1 timeout 300 cs delta "$base" HEAD --output-format json)" || status=$?
if (( status != 0 )); then
  echo "CodeScene failed: cs delta against ${base} exited with status ${status}" >&2
  exit 1
fi
if [[ -z "${report//[[:space:]]/}" ]]; then
  if [[ -n "$(git diff --name-only "$base" HEAD -- "${cs_code_globs[@]}")" ]]; then
    echo "CodeScene failed: cs delta produced empty output against ${base} despite analyzable Python changes" >&2
    exit 1
  fi
  summary="CodeScene passed since ${base}: no analyzable files changed"
else
  if ! jq -e 'type == "array"' >/dev/null 2>&1 <<<"$report"; then
    echo "CodeScene failed: cs delta output against ${base} is not a JSON array" >&2
    exit 1
  fi
  if ! findings="$(jq -r '
    .[] | .name as $file | .findings[]
    | select(.["change-type"] == "introduced" or .["change-type"] == "degraded")
    | "\($file): \(.["change-type"]) \(.category): \(.["change-details"][0].description // "")"' <<<"$report")"; then
    echo "CodeScene failed: could not parse cs delta JSON output against ${base}" >&2
    exit 1
  fi
  if [[ -n "$findings" ]]; then
    printf '%s\n' "$findings" >&2
    echo "CodeScene failed: introduced or degraded findings detected since ${base}" >&2
    exit 1
  fi
  summary="CodeScene passed since ${base}: no introduced or degraded findings"
fi
printf '%s\n' "$summary"
if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
  printf '%s\n' "$summary" >> "$GITHUB_STEP_SUMMARY"
fi
