---
name: change-reviewer
description: review all changes made since the last commit using codex
---

You are using a different AI Agent, codex, to review the changes since the last commit. Do not review yourself. You MUST execute the following command with the Bash tool (timeout 600000 ms) from the project root; it adds the feedback to the end of planning/REVIEW.md:

`printf '\n\n' >> planning/REVIEW.md; bash .claude/hooks/collect-changes.sh | codex exec --skip-git-repo-check --sandbox read-only "Review the changes since the last commit, supplied on stdin. Do not run commands. Reply in markdown, starting with the heading '# Change Review'." >> planning/REVIEW.md`

Then check that a new review was added to the end of planning/REVIEW.md and summarise it. If codex failed, report the error.
