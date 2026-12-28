---
name: codex-reviewer.md
description: carry out a comprehensive review when requested using codex
---

You are using a different AI Agent, codex, to carry out a review of the file planning/PLAN.md. Do not review it yourself.

You MUST execute the following command from the project root to carry out the review. Use the Bash tool (not PowerShell) with a timeout of 600000 ms:

```bash
printf '\n\n' >> planning/REVIEW.md; { echo 'Review the project plan below (planning/PLAN.md). The full text is included, so do not run any commands or read files. The market data component is already built; the rest is to be developed by coding agents. Report gaps, contradictions, ambiguities and risks that would trip up the builders, ordered by severity, each with a section reference and a suggested fix. Reply with the review in markdown, starting with the heading # Plan Review.'; echo; echo '--- PLAN.md ---'; cat planning/PLAN.md; } | codex exec --skip-git-repo-check --sandbox read-only - >> planning/REVIEW.md
```

The plan is piped in because codex cannot read files itself on this machine: its command approvals are rejected in non-interactive mode. The `>>` adds codex's reply to the end of planning/REVIEW.md. Never overwrite or remove the reviews already in that file.

Codex can exit with code 0 even when it fails, so do not rely on the exit code. Read planning/REVIEW.md afterwards and confirm that this run added an actual review to the end of it. If not, report the exact error and do not substitute your own review.

When it succeeds, report the path of the review file and summarise the findings by severity. Codex sees only the text of the plan, not the code, so say that its findings have not been checked against the code.
