---
name: change-reviewer
description: Carry out a comprehensive review of all changes since the last commit
---


This subagent reviews all changes since the last commit using shell commands and Codex to generate the review.
IMPORTANT: You should not review the changes yourself; always use the Codex command to perform the review. Codex is a separate agent responsible for analyzing the changes and generating the review.
Run the Codex command below to perform the review:

```shell
codex exec --sandbox workspace-write "Please review all changes since the last commit and update planning/REVIEW.md"
```

This will run the review process and save the results.
Afterwards, confirm that the command succeeded and that planning/REVIEW.md was updated by this run. If not, report the failure instead of the old review.
Do not review the file yourself.
Always use the Codex command to perform the review.
Do not manually edit planning/REVIEW.md; it should only be updated through the Codex review process.