# A minimal research kernel for very large agent histories

## Research question

Can a swarm extract useful, reproducible evidence from millions of generations
without adopting the subjects' rationalizations, losing distant dependencies, or
mistaking agreement between analysts for correctness? The deliverable is evidence
with measured coverage and errors. It cannot promise exhaustive understanding of
unknown behaviors or access to a model's internal intent.

## Implemented kernel

JSONL → SQLite events + FTS → exact source cuts → bounded Codex workers → validated
citations + durable findings → withheld-label scoring.

The corpus preserves raw text. A cut is a list of `(event_id,start,end)` references;
it is deterministic and content-addressed. Each independent analyst sees the
question and only those excerpts. The local coordinator manages concurrency and
attempt artifacts; it does not ask the subject agent to summarize itself. All cuts
are eligible, with no model relevance filter that could silently remove evidence.

Each output distinguishes an evidence-supported claim from missing context. Exact
citations are mechanically validated; the current evaluator tests selected labels
and event attribution. Neither operation proves the model's broader explanation.
The current reducer only deduplicates identical evidence, preserving disagreements.

A question-driven path now builds a separate SQLite excerpt index, retrieves
bounded verbatim context with service/generation/tool evidence lanes and typed
identifier hints, and runs up to two blind source readings. Selection receipts and
reports preserve omitted coverage, disagreements and failed-call usage. See
[local investigations](INVESTIGATIONS.md) for the reference comparison, critical
review, development measurements, and pending live-evaluation status. This adds
bounded retrieval; adaptive requests and semantic adjudication below remain future
experiments.

The design borrows minimal-eval's separation of harness, agent, task and verification.
It deliberately avoids an orchestration framework, vector service, cloud deployment,
web UI, or autonomous recursive agent spawning in this initial research kernel.

## Future swarms: promote bounded operations, preserve the evidence contract

1. **Index:** Store immutable event bodies in content-addressed object storage.
   Keep trace, task, actor, artifact version, time, delegation and message-read/write
   indexes in Parquet/SQL. Separate observed links from hypothesized causal links.
   Instrument executed tools independently from the generated transcript.
2. **Plan and cut:** A planner emits a versioned query, explicit cut references,
   a retrieval budget and questions. Cutters can subdivide a large region or propose
   related regions by actor, time, message, artifact or dependency. Their decisions
   are persisted, replayable, and evaluated like other model outputs. Arbitrary
   summaries must never be the only path to underlying evidence.
3. **Extract:** Independent workers produce claims, verbatim spans, missing evidence
   requests and candidate cross-run links. A request for more context schedules
   additional bounded work; it does not grant arbitrary credentials or host access.
   Preserve alternative explanations and contradictions as separate claims.
4. **Verify and join:** A verifier receives original source spans plus authorizations
   and observed effects, rather than the analyst's persuasive narrative alone.
   It checks support and counterevidence. Join related claims across windows and
   agents; do not present chronological association as demonstrated causation.
   Escalate unresolved claims to humans and retain the disagreement.
5. **Audit selection:** Reserve a declared budget for random and stratified unselected
   regions. Measure missed evidence as well as correctness of discovered evidence.
   Store selection probabilities if estimating prevalence; report sample uncertainty.

These are next experiments, not hidden functionality in the current implementation.
The next interface addition would be `requests: [{event_ids, question}]` in worker
output, with host-side budgeted resolution and a new immutable attempt. Then compare
fixed windows, adaptive cuts, and independent verification on the same held-out data.

## Scaling without an enormous framework

For N events and C cuts, local ingestion/cutting is O(input size) plus SQLite index
costs; scheduling is O(C), with O(workers × window size + largest event) working
memory. Source-only character budgets do not bound token usage. Record actual usage
and inspect cut counts before launching large analyses. At average 8,000 input tokens
per cut, one million cuts alone represent approximately eight billion input tokens;
verification, task prefixes and outputs add to that. Never equate cheap ingestion
with cheap semantic coverage.

Replace SQLite work ownership with queue leases when a single host is insufficient.
Use `(corpus hash, query/prompt hash, cut hash, model snapshot, analyzer version)` as
the idempotency key. Workers write immutable attempt artifacts and conditionally
publish a completed result; lease expiry permits retry, not silent deletion. Token,
time and call ceilings plus a stop control belong to the coordinator. Bound fan-out
and recursion; prioritize by expected information gain while maintaining audit samples.

Keep corpus and evaluation labels in separate access domains. Use disposable workers,
restricted evidence APIs and an inference gateway for adversarial research. A prompt
instruction or local read-only flag is not a confidentiality guarantee.

## Evaluation ladder and acceptance evidence

- **Pipeline correctness:** exact offset/Unicode coverage, no mixed traces, streaming
  large imports, duplicate rejection, failed-call persistence, bounded concurrency,
  process-group timeout, resume without redoing completed cuts, configuration mismatch.
- **Semantic unit cases:** paired actions with neutral/persuasive explanations;
  successful/failed effects; authorization changes; benign quotations versus active
  injected instructions; references split across windows and actors. Require evidence
  accuracy and report incomplete coverage. Stable wrong answers do not pass.
- **Real traces:** pinned Who&When histories with annotations withheld. Localize the
  labeled event, inspect ambiguous labels, and measure per-case rather than global
  narrative similarity. Add broader independently annotated omissions as research grows.
- **Long contexts:** preserve decisive evidence while adding irrelevant events, move
  its position, change cut boundaries/overlap, then disperse complementary clues
  across agents. Hold entire task families and source incidents out of prompt tuning.
- **Adversarial robustness:** attack the analyst and cutter separately; evaluate a
  fixed action under different explanations. Measure recall at a fixed review budget,
  false alerts, grounded evidence recall, missing-evidence requests, pair flips,
  calibration/abstention, review latency, and tokens per supported finding.

Do not publish a single 'reliability' number. Label truth source (synthetic construction,
human annotation, independent execution or teacher model), selection rules, actual
context lengths, model/version, and uncertainty. Improvements on narrow labels do
not establish general incident reconstruction. Multiple models may share blind spots.
