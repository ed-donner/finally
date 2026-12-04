#!/usr/bin/env bash
# Stop hook: ask a separate, headless Claude to review the uncommitted diff
# and show its findings in the chat.
set -uo pipefail

# The reviewer is itself a Claude session; stop its own Stop hook recursing.
[ -n "${INDEPENDENT_REVIEWER_RUNNING:-}" ] && exit 0

cat >/dev/null # hook input JSON is not needed

cd "${CLAUDE_PROJECT_DIR:-.}" || exit 0
diff=$(git diff HEAD 2>/dev/null) || exit 0
[ -z "$diff" ] && exit 0

# Stop fires after every reply: skip a diff that was already reviewed.
hash=$(printf '%s' "$diff" | shasum | cut -d' ' -f1)
state="${TMPDIR:-/tmp}/independent-reviewer-$(pwd | shasum | cut -c1-12)"
[ "$(cat "$state" 2>/dev/null)" = "$hash" ] && exit 0

prompt="You are an independent code reviewer. The git diff of uncommitted changes is on stdin. \
List only real problems (bugs, security issues, broken behaviour), most severe first, each with \
its file and line. If there are none, reply exactly: No issues found. Be brief."

if review=$(printf '%s' "$diff" | INDEPENDENT_REVIEWER_RUNNING=1 \
    claude -p --tools "" --no-session-persistence "$prompt" 2>&1); then
  echo "$hash" >"$state"
else
  review="Review failed: $review"
fi

jq -n --arg msg "Independent review:
$review" '{systemMessage: $msg}'
