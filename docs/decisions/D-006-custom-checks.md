# D-006: Custom checks plus dbt tests instead of a framework

**Context.** The pipeline needs checks on raw (volume, freshness, schema, nulls) and on models (uniqueness, relationships).

**Options.** (a) Great Expectations or Soda. (b) Custom Python checks plus dbt tests.

**Decision.** (b). Most raw checks compare a recent window with recent history. That is about 20 lines of SQL each, and every failure must become an incident with observed and expected values.

**Consequences.**
- One result format for all checks, so incidents, dashboard and agent treat dbt tests and Python checks the same.
- Every line can be explained, but there is no ready-made library of checks.
- The bot-share check watches the finished mart, not staging. That way it also catches wrong SQL that no dbt test notices.
- Thresholds were set from the 3-hour recording. They may need tuning for nights, weekends and unusual news days.
