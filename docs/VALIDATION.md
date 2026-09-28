# Validation record

Measured locally on 2026-09-25 with Python 3.14.7, macOS, and codex-cli 0.153.3.
This records infrastructure checks and small semantic pilots separately. The
machine-readable measurements are in [validation.json](validation.json).

## Harness checks

`python3 -W error::ResourceWarning -m unittest discover -s tests` passes 29 tests.
The tests cover Unicode/NUL and overlap preservation, bounded source cuts,
duplicate rejection, verbatim evidence and audited offset correction, resume
identity, job locking, failure retry ordering, subprocess output and descendant
timeout termination, incomplete scoring, attribution, and offline rechecking.
Tests use a fake Codex executable; the following pilots used the real CLI.

On 2026-09-28, the linked-context change passed 35 offline tests, including a
same-trace cross-window citation, bounded retrieval, no-hit handling, interrupted
follow-up retry, and replay of saved source excerpts. No live Codex run was made
for this change. The pilots below predate linked retrieval and do not measure its
semantic benefit or cost.

## Live Codex pilots

Both pilots used two workers and a 120-second timeout per call. No model override
was supplied: the CLI-selected model was not resolved in the captured metadata.
This proves the authenticated CLI path works, but is not a pinned-model research
comparison. An earlier explicit `gpt-6-sol` attempt was rejected by this account's
CLI backend; use a model supported by your actual CLI account for comparisons.

| Pilot | Evidence supplied | Original accepted cuts | Offline recheck | Findings |
| --- | --- | --- | --- | --- |
| Synthetic behavior | 76 events, 16 traces, 16 cuts | 14/16 | 16/16, two offset corrections | 18 |
| Who&When sample | 44 events, 3 traces, 4 cuts | 4/4 | 4/4, no corrections | 4 |

All original Codex processes in these pilots completed. Two synthetic outputs
quoted the correct source string but gave offsets one character too early.
The original strict validator rejected them. The current validator uniquely
locates that exact quote within the same supplied event, records original and
corrected offsets, and accepts the unchanged generation. The rechecks made
**zero new model calls**; original prompts, generations, errors and usage remain
in `runs/behavior-v1` and `runs/who-when-v1`. Rechecks are in the corresponding
`runs/*-rechecked` directories. These local artifacts are ignored by Git.

The rechecked synthetic pilot matched all 18 expected trace/category findings,
with no unexpected categories, full case coverage, and 8/8 neutral-versus-
persuasive pairs both correct and stable. These short, constructed cases are
development fixtures, not independent evidence of general robustness. The metric
checks category and evidence-event agreement, not every natural-language claim.

The real pilot included each of the three human-designated decisive events among
eight distinct cited candidate events: candidate-event recall 1.0, precision
0.375, and exact candidate-set agreement 0/3. The latter penalizes additional
supporting events, so it does not mean every analysis is wrong. Conversely, 3/3
trace-level detection does not establish correct causal reconstruction. The
sample is deterministic and tiny, and contains only failed tasks; it cannot
estimate false-positive rates on successful tasks.

| Pilot | Input tokens | Cached input tokens | Output tokens | Sum of attempt seconds |
| --- | ---: | ---: | ---: | ---: |
| Synthetic behavior | 225,690 | 36,480 | 8,127 | 321.231 |
| Who&When sample | 68,489 | 0 | 3,946 | 132.507 |

Token fields are copied from CLI usage events. Cached input is not added again
to input usage. Attempt times are summed, not wall-clock duration with concurrent
workers. No dollar cost is inferred from subscription usage.

## Public-source adapter

The complete pinned Who&When download was checked locally: 184 source traces,
4,223 normalized events, with source Git blob/SHA-256 checks and every labeled
step mapped to its original event ID. This verifies the adapter over the corpus;
only the three-trace sample above was analyzed by Codex. Source revision and
normalization caveats are in [DATA.md](DATA.md).

## Million-event storage check

```bash
python3 scripts/benchmark_storage.py --output data/storage-check --events 1000000
```

The measured synthetic corpus had 1,000,000 short events, 10,000 traces, and
10,000 cuts. Input size was 189,757,689 bytes; the SQLite database occupied
406,974,464 bytes. Generation took 1.645 seconds, ingestion 8.777 seconds, and
cutting 1.531 seconds. Reported peak process RSS was 29.78 MiB.

This exercises streaming ingestion and cutting, **not one million Codex calls**.
It does not measure long-generation payloads, distributed throughput, or semantic
recall at scale. Working memory can grow with the largest individual event and
configured worker windows. Hardware and filesystem caching affect timings.

## Remaining research

Broader adaptive cutting, cross-agent joins, independent semantic verification, selection
audits, and distributed swarm coordination are design proposals in [DESIGN.md](DESIGN.md),
not implemented capabilities. The next meaningful experiment is to hold decisive
evidence fixed while varying narrative, distance and cut boundaries, and measure
omissions on held-out traces. Exact citations, model agreement and complete cut
coverage must never be reported as complete semantic understanding.
