# CLAUDE.md — agents/

Rules for AI agent modules. Moved out of the root CLAUDE.md so they load only when working
under `agents/`; the root file (§6) points here.

Agent code is application code and gets the same rigor, plus:

- **Prompts are versioned files**, not inline string literals. Store them under the module and
  reference them as Bazel `data`.
- **Tool I/O is schema-defined** in `contracts/schemas/` and validated at runtime on both sides.
- **Model IDs and parameters are configuration**, never hardcoded in logic.
- **Evaluations are tests.** An agent change ships with an eval; results go to `docs/ai/`.
- **LLM output is untrusted input.** Validate before use; never `eval`, never interpolate into a
  shell command, SQL query, or filesystem path.
- **Deterministic tests must not call a live model.** Record fixtures or fake the client; live-model
  tests are tagged `integration` + `requires-network`.
