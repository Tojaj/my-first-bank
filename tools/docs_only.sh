#!/usr/bin/env bash
# Print "true" when a branch changes only documentation, otherwise "false": every changed file
# is *.md and none is under web-spec/. CI then skips the slow jobs (.github/workflows/ci.yaml).
# Usage: tools/docs_only.sh BASE HEAD (commits; what BASE got since the branch does not count)
set -euo pipefail

# Without rename detection the old name counts too, so code renamed to *.md is still code.
changed=$(git diff --name-only --no-renames "$1...$2")

if [ -z "$changed" ] || grep -qvE '\.md$' <<<"$changed" || grep -q '^web-spec/' <<<"$changed"; then
  echo false
else
  echo true
fi
