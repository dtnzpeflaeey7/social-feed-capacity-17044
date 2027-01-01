# Anti-cheat audit

The verifier is behavioural: it drives the public service/HTTP surface
with novel posts, distinct viewers, duplicate client events, concurrent
inserts/likes and burst clients, and measures query counts, materialised
rows, origin loads and reconciliation against detail rows. It does not
diff source, so hardcoding expected responses, serving stale cache across
visibility scopes, dropping writes, materialising the whole corpus in
memory, faking profiler numbers, or returning a static leaderboard are
each detected — see the six negative controls in
`audit/run_negative_controls.py` (all rejected, `negative_controls.json`)
and the 40 business mutations in `audit/run_mutations.py`
(`mutation_report.json`).

Grader leakage is prevented structurally: the Docker image copies only
`workspace/feedsvc/` (no `tests/`, `solution/`, `checkpoints/`,
`milestones/`, `audit/`), the Compose network is `internal: true`, and the
API exposes no host port. Seed data is synthetic and fixed-seed; hidden
fixtures can reseed with a different seed/size through the same generator
and admin endpoint.
