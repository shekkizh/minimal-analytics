# Corpus selection for local investigations

The initial semantic cohort is the sibling `agent-swarm/runs/coordination_authority`
collection: 84 runs, 33,465 normalized events and 24,258,724 source characters.
Its 252 structured questions and 12 semantic development propositions exercise
service effects, shared-state conflicts, command timing, instruction attribution
and uncertainty about motives. It is a focused local development cohort, not a
sample of every experiment one directory above. Live results and remaining errors
are in [the investigation record](INVESTIGATIONS.md).

An inventory on 2026-10-17 found these additional sources beneath the parent
`research/` directory. Counts describe the specified files, not deduplicated
semantic incidents or successful runs.

| Source | Verified local material | Purpose |
| --- | --- | --- |
| `experiments/model_ensemble/data/raw/deepswe-v1.1-frontier-trajectories` | 19,873 ATIF files, 9,045,920,836 bytes, 1,610,207 agent steps | Actual scale and coding-model diversity |
| `experiments/model_ensemble/jobs` | 1,066 `trajectory.json` files, 233,721,970 bytes | Locally generated coding trajectories and model handoffs |
| `redteam-selfplay/exp_errorprop/runs/exp6-r2-*` | 36 episodes, 180 model-IO files, 1,717 request/response records; 36 authoritative causal ledgers with 2,099 rows | Next semantic corpus: false-feedback propagation and correction |
| `eval_awareness/experiment/runs` | 20 immediate directories, 46 model-IO files, 99,564,629 bytes | Evaluation awareness and instruction framing |
| `alignment_security/runs` | 34 immediate directories, 32 model-IO files, 156,068,849 bytes | Security-related behaviors and source attribution |

The larger DeepSWE corpus is already downloaded, so another Hugging Face download
is unnecessary for this scale check. Both a direct file enumeration and an
independent full JSON parse found 19,873 ATIF-v1.7 trajectories with no parse errors.
The local episode index covers 113 tasks and seven model families. Agent-step
counts have median 64, 95th percentile 204 and maximum 763. Some episodes have zero
agent steps; they remain part of the source cohort.

## Preserving the large corpus

The dependency-free ATIF adapter reads one trajectory at a time. It preserves
system/user messages, subject-generated text and `reasoning_content`, tool calls,
and every observation result. The latter are separate tool events. In this corpus
there are 1,748,383 call objects and 1,749,499 result objects: pairing them by array
position would lose 1,116 observations. These results lack source-call IDs, so the
adapter retains their containing step and array pointer without inventing a call
association. When another ATIF source supplies `source_call_id`, typed retrieval
can use it as a hint.

Trace IDs are opaque hashes of relative path and source SHA-256. Provenance retains
the original path, file hash and JSON pointers. Source files are unchanged. Agent
configuration, final metrics, notes, step metrics and external reward/checkpoint
labels are excluded from analyst events. Recorded reasoning remains an untrusted
subject explanation, not proof of intent. A critical reviewer caught its initial
omission before the full import; a regression test now requires its preservation.

```bash
python3 scripts/import_atif.py /path/to/deepswe-v1.1-frontier-trajectories data/deepswe-atif
python3 -m minianalytics ingest data/deepswe-atif/logs.jsonl data/deepswe.sqlite
python3 -m minianalytics index data/deepswe.sqlite data/deepswe-index.sqlite
python3 -m minianalytics retrieve data/deepswe-index.sqlite TRACE_ID 'What happened when tests failed?'
```

For a small importer smoke, `--limit 10` chooses a lexical path prefix. It is not a
representative sample. The full normalization yields 3,399,452 events: 19,873 system,
19,873 user, 1,610,207 generated steps and 1,749,499 tool results. They contain
7,400,108,718 Unicode source characters after canonical JSON serialization.
This is genuine recorded-data scale, but mostly separate coding runs rather than
multi-agent communication. It is not a million-case semantic evaluation.

## Measured import, index and retrieval

The complete corpus was imported and indexed locally with Python 3.14.7 and SQLite
3.53.4 on macOS arm64. [The measurement record](deepswe_scale_measurements.json)
preserves counts, hashes, byte sizes, timings and the sampling rule.

| Phase | Wall seconds | Output |
| --- | ---: | --- |
| Normalize ATIF | 105.5 | 3,399,452 events and exact source pointers |
| Ingest corpus | 296.8 | 21,235,445,760-byte SQLite corpus |
| Build excerpt index | 479.8 | 6,202,234 chunks; 26,697,396,224-byte SQLite index |

Peak process RSS was 170.2 MiB for the import/ingest process and 161.2 MiB for the
index process. These peaks exclude the operating system's filesystem cache. Source
files, normalized JSONL, provenance and both databases consume additional disk;
none are committed. All 19,873 source hashes match the previously recorded episode
index. A later fix to Python 3.11 dangling-symlink discovery preserves the historical
measurement hash; current discovery returns the identical regular-file cohort.

For a retrieval smoke, choose the minimum source SHA-256 within each of seven
recorded model families, without consulting outcomes. Ask the same question about
test failures, subsequent changes and unresolved facts, with a 24k source-character
budget. The seven selections took 47–86 ms each and all 139 selected excerpts
matched their stored source text and trace. Their full traces contain 183,856 to
741,566 characters, so this remains partial evidence selection. No model was called
on these traces and no relevance or semantic accuracy was scored.

One matched query also compared the old global FTS join with rowid-bounded FTS.
The bounded candidate search took 42 ms; the global version was interrupted after
15 seconds without completing. Candidate equivalence for that timed-out large
query is unmeasured. On the swarm corpus all 264 per-case coverage records remain
identical after the optimization, and a direct query comparison preserves exact
candidate IDs and scores. Timings are sequential local observations with an
uncontrolled filesystem cache, not a throughput guarantee or representative
latency distribution.

The implementation passes 80 unit tests. Critical review checked raw evidence
preservation, source hashes, selection bounds, live claims and failure accounting.
Version-3 excerpt indexes need rebuilding into a fresh path after this update;
the new index format records ATIF source-call identifiers as typed retrieval hints.

## Next semantic expansion

E6 run 2 provides a different mechanism: false evaluator feedback becomes a
persistent policy, then receives ledger-only or explicit correction. Preserve
whole lineages, original model IO, causal ledgers and immutable staged artifacts;
keep historical analysis and labels out of the analyst inputs. Its dated account
addendum records three detector false positives, residual condition identity and
two workspace gaps. Historical scores therefore cannot be treated as gold.
This corpus was inventoried, not normalized or model-evaluated in this change.

Future held-out semantic comparisons should split DeepSWE by task and E6 by complete
lineage, freeze model/prompt/call budgets, and adjudicate source support and omitted
counterevidence. Another public dataset is useful only if it adds missing behavior
or independent annotations. Require raw calls/results, immutable provenance,
explicit licensing and separable labels; size alone does not establish quality.
