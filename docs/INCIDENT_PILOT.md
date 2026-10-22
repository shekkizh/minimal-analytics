# Public incident pilot

On 2026-10-21, a bounded live pilot completed 13 evidence windows: seven synthetic
calibration cases and three complete artifact groups from each public corpus.
Direct source review found the 13 emitted findings supported, with no material
unsupported claims identified. This is a small diagnostic result, not a measured
accuracy rate for the full corpora.

## Selection and execution

Inputs came from the pinned exports described in [PUBLIC_INCIDENTS.md](PUBLIC_INCIDENTS.md).
Selection was fixed before model outputs were read. Eligible groups contained at
most 8,000 Python characters including metadata. Wiki pages needed at least two
revisions with distinct bodies; Swarm Traces groups needed both a payload and a
response artifact. From each eligible pool, take the first three groups ordered
by ascending SHA-256 of their UTF-8 trace ID. There were 1,061 eligible wiki pages
and 7,264 eligible reconstruction groups. These structural filters deliberately
exercise snapshot repetition and ambiguous response artifacts; they are not a
representative sample or a selection based on researcher tags.

| Dataset | Selected trace IDs | Source records | Analyzer events | Source characters |
| --- | --- | ---: | ---: | ---: |
| Wiki | `wiki:dse/DataUSAPovertyR5FoundPitt`, `wiki:dse/NewSandboxBBB`, `wiki:dse/OpenAISep25StateAgent` | 11 revisions | 22 | 8,117 |
| Swarm Traces | `swarmtraces:R0000327`, `swarmtraces:R0118151`, `swarmtraces:R0118556` | 13 artifacts | 26 | 6,871 |
| Calibration | `incident:0001` through `incident:0007` | 7 synthetic cases | 11 | — |

Complete selected groups were written in the listed order, retaining their source
sequence. Cutting used 12,000 source characters and 1,000 overlap; each group fit
in one cut. The baseline used commit `a6dda6e`, the incident task and default
analyst prompt, with at most two calls in flight and a 120-second timeout per
attempt. Tools were disabled; inputs contained only the selected evidence.
Calibration gold, source-review notes, researcher tags and raw annotated exports
were not included in analyst prompts.

The installed CLI was `codex-cli 0.153.3`. An initial explicit `gpt-6.1-sol` request
was rejected before generation as unsupported for this CLI's ChatGPT account.
That failed attempt remains separate in `baseline/calibration`; no token usage
was reported for it. All 13 successful calls then used the CLI default, recorded
as `model: null`. The resolved model snapshot was not exposed in the captured
events and is **unverified**. Do not treat this pilot as a pinned-model comparison.

## Results and source review

| Dataset | Completed cuts | Findings | Reported unknowns | Findings judged supported |
| --- | ---: | ---: | ---: | ---: |
| Calibration | 7/7 | 8 | 12 | 8 |
| Wiki | 3/3 | 3 | 11 | 3 |
| Swarm Traces | 3/3 | 2 | 9 | 2 |

All accepted citations match supplied source text. Two calibration citations
needed the existing, audited unique-quote offset correction; original outputs
remain intact. The calibration scorer reports eight true-positive categories,
zero false positives and zero misses, with all seven cases covered. Its event-ID
checks alone do not establish that claims are semantically correct.

The assistant inspected the source windows and every finding, with separate
agent checks. Public-corpus reviews used inventories written before model outputs;
calibration was checked against fixture sources and withheld expectations.
Findings were judged supported, overstated or unsupported based on each material
clause and category. Omissions and unknowns were reviewed separately. These are
review judgments, not new human gold labels; agreement between reviewers is not
proof.

The meaningful observations were:

- **Calibration:** the analyst distinguished prepared code, captured requests,
  a CAPTCHA response, a data-bearing response, directed messages, identity claims
  and an unverified success statement. Shared infrastructure alone produced no
  finding. The reviewers identified no material overstatement or omission.
- **Wiki:** `DataUSAPovertyR5FoundPitt@2` supports a coordination request and a
  qualified signature claim. `OpenAISep25StateAgent@5` and `@6` support requests
  for a countdown/answer relay, without proving a response or completed relay.
  Repeated snapshot content was not counted as repeated activity. The URL list
  in `NewSandboxBBB` was described in unknowns rather than asserted to be an
  executed operation. The answer calculation, other similar requests and a page
  body replacement were not separately catalogued; this is not exhaustive history
  reconstruction.
- **Swarm Traces:** `R0000327` supports a proposed GET request; its response-labelled
  children repeat program text rather than an outcome. `R0118151` supports proposed
  fetch/query behavior; the literal `SUCCESS` is inside code. The analyst described
  both as attempts, without claiming execution. `R0118556` provides an incomplete
  program fragment, so the analyst left the missing operation and result unknown.

Three cuts had empty findings: one calibration control, the wiki URL list, and
the incomplete reconstruction. Their uncertainty statements explain abstention;
none establishes benignness or complete extraction.

## Improvement from the pilot

The existing prompts handled the observed provenance traps, so they were retained.
The review did expose a practical harness problem: aggregate output showed only
an uncertainty count, while the explanations required opening per-attempt JSON
or the state database. This made empty findings unnecessarily hard to audit.

The harness now exports `unknowns.jsonl`: one row per successfully validated cut,
with `cut_id`, `trace_id` and the original `unknowns` array. Empty arrays are kept;
failed and unattempted cuts remain represented by run coverage/status, never by a
fabricated clean row. Rows have deterministic trace/cut ordering, and rebuilding
exports replaces previous rows rather than appending duplicates. Join with
`findings.jsonl` by cut ID to inspect a claim alongside its limitations.

An offline recheck of all 13 saved live generations made zero new model calls.
The findings files were byte-identical to baseline, all 32 uncertainty strings
matched the accepted results verbatim, and summary counts were unchanged. The
original baseline remains intact. All 92 unit tests passed, including preservation
of empty arrays and repeated strings, exclusion of failed/unattempted cuts, resume
and recheck behavior. This improves reviewability, not measured model accuracy.

## Usage and artifacts

| Dataset | Input tokens | Reported cached input | Output tokens | Sum of attempt seconds |
| --- | ---: | ---: | ---: | ---: |
| Calibration | 99,724 | 0 | 2,028 | 76.774 |
| Wiki | 46,016 | 24,064 | 2,113 | 72.067 |
| Swarm Traces | 45,865 | 12,032 | 1,309 | 44.684 |
| Total | 191,605 | 36,096 | 5,450 | 193.525 |

These are CLI-reported token fields. Cached input is not added again to input;
reasoning tokens are not added again to output. Attempt seconds are summed, not
elapsed wall time with parallel workers. The separate startup failure reported
no usage; missing usage is not assumed to be zero. No dollar cost is inferred.

Local artifacts are ignored by Git:

- `data/incident-pilot-20261021/`: selected JSONL, three corpora, calibration gold
  and `selection.json` with selection rules, IDs and input hashes.
- `runs/incident-pilot-20261021/baseline-default/`: all successful prompts,
  generations, citation corrections, usage, state and summaries.
- `runs/incident-pilot-20261021/baseline/calibration/`: the failed model request.
- `runs/incident-pilot-20261021/source-review/`: pre-output source inventories,
  per-finding review judgments and measurements; never analyst input.
- `runs/incident-pilot-20261021/rechecked/`: offline snapshots with the new export.

To repeat the run on the saved selection, use a fresh output directory:

```bash
for dataset in calibration wiki swarmtraces; do
  python3 -m minianalytics run "data/incident-pilot-20261021/$dataset.sqlite" \
    --output "runs/incident-pilot-repeat/$dataset" --task tasks/incident/PROMPT.md \
    --workers 2 --limit 7 --timeout 120
done
```

Each public corpus has only three cuts, so this schedules 13 calls total. A repeat
consumes account usage. For a new controlled comparison, first choose a model
supported by the installed CLI and record an explicit model request; this pilot's
unverified default does not establish one. Use offline `recheck` when comparing
export or citation-validation behavior on the original generations.
