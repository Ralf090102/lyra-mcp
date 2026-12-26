# 10 Eval

- **Claude-runs, owner's account:** steps 1 to 7, each with its command and its numbers in `specs/v3/evidence/real-run.md`; the search for queries and quotes in that file finds nothing, and finds one that is put in on purpose.
- **Claude-runs, owner's account:** the oracle passes, and fails once with `k` changed on one side.
- **Claude-runs, owner's account:** the live tests of Orion pass, and `git status` of Orion is the same before and after.
- **Claude-runs, owner's account:** the comparison of step 2 takes under three minutes, the cold start included.
- **User-checks:** the user reads ten of the questions, picked at random, and says whether they are ones they would ask.
- **User-checks:** the user asks Claude, in a session of their own, whether some setting would make one of their RAGs better, and says whether the answer helped.

Done when every Claude-runs item passes.
