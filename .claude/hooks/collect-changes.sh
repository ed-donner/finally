#!/usr/bin/env bash
# Print all changes since the last commit, for review by an external AI.
# Leaves out review output and files whose names suggest secrets, plus
# untracked files that are binary or larger than MAX_BYTES.
set -euo pipefail
shopt -s nocasematch
cd "$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel)"

MAX_BYTES=200000

excluded() {
  case "$1" in planning/*REVIEW.md) return 0 ;; esac
  case "${1##*/}" in
    .env.example) return 1 ;;
    .env|.env.*|*.env|*.pem|*.key|*.p12|*.pfx|*.jks|*.keystore|id_rsa*|id_ed25519*|id_ecdsa*|\
    *credential*|*secret*|.npmrc|.pypirc|.netrc|*.db|*.db-*|*.sqlite|*.sqlite3) return 0 ;;
  esac
  return 1
}

tracked=()
while IFS= read -r -d '' f; do
  excluded "$f" || tracked+=("$f")
done < <(git diff HEAD --name-only --no-renames -z)
if ((${#tracked[@]})); then
  git --literal-pathspecs diff HEAD -- "${tracked[@]}"
fi

while IFS= read -r -d '' f; do
  excluded "$f" && continue
  [[ -f $f && ! -L $f ]] || continue
  if (($(wc -c < "$f") > MAX_BYTES)); then
    printf '\n==> %s <== (untracked, skipped: too large)\n' "$f"
  elif [[ -s $f ]] && ! grep -Iq '' "$f"; then
    printf '\n==> %s <== (untracked, skipped: binary)\n' "$f"
  else
    printf '\n==> %s <== (untracked)\n' "$f"
    cat -- "$f"
  fi
done < <(git ls-files -o --exclude-standard -z)
