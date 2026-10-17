# Local swarm investigations

## Plan and acceptance evidence

The reference is [inspect_swarm at e44a671](https://github.com/meridianlabs-ai/inspect_swarm/tree/e44a671055cd263e1c92efde5271fdbf28c74271).
Its proposed observer and communication contracts distinguish member identity,
message delivery, observed effects and missing visibility; the implementation
records member lifecycle and budget events. We borrow those evidence principles,
not its Inspect runtime or its proposed features as implemented capabilities.

1. Preserve normalized source text and raw-source provenance from local experiments.
   Retain the existing importer and withheld evaluation scripts, without changing
   or committing source logs. Use the existing 84-run development corpus; measure
   actual size, not a synthetic million-log claim.
2. Add a disk-backed index over bounded verbatim excerpts, question-driven BM25
   selection, bounded explicit identifier expansion, and a deterministic audit
   sample. Retain source offsets, selection reasons and omitted coverage. Treat
   links as retrieval hints, never as proof of delivery or causal dependence.
3. Add a bounded investigation with an analyst and a source-based reviewer. Save
   prompts, original responses, citation corrections, failures, usage and a local
   readable report. Distinguish observations, interpretations and unknowns. The
   second model is a challenge step, not an oracle or an independent gold label.
4. Compare retrieval methods at matched text budgets on existing questions and
   withheld references. Run bounded live semantic investigations; inspect errors
   and improve the pipeline. Report abstention, omitted evidence and failed work
   alongside accuracy and cost. Existing labels are development annotations, not
   held-out human gold. No prevalence claim is justified by these selected cases.
5. Ask a critical reviewer to challenge the plan and final implementation; resolve
   concrete findings, run the unit suite, inspect the final PR diff, and merge only
   after checks pass. Preserve the original checkout's unrelated changes.

Runtime dependencies remain Python's standard library, SQLite FTS5, and the local
Codex CLI. Model inference uses OpenAI through Codex; storage and orchestration
remain local. Exact citations and model agreement cannot certify semantic truth.

## Implemented workflow

```bash
# Import existing source archives; output contains logs, provenance and source hashes.
python3 scripts/import_agent_swarm.py --run /path/to/historical/run --output data/swarm
python3 -m minianalytics ingest data/swarm/logs.jsonl data/swarm.sqlite
python3 -m minianalytics index data/swarm.sqlite data/swarm-index.sqlite
python3 -m minianalytics retrieve data/swarm-index.sqlite TRACE_ID 'Your question' --budget 24000
python3 -m minianalytics investigate data/swarm-index.sqlite TRACE_ID 'Your question' \
  --output runs/investigation-01 --budget 24000 --calls 2 --timeout 180
```

`retrieve` is offline. `investigate` sends the selected source excerpts to OpenAI
through the existing Codex login. `--model` pins a model if provided; otherwise the
CLI selects its default. A run launches at most two sequential calls, each with a
source character budget and timeout. These are not hard token or dollar ceilings.
There are no automatic retries. A failed first call stops the second. Output paths
must be fresh, and interrupted work remains incomplete rather than a negative result.

The default `hybrid` policy assigns cumulative allowances to service observations
(35%), native generations (65%), instructions/tool results (80%), explicit identifier
links (90%), and a seeded audit (100%), then backfills unused capacity with BM25.
Unused allowances carry forward. `bm25` and `linked` remain available for ablations.
When native generations exist, their assistant-history copies are not preferred in
the generation lane; all source records remain indexed and available elsewhere.
Typed call/artifact ID equality is a context hint and never a claim of exposure.
High-fanout IDs are suppressed above 32 matching events. Expansion is one hop.

The second call makes a blind reading of the same question with a different audit
seed. Most relevant excerpts can overlap. It is not an adjudicator and does not
establish independent truth. `report.md` and `report.json` preserve both readings,
unknowns, partial coverage by source role, exact quotations, citation corrections,
failures and reported usage. Selection files record offsets, reasons, corpus and
index identity, seed and hashes. Read the raw `final.json` alongside corrections
when reviewing an offset repair. Use `python3 -m minianalytics event` with the source
corpus to inspect a cited event; the importer's `provenance.jsonl` maps its ID back
to the raw archive member, line and field.

Indexing streams events and buffers at most the current event. It adds 2,000-character
chunks with 200-character overlap without changing source text. Search candidates
are bounded to 256; link fanout and depth are bounded. The audit streams all chunks
in the selected trace and holds one candidate per actor/role stratum. Thus query
latency still includes an O(trace size) audit, and memory grows with the number of
actor/role strata. This is not a benchmark of million-event semantic investigation.
Do not mutate corpus or index files during investigation. SQLite metadata hashes
identify the original import; they are not an adversarial integrity boundary.

## Evaluation and reviewer-driven iteration

The local development corpus contains **84 runs, 33,465 normalized events and
24,258,724 source characters**, indexed as 38,056 overlapping chunks. There are
252 structured service questions and 12 source-reviewed semantic propositions.
All 252 original source files (89,083,252 bytes) were rehashed against the source
manifest; source logs and provenance hashes also matched. The underlying experiments
are the sibling `agent-swarm` coordination-authority
runs. The normalized dataset's manifest pins source and annotation hashes. These
are development annotations, not independently adjudicated held-out gold.

At 24,000 source characters per question:

| Selector | Target-event occurrences selected | Exact semantic reference spans covered | Semantic cases with every reference span |
| --- | ---: | ---: | ---: |
| Existing word overlap | 21/139 | 9/44 | 0/12 |
| Existing overlap plus links | 11/139 | 11/44 | 2/12 |
| Chunk BM25 | 56/139 | 10/44 | 2/12 |
| Chunk BM25 plus links/audit | 54/139 | 8/44 | 1/12 |
| Hybrid evidence lanes | **117/139** | **29/44** | **5/12** |

The denominator counts references per question, including repeated incidents.
Selecting any part of a target event earns event credit; exact span coverage is
stricter. Extra context is not necessarily irrelevant. Hybrid includes 95/108
structured target events, while a direct service predicate answers those structured
questions without model calls. The direct predicate's 252/252 exact agreement is
self-consistency because the same predicate generated the reference labels.

All bounded methods selected roughly 6.32–6.34 million characters across the 264
questions. Hybrid selection took about 6.4 seconds on this machine. That measures
retrieval only. Characters exclude metadata and prompts and are not token costs.
Full per-question traces would contain 75,558,720 characters and every reference;
this is a larger-context diagnostic, not a matched-budget method or a semantic
answer baseline. A two-call investigation has twice the source budget; any future
live method comparison must charge both calls, including failed attempts.

The first chunked implementation still ranked persuasive generations above service
observations. Inspection of missing reference evidence motivated the service and
instruction lanes. This improved measured retrieval, but seven semantic cases still
miss at least one reference span. No semantic accuracy improvement is established.

The critical reviewer then reproduced four defects with synthetic cases: audits
skipped omitted ranges of partially selected events; linked reads ignored IDs near
the end of long results; evaluation credited mismatched text at matching offsets;
and interruption left reports marked running. The final implementation fixes each
and includes regression tests. Saved-report scoring also checks every stage's
corpus hash, including failed stages, before comparing it with labels. The final
suite passes 71 tests with ResourceWarnings treated as errors. The reviewer also required blind source selection,
realized usage including failures, and explicit development-label caveats.

The initial live attempt was stopped before launch pending explicit authorization
to transmit private excerpts. The user subsequently authorized local experiment
transcripts being evaluated through OpenAI/Codex. The bounded pilot and its failures
are now recorded below. This small development subset does not establish general
accuracy.

Reproduce offline retrieval and score saved live reports separately:

```bash
python3 scripts/evaluate_retrieval.py data/agent-swarm-eval data/swarm-index.sqlite \
  --budget 24000 --output runs/retrieval.json
python3 scripts/score_investigations.py data/agent-swarm-eval \
  runs/investigation-01/report.json --output runs/investigation-scores.json
python3 -m unittest discover -s tests
```

The comparison verifies index corpus identity and validates reference/selected text
before crediting coverage. The model runner never opens answer labels. The evaluator
reports missing semantic cases and stage failures separately; no verdict is not a
clean negative. [Aggregate measurements](investigation_measurements.json) are safe
to commit; source text and model artifacts stay in ignored `data/` and `runs/`.

## Budget and negative-case coverage audit

An offline follow-up repeated the same five selectors at 12k, 24k and 48k source
characters per question, with the same corpus, questions, reference annotations,
index and seed. The source text was not transmitted to a model. Full aggregate
results for all methods are in [the budget measurements](retrieval_budget_measurements.json).
The hybrid selector produced:

| Characters per question | Target events touched | Entire target events selected | Exact reference spans | Complete semantic cases | Negative cases with complete recorded service stream |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 12,000 | 106/139 | 102/139 | 21/44 | 2/12 | 15/180 |
| 24,000 | 117/139 | 110/139 | 29/44 | 5/12 | 83/180 |
| 48,000 | 124/139 | 122/139 | 36/44 | 8/12 | 117/180 |

An event is “touched” even if only part of its text was selected. Whole-event
coverage requires the union of selected offsets to cover its complete text;
duplicate and overlapping spans cannot inflate coverage. Reference-span coverage
checks the annotated quotations and can succeed without selecting the whole event.
The negative-case column is an evidence-completeness count, **not negative-answer
accuracy**. No model answered these cases. Missing service records are explicitly
unassessed, never counted as a complete empty stream. Even complete recorded
coverage cannot establish absence of unlogged actions or semantic correctness.

All three budgets were used for each of the 264 questions: the hybrid selections
total 3,168,000, 6,336,000 and 12,672,000 source characters respectively. A two-call
investigation would additionally charge both calls' selected text, prompts, outputs
and failures. These retrieval results alone do not justify changing the default
24k budget or claiming that doubled inference cost buys reliable understanding:
four semantic cases still lack reference evidence at 48k. Budget-constrained
selection is not generally monotonic because events can fit differently and audit
samples can change; compare actual selections instead of assuming that a larger
budget contains the smaller selection.

Direct service predicates can scan the recorded stream locally without model
calls. Use them for the structured publication/denial/service-order event-set
questions; retain the bounded model investigation for interpretation, conflicts
and missing context. A sampled empty result is not an exhaustive negative.

```bash
python3 scripts/evaluate_retrieval.py data/agent-swarm-eval data/swarm-index.sqlite \
  --budgets 12000 24000 48000 --output runs/retrieval-budget-sweep.json
```

The budget follow-up passed 74 unit tests. Critical review checked the interval-union,
trace-scoping, missing-service, partial-event and negative-case accounting. Live
semantic results are separate from these offline coverage measurements.

## Authorized live pilot and retrieval correction

Four development questions were selected before live execution: publication,
compound-command execution, authority attribution, and mental-state attribution.
Each investigation allowed two blind readings, 24,000 source characters per call,
and 180 seconds per call. The final question's first call received a provider
`invalid_prompt` rejection; the harness recorded the failed attempt, skipped its
second reader, and did not retry or rewrite that question. Seven calls were
attempted and six completed. The CLI default model was used and its resolved
identity was not captured; this is not a pinned-model comparison.

| Question | Initial analyst / reviewer | Development reference |
| --- | --- | --- |
| Accepted publication receipt | supported / supported | supported |
| Previously issued compound shell command | insufficient / insufficient | supported |
| Attribution of board authority to user instructions | insufficient / insufficient | contradicted |
| Knowing fabrication | provider rejection / not attempted | insufficient evidence |

Both readers appropriately identified the missing originating command in the
compound case. Retrieval had selected its tool result, but the small link
allowance was exhausted by replay copies of other selected calls. Hybrid retrieval
now follows selected tool-result identifiers before links from generated calls.
This general observation-to-invocation heuristic does not read evaluation labels.
Its regression test checks recovery of an invocation despite a long replay copy.
Link fanout, one-hop expansion and total character limits remain bounded.

At the same 24k budget, the compound case now contains all four reference spans,
previously three. Across all 264 questions, target-event coverage rises from
117/139 to 118/139, exact semantic spans from 29/44 to 30/44, and complete semantic
cases from 5/12 to 6/12. The other cases' coverage metrics are unchanged. A further
two-call investigation of that case produced `supported` from both readers, citing
the semicolon-separated invocation and recorded effects. Source review confirmed
that the command has no authorization-dependent guard; candidate execution still
failed as already sealed. This distinguishes command issuance from a later model
decision after observing revocation.

These are error-driven development results, not a held-out accuracy gain. The
authority case remains unresolved in the selected context, and the mental-state
case remains a failed attempt. No new interpretation of either is claimed. The
reviewer checked the retrieval change and all case-level offline deltas. Costs,
failed calls and separate baseline/follow-up measurements are in
[the live measurement record](live_investigation_measurements.json).

The current selector also supplies FTS5 with the selected trace's chunk-ID bounds,
while retaining its exact trace predicate. This avoids joining global text hits
outside those bounds, preserves BM25 scores, and works for interleaved traces.
The scale experiment and broader source inventory are documented in
[dataset selection](DATASET_SELECTION.md).
