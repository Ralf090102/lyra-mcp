# 03 Eval

- **Claude-runs, worked by hand:** three wins and no loss give 0.25; six wins 0.03125; five wins and one loss 0.21875; differences (1, 2, 3) give 0.25, since 2 of 8 flips are as extreme.
- **Claude-runs, against SciPy** (`-m frameworks`): on 300 generated inputs, `paired_p` equals `scipy.stats.binomtest` for signs, and `scipy.stats.permutation_test` with `permutation_type="samples"` for the exact case, within 1e-9; the random case is within 0.02 of SciPy with 100,000 flips. `interval` equals `binomtest(...).proportion_ci(method="wilson")` within 1e-9. `holm` matches cases worked by hand: (0.03125, 1, 1) gives 0.094 for the first, (0.03125, 0.0001, 0.0001) gives 0.03125 for the first, (0.03125) with three tests gives 0.094.
- **Claude-runs, false alarms:** 2,000 simulated comparisons of a setting that changes a quarter of 80 questions at random, for one measure: at most 5% are called different. The same with three variants and `holm`: at most 5% have any verdict.
- **Claude-runs, sensitivity:** 5,000 simulations for each cell of `evidence/power.md` come within 3 points of its table.
- **Claude-runs:** each simulation ends within 20 s. The result is the same on every run.

Done when all pass.
