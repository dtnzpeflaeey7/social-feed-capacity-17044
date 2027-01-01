# Verification

## Offline (no containers)

```sh
python3 -m unittest discover -s tests -v        # baseline: FAILS (nop)
git apply solution/reference.patch
python3 -m unittest discover -s tests -v        # reference: 100% pass, 0 skipped
git checkout -- workspace
git apply solution/alt_impl.patch
python3 -m unittest discover -s tests -v        # alt: 100% pass, 0 skipped
```

## Live stack

```sh
docker compose up --build -d
docker compose exec api sh -c \
  'REQUIRE_LIVE_INFRA=1 FEED_API_URL=http://127.0.0.1:8080 python3 -m unittest discover -s tests -v'
```

The API has no host port binding; live checks run inside the isolated
Compose network and assert PostgreSQL/Redis backing, seeding, pagination
stability under inserts, and leaderboard shape. With
`REQUIRE_LIVE_INFRA=1` the live test fails rather than skips when the stack
is unreachable, so a green run has zero skipped tests.

## Full audit

```sh
python3 audit/verify_all.py            # static + nop/ref/alt + controls + mutations
python3 audit/run_mutations.py         # 40 business mutations, kill rate
python3 audit/run_negative_controls.py # 6 cheat strategies, all rejected
```

`audit/verify_all.py` works in disposable copies and writes nothing into
the repository tree. Stored results: `audit/mutation_report.json`,
`audit/negative_controls.json`, `audit/SHA256SUMS`.
