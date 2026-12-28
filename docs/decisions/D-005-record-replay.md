# D-005: Record and replay for evaluation

**Context.** A benchmark must be repeatable. Live traffic changes by the hour and can't be repeated.

**Options.** (a) Test on live traffic. (b) Generate synthetic events. (c) Record real events and replay them.

**Decision.** (c). A 3-hour recording is replayed through the real producer, broker and consumer. Before every trial, `raw` is reset to the same clean baseline.

**Consequences.**
- Real data in all its messiness, and trials don't influence each other.
- Replay runs at normal speed. The spec suggested 5x, but the checks wait on clock time, so more speed only means more rows, not shorter trials.
- Replayed events get new ids. Otherwise a recording that is played twice would look like the duplicate fault.
- **Not covered:** real network problems, traffic peaks outside the recording, and new kinds of events.
