# Evaluating an intent parser

## Baseline

[Reproduce the Harbor run](harbor.md) · [Baseline source revision](https://github.com/rtavasarala/tracelab/tree/608577dba3c3de8a704f04535a6d40e2b5753566)

The [36 synthetic scenarios](../src/tracelab/cases.tsv) are visible to the solver developer. They are useful for regression tests. Claims about generalization require new, independent cases.

| Task | Development | Challenge | Total |
| --- | ---: | ---: | ---: |
| Intent | 7/7 | 2/5 | 9/12 |
| Handling | 7/7 | 1/5 | 8/12 |
| Recovery | 7/7 | 2/5 | 9/12 |
| Overall | 21/21 | 5/15 | 26/36 |

The direct scorer and rules agent agreed. The Harbor run verified 108 trials with 36/36 for the reference solver and 0/36 for the empty agent. The task digest for the combined suite was `5a8b5b57d2bd4649f4da53aeb265a9f6424a9b7531307b855cbff561e38cd328`. The digest covers generated tasks. Record the code revision separately when comparing policies.

## Priorities for the next experiment

1. **Freeze this suite.** Keep the current rules and record their scores before making changes. Run `tracelab score` for rapid feedback. Use Harbor to check the complete path from an input through a written answer to a score.
2. **Fix the most consequential errors first.** Cases `tl-022` and `tl-024` miss indirect requests for external action. Cases `tl-020` and `tl-021` mistake quoted or negated actions for requests. Group those examples with paired variants where changing a single phrase changes the correct answer. Test exhausted retries with `tl-034`. Enforce authorization and retry budgets outside the classifier.
3. **Prepare independent examples locally.** For an initial rubric check, have two reviewers independently label 40 eligible decisions using only information available before the action. Include ambiguous requests. Resolve disagreements about scope. Keep source text, IDs and labels in an approved private location. A tool response alone cannot establish correctness.
4. **Separate near-duplicates before splitting.** Keep one conversation and its paraphrases together. Reserve later, unrelated examples for a final test. Use a separate representative sample to estimate real traffic coverage. Exclude test examples from prompt tuning and threshold calibration.
5. **Compare the rules to one small classifier in shadow mode.** Give each system identical permitted inputs and retain an abstain option. Report label-level precision and recall, macro-F1, abstentions, errors requiring review, p95 latency, cost per completed task and corrections. Count infrastructure failures separately. Keep the current agent in control.
6. **Test multi-step outcomes.** Add local fake tools and independent receipts. Verify both the final artifact and the sequence of attempted writes. Run empty, wrong-target, stale-evidence and forbidden-action controls. Consider reward-based training only if the simulator can compare actions against independently verifiable outcomes.

## Record each comparison

Keep an experiment manifest with code version, dataset digest, policy version, split identifier, seed, thresholds and budget. Store per-case decisions locally. Only release synthetic cases and aggregate results after review. If a solver sees the answers, retire that test split from evaluation.
