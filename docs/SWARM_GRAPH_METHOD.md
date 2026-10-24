# Graph mining for agent-swarm analytics

## Contribution and evidence status

Use a **source-backed, temporal, typed graph** to distinguish collaboration,
information flow and evidence dependence, then derive a different projection for
each analytical question. Cluster episodes and workstreams; classify individual
events and episode outcomes separately. A cluster identifier is not a diagnosis.

The proposed improvement is a representation and evaluation methodology around
existing graph algorithms. It is not a claim of a novel clustering algorithm,
causal discovery from transcripts, or demonstrated superiority on held-out swarms.
This document supplies a research protocol and a small executable reference for
projection, repeated-evidence control and abstention. A subsequent
[real-trace evaluation](SWARM_GRAPH_EVALUATION.md) implements a narrower study:
retrospective designated-step localization on 184 Who&When traces, using typed
context and actual native Google clustering. It does not validate the full
semantic extraction, evidence-lineage or causal-classification proposal below.

This is a synthesis of established ideas, adapted to swarm evidence:
[W3C PROV-DM](https://www.w3.org/TR/2013/REC-prov-dm-20130430/) distinguishes
generation, usage, derivation and quotation;
[Temporal Graph Networks](https://arxiv.org/abs/2006.10637) warns against using an
interaction to update memory before predicting that interaction;
[R-GCN](https://arxiv.org/abs/1703.06103) provides relation-aware entity
classification; and [Beyond Homophily](https://arxiv.org/abs/2006.11468) studies
classification when neighboring nodes have different labels. None establishes
the proposed swarm-specific gains. The contribution to test is their combination
with source availability, evidence dependence and analytical-task evaluation.

This repository already shows why more connectivity is not automatically useful.
On its 84-run development cohort, word overlap plus identifier links selected
11/139 target-event occurrences, versus 21/139 without links at the same 24k
character budget. Later evidence lanes and invocation prioritization reached
118/139, 30/44 exact semantic spans and 6/12 complete semantic cases. Those are
retrieval/development results, not semantic accuracy or results of this proposal.
See [the measured investigation record](INVESTIGATIONS.md) and
[actual corpus sizes and source limitations](DATASET_SELECTION.md).

## What to reuse from Google's library

Inspection is pinned to
[`google/graph-mining@dca52ed`](https://github.com/google/graph-mining/tree/dca52ed1c35ca530d11ea7f76b0bf74634cdeb5c).
The repository was archived when checked on 2026-10-22. Its
[README](https://github.com/google/graph-mining/blob/dca52ed1c35ca530d11ea7f76b0bf74634cdeb5c/README.md)
describes a broader team mission including node classification; that does not
make these clustering APIs a ready-made transcript classifier.

| Component | Use in this study | Constraint that affects the experiment |
| --- | --- | --- |
| [Parallel correlation clustering](https://github.com/google/graph-mining/blob/dca52ed1c35ca530d11ea7f76b0bf74634cdeb5c/in_memory/clustering/correlation/correlation.proto) | Weighted workstream partition baseline | Undirected input. Positive resolution penalizes absent pairs; missing telemetry is not evidence that two events are unrelated. Inspect the adjusted signed objective and record resolution/offset. |
| [ParHAC / TeraHAC](https://github.com/google/graph-mining/blob/dca52ed1c35ca530d11ea7f76b0bf74634cdeb5c/in_memory/clustering/config.proto) | Event → episode → workstream hierarchy | Approximation guarantees concern the graph objective, not semantic correctness. The repository's TeraHAC implementation is shared-memory, unlike the distributed paper. |
| [Affinity clustering](https://github.com/google/graph-mining/blob/dca52ed1c35ca530d11ea7f76b0bf74634cdeb5c/in_memory/clustering/affinity/affinity.proto) | Sparse hierarchical baseline | Aggregation choice matters: average similarity over all cross-cluster pairs treats sparsification differently from averaging retained edges. |
| [Clique aggregator](https://github.com/google/graph-mining/blob/dca52ed1c35ca530d11ea7f76b0bf74634cdeb5c/in_memory/clustering/clique_aggregator/clique_aggregator.h) | Overlapping collaboration-group baseline | Overlap already exists upstream; this implementation takes an unweighted graph. Thresholding confidence is an explicit, lossy adapter choice. |
| [Dynamic HAC](https://github.com/google/graph-mining/blob/dca52ed1c35ca530d11ea7f76b0bf74634cdeb5c/in_memory/clustering/dynamic/hac/hac.h) | Append-only events and rolling-window experiment | Public updates insert new nodes with edges or remove nodes; arbitrary revision of existing edges is not a public update primitive. Late evidence may require a rebuild. |

Keep the canonical graph directed. Directed containers exist upstream, but the
chosen correlation/HAC interfaces have their own constraints. In particular,
[`GbbsGraph` import](https://github.com/google/graph-mining/blob/dca52ed1c35ca530d11ea7f76b0bf74634cdeb5c/in_memory/clustering/gbbs_graph.h)
does not create reverse edges: supply symmetric adjacency explicitly and save
the integer-ID-to-source-ID map. Test isolates, float conversion and weights.
The [generic parallel correlation implementation](https://github.com/google/graph-mining/blob/dca52ed1c35ca530d11ea7f76b0bf74634cdeb5c/in_memory/clustering/correlation/parallel_correlation.cc#L598)
initializes node weights to one;
do not assume its configuration alone implements custom exposure weights.

Build the C++/Bazel backend separately and optionally. The analytics harness
remains dependency-free. Record upstream commit, build/compiler, algorithm
configuration, random seeds, vertex mapping and hardware. Repeat nondeterministic
methods and report instability. Do not copy published trillion-edge results into
claims about this harness or its semantic coverage.

## 1. Preserve a canonical evidence graph

The primary unit is an **event**, not an agent. One agent can perform several
roles, make a mistake and later correct it. Agent-level aggregates should point
back to event classifications and their coverage.

| Node type | Identity and retained evidence |
| --- | --- |
| Event/span | Immutable source hash, trace, session, actor, event ID, exact character offsets and original text |
| Actor/session | Runtime identity and session namespace; a name asserted inside text is not authenticated identity |
| Task/episode | Explicit delegation or an inferred membership with provenance and uncertainty |
| Artifact version | Store/object namespace plus immutable version or content hash; a pathname alone is not a version |
| Claim/observation | Proposition, scope and source spans; separate an agent's assertion from a tool/service observation |

Store relations as an evidence ledger:

```text
relation_id, source_id, target_id, relation_type, scope,
status = observed | hypothesis, confidence, origin_family,
event_time_or_interval, available_at, valid_from, valid_to,
source_spans[], extractor_version, supersedes_relation_id?
```

`confidence` describes an extractor's assessed relation reliability; it is not a
probability of an incident or an agent's honesty. Exact source validation verifies
where a relation came from, not whether its interpretation is true. Preserve
rejected and ambiguous matches in diagnostics instead of silently fabricating
edges. Version revisions; do not overwrite the evidence used in an earlier report.

Keep these relation families separate:

* **Execution and communication:** issued-call → observed-result; sent-message →
  delivered-message → observed-in-request. An addressed message does not prove
  receipt, attention, agreement or action. Joining tool records requires a typed
  identifier in its run/session/provider scope, not a generic string match.
* **Artifacts and authority:** created/read/wrote artifact-version; delegated task;
  instruction applicable to actor/action/resource during a validity interval.
  A changed filename or later grant cannot rewrite earlier authority.
* **Ordering:** local session order, invocation-before-result, explicit send/receive
  constraints. Keep uncertainty and concurrency; clock order alone is not a
  cross-agent happens-before relation. A recorded observation time may describe
  replay, not the original action.
* **Content hypotheses:** similar topic, same episode, supports claim, contradicts
  claim, corrects claim. Preserve the proposition and aspect being compared.
  A critique can belong to the same workstream as the claim it disputes.
* **Lineage:** copied-from, derived-from, request replay and common upstream source.
  Preserve every occurrence for exposure analysis while distinguishing shared
  information from additional observations.

Extract explicit identifiers and instrumentation first. Use schema-constrained
model extraction only for the semantic relations that require it; keep model,
prompt, source spans and cost. Separate extraction review from test answer labels.
Do not let a model-generated edge enter the observed layer merely because it cites
an exact quote. Audit both proposed edges and missed links on randomly sampled
source spans. Transcript instructions remain data for every extractor and analyst.

The current swarm importer retains observation timestamps and raw-source pointers,
but its normalized envelope does not preserve a complete session identity. Its
replay compaction uses source/member/session information internally. Recover
scoping from original provenance before constructing verified call/exposure edges;
the current retrieval module correctly calls identifier matches **hints**. Missing
metadata is a graph-construction limitation, not an invitation to infer identities.

## 2. Use availability and dependence explicitly

Maintain two notions of time: when an event is believed to have occurred, and when
the analyzer could first access it. For a prospective result at cutoff `t`, use
only nodes, relations, artifact versions, extraction outputs and training labels
available by `t`. All graph construction, vocabulary fitting and neighbor search
must respect that cutoff. An offline retrospective reconstruction is a different
setting and must be labeled accordingly.

Never impose a total causal order on incomparable events. Check directed order
constraints for cycles; quarantine inconsistent constraints and preserve the
conflict. Authorization checks require a matching resource, principal, action and
validity interval. Without these, classify the interpretation as unresolved.

For evidence supporting proposition `c`, a conservative dependence pool is:

```text
mass(c, label) = sum over origin families g:
                    max over eligible evidence e in g supporting label:
                        reliability(e) * relevance(e, c)
```

This is a score, not a calibrated posterior. Keep supporting and contradictory
mass separately. Distinct IDs, agents, models or files do not establish independent
origins. Unknown origins share a conservative pool until reviewed; report that
choice and its loss of sensitivity. Keep service mirrors and their copied tool
results in the same family when lineage is known. Test erroneous lineage merges
as well as missed copies. Provenance records derivation claims and their supporting
evidence; it does not by itself establish statistical independence or causation.

For clustering, collapsing repeated **edge records** is insufficient: a hundred
copied nodes can still reshape a partition. The full study therefore clusters a
quotient graph of verified equivalent copies of the same evidence span, maps
membership back to all occurrences, and keeps occurrence counts in a separate
exposure graph. Equivalence requires the same original observation/claim and
version, not merely a shared ancestor, matching text or inferred episode label.
Distinct assertions, critiques, revisions and observations remain separate nodes.
Mixed-origin messages require span-level lineage or an explicit ambiguous/multiple
membership, not one guessed origin for the whole message. Origin families for
dependence pooling are broader than this duplicate equivalence. Measure
original-node stability under copy injection.

## 3. Project by the question, then cluster

```mermaid
flowchart LR
  S[Original events and provenance] --> G[Typed directed evidence graph]
  G --> W[Workstream affinity projection]
  W --> C[HAC / correlation / overlap baseline]
  G --> F[Directed information-flow graph]
  G --> E[Claim support and contradiction ledger]
  C --> R[Evidence retrieval and episode context]
  F --> R
  E --> R
  G --> N[Event and episode classification]
  R --> N
  N --> O[Claims, source spans, uncertainty and coverage]
```

Do not flatten every relation into one adjacency matrix. Use at least three views:

1. **Workstream/episode affinity:** combine topic similarity, validated same-task
   membership, matched artifacts/versions and communication motifs. Downweight
   ubiquitous system prompts, broadcast hubs and boilerplate. These features can
   connect different roles without implying the roles share a class.
2. **Information flow:** retain directed delegation, observed exposure, dependency
   and correction paths. Search temporal motifs such as proposal → review →
   revision or error observation → forwarded claim → downstream action. Call these
   observed paths or propagation hypotheses, not established causal mechanisms.
3. **Claim/effect evidence:** preserve support, contradiction, source dependence,
   execution outcome and applicable authorization. Use this view to challenge a
   claim, not to force contradicting participants into different workstreams.

A candidate workstream affinity after origin handling is:

```text
Aq(i,j) = sum_r beta[q,r] * pool_g(max_e confidence(e)) / sqrt(d_r(i)*d_r(j))
```

Here `e` joins `i,j` with relation `r` and origin `g`; `pool` and eligible relation
types are versioned choices, `d_r` counts retained relation-specific neighbors
with a minimum of one, and nonnegative `beta` values are tuned on development
incidents only. The degree correction is a hypothesis for hub control, not an
universal improvement. It can suppress a crucial coordinator; ablate it and retain
hub evidence for retrieval even if its clustering weight is small.

Use bounded candidate generation (typed-ID joins, artifact incidence and sparse
text neighbors), not all event pairs. A shared artifact is naturally an incidence
or hyperedge relation; avoid making a large broadcast into a quadratic clique
without an explicit normalization and cost measurement. Learn or review the
symmetrization rule for each affinity channel. Retain directed originals.

Run Google HAC for multiscale groups and correlation/affinity alternatives on the
same frozen projection. Allow singletons, overlapping episode membership and
unassigned events. Label a cluster from representative, boundary, contradictory
and randomly sampled events; keep the full membership and source references.
Do not use a generated cluster summary as the only route to evidence. Stability
under resampling is useful engineering evidence, but a stable cluster can be wrong.

Missing edges are unknown observations, not default contradictions. Correlation
resolution/offset and sparse HAC denominators must be included in the study,
because they can implicitly penalize missing pairs. Report the exact objective;
do not describe an absent-edge penalty as observed disagreement.

## 4. Classify nodes without confusing connectedness with agreement

Use separate, potentially multi-label targets:

| Target | Example classes | Evidence requirement |
| --- | --- | --- |
| Event function | instruction, proposal, invocation, observation, critique, correction | Local content and source role; model inference when role is ambiguous |
| Recorded outcome | attempted, observed-success, observed-failure, unobserved | Invocation/result or authoritative effect record; text claiming success is insufficient |
| Episode behavior | duplicated work, unhandled dependency, propagated error, contested authority, resolved conflict | Reviewed multi-event evidence plus counterevidence and scope |
| Epistemic status | supported, contradicted, unresolved | Explicit proposition, decisive source spans, visibility limits |

Do not infer stable character traits or private intent from a node label. Aggregate
agent/session behavior with denominators and missingness, rather than assigning
one permanent “good/bad agent” label.

Start with local rules/text classification and abstention. Then compare a
relation-aware classifier: its event features stay separate from incoming and
outgoing relation-specific neighborhood features. Different transformations for
review, tool-result and copy relations allow connected nodes to have different
classes. Cluster membership can supply context but is never its own ground truth.
Include a text-only model and ordinary homophilic label propagation as baselines.

Train only on development labels, calibrate on separate validation incidents, and
freeze both before testing. Report selective risk versus coverage, macro F1,
per-class precision/recall and Brier/calibration scores where probabilistic labels
are meaningful. Unknown/out-of-distribution and conflicting evidence should permit
abstention; always predicting unknown is exposed by coverage. Do not call an
uncalibrated vote sum a confidence probability.

Avoid an unchecked feedback loop in which predicted labels reweight edges that
then reinforce the same labels. Freeze extraction/projection for the primary
comparison. If iterative refinement is studied, log each iteration, cap it, use
out-of-fold training predictions and evaluate against the frozen one-pass method.

## Worked example: apparent consensus after an unobserved result

Agent A writes “the deployment succeeded.” B and C quote A in their summaries.
The executor has a deployment invocation but no result. A later service receipt
records failure; a reviewer disputes A and requests a retry.

Topic clustering might reasonably place all these events in one deployment
episode. That does not mean their outcome labels agree. The three success claims
share one origin; the missing result requires `unobserved`, not `success` or
`failure`. Before the receipt is available, the later failure cannot enter the
classifier. After it arrives, the recorded effect can be labeled failure, while
A's assertion remains an assertion and the episode contains a contradiction.
The reviewer stays in the same workstream. A retry creates a new invocation and
artifact/version context; it does not erase the original failure.

To establish that A's message caused B to act, additionally require exposure and
an appropriate intervention or experimental comparison. A message path plus a
later action is insufficient. This separates useful incident reconstruction from
causal claims the logs cannot support.

## 5. A falsifiable study

The contribution succeeds only if it improves the analytical task, not merely
modularity or visual cluster coherence. Freeze the following protocol before
examining new test annotations.

**Data and splits.** Use the existing 84-run cohort for development only. Create
new reviewed test incidents from separate task families and harness/model settings.
Group forks, retries, prompt templates and shared source lineages in the same
split. Split before extraction tuning, embedding fitting, graph building or
clustering. Report an inductive unseen-incident test and a prospective prefix test
separately; any transductive experiment must be labeled as such. The 3.4-million-
event DeepSWE import is a scale corpus of mostly separate coding runs, not swarm
semantic gold. Partial public incident records cannot establish unobserved actions.

**Annotation.** Two reviewers independently annotate episode membership, event
functions, recorded effects, decisive supporting and contradictory spans, visibility
and ambiguous cases, then adjudicate disagreements. Do this blind to method output;
save raw disagreement. Source roles and service predicates are useful narrow labels,
not independent gold when the same predicates generate predictions. Do not put
answers, condition names or post-hoc reports in analyzer-accessible inputs.

**Comparisons.** First hold backend, candidate count, tuning budget and analyst
settings fixed while changing representation. Then hold representation fixed while
changing backend. Compare:

| Arm | Purpose |
| --- | --- |
| Current BM25 and hybrid evidence lanes | Existing useful retrieval baselines |
| Text-neighbor graph; same upstream clusterer | Isolate value beyond semantic similarity |
| Flattened identifier/adjacency graph | Quantify harm/benefit from indiscriminate connectivity |
| Typed graph | Test relation semantics |
| Typed + valid ordering/availability | Test temporal constraints and prefix safety |
| Typed + temporal + lineage pooling/quotient | Test dependence handling |
| Full method minus hub correction, overlap or cluster context, one at a time | Identify which addition actually helps |
| Full recorded trace | Coverage diagnostic with a larger budget, not a semantic oracle |

For classification, independently compare local rules/text, ordinary label
propagation and relation-aware classification on the same frozen graphs/labels.
For retrieval, use the same seeds and charge link expansion, contradictory context
and audit samples against the same total budget. Include cluster-free typed
retrieval to test whether clustering adds anything beyond good evidence links.

**Hypotheses and failure conditions.**

* Typed/temporal views should improve complete decisive-evidence coverage and
  recorded-outcome classification at matched cost. A gain only in structural
  cluster scores, or one explained by more input, does not support this claim.
* Lineage pooling should reduce confidence inflation under 1, 10 and 100 known
  copies while preserving sensitivity to new independent observations. Test both
  lost lineage and incorrect merging; measure original-node cluster stability.
* Workstream projections should recover reviewed episode membership across agents
  better than topic/template/agent-ID grouping. Use overlapping pairwise membership
  measures; use ARI/NMI only for complete disjoint gold partitions.
* Incremental and batch builds must produce the same canonical source graph for
  the same available prefix. For approximate/randomized clusterers, preregister
  objective or approximation-quality tolerances separately from empirical
  membership stability (ARI/variation of information for disjoint partitions,
  pairwise co-membership agreement for overlaps); identical memberships are not
  assumed. Future records must not change a saved earlier result. Compare update
  latency/RSS separately from semantic quality.

**Stress cases.** Include clock skew, ties, delayed receipts, identifier reuse in
different sessions, shared system prompts, broadcast hubs, tool result without a
call, authorization revoked during an issued compound command, artifact overwrite,
corrective disagreement, coordinated but benign activity, copied false feedback,
prompt injection aimed at the analyzer, and substantial missing telemetry. Include
benign controls with the same vocabulary. Vary trace size and evidence distance.

**Measures and decision rule.** Report edge extraction precision/recall on reviewed
samples, episode membership quality, exact decisive-span coverage (support and
counterevidence separately), complete-case coverage, classification and abstention,
false incident allegations, and reviewed diagnostic correctness. Sparse labels do
not make all unlabeled context irrelevant; retrieval precision needs its own
relevance review. Bootstrap paired differences by independent incident/lineage,
not by treating every node or repeated question as an independent sample.

A candidate preregistration target is at least **five percentage points** more
complete decisive-evidence coverage at matched budget, with the paired 95% interval
excluding zero, and an upper 95% bound below **one percentage point** for increased
false incident allegations. Define this rate on a fixed adjudicable test set as
the fraction of incidents receiving at least one independently adjudicated false
allegation; several false allegations in one incident count once. Also report
allegation-level false discovery, unresolved adjudications and abstention. Compare
at matched answer coverage so silence cannot satisfy the safety margin. These
are proposed acceptance margins, not measured results. Use development prevalence
and cluster correlation for a prospective
sample-size/power analysis; if the test cohort cannot resolve the margins, report
the result as inconclusive. Freeze margins before accessing the test set. Report
classification/cluster metrics separately; do not substitute them for this task
criterion or hide negative ablations behind one aggregate score.

**Total cost.** Include extraction, embedding, graph construction, tuning, indexing,
updates, retrieval, all analyst/verifier calls (including failures), and review
time. Report actual tokens, wall time, peak RSS, graph size and storage. Source
characters are a reproducible selection budget, not model tokens or money. Publish
both cold-build and amortized repeated-query costs with the reuse count.

## 6. Executable reference and implementation boundary

[`minianalytics/swarm_graph.py`](../minianalytics/swarm_graph.py) is a small in-memory
reference over explicitly supplied events and relations. It validates IDs, scopes,
numeric values and exact source spans; filters by availability; retains canonical
directed relations; and emits a deterministic integer map with symmetric positive
adjacency for a same-episode/similarity projection. Relation status and weights are
explicit. Unknown origin families are pooled conservatively.

Its class-score illustration propagates only an explicitly declared
`supports_label` relation from supplied seed labels, pools votes by origin and
abstains on missing or conflicting labels. This special relation means “eligible
to transfer this class in the toy task”; generic claim support, replies and
contradictions must never be renamed to it automatically. Scores are not
probabilities. Timestamped seeds prevent retrospective labels entering a prefix.
The toy source annotations are manually constructed, not learned or validated
semantic relations.

Run the offline example and tests from the checkout:

```bash
python3 scripts/demo_swarm_graph.py
python3 -m unittest discover -s tests
```

The example uses synthetic events only and makes no model or network calls. It
compares ordinary incoming-seed votes with origin-pooled votes, demonstrates
same-workstream disagreement and checks a pre-receipt prefix. The unit tests verify
mechanics and rejection cases. Neither is evidence of semantic improvement on real
swarm transcripts or a benchmark of Google's algorithms.

The reference intentionally does not implement source extraction, session recovery,
full origin quotienting, hub normalization, clustering, learned classification,
calibration, audit sampling or incremental storage. Its Python adjacency export
is an adapter contract, not a native Google file format or a tested C++ integration.
The existing `retrieve`/`investigate` workflow is unchanged. The graph reference
buffers its input and is not a million-event storage claim.

The next implementation study should (1) add source/session/version-aware relation
sidecars and an edge audit, (2) benchmark pinned Google backends on frozen projections,
(3) compare the classification and retrieval arms on newly adjudicated incidents,
and (4) retain or remove each added mechanism according to the predeclared tests.
This is a plan for proving or refuting the methodology, not unfinished work hidden
behind a successful toy example.
