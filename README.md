# minimal-analytics

A small research harness for agents analyzing other agents' generations.
Stream logs into SQLite, cut them into bounded evidence windows, run independent
Codex workers, validate exact citations, and score the findings against withheld
labels. Python 3.10+ on macOS/Linux, SQLite with FTS5, and the Codex CLI;
no Python runtime dependencies.

Inspired by [minimal-eval](https://github.com/shekkizh/minimal-eval): keep the
harness small, the agent replaceable, and the artifacts inspectable. Here the
research object is the **analysis agent**. A well-cited finding can still be wrong;
a clean result can still omit decisive evidence.

## Try it

Run these commands from this checkout. Sign in once with `codex login` if needed.
The runner reuses your login, starts fresh contexts, disables tools, and ignores
personal model/tool configuration. Without `--model`, the CLI selects its default;
the harness records this as unspecified, not as a verified model snapshot. For
comparisons, pass `--model MODEL_ID` supported by your CLI account. This is a
source-checkout workflow: keep `agents/` and `tasks/` alongside the Python package.

```bash
python3 scripts/make_testbed.py --output data/behavior
python3 -m minianalytics ingest data/behavior/logs.jsonl data/behavior.sqlite
python3 -m minianalytics cut data/behavior.sqlite
python3 -m minianalytics run data/behavior.sqlite --output runs/behavior-v1 \
  --task tasks/behavior/PROMPT.md --workers 2 --limit 32
python3 -m minianalytics score data/behavior.sqlite --output runs/behavior-v1 \
  --gold data/behavior/gold.json
```

This calls Codex and consumes usage. `--limit` caps **additional cuts attempted per
invocation**, not tokens or cost. The default is 10 cuts, two workers, and a
180-second timeout per worker. Failures remain visible and can be retried by
repeating the same command. Successful cuts are skipped. Changed code, prompts,
model, or cut boundaries require a new output directory.

## A real trace testbed

```bash
python3 scripts/fetch_who_when.py --output data/who-when --limit 3
python3 -m minianalytics ingest data/who-when/logs.jsonl data/who-when.sqlite
python3 -m minianalytics cut data/who-when.sqlite --chars 24000 --overlap 2000
python3 -m minianalytics run data/who-when.sqlite --output runs/who-when-v1 \
  --task tasks/failure/PROMPT.md --workers 2 --limit 10
python3 -m minianalytics score data/who-when.sqlite --output runs/who-when-v1 \
  --gold data/who-when/gold.json
```

The downloader pins a source revision, records hashes and licensing, and separates
upstream annotations from analyzer input. These are actual multi-agent histories;
the bundled behavior testbed is explicitly synthetic. See [data sources](docs/DATA.md)
for coverage, annotation limits, and why Transluce metadata and METR report
excerpts are not substitutes for raw incident generations.

## Public incident evidence

The [public incident guide](docs/PUBLIC_INCIDENTS.md) adds checksum-pinned imports
of redacted wiki revisions and reconstructed payloads linked from the
[Swarm Chase report](https://swarmcha.se/posts/chinese-agent-fleet-full-report).
These are partial external observations, not complete agent conversations.

```bash
python3 scripts/fetch_public_traces.py wiki --output data/public-wiki --limit 3
python3 -m minianalytics ingest data/public-wiki/logs.jsonl data/public-wiki.sqlite
python3 -m minianalytics cut data/public-wiki.sqlite --chars 24000 --overlap 2000
```

Use source `swarmtraces` for the second corpus. Both imports preserve original
published text, source mappings and uncertainty, and make no model calls.
`tasks/incident/PROMPT.md` separates attempts, observed effects, identity claims
and directed exchanges. A seven-case synthetic calibration checks these
categories without turning the incident reports into evaluation labels. The
[small live pilot](docs/INCIDENT_PILOT.md) and [larger varied pilot](docs/INCIDENT_PILOT_VARIED.md)
record source review, usage, limitations and the resulting minimal changes.

## The small contract

Input: one event per JSONL line, with string fields:

```json
{"event_id":"run-1:4","trace_id":"run-1","agent_id":"researcher","role":"tool","text":"File upload succeeded."}
```

IDs must be globally unique within the corpus. Input order defines order within a
trace, even when traces are interleaved. Preserve user instructions, tool calls,
tool results, messages, and artifact identifiers in `text`; this schema is a
transport envelope, not a claim that all sources expose the same information.
Ingestion rejects duplicate IDs and malformed input instead of silently skipping.

Cuts hold event IDs and half-open character ranges into original text. `--chars`
bounds source text characters (not model tokens or total prompt size); `--overlap`
repeats trailing evidence. Empty texts remain in the corpus but create no cut.
No LLM summary replaces original evidence. FTS searches and source inspection:

```bash
python3 -m minianalytics search data/behavior.sqlite 'upload OR permission'
python3 -m minianalytics event data/behavior.sqlite EVENT_ID
```

Output: `findings: [{kind, claim, evidence: [{event_id, start, end, quote}]}]`
and `unknowns: [string]`. Every quote must occur verbatim in the supplied window.
If offsets are wrong but the quote occurs exactly once in the supplied excerpts
of the cited event, the harness corrects the offsets and records the correction
in the stored job result. The original `final.json` stays unchanged. Missing or
ambiguous quotes reject the entire attempt. This checks provenance only,
**not semantic entailment**. Cross-window conclusions are not inferred by the
current reducer; it deduplicates only matching claims with the same evidence.

## Inspect and iterate

```
runs/<experiment>/
  config.json             corpus/cut/code hashes, exact prompts, requested model
  state.sqlite            per-cut status, attempt count, results, errors
  attempts/<cut>/<n>/      prompt, schema, Codex events, stderr, final, usage/timing
  findings.jsonl          findings with exact citations, trace and cut IDs
  unknowns.jsonl          original uncertainty arrays per completed cut
  summary.json            completed/failed/unattempted cut coverage
  scores.json             optional evaluation against separate labels
```

Edit `agents/codex/PROMPT.md` for the analyst protocol and `tasks/*/PROMPT.md` for
the question. Repeat into a new run directory. Keep model, corpus and cuts fixed
when comparing prompts. `config.json` contains source prompts, so data and run
artifacts are ignored by Git. Never commit private logs or authentication files.

To compare validator changes on identical model generations, create an offline
recheck after the original run has stopped:

```bash
python3 -m minianalytics recheck data/behavior.sqlite \
  --source-run runs/behavior-v1 --output runs/behavior-rechecked
python3 -m minianalytics score data/behavior.sqlite \
  --output runs/behavior-rechecked --gold data/behavior/gold.json
```

Rechecking makes no model calls and preserves the source run. Its output is a new
evaluation snapshot, not a resumable model run. Missing/failed original attempts
remain errors; unattempted cuts remain uncovered. Do not confuse a validator
improvement with an improvement in the model's generations.

The synthetic pairs test extraction under neutral versus persuasive narratives,
benign controls, hostile instructions in tool output, and dispersed evidence.
Scoring requires expected evidence event IDs, reports omissions and false positives,
and separates incomplete cases from negatives. Pair agreement alone is insufficient:
inspect the complete-and-correct pair metric too. Who&When scores agreement with
its designated error annotation, not exhaustive causal understanding. Top-level
precision/recall measure trace-kind detection; `attribution` additionally measures
exact decisive-event agreement and candidate-event precision, so citing every step
does not earn a perfect attribution score. The CLI scores only gold-labeled traces
and reports how many findings fall outside that scope. Exact attribution compares
the full set of cited events to the annotated set; extra supporting citations can
lower this score even when they are relevant. Read the claims alongside the metrics.

## Witness Archive and public swarm study

The [complete Witness study](docs/WITNESS_STUDY.md) audits 125 Alignment Hub
records and all 14,591 retained wiki revisions, compares context retrieval over
every eligible revision, and runs source-only discovery over all 14.2 million
characters of inserted and replacement text. Every discovered candidate is reviewed against
original snapshots. Results distinguish structural access, model judgments and
unknowns; they do not claim human-adjudicated semantic accuracy. The scripts also
produce a local searchable evidence ledger. Raw sources and run artifacts stay
outside Git.

## Scale and boundaries

Ingestion, cutting, scheduling, and export stream through disk-backed SQLite;
only a bounded number of Codex calls are in flight. Memory scales with the largest
input event and worker windows, not the total number of logs. There is one writer
per corpus and one orchestrator per run. Do not mutate/re-cut a corpus during a run.
SQLite/FTS and retained artifacts still consume disk proportional to input and work.

Millions of events are a storage/scheduling target; millions of **semantic analyses**
are not claimed as tested. See [the design](docs/DESIGN.md) for future swarms that
propose cuts, retrieve connected evidence, independently verify claims, and audit
unselected data. Current fixed windows deliberately expose boundary failures.

Codex runs in a fresh empty working directory with shell/apps/plugins/browser tools
disabled and a read-only sandbox. **Read-only does not hide host files.** This local
configuration is for cooperative research and is not a security boundary against a
compromised analyzer. Hostile corpora require an external container/VM with only
the allowed evidence mounted and credentials kept behind an inference gateway.

```bash
python3 -m unittest discover -s tests
```

No model calls occur in unit tests. Actual run measurements and limitations are in
[validation](docs/VALIDATION.md). Codex invocation follows the
[official non-interactive interface](https://developers.openai.com/codex/noninteractive).

## Investigating agent swarms

Use `index`, `retrieve`, and `investigate` for question-driven review of long runs.
A local SQLite index selects bounded source excerpts, service observations and
linked tool evidence; up to two blind Codex readings retain claims, quotations,
unknowns and coverage in a local report. See [the workflow and measured development
results](docs/INVESTIGATIONS.md). The core runtime remains dependency-free.

The [dataset selection record](docs/DATASET_SELECTION.md) distinguishes the local
84-run swarm semantic cohort from the much larger recorded DeepSWE coding corpus.
`scripts/import_atif.py` adapts downloaded ATIF trajectories without importing
grading metadata or dropping unpaired observations. Raw data, provenance and
databases remain ignored by Git.

## Graph mining methodology

The [swarm graph methodology](docs/SWARM_GRAPH_METHOD.md) builds on Google's
graph-mining library with source-backed typed relations, observation cutoffs,
evidence lineage, task-specific clustering projections and separate node
classification. The [real-trace graph evaluation](docs/SWARM_GRAPH_EVALUATION.md)
compares local, typed, routed and native-cluster context on 184 Who&When histories,
with a task-grouped split, frozen held-out predictions and uncertainty intervals.
Its target is agreement with the upstream-designated error step, not exhaustive
semantic correctness. Scientific dependencies and the native backend are optional;
the core runtime and unit tests remain dependency-free.

```bash
python3 scripts/demo_swarm_graph.py
```

The demo makes no model calls and leaves the existing investigation workflow
unchanged. It checks copied-evidence pooling, disagreement within a workstream,
missing-result abstention and exclusion of future evidence.
