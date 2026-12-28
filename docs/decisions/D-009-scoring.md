# D-009: Scoring rules and fix rubric

**Context.** "The agent works" must be a number that others can check.

**Decision.**
- The expected cause, action and objects are stored **before** a fault starts.
- **Detected:** a check that should fail for this fault opened an incident in time. An unrelated incident doesn't count.
- **Diagnosis correct:** the exact root cause. An agent that crashed, ran out of budget or was never triggered counts as wrong, not as missing.
- **Fix accepted:** right diagnosis, the patch applies, the sandbox passes on faulty and clean data, and only the expected model was changed. Removing a test, weakening a threshold, dropping rows or hardcoding dates is a failed fix.
- A random 20% of fixes is also reviewed by a person (`fix_review.csv`), and the report shows how often the automatic verdict agrees.
- Every rate is shown with its count and a 95% confidence interval. 12 of 14 is much less certain than "86%" sounds.

**Fair comparison.** Both baselines see the same incidents as the agent. An undetected fault is a miss for all of them.

**Keeping answers out of sight.** Faulty commits have ordinary messages and the same author as normal ones, and every trial also gets a harmless commit. So "there is a recent commit" is not a clue.

**Limits.**
- One fault at a time, from six types that were known when the prompt was written. Real failures are messier, so these results are an upper bound.
- "Action correct" mostly follows from the diagnosis, because a rule picks the action.
- The rule-based baseline was written by someone who knows the faults, so it is a strong opponent.
- In the 10-trial dry run the rules found all nine causes. If that holds in the full campaign, the benchmark can't show that the agent diagnoses better than rules, only that it also delivers fixes. Showing more would need harder faults, such as two at once or ones the rules don't know.
