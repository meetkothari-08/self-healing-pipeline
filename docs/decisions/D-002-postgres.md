# D-002: Postgres as the warehouse

**Context.** We need to store semi-structured events, run dbt, and let an AI agent query data without being able to change it.

**Options.** (a) Postgres. (b) DuckDB. (c) A cloud warehouse.

**Decision.** Postgres 16.

**Consequences.**
- `jsonb` keeps each event whole, so a renamed field is still visible in raw instead of being lost while loading.
- Roles let the database itself enforce the agent's limits (`infra/postgres/init/40_grants.sql`). DuckDB has no comparable user permissions.
- Several processes can write at once, which DuckDB's single-writer files don't suit.
- It is a row store, so large scans are slower than in a columnar warehouse. At about 30 events/s with 7-day retention that is acceptable.
