#!/usr/bin/env bash
# UserPromptSubmit hook: append the submitted prompt to docs/PROMPTS.md as the next
# numbered blockquote entry. Section headings and outcome notes are added by hand.
set -euo pipefail
file="${CLAUDE_PROJECT_DIR:-$(pwd)}/docs/PROMPTS.md"
[ -f "$file" ] || exit 0
prompt="$(jq -r '.prompt // empty')"
[ -n "${prompt//[[:space:]]/}" ] || exit 0
last="$(grep -oE '^[0-9]+\.' "$file" | tr -d . | sort -n | tail -1)"
n=$(( ${last:-0} + 1 ))
indent="$(printf '%*s' $(( ${#n} + 2 )) '')"
{
  printf '\n'
  first=1
  while IFS= read -r line || [ -n "$line" ]; do
    if [ $first -eq 1 ]; then printf '%s. > %s\n' "$n" "$line"; first=0
    else printf '%s> %s\n' "$indent" "$line"; fi
  done <<< "$prompt"
} >> "$file"
