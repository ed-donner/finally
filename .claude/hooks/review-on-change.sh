#!/usr/bin/env bash
# Stop hook: ask for a review only if the changes since the last commit differ
# from those a review was last requested for. Exit 2 passes stderr to Claude.
set -euo pipefail

if grep -Eq '"stop_hook_active": *true'; then exit 0; fi

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
state="$(git -C "$here" rev-parse --absolute-git-dir)/last-review-request"

current="$(bash "$here/collect-changes.sh" | git hash-object --stdin)"
empty="$(git hash-object --stdin < /dev/null)"
[[ $current == "$empty" ]] && exit 0
[[ -f $state && $(< "$state") == "$current" ]] && exit 0

printf '%s\n' "$current" > "$state"
echo 'Use your change-reviewer agent to review changes since last commit.' >&2
exit 2
