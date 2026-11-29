# Prompts

A record of the prompts used to build FinAlly with coding agents, in order.

## Planning: PLAN.md review (2026-11-28)

1. `/doc-review PLAN.md`

   > Review the documentation file in the planning folder called PLAN.md and add questions, clarifications or feedback to a new section at the end, along with any opportunities to simplify

2. > for the chart which one do you recommend?

3. > yes

   (Apply the charting recommendation to PLAN.md.)

4. > I've updated the comments at the end of PLAN.md with my feedback and removed the simplifications that I disagree with. Please now review the remaining issues, and incorporate the solutions throughout PLAN.md, letting me know any questions.

   ("Comments at the end of PLAN.md" refers to the temporary review section, since folded into Sections 5–13.)

5. > create PROMPTS.md and go ahead with the defaults

6. > review the file in the planning/PLAN.md and write your review in the planning/REVIEW.md file. Replace the review file that already exists.

7. > Are the items in High priority section in REVIEW.md resolved?

8. > yes

   (Apply the high- and medium-priority fixes from REVIEW.md to PLAN.md.)

## Planning: reviewer agent review (2026-11-29)

9. > User the reviewer agent to carry out a review

   (The `reviewer` agent wrote a new `planning/REVIEW.md`: 4 high-, 6 medium- and 8 low-priority items, plus notes on the pending non-PLAN changes.)

10. > yes apply the high and medium priority fixes to PLAN.md and record the all prompt to PROMPTS.md forwards

    (Applied REVIEW.md items 1–10 to PLAN.md; from now on every prompt is appended here.)

11. > commit all the changes and new files and afterwards you don't need to review the PROMPT.md file

    (Committed all pending changes on the `start` branch. From now on, reviews skip PROMPTS.md.)
