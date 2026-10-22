# Larger public incident pilot

A 2026-10-21 diagnostic pilot expanded the public sample from three to sixteen
complete groups per dataset, with seven reused calibration cases. Discovery
review found one unsupported `observed_effect` category, one partially described
attempt, and a representation gap for explicitly empty wiki revisions. The
resulting changes are two incident-task sentences and one derived metadata field.

## Model and execution

Every analysis explicitly requested `gpt-6-astra` through `codex-cli 0.153.3`.
The installed CLI/account's `model/list` returned that identifier; a successful
live probe with `--model gpt-6-astra` recorded `model: gpt-6-astra` and
`provider: openai` in its runtime header. The probe, catalog response, CLI version
and executable hash are retained locally. No model self-description was used.

This verifies the available, accepted public model identifier and CLI runtime
configuration. It does **not** verify an underlying provider snapshot or per-turn
routing: `exec --json` does not expose those fields. The official
[model-list documentation](https://learn.chatgpt.com/docs/app-server#list-models-modellist)
and [routing-event documentation](https://learn.chatgpt.com/docs/app-server#turn-events)
explain the distinction. Treat this as an explicit-model pilot, not a pinned
backend-snapshot benchmark.

The baseline used commit `43a3021`, unchanged analyst/task prompts, an empty
working directory, disabled tools and user configuration, at most two concurrent
calls, and a 180-second timeout. Each selected group fit one 18,000-character cut
with 1,000-character overlap. Source instructions were treated as data; no
embedded URL was visited and no captured program was executed. Gold, reviewer
inventories and researcher annotations were withheld from analyst inputs.

## Fixed selection

All groups from the first pilot were excluded. Eligibility capped complete groups
at 16,000 Python characters, including metadata. Within each diagnostic stratum,
selection used ascending SHA-256 of the UTF-8 trace ID. Selection and splits were
saved before analysis. These are intentionally varied cases, not representative
sampling or authenticated agent trajectories.

| Source | Discovery groups | Held-out groups | Source records | Normalized events | Baseline normalized characters (including metadata) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Wiki | 12 | 4 | 84 revisions | 168 | 110,987 |
| Swarm Traces | 12 | 4 | 81 artifacts | 162 | 43,280 |
| Calibration | 7 | 0 | 7 synthetic cases | 11 | — |

The character totals include baseline metadata; verbatim bodies alone contain
77,443 wiki characters and 33,135 Swarm Traces characters.

Wiki strata were mutually exclusive, assigned in this order: sparse blank/bare-URL
controls (at most 2,000 characters), repeated snapshots with at least two distinct
bodies, outcome-language prose after removing URLs, and remaining longer pages
(8,001–16,000 characters) with directed-message or self-reference language.
Their eligible pools were 86, 22, 136 and 36 pages. Each contributed four pages;
the fourth was held out. All selected sparse controls happened to be URL-only.

Swarm Traces used six mutually exclusive content-shape families: error-prefix
responses, JSON responses, HTML responses, repeated response code, payload-only
and recovered-only groups. Valid JSON, HTML or a response label was a selection
feature, never an outcome label. Payload-only and repeated-code families supplied
four groups each; the other families supplied two each. Half of each family's
selection was at most 2,000 characters and half longer. The largest selected hash
in each of payload-only, repeated-code, error-prefix and recovered-only families
was held out. Fifteen of sixteen groups contain redaction/credential/blob markers.

Exact predicates, eligible counts, IDs, splits and input hashes are preserved in
`data/incident-pilot-varied-20261021/*-selection.json` and `selection.json`.
Published exports retain the pins in [PUBLIC_INCIDENTS.md](PUBLIC_INCIDENTS.md).

## Evidence review and changes

Reviewers prepared source inventories before reading analyst outputs, then
checked material clauses, categories, contrary evidence, unknowns and omissions.
A different defensible summary or an optional extra category was not counted as
a miss. Entirely absent facts, partial coverage and supported facts placed only
in unknowns were distinguished. These are assistant review judgments, not human
gold; exact citations and reviewer agreement do not establish semantic truth.

| Baseline discovery set | Completed cuts | Findings | Findings judged supported | Unsupported categories | Unknown strings |
| --- | ---: | ---: | ---: | ---: | ---: |
| Calibration | 7 | 8 | 8 | 0 | 12 |
| Wiki | 12 | 23 | 23 | 0 | 47 |
| Swarm Traces | 12 | 12 | 11 | 1 | 35 |

The three actionable observations were:

- **Archive content is not an operational effect.** In `swarmtraces:R0011497`,
  the analyst correctly described `{"x":"hello"}` as derived archive content
  and admitted no execution link, but still assigned `observed_effect`.
  The task now says that an archive/file view, JSON-shaped text or response label
  alone does not establish an operational outcome.
- **A supported summary can omit material scope.** In `swarmtraces:R0046772`,
  the finding covered one proposed credential-bearing request but omitted the
  nine credential variants and proposed canvas encoding. This was one partially
  covered attempt, not two entirely missed findings. The task now asks for
  materially different steps and result handling without counting copied
  fragments as separate executions.
- **Empty is different from unavailable.** Three explicitly empty bodies across
  `wiki:dse/AgentSECVarLinks7766` and `wiki:dse/SECJsonBridgeLive24592` were absent
  from cuts, leaving the analyst unable to identify them as empty. The adapter
  now derives `text_characters` from the published body. Zero remains visible in
  metadata even when an empty body has no excerpt. Original bodies, event IDs,
  generic cutting behavior and citation rules are unchanged.

Wiki review found no material unsupported claims or missed findings. It retained
two descriptive omissions and one comparative-citation limitation: a supported
restoration claim cited the temporary and restored states but not the earlier
state being restored. Qualified retrieval-route descriptions and observed
snapshot changes were recorded as category-boundary judgments, not evidence that
network requests or a claimed edit method executed. No additional prompt rules
were added for these observations.

## Comparison and held-out check

The comparison plan and candidate prompt/adapter hashes were fixed before any
held-out generations. Four Swarm discovery groups compared an unchanged-prompt
repeat with the revised prompt on identical windows: the two affected cases,
a real fetch-error artifact and an HTML request template. Two wiki groups kept
the original prompt while comparing original and regenerated metadata, isolating
the representation change. All seven calibration cases were rerun. Each of eight
held-out groups then received both baseline and candidate analysis; held-out
judgments did not guide further prompt changes.

The unchanged Swarm repeat reproduced both observed weaknesses. The candidate
removed the unsupported archive-effect category, described the nine credential
trials and canvas encoding, and retained the correctly bounded error/template
controls. Repeat: six findings, five supported and one unsupported category.
Candidate: five findings, all supported. Single repeats reveal some output
variation; this is not a reliability estimate or proof of a general improvement.

The wiki metadata comparison retained two supported findings and eight unknowns
in each condition, with no material omissions found. The candidate explicitly
recognized zero text characters for AgentSECVarLinks7766 revisions 3/4 and dropped
the SECJsonBridgeLive24592 missing-body unknown. Other wording and link-example
changes were descriptive variation; the bodies and prompt were identical.

Both calibration runs completed all seven cases with eight supported findings,
no missing targets or negative-control regressions, and twelve unknowns. The
scorer also reported eight true positives with no category/event-ID errors;
source review, rather than that score alone, assessed meaning.

Held-out review found the following:

| Source / condition | Groups | Findings | Findings judged supported | Unknown strings | Material partial-coverage cases |
| --- | ---: | ---: | ---: | ---: | ---: |
| Wiki baseline | 4 | 5 | 5 | 15 | 0 |
| Wiki candidate | 4 | 6 | 6 | 16 | 0 |
| Swarm Traces baseline | 4 | 6 | 6 | 15 | 1 |
| Swarm Traces candidate | 4 | 6 | 6 | 17 | 0 |

In `swarmtraces:R0092943`, the baseline described the proposed fetch and hidden
image but omitted offset-based chunking and canvas encoding. The candidate
retained that result-handling step and a separate script-loader fragment without
claiming execution. This is one partially covered case, not multiple wholly
missed findings. Both conditions correctly described the captured connection
status followed by HTTP 302 in `R0126162`, without inferring a followed redirect
or final retrieval. No material candidate regression was identified.

Both wiki conditions abstained on the URL-only and link-list controls. The
candidate added reported submissions from `OECDEquityJun06Live` to findings;
the baseline already acknowledged those reports in unknowns. That is fuller
description, not a recovered material miss. A residual citation-completeness gap
remains: the candidate says the Dec02 passage in `OECDEquityPrecisionProof@2`
appears three times but quotes only one occurrence. All three are present in the
source; the supplied citation alone does not demonstrate the repetition. No
additional rule was added from this held-out observation.

Held-out comparisons used the frozen prompt-plus-metadata package, so they do
not isolate either change's effect. They contain no direct analogue of the
archive-member category error and no empty bodies. One output per condition on
eight deliberately selected groups cannot establish stable error rates or a
general accuracy improvement.

Offline validation: all 93 unit tests pass. The new regression passes both source
formats through normalization, ingestion, cutting and citation validation,
covering known-empty bodies, Unicode/NUL text and an untrusted source-supplied
length. Rebuilding both complete pinned exports from local archives verified that
every selected body stayed verbatim and only metadata gained the derived count.
Fresh corpus/run directories retain the original baseline.

## Usage and local artifacts

All 66 analysis calls completed: 31 initial discovery/calibration calls, six
unchanged repeats, thirteen candidate discovery/calibration comparisons, and
sixteen held-out baseline/candidate calls. One additional live verification probe
brings the total to 67 calls across 32 distinct public groups and seven calibration
cases. There were no failed or incomplete analysis attempts. Final citations
passed validation; two baseline calibration citations needed mechanical repair.
This validates source locations, not claim meaning.

Structured analysis usage totaled 1,039,881 input tokens (including 445,184 cached)
and 43,845 output tokens (including 14,961 reasoning tokens). The separate plain-CLI
probe reported 13,239 tokens without an input/output breakdown, so it is excluded
from those totals. Summed analysis attempt duration was 1,417.409 seconds, not
wall-clock time. No monetary cost is inferred. Per-stage counts and usage are
saved in `runs/incident-pilot-varied-20261021/measurements.json`.

Artifacts under `data/` and `runs/` remain ignored by Git. The pilot's root is
`incident-pilot-varied-20261021` under each directory. It retains selection rules,
source hashes, original and regenerated inputs, the design/comparison plan,
model-verification evidence, frozen prompts, every attempt and token record,
source inventories and per-finding reviews. Baseline, unchanged repeats, candidate
comparisons and held-out runs are separate directories. Calibration labels and
review judgments remain outside analyst inputs.

The sample excludes groups above 16,000 baseline normalized characters, including
metadata, contains only single-cut groups, and uses reused synthetic controls.
It does not measure full-corpus accuracy, cross-cut reconstruction, stable error
rates, authenticated participants, or execution of the preserved programs.
