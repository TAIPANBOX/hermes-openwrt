# Invariants

One file per invariant, named by its number: "CLAUDE.md, invariant 28", as code and scripts cite it, is [28.md](28.md).
`CLAUDE.md` carries the number and the title of each, by area; the rule, its reasons and what holds it are here. The texts
were moved out of `CLAUDE.md` on 2026-12-28 word for word, each with a title added in front where it had none.

To add one:

1. Take the next number. Write `<number>.md`, opening with `<number>. **The rule in one sentence.**`, then the reasons and
   what holds it: a gate and its teeth, or a plain statement that nothing does.
2. Add `- <number> The rule in one sentence.` under its area in `CLAUDE.md`, the title exactly as in the file.
3. Run `./scripts/gate-invariants-indexed.sh`.
