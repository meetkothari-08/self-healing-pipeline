# D-001: Redpanda instead of Apache Kafka

**Context.** The pipeline needs a durable buffer between the Wikipedia stream and Postgres, on a 16 GB laptop.

**Options.** (a) Apache Kafka. (b) Redpanda. (c) No broker: write straight to Postgres.

**Decision.** Redpanda, single node, 1 core and 1 GB. It speaks the Kafka protocol, so the code uses the standard `confluent-kafka` client and would work against real Kafka by changing the address.

**Consequences.**
- One container with a hard memory cap and no JVM to tune.
- With a broker, Postgres can be down without losing events (up to the 24 h retention), and messages can be re-read after a bug.
- One node means no replication: losing its disk loses the unread buffer. Fine here, not in production.
