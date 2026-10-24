# Real-trace graph evaluation

This experiment evaluates **retrospective localization of the upstream-designated
error step** in Who&When multi-agent histories. It is a supervised, local CPU
benchmark, with no Codex or other model API calls. It tests a limited, executable
part of the [swarm graph methodology](SWARM_GRAPH_METHOD.md): relation-specific
context for classifying individual events, including context from Google's native
clustering algorithms. It does not implement or validate the entire proposed
semantic evidence graph.

## Held-out result

The validation-selected routed graph increased held-out F1 from **0.304 to
0.343**, and precision from **0.216 to 0.281**, while recall fell from **0.512 to
0.439** and pooled ROC-AUC changed from **0.863 to 0.861**. The primary F1
difference was **+0.0385**, with a task-group bootstrap 95% interval of
**[−0.0331, +0.1098]**. This test does **not establish a reliable overall gain**.
The threshold tradeoff is concrete: 18 designated and 46 non-designated steps
flagged by the routed model, versus 21 designated and 76 non-designated steps
flagged by the local model. No retuning followed this test.

All arms below use their frozen validation-selected thresholds. `text` and
`routed_graph` were the selected local and graph pipelines before test access.
The native cluster arms did not achieve higher F1 than the selected routed model
in this run; their standalone F1 results were close to the local baseline. This does not
show that clustering is generally ineffective.

| Arm | Validation F1 | Test precision | Test recall | Test F1 | Test ROC-AUC | Test AP |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `position` | 0.287 | 0.163 | 0.659 | 0.261 | 0.819 | 0.144 |
| `text` | 0.370 | 0.216 | 0.512 | 0.304 | 0.863 | 0.227 |
| `flat_graph` | 0.396 | 0.216 | 0.512 | 0.304 | 0.862 | 0.225 |
| `typed_graph` | 0.416 | 0.224 | 0.537 | 0.317 | 0.857 | 0.258 |
| `typed_capped` | 0.416 | 0.224 | 0.537 | 0.317 | 0.857 | 0.257 |
| `parhac_context` | 0.364 | 0.222 | 0.537 | 0.314 | 0.862 | 0.218 |
| `correlation_context` | 0.377 | 0.208 | 0.488 | 0.292 | 0.861 | 0.220 |
| `typed_parhac` | 0.420 | 0.218 | 0.537 | 0.310 | 0.857 | 0.254 |
| `typed_correlation` | 0.420 | 0.214 | 0.512 | 0.302 | 0.856 | 0.253 |
| `text_trace_balanced` | 0.261 | 0.182 | 0.634 | 0.283 | 0.791 | 0.215 |
| `typed_trace_balanced` | 0.305 | 0.208 | 0.488 | 0.292 | 0.827 | 0.261 |
| `routed_graph` | 0.421 | 0.281 | 0.439 | 0.343 | 0.861 | 0.267 |
| `routed_trace_balanced` | 0.327 | 0.204 | 0.561 | 0.299 | 0.833 | 0.261 |

The selected graph's trace-level top-1 accuracy was **15/41 (0.366)**, versus
**11/41 (0.268)** for the local baseline; MRR was 0.534 versus 0.484. Top-3 accuracy
fell from 0.659 to 0.634. The corresponding top-1 difference interval was
[−0.028, +0.238], also crossing zero. Macro trace ROC-AUC was 0.794 versus 0.776;
it answers a different question from the pooled AUC in the table.

| Selected graph minus selected local | Difference | Paired 95% interval |
| --- | ---: | ---: |
| **F1 (primary)** | +0.0385 | [-0.0331, +0.1098] |
| precision | +0.0648 | [+0.0028, +0.1292] |
| recall | -0.0732 | [-0.1818, +0.0244] |
| roc_auc | -0.0020 | [-0.0229, +0.0154] |
| average_precision | +0.0400 | [-0.0251, +0.1212] |

Precision's unadjusted secondary interval is positive, but the predeclared primary
F1 interval includes zero. The study is small, uses one grouped split, and does
not establish broad superiority. Equal-trace weighting reduced validation F1,
so it was not selected. Repeated-text capping had little measured effect.

The final development run took 41.35 seconds; the test stage, including paired
bootstrap intervals, took 38.81 seconds on this machine. These exclude downloads,
package installation, native build and prior development runs. Unit tests: **181
passed**; native adapter contract cases: **26 passed**. Independent metric checks
matched scikit-learn on 1,155 tied-score controls and a separate paired-bootstrap
calculation. These implementation checks do not establish semantic validity.

[Machine-readable results](SWARM_GRAPH_RESULTS.json) preserve all final validation
trials, held-out aggregate metrics, paired intervals and artifact/code hashes.
Per-step outputs, transcripts and fitted models remain in ignored local run files.

## Corpus and label meaning

The corpus is pinned to
[`ag2ai/Agents_Failure_Attribution@f4d2b6d`](https://github.com/ag2ai/Agents_Failure_Attribution/tree/f4d2b6da464a826580e59b3a0eae15ea2d642d7c).
All **184 real failed traces** contribute **4,092 original history steps**.
Normalization additionally inserts 131 question records, making 4,223 normalized
events; those inserted records are excluded from both candidate steps and graph
context. Original history records that contain the question remain ordinary
inputs. The source has 6,785,232 raw bytes and 5,209,221 normalized text characters.
Raw-source SHA-256 and Git blob hashes are checked against pinned provenance;
split preparation rechecks that normalized inputs exactly match source histories.

There is one designated step per trace. All 184 references are in range under
the original zero-based step numbering. Actor labels agree literally in 160
cases; 18 use an Orchestrator alias and six have other actor-label mismatches.
The experiment scores the original step designation and does not move labels to
make actor names agree. It uses exact event identity, not substring matching.

The other 3,908 steps are **non-designated**, not established error-free steps.
Precision, recall, F1 and AUC measure agreement with that single designation.
Every trace failed, so this corpus cannot estimate false alarms on successful
runs, generic harmful-behavior detection, or exhaustive causal attribution.
Raw `ground_truth`, `mistake_reason`, system-prompt metadata and annotation
fields are absent from model features. The only content features are normalized
history text and its recorded actor/role; position and length are derived inputs.

## Grouped split and sealed test

Exact question IDs **or** NFKC/casefold/whitespace-normalized question equality
join traces across both source systems. The resulting 139 task groups prevent
the same task appearing in different splits. This is exact task grouping, not
semantic task-family or near-duplicate isolation.

| Split | Task groups | Traces | Candidate steps |
| --- | ---: | ---: | ---: |
| Train | 83 | 109 | 2,551 |
| Validation | 27 | 34 | 674 |
| Test | 29 | 41 | 867 |
| Total | 139 | 184 | 4,092 |

Groups are sorted by a SHA-256 ordering with seed `20261024`; the first
floor(60%) train, next floor(20%) validate, and the remainder test. Neither
designation nor failure-reason fields affect grouping. A separate preparation
step exports labels and pins their hashes. During development, the expected
test-label hash is read from that receipt, without opening test-label bytes.

TF-IDF vocabulary/IDF and metadata feature dictionaries are fitted on training
inputs only. Training labels fit the classifier; validation labels choose the
regularization, decision threshold and primary model. The freeze pins source
code, corpus, split, label receipt, models, library versions, native binary and
configuration. The final test stage checks the freeze, writes **all predictions
before reading any test-label bytes**, checks the expected label hash, and scores
without changing models or thresholds. These boundaries have automated regression
tests. This is an execution discipline, not an OS-level security boundary.

All graph construction is within one complete trace. It deliberately includes
later messages and responses, so these are **retrospective** results. This is not
a prospective detector or evidence that future events can be used online.

## Models and development changes

Every arm uses logistic regression with the same six-value regularization grid
`C = [0.03, 0.1, 0.3, 1, 3, 10]`, `liblinear`, seed `20261024`, and a 2,000-iteration
limit. Convergence warnings fail the run. Thresholds maximize validation F1 over
complete tied-score boundaries; equal F1 favors the higher threshold. Within an
arm, model selection uses F1, then ROC-AUC, then smaller C. Primary graph/local
selection uses F1, then ROC-AUC, then the arm name as a deterministic final tie-break.

Local text uses training-fitted unigram/bigram TF-IDF, at most 12,000 features,
minimum document frequency two and sublinear term frequency. Metadata includes
recorded actor and role, normalized position, first/last flags, and log-scaled
trace/text length. Each context channel computes a normalized weighted average
of neighboring TF-IDF vectors, excludes self, and is concatenated at weight 0.5.
Typed channels have more parameters than the flat arm; this is not a
parameter-count-matched comparison.

| Arm | Inputs beyond the local text and metadata |
| --- | --- |
| `position` | Uses only position/first/last and trace/text lengths; no text vectors or actor/role features |
| `text` | None; the main local baseline includes metadata |
| `flat_graph` | One union of chronology, same-actor and lexical neighbors |
| `typed_graph` | Separate previous/next event, previous/next raw actor and lexical channels |
| `typed_capped` | Typed context with exact repeated-text contribution capped per channel and target |
| `parhac_context`, `correlation_context` | One native-cluster context channel |
| `typed_parhac`, `typed_correlation` | Capped typed channels plus native-cluster context |
| `text_trace_balanced`, `typed_trace_balanced` | Corresponding local/capped typed model with equal loss mass per trace |
| `routed_graph` | Capped typed channels plus previous/next canonical actor and addressed request/response hints |
| `routed_trace_balanced` | Routed model with equal loss mass per trace |

The standard arms use global balanced class weights. Trace-balanced variants
give every trace equal total loss mass and divide it equally between its
designation and its non-designated steps, with mean sample weight one and no
additional class weighting. Single-node traces place all mass on their only node.

Lexical edges are the symmetric union of each node's top three TF-IDF cosine
neighbors at least 0.08. The native undirected projection adds 0.15 affinity for
adjacent recorded events and 0.1 for successive events of the same raw actor.
ParHAC uses threshold 0.3 and epsilon 0.1; correlation uses resolution 0.1,
offset zero and synchronous moves with 10 outer/inner iteration caps. Both run
the actual pinned Google implementation, with no fallback. Cluster membership
is context, never itself a failure label.

The routed model canonicalizes only the known Orchestrator role spellings in
recorded metadata. An `Orchestrator (-> NAME)` record is associated with the next
recorded event from that named actor; a newer request to that recipient supersedes
an unmatched request. These are addressed-role hypotheses, not proof of delivery
or causation. Free-text actor mentions never create these links. Original IDs
and raw roles remain in the relation ledger; unmatched and overwritten request
indices remain in graph receipts.
The repeated-text cap is a lexical heuristic, not verified evidence lineage.

Two development iterations preceded test access. The first evaluated nine arms
(54 fits); validation errors motivated role-routing features and equal-trace
weighting. The second evaluated all 13 arms (78 fits), also matching the flat
channel's scale to the typed channel scale. Validation results are therefore
tuned and optimistic, not a second independent test. No final train+validation
refit was done: the frozen models remain trained on the 109 training traces.
The second configuration was rerun unchanged after adding the explicit primary
inference endpoint to the freeze metadata; no held-out scores informed that rerun.
Thus three completed development executions performed 54 + 78 + 78 = **210 fits**.

## Native implementation and repeatability

The adapter uses Google Graph Mining commit
`dca52ed1c35ca530d11ea7f76b0bf74634cdeb5c`. Its 26 native contract cases exercise
empty/isolated nodes, complete partitions and malformed inputs. See the
[build instructions](../scripts/google_graph_mining/README.md) and
[build/stability evidence](SWARM_GRAPH_NATIVE_EVIDENCE.json).

Repeating each algorithm three times on all 143 development graphs gave 429
partitions per algorithm, compared with the first development run. ParHAC changed
on 60 of 143 graphs (138 of 429 repeated partitions; mean adjusted Rand index
0.910, minimum 0.241). Synchronous correlation had no changed partitions in this
audit. ParHAC arms remain reported, but were excluded from primary selection
before the final development freeze. This measures partition variability, not
downstream classifier variance, and does not prove universal determinism for
correlation.

The optional C++ backend was built on macOS arm64 with Bazel 8.3.1, Apple Clang
15 and default `fastbuild`; timings are not optimized performance benchmarks.
Cosine construction is dense O(n²) within each trace, and cluster-context
expansion is quadratic within each cluster. This experiment establishes no
million-log or production scalability result.

## Metrics and interpretation

Binary metrics pool candidate steps at each arm's validation-selected threshold.
ROC-AUC gives half credit to tied positive/negative pairs. Average precision (AP)
uses the full tied-score boundaries; it is **not trapezoidal PR-AUC**. Single-class
ROC-AUC is undefined. Per-trace top-1/top-3 and MRR use expected random ordering
within ties. Macro trace metrics give each trace equal weight, unlike pooled AUC.

The pre-test primary endpoint is **pooled F1**, comparing the validation-selected
graph model minus the validation-selected local model. The graph family searches
more candidates than the local family; the comparison is between selected
pipelines, not an isolated causal effect of adding edges. Confidence intervals resample whole task groups,
keeping paired predictions and all steps/related traces together: 2,000 bootstrap
replicates, seed `20261024`, percentile 95% intervals. They condition on the chosen
split, fitted models and thresholds; they do not include training or model-selection
uncertainty. Secondary comparisons are descriptive, with no multiple-comparison
correction. A confidence interval containing zero does not establish a gain.

## Reproduce

The core harness and unit tests need no added packages. For this optional offline
benchmark, create a Python 3.11 environment and install the pinned scientific
dependencies. Build and verify the native adapter separately using its README.
All output directories below must be fresh.

```bash
python3.11 -m venv /tmp/swarm-graph-env
/tmp/swarm-graph-env/bin/pip install -r scripts/requirements-graph-benchmark.txt
python3 scripts/fetch_who_when.py --output data/who-when-full --limit 184
python3 scripts/prepare_graph_split.py data/who-when-full
python3 scripts/prepare_graph_split.py data/who-when-full \
  --labels-output data/who-when-full/evaluation-labels
python3 scripts/google_graph_mining/check_contract.py /path/to/cluster
/tmp/swarm-graph-env/bin/python scripts/evaluate_swarm_graph.py develop \
  data/who-when-full --splits data/who-when-full/splits.json \
  --backend /path/to/cluster --output runs/swarm-graph-development
/tmp/swarm-graph-env/bin/python scripts/evaluate_swarm_graph.py test \
  data/who-when-full --splits data/who-when-full/splits.json \
  --backend /path/to/cluster --frozen runs/swarm-graph-development \
  --output runs/swarm-graph-test
python3 -m unittest discover -s tests
```

Do not edit source, configuration or models between development and test. The
runner refuses changes to pinned inputs. Native binary hashes are build-specific;
the committed receipt identifies this measured build, while a new build gets its
own frozen hash. Local runs retain full grids, per-step predictions, model files,
graph assignments and label-free relation ledgers under ignored `runs/`. Downloaded
data, annotations and generated models are excluded from commits.
