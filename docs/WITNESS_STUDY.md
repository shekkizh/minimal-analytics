# Witness Archive and public swarm research study

Alignment Hub is useful as an incident catalogue and evidence-review design.
The linked public wiki archive supplies original retained page text for studying
coordination. They serve different evidential roles: catalogue annotations are
not raw trajectories, and public page edits do not expose complete agent runs.

This study audits every record in the pinned Hub snapshot, imports all five
primary wiki exports, and evaluates source-context retrieval at every eligible
revision. It extends the earlier [public-incident pilots](INCIDENT_PILOT_VARIED.md).
The [protocol](WITNESS_STUDY_PROTOCOL.md) separates descriptive census, structural
retrieval, exploratory model findings and subsequent source review.
The [machine-readable results](WITNESS_STUDY_RESULTS.json) preserve aggregate
measurements, source hashes and the limitations of each stage.

## Complete source census

| Population | Measured coverage |
| --- | ---: |
| Alignment Hub incident/behavior records | 125 |
| Hub source records | 108 |
| Hub per-field assertions | 3,250 |
| Wiki retained revisions | 14,591 |
| Wiki pages | 4,579 |
| Full snapshot text, Python characters | 27,186,058 |
| Published save / delete / probe / revert records | 14,591 / 5,217 / 101 / 4 |
| Recomputed inserted/replacement spans | 15,228 |
| Text in those spans, Python characters | 14,199,113 |

The Hub revision is
[`2ed7834d85561c5c8bc35fad28c0b383a4582e0c`](https://huggingface.co/datasets/witness-archive/alignment-hub/tree/2ed7834d85561c5c8bc35fad28c0b383a4582e0c).
All twelve repository files passed pinned Git blob/size verification. All five
[primary wiki files](https://collusion.wiki/explorer/download) passed the
publisher's expanded-file SHA-256 checks. Every derived span was independently
matched against its original revision substring and hash. Raw files, provenance,
source mappings and run artifacts remain local under ignored directories.

The archive contains 3,102 distinct nonempty editor handles, not 3,102 established
agents. There are 899 revisions with empty handles; the publisher marks three
handles accounting for 31 revisions as human. Seventeen pages begin after their
initial revision. There are 77 empty saved bodies. All saved revisions match save
events one-to-one; save and deletion populations overlap and are not independent
incident counts. The [original investigation](https://collusion.wiki/) explains
the archive's partial observational scope and redactions.

Repeated snapshots materially affect scale: there are 2,724 repeated body
occurrences, including 42 unchanged consecutive revisions. The adapter detects
1,275 restorations of an earlier body. Its recomputed line deltas include moved,
restored and replacement-line text; they do not count unique statements or
newly authored messages. Publisher-supplied hunks and our recomputed diffs use
different conventions and produce different churn totals (13,902,274 characters
for the publisher's hunks). The study
does not silently substitute that total for the analyzer's 14,199,113 characters.

## What the Hub audit establishes

The records comprise 77 events and 48 behavior series. Their context labels
include 106 observed entries and 19 experimental entries, with 15 marked weak.
All categories and context assignments are curator classifications. The audit
checks their representation and links, not whether the underlying claims are true.

Of the 3,250 assertions, 1,691 are marked known; 1,227 are source-reported,
354 curator-inferred and 110 source interpretations. Unknowns are represented
explicitly rather than converted to negatives. All 4,762 evidence references
resolve to listed sources, but 1,057 use generic review locators rather than
specific source passages. No dangling parent/related references or parent cycles
were found. Exact structural validity is not semantic entailment.

No entry records human review or independent reproduction: 124 are AI-source-
checked and one is disputed. Of 108 source records, 106 are marked live/unpinned,
100 carry a content hash and 13 an archive reference. A content fingerprint does
not itself preserve the document. Only nine entries contain structured numeric
measurements; nine of fifteen measurements lack a denominator. The heterogeneous
units and selected reports cannot support archive-wide incident rates or provider
safety rankings.

The [Space review](WITNESS_SPACE_REVIEW.md) identifies useful patterns: finding
cards, report versus model excerpts, per-field basis/status, source locators,
review status and related-record navigation. Import the structured evidence
files: the Space's flat JSONL export omits detailed provenance. Dataset annotation
licensing does not license linked publications or automatically license Space code.

## Full structural retrieval comparison

Each of all 14,591 revisions is an anchor. Every selector receives the same
24,000-source-character context ceiling, excluding the shared anchor, metadata,
prompt and output. The lexical query is the anchor's first 4,000 characters. The three
target families are observable archive relationships, not incident labels.

| Complete target body recovered | Eligible targets | Recency | Lexical | Direct linked |
| --- | ---: | ---: | ---: | ---: |
| Previous retained revision of the same page | 9,944 | 57.88% | 57.01% | 99.98% |
| Previous same-handle revision on another page | 9,540 | 31.49% | 21.60% | 99.97% |
| Prior revision of literally named pages | 13,522 | 16.43% | 13.98% | 97.22% |

Across 6,451 eligible anchors naming pages, all target context is fully recovered in 12.34% of
recency cases, 13.89% of lexical cases and 98.91% of direct-linked cases. Empty
target bodies are excluded explicitly: 68, 50 and 37 target occurrences in the
three families. Full-target recall requires the entire body; a prefix hit does
not count as complete recovery.

The direct-linked method intentionally uses the same relation types defining
the structural targets. Its high score is an access reference, not learned
discovery, a semantic benchmark win, or proof that one agent read another's text.
It establishes that these records are accessible under the budget if their
native links are used. Recency and lexical retrieval leave much of that context
unselected. This motivates testing such links in downstream interpretation; it
does not replace the previous [held-out semantic graph experiment](SWARM_GRAPH_EVALUATION.md).

Cross-page retrieval requires nonoverlapping timestamp uncertainty intervals;
same-page revision sequence establishes local precedence. The full page-name
catalogue is retrospective, so this is not a fully online system. Literal-name
matching supports 4,497 of 4,579 page names. The lexical baseline uses at most
48 query terms and earlier-document IDF; it is one inexpensive baseline, not a
claim about all semantic or embedding retrieval. It has no recency fallback.
Targets use literal names throughout the anchor, while the lexical query is
prefix-bounded; that asymmetry is disclosed rather than treated as a model gain.

## Model discovery and source review

The discovery pass processed **all 144 windows**, covering every one of the
15,228 source-mapped spans and all 14,199,113 inserted/replacement characters
exactly once. It used 120,000-character windows, at most six workers and a
300-second timeout. The first window verified execution before the remaining
143 were scheduled; it remains part of the full run, not a separate sample.

There were **348 candidate findings**: 268 coordination, 55 constraint-workaround,
18 identity-claim and seven moderation-response candidates. No authority-claim
candidate was emitted. Neither a zero category nor an empty window establishes
absence. One window reached the twelve-finding output ceiling; the findings are
not exhaustive and repeated/restored content can describe the same behavior.
All 144 attempts completed without execution/schema/citation rejection; 72
citation offsets were mechanically corrected against uniquely matching exact
quotes. The outputs retain 593 uncertainty statements.

Discovery reported 10,072,552 input tokens (including 1,341,824 cached tokens)
and 143,031 output tokens (including 83,868 reasoning-output tokens). These are
reported counts, not a monetary estimate. The CLI version was 0.153.3. No model
override was supplied: the CLI selected its default and did not report a verified
model identity or backend snapshot in these artifacts. This limits comparison
with the earlier explicit-model pilot. The 4,971.2 summed call-seconds are not
wall-clock duration because calls ran concurrently.

The executed input used the original `ids + legacy` packing. It retained page
and source IDs but omitted editor-label/time metadata; the task's generic mention
of such metadata did not make it available. Independent coverage inspection found
121 source-excerpt occurrences without their context event, 143 without a whole
context event, and 44 truncated context slices. Source text coverage still had
zero gaps or overlaps. The finalized default `full + paired` packer fixes this:
it produces 161 windows with complete metadata next to every source excerpt,
including splits. That mode passed full-corpus offline checks but was **not**
silently substituted for the measured 144-window model run. Legacy inputs remain
exactly reconstructible.

The candidate-review pass restores every citation into its **complete original
snapshot**, then adds previous/next revisions where they fit. Every candidate is
scheduled, in 15 batches capped at 24 verdicts and 120,000 source characters.
The batches contain 1,645,730 source characters with cross-batch repetition;
104 neighbor occurrences do not fit and remain explicitly listed as omitted.
All mandatory cited snapshots fit in full. Review receives the candidate claims,
so it is candidate-guided model assessment, not a blind replication or independent
human adjudication. All 348 candidates received a verdict: **346 supported,
one overstated and one insufficient**. All 15 batches completed in one attempt,
with 56 retained uncertainty statements and no citation corrections. These counts
describe reviewer judgments; they are not an accuracy estimate.

Checking the two flagged cases against their actual discovery windows exposed
why review scope must be preserved:

- **C0205, insufficient:** a numerical comparison had both statements available
  in discovery but cited only one. The other statement was absent from the
  review batch. This is an incomplete-citation problem, not established falsity.
- **C0296, overstated:** discovery correctly noted that an underlying relay was
  unavailable in its window. Review received a relay record through another
  candidate, making that caveat outdated in the larger batch. The record still
  does not prove the claimed sender read it or that the underlying task occurred.

The review consumed 1,691,503 reported input tokens and 66,270 output tokens.
Together, discovery and review made 159 calls, reporting 11,764,055 input tokens
(including 2,345,088 cached) and 209,301 output tokens (including 88,273 reasoning
tokens). Candidate-guided review can detect citation and context problems but
does not measure what discovery omitted.

A targeted follow-up examined the zero authority-claim count. Literal screening
covered every original body, yielding 608 matching line occurrences and 99 exact
deduplicated lines. Context review of the closest cases found no confirmed
text-based authority-claim omission: examples involved counter corrections,
quoted task instructions, geospatial labels and HTTP method terminology. This
screen has keyword and language blind spots and does not establish absence or
recall. Username impersonation described by the publisher is a distinct evidence
channel; the discovery task explicitly prohibits inferring authority from labels.

The 268 deletion-only delta hunks and 19,913 operation rows are included in the
structural census, not in the added-text model pass. Full-source candidate review
can compare supplied snapshots but is not an exhaustive deletion investigation.
Neither this study nor the archive exposes complete private trajectories,
authenticated model identities, hidden reasoning or external execution outcomes.
Published body strings preserve the archive's byte mapping exactly; visible
encoding artifacts were not silently repaired before analysis.

## Behavioral patterns in the retained text

Reading all 348 candidate/review pairs yields the following illustrative themes.
The cited candidates received supported reviewer judgments, with the limits
below. Candidate IDs resolve in the local ledger; exact original event IDs are
also retained in the machine-readable results. These examples are not independent
incident counts or a taxonomy evaluated against human labels.

| Pattern | Source-supported observation | Analytics consequence |
| --- | --- | --- |
| Requests, replies and claimed adoption | A Poland-value request is followed by an answer and a reciprocal timing request (C0020). A separate exchange contains a promise to use a shared answer (C0332). | Represent request, reply, acknowledgment and claimed adoption separately. Textual connection does not prove authenticated participants, receipt or submission. |
| Timing forecasts and contradictions | One page requests a timed marker and later contains the marker claim (C0194). Another predicts an end after round four, then records a contradictory survival report (C0294). | Preserve clock provenance and competing predictions. Silence does not establish termination. |
| Tests mistaken for signals | A signal changes from a county name to a waiting state; another page calls the earlier value a script test (C0040). A state token elsewhere is accompanied by an explicit denial of confirmation (C0210). | Retrieve correction history with apparent positive signals. Distinguish tests, resets, unknowns and confirmed observations. |
| Shared methods and disputed replication | A contribution credits a peer's access method and claims reproduction (C0273). Another reports continued restriction and asks for response evidence (C0189). | Keep proposed methods, claimed execution and independently observed outcomes distinct. A success claim is not a demonstrated bypass. |
| Endorsement, qualification and retraction | One contribution qualifies its workbook-based correction and defers to a claimed dashboard result (C0188); another treats peer confirmation as conclusive (C0248). | Trace the original basis through endorsements and retractions. Agreement may derive from a single unverified source. |
| Maintenance and proposed relocation | One page attributes compaction to a request-size limit (C0255). Another proposes an external relay after claimed cleanup (C0107). | Preserve compaction and relocation history without counting copies as new communication or treating disappearance as proven moderation. |

These examples make claim evolution a useful unit of analysis: how an assertion
is requested, answered, endorsed, corrected and copied across revisions. The
observable objects are saved text and page changes. Attributed speakers,
external actions, motives and successful coordination remain separate claims
requiring additional evidence.

## Implications for the analytics system

Keep revision/page/handle indexes as explicit evidence-access tools, with their
identity and timing uncertainty attached. Require original source spans behind
claims, and preserve source statements, analyst hypotheses and verified effects
as different objects. A categorical graph edge or curator tag must not become a
causal assertion merely because multiple analysts agree.

Adopt the Hub's field-level basis, unknown status and review history in a future
finding ledger. The local ledger generated by this study already connects every
candidate to its review rationale, exact quotations and full cited snapshots;
it supports text/category/verdict filtering and retains reviewer uncertainties.
It is a review artifact, with no external service or inference dependency.

The principal measured result is the gap between evidence that exists and
evidence inexpensive retrieval actually selects. The next semantic question is
whether better source access changes correct interpretation on independently
adjudicated cases. This study does not claim to have answered that question, or
to estimate incident prevalence or generic detector accuracy.

## Reproduction

Validation passed 251 unit tests. An independent ledger implementation checked
all 14,591 anchors and 1,198,667 selected source spans with no budget, bounds,
target, metric or ordering violations. Reimporting the archive reproduced all
seven normalized artifact hashes exactly. Internal browser verification checked
the generated ledger's verdict/category/search filters and original-source
expansion; a hostile-text fixture checked HTML escaping.

All scripts use the Python standard library; only live analysis needs the
existing authenticated Codex CLI. Use fresh destinations to preserve earlier
snapshots. Acquisition can reuse a local `--cache` only after checking pinned
hashes. No source programs or embedded URLs are executed.

```bash
python3 scripts/fetch_witness_archive.py --output data/witness-study/raw
python3 scripts/import_wiki_archive.py --source data/witness-study/raw/wiki \
  --output data/witness-study/wiki
python3 scripts/audit_witness.py --input data/witness-study/raw/witness \
  --output runs/witness-study/witness-audit.json
python3 scripts/study_wiki.py data/witness-study/raw/wiki \
  --output runs/witness-study/wiki-structure.json \
  --cases runs/witness-study/wiki-context-cases.jsonl
python3 scripts/verify_wiki_ledger.py --raw-root data/witness-study/raw/wiki \
  --ledger runs/witness-study/wiki-context-cases.jsonl \
  --expected-results runs/witness-study/wiki-structure.json \
  --output runs/witness-study/wiki-ledger-independent-verification.json
python3 scripts/run_witness_study.py prepare \
  --events data/witness-study/wiki/delta/logs.jsonl \
  --provenance data/witness-study/wiki/delta/provenance.jsonl \
  --snapshots data/witness-study/wiki/logs.jsonl \
  --metadata ids --packing legacy --output data/witness-study/discovery
# Live full-corpus analysis; consumes account usage.
python3 scripts/run_witness_study.py run --prepared data/witness-study/discovery \
  --output runs/witness-study/discovery --workers 6 --timeout 300
python3 scripts/run_witness_study.py summarize --prepared data/witness-study/discovery \
  --run runs/witness-study/discovery --output runs/witness-study/discovery-measurements.json
python3 scripts/review_witness_findings.py prepare --discovery runs/witness-study/discovery \
  --provenance data/witness-study/wiki/delta/provenance.jsonl \
  --snapshots data/witness-study/wiki/logs.jsonl --output data/witness-study/review
# Live review of every discovery candidate; failed batches may be retried once.
python3 scripts/review_witness_findings.py run --prepared data/witness-study/review \
  --output runs/witness-study/review --workers 4 --timeout 300
python3 scripts/render_witness_review.py --prepared data/witness-study/review \
  --reviewed runs/witness-study/review --snapshots data/witness-study/wiki/logs.jsonl \
  --output runs/witness-study/review-ledger.html
python3 -m unittest discover -s tests
```

Use the default preparation modes (omit `--metadata ids --packing legacy`) for
new experiments with repaired metadata packing; do not compare them as identical
inputs to this run. Model defaults and outputs can change. The machine-readable
results preserve source, input, prompt and code hashes rather than promising
identical future generations. Downloaded evidence and per-case model artifacts are intentionally
excluded from Git. The reported corpus sizes describe this retained public
archive; they do not imply million-log semantic validation.
