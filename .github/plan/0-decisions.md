# Plan 0: Decisions and groundwork

See `planning/PLAN.md` sections 13.1, 13.2 and 13.5.

**Decisions for the project owner**
- [ ] Are price resets on restart acceptable?
- [ ] Should chat history survive a page refresh?
- [ ] Keep or drop `user_id`?
- [ ] Named volume, or a visible `db/` directory?

**Groundwork**
- [ ] Agree the API contract (13.2)
- [ ] Fix `.gitignore`: the `lib/` rule, plus `db/finally.db`, `node_modules/`, `.next/` and `out/`
- [ ] Add `.env.example`
