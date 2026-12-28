# D-004: Append-only raw, without event-level dedup

**Context.** "Duplicate" can mean two different things:
1. We read the same Kafka message twice, for example after a consumer crash. That is our own artefact.
2. The same event was published twice. That is a fact about the source.

**Options.** (a) Make `event_id` unique in raw. (b) Make only the Kafka position unique and keep everything received.

**Decision.** (b). Raw is unique on `(kafka_topic, kafka_partition, kafka_offset)`. `event_id` is deliberately not unique.

**Consequences.**
- Crashes and re-reads never add rows.
- Source duplicates stay visible, so dbt's `unique` test can catch them and the agent can diagnose them. Dedup in raw would hide the `duplicate_events` fault.
- Everything downstream must handle duplicates.
- **Watch out:** deleting only the Redpanda volume restarts offsets at 0. New messages then reuse positions that raw already holds and are silently skipped. Reset both volumes together (`docker compose --profile core down -v`). The symptom is `already_loaded` climbing in the consumer log.
