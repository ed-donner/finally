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

## Docs: README (2026-11-29)

12. > please make a concise README.md for the projecty

    (Rewrote README.md: overview, status, features, stack, quick start, layout, doc links.)

## Environment: WSL2 check (2026-11-30)

13. > can you check whether the WSL2 is available in my computer

    (WSL2 is installed: default distro Ubuntu on version 2, plus docker-desktop.)

14. > do i need to install vs code in wsl if i want to develop project in the same way I am working?

    (No: keep VS Code on Windows and connect to Ubuntu with the WSL extension; install Claude Code inside WSL.)

15. > how to install those tools in ubuntu?

    (Gave Ubuntu install commands for git, uv/Python 3.12, Node 22 via nvm, Claude Code, and the Docker check.)

16. > how to install gh

    (Gave GitHub CLI install steps for Ubuntu/WSL (official apt repo) and Windows (winget), then `gh auth login`.)

17. > I installed gh but when I open another terminal in the vs code the command was not recognised. but when I open external terminal it worked what's the problem?

    (VS Code terminals inherit the PATH VS Code had at launch; fully restart VS Code or refresh PATH in the session.)

## Planning: market data research (2026-12-01)

18. > please carry out comprehensive research and write 3 documents to the planning directory.
    > Research the API from Massive(formerly Polygon.io) for retrieving realtime and end of day prices for multiple tickers.
    > Write documentation with code examples in MASSIVE_API.md.
    > Use that to design the unified Python API that we should use in this project for retrieving stock prices that uses the Massive API if MASSIVE_API_KEY is set otherwise use a simulator; document this in MARKET_INTERFACE.md.
    > Finally, document the approach for the simulator in MARKET_SIMULATOR.md.
    > This is the approach and code structure for simulating stock prices.

    (Wrote planning/MASSIVE_API.md, MARKET_INTERFACE.md and MARKET_SIMULATOR.md. Found that Massive's free tier has no snapshot endpoint and only end-of-day data, so the interface adds an end-of-day fallback mode.)

19. > please update the PLAN.md

    (Updated PLAN.md from the market data research: listed the three new docs in §4 and §6, corrected the free-tier note in §5, and rewrote the Massive section in §6 with the plan limits and the snapshot / end-of-day modes.)

20. > okay commit all the files

    (Committed all pending changes on the `start` branch, including the three market data docs.)

## Planning: market data design (2026-12-03)

21. > Please read all the documents in the planning directory. Then design the market data backend in detail.
    > Write a new document called MARKET_DATA_DESIGN.md that has code snippets and examples to implement all the market data functionality(unified API, simulator, Massive API)

    (Wrote planning/MARKET_DATA_DESIGN.md with full code for every market data module, validated against a 35-test suite before writing. Closes 12 gaps found in MARKET_INTERFACE.md.)

22. > I can't see the generated file in my repository dgkwon/finally

    (The file was on branch `claude/kind-feynman-e24pl3`, not `main`.)

23. > please create a pr

    (Opened dgkwon/finally#2 to merge the design doc into `main`.)

24. > please add the prompt to docs/PROMPTS.md whenever it is added

    (Added a UserPromptSubmit hook, `.claude/hooks/log-prompt.sh`, that appends every prompt here as the next numbered entry; backfilled prompts 21–24.)

25. > create a pr for this

    (dgkwon/finally#2 had already merged without the hook, so the hook goes in its own PR.)
