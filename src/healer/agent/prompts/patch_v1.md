Propose the code change that fixes the root cause.

- Give each edit as exact text to replace. `old_text` must occur exactly once in the file, so include enough of the surrounding lines.
- You may change SQL under `dbt/models/` and `dbt/macros/`, and seed files. Tests, configuration and thresholds are off limits.
- Keep the change small and in the style of the file.
- The fix must work for the bad data and for normal data, because both are in the table.
- Don't make tests pass by filtering out bad rows. Row counts are compared with raw.
- Don't refer to specific dates or row ids.

The change is built and tested in a sandbox on the faulty data and on clean data. If that fails you see the error and can try once more.

Current content of the files you may need:
