# D-008: Local PR mode for campaigns

**Context.** A 100-trial campaign produces dozens of fixes. Opening each as a real pull request would flood the repository, and a network problem at GitHub would count as an agent failure.

**Decision.** `PR_MODE=local` writes the same patch and PR text to files. `PR_MODE=github` opens a real pull request and is only used for demos.

**Consequences.**
- Both modes share all code up to the last step, so a local result says how the real one would look.
- GitHub mode applies the edits to the file as it is on GitHub. If that file differs from the running pipeline, it stops instead of opening a wrong PR.
- The token should be fine-grained and limited to this repository (contents and pull requests).
