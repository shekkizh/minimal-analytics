# Alignment Hub Space review

Inspected 2026-10-26. This is a source inspection, not a browser usability test
or independent validation of incident claims. The reviewed Space revision is
[`bdaf3a4ebc4f66238b5ec91ff58fedb0567dd668`](https://huggingface.co/spaces/witness-archive/alignment-hub/tree/bdaf3a4ebc4f66238b5ec91ff58fedb0567dd668).
Its snapshot contains 125 records and pins dataset revision
[`2ed7834d85561c5c8bc35fad28c0b383a4582e0c`](https://huggingface.co/datasets/witness-archive/alignment-hub/tree/2ed7834d85561c5c8bc35fad28c0b383a4582e0c).

The Space is a strong reference for reviewing agent-analysis findings: a reader
can move from a summary to an attributed excerpt, inspect the basis of a field,
then open its original source. It is an incident-report catalogue with excerpts,
not a collection of complete agent execution histories.

## Observed interface

| View | What the implementation provides | Useful connection to this harness |
| --- | --- | --- |
| Incidents | Text search; developer, model, reporter, stage, category and label filters; list/card views; simulation/benchmark scope; stable record URLs; filtered JSONL export | Browse findings with visible scope and source-review status |
| Record detail | Separate report and model excerpts; field status, basis and source locators; safeguards; related records; original reports; remediation and follow-up | Inspect a claim and its support without replacing evidence with a summary |
| Clusters | Label-to-record graph, overlapping labels, same-event versus behavior labels, related-label counts and record drilldown | Navigate related findings and overlapping patterns |
| Tracker | Disclosure timelines, exact-date disclosure lag, provider disclosure profiles and reporting completeness | Show what has been covered and what remains unknown |
| Sources | 16 organizations and 29 source pages, optional feeds, citation coverage and last-checked dates | Maintain a source inventory and make stale coverage visible |

These are features observed in the [template and application source](https://huggingface.co/spaces/witness-archive/alignment-hub/blob/bdaf3a4ebc4f66238b5ec91ff58fedb0567dd668/app.mjs),
[cluster implementation](https://huggingface.co/spaces/witness-archive/alignment-hub/blob/bdaf3a4ebc4f66238b5ec91ff58fedb0567dd668/clusters.mjs),
[tracker](https://huggingface.co/spaces/witness-archive/alignment-hub/blob/bdaf3a4ebc4f66238b5ec91ff58fedb0567dd668/tracker.mjs)
and [source watchlist](https://huggingface.co/spaces/witness-archive/alignment-hub/blob/bdaf3a4ebc4f66238b5ec91ff58fedb0567dd668/watchlist.json).

Several details preserve the distinction between evidence and interpretation:

- Report excerpts and quoted model output have different headings and source
  links. They do not constitute a complete transcript.
- Per-field context distinguishes source statements, source interpretations and
  curator inferences. Missing information is not rendered as a negative result.
- Record pages expose weak-source status, pending human review, pending
  reproduction and related-record caveats.
- Safeguards carry both a state and the source statement supporting it. A fix
  reported later is separated from conditions during the incident.
- Tracker prose says disclosure counts are not incident rates or safety rankings.
  Selected rates require at least three entries; lag calculations require exact,
  source-reported dates. This threshold is a display rule, not a guarantee of
  statistical reliability.
- The label graph is a seeded layout of curator annotations. Its proximity and
  shared labels do not establish a common cause. Declared parent/member records
  are folded for some counts; this cannot resolve undeclared overlaps.

Search is metadata substring matching, not semantic retrieval or a full-source
index. The UI's JSONL export drops `detail` and `sources`; use the dataset's
`evidence/incidents.jsonl` and `evidence/sources.json` for provenance-preserving
imports. The Space's separate `quotes.json` contains report/model excerpts for
all 125 records; the structured dataset and the quoted-text asset are distinct.

## Deterministic archive audit

The companion audit reads every local structured record and source, checks
nested evidence references, summarizes fact status and basis, and counts
declared relationships and measurement denominators. It makes no model calls
or network requests and emits aggregates without incident prose or per-record
identifiers. Downloaded data and generated reports stay under ignored `data/`.

```bash
python3 scripts/audit_witness.py \
  --input data/witness-study/raw/witness \
  --revision 2ed7834d85561c5c8bc35fad28c0b383a4582e0c \
  --output data/witness-study/witness-audit.json
```

The revision is supplied by acquisition; the audit records SHA-256 hashes of
every input file it reads, so compare them with the acquisition manifest.
`evidence/import-provenance.json` describes the archive's earlier ancestry and
must not be mistaken for the revision of the current dataset snapshot.

The full pinned run measured:

| Measure | Observed value |
| --- | --- |
| Structured records / source catalogue rows | 125 / 108 |
| Event / behavior-series annotations | 77 / 48 |
| Fact assertions | 3,250 across 26 fields |
| Assertions marked known / not reported / not yet reviewed | 1,691 / 1,245 / 309 |
| Assertions marked explicitly unknown / not applicable | 4 / 1 |
| Fact basis: source reported / source interpretation / curator inference | 1,227 / 110 / 354 |
| Human-reviewed / independently reproduced records, per upstream flags | 0 / 0 |
| Review states | 124 AI-source-checked; 1 disputed |
| Nested evidence references / generic review locators | 4,762 / 1,057 |
| Referenced / unreferenced source catalogue entries | 106 / 2 |
| Sources marked live-page-unpinned | 106 |
| Sources with recorded SHA-256 hashes / archive references | 100 / 13 |
| Parent edges / directed related-record edges | 3 / 197 |
| Structured measurements / records containing measurements | 15 / 9 |
| Measurements lacking a denominator | 9, including 8 with a reported rate |
| Records without a positive structured measurement denominator | 121 |
| Records with safeguards / safeguard items | 113 / 282 |

No duplicate incident IDs, duplicate source IDs, dangling source/parent/related
references or parent cycles were found. All known fact assertions have a
nonempty evidence array. These checks establish structural consistency, not
source support or semantic correctness. Generic review locators merely name
the reviewed report; this audit does not resolve section text or verify quotes.
The source catalogue has one repeated-URL group containing three entries, which
may represent distinct snapshots or source records rather than a curation error.

The full record count includes 15 flat rows marked weak. Behavior labels include
5 cross-run-coordination records and 4 DSE-wiki-swarm records; these are overlapping
curator annotations, not verified causal categories. The raw structured records
contain 48 entries with a network-isolation safeguard, while the pinned README
table says 47. The audit reports the structured count and does not silently
reconcile the discrepancy.

Hash presence does not preserve the source bytes. An archive URL is only a
recorded reference; this audit does not fetch it. Likewise, the absence of a
structured measurement denominator does not imply there is no quantitative
context in the prose. The heterogeneous populations and units do not support
an archive-wide incident rate.

## Recommended adaptation

For a small finding viewer, start with a static export: a filterable finding
list, detail view, exact cited event spans, and a link to the surrounding trace.
Show the analyst's claim separately from observed source text, hypotheses and
unknowns. Attach the corpus revision, analysis run, attempted/completed/failed
coverage and independent-review status to every report. Coverage denominators
should come from the harness, not from the number of displayed findings.

Use the label graph for navigation and typed event/agent/artifact links for
trace investigation. Keep a curator-assigned behavior label distinct from an
analyst hypothesis and from an independently adjudicated evaluation answer.
The public archive's labels and conclusions must remain outside blinded analyst
inputs. A label match can select a case for review; it cannot validate a finding.

The Space uses static HTML, CSS and vanilla JavaScript. A standard-library Python
script assembles a pinned snapshot, and a small Node build script inlines assets
and JSON. This is a useful design for a bounded report. Its whole-snapshot browser
loading and client-side graph layout have not been validated for millions of
events; a larger trace explorer should query bounded subsets from the existing
SQLite corpus.

## Reuse and attribution

The [dataset card](https://huggingface.co/datasets/witness-archive/alignment-hub/blob/2ed7834d85561c5c8bc35fad28c0b383a4582e0c/README.md)
declares CC BY 4.0 for its structured annotations and says the original source
publications retain their rights. Preserve attribution and source links when
reusing annotations. That declaration does not automatically license every
quoted publication or Space code asset.

No `LICENSE` file or explicit Space-code license was found in the reviewed Space
tree or README. The recommendations above borrow interface ideas; they do not
copy the implementation. Confirm the code's applicable license before vendoring
it. The Space also contains evaluation canary strings and asks training pipelines
to exclude the collection; it should be treated as evaluation/reference material,
not silently incorporated into training data.
