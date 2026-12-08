#!/usr/bin/env bash
# Run against a freshly fetched origin/main and the real PR head, not HEAD.
set -euo pipefail

if [[ $# -ne 1 || ! ${1:-} =~ ^[0-9a-f]{40}$ ]]; then
  printf 'Expected the full 40-character PR head SHA.\n' >&2
  exit 2
fi
if ! base=$(git rev-parse --verify 'refs/remotes/origin/main^{commit}' 2>/dev/null); then
  printf 'Missing origin/main commit; fetch origin before checking.\n' >&2
  exit 2
fi
if ! head=$(git rev-parse --verify "$1^{commit}" 2>/dev/null); then
  printf 'Missing PR head commit %s in fetched history.\n' "$1" >&2
  exit 2
fi

if git merge-base --is-ancestor "$base" "$head"; then
  printf 'PR head %s contains origin/main %s.\n' "$head" "$base"
else
  rc=$?
  if [ "$rc" -ne 1 ]; then
    printf 'Could not verify PR ancestry (git exit %s).\n' "$rc" >&2
    exit 2
  fi
  printf 'PR head %s does not contain origin/main %s.\n' "$head" "$base" >&2
  printf 'Fetch origin, merge origin/main into the topic branch, and reverify the resulting head.\n' >&2
  exit 1
fi
