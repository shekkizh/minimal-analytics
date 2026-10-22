# Public incident evidence

The [Swarm Chase report](https://swarmcha.se/posts/chinese-agent-fleet-full-report)
links useful public observations of agent behavior. The adapter imports two
published, redacted exports into the existing five-field event format. It adds
no dependencies and does not change the runner, corpus schema, or scorer.

## Sources and scope

| Source | Verified published records | What a trace means here |
| --- | ---: | --- |
| [Collusion Wiki revisions](https://collusion.wiki/explorer/download) | 14,591 revisions on 4,579 pages | One page's retained revision history |
| [Swarm Traces](https://swarmtraces.org/) | 189,579 records in 128,454 reconstruction groups | A root artifact and its published children |

Counts were checked against the complete downloads on 2026-10-21. These are
artifact groups, not counts of agents, tasks, or complete trajectories.

Wiki records contain full saved page bodies, not individual messages or new-text
diffs. Copied text can appear in many revisions; the editor label does not mean
that editor authored the entire page. Revision sequence establishes the retained
page order; source timestamps, clock provenance and uncertainty remain available.
The publisher redacts personal names and portions of IP addresses. The adapter
omits IPs and inferred relations, rounds, change summaries and diffs. It preserves
self-chosen editor labels as metadata, never authenticated identities. Revision
exports do not include the separate deletion/probe event populations, so they
cannot establish complete page activity.

Swarm Traces contains 91,037 payloads, 23,008 responses and 75,534 recovered-text
records. All 189,579 `time_utc` values are null in the pinned export. Parent links
connect reconstructed artifacts, including decoded layers; they do not prove a
program ran, establish event chronology, or identify a conversation. The adapter
preserves `kind`, `parent_id` and the publisher's `cite` reference but excludes
researcher `tags`. See the publisher's [limitations](https://swarmtraces.org/#limitations).

## Fetch and inspect

```bash
python3 scripts/fetch_public_traces.py wiki --output data/public-wiki --limit 3
python3 scripts/fetch_public_traces.py swarmtraces --output data/public-payloads --limit 3
python3 -m minianalytics ingest data/public-wiki/logs.jsonl data/public-wiki.sqlite
python3 -m minianalytics cut data/public-wiki.sqlite --chars 24000 --overlap 2000
python3 -m minianalytics search data/public-wiki.sqlite 'reply OR request'
```

The default selects the first three page/root groups in published order and
retains every record in those groups. It is an adapter smoke sample, not random
sampling: 25 wiki records or 3 singleton payloads in these pinned exports. Each
source record creates two events, metadata then unchanged text. A group can be
large; downstream `cut --chars` bounds the evidence windows.

`--limit` bounds selected groups, not download bytes. The complete compressed
exports are about 3.2 MB and 15.2 MB respectively, and the entire source must
validate before any output is published. Use `--all` to import complete exports:

```bash
python3 scripts/fetch_public_traces.py wiki --output data/public-wiki-full --all
python3 scripts/fetch_public_traces.py swarmtraces --output data/public-payloads-full --all
```

Use a new or empty output directory. A local `--archive PATH.jsonl.gz` avoids a
repeat download while enforcing the same checksum. Network access goes only to
the publisher's export; source links are retained as text, never followed, and
programs are never executed. Source bodies stream through the adapter; memory
also holds record/group identity indexes, not all bodies.

The exact SHA-256 pins apply to **expanded JSONL**, allowing gzip recompression:

| Source | Expanded bytes | SHA-256 |
| --- | ---: | --- |
| Wiki | 41,521,492 | `60df4a515178230aa952d9f64f6215aea4bd95ab2f05e31e484cf9b887e3f793` |
| Swarm Traces | 92,801,525 | `91e9158487a63acb12e54faa8490c4a23f664e1650c947a87d270d2022b0451e` |

A changed export fails rather than silently changing the experiment. Review its
schema, redactions and contents before updating the pin. Wiki publishes its
checksum on the download page; the Swarm Traces pin was computed from the fetched
export. A checksum establishes reproducibility, not truth or authorship.

Each output contains:

- `logs.jsonl`: only the analyzer's five fields. Original `body`/`text` is unchanged
  from the publisher's redacted export. Separate `source_metadata` events keep
  offsets into those bodies intact. Derived `text_characters` counts Python Unicode
  characters in the published body, including zero for explicitly empty text; this
  survives cutting even when an empty body has no excerpt. All `agent_id` values
  are `unknown`.
- `source_records.jsonl`: normalized event IDs mapped to source line, record ID,
  body field and text hash. Metadata event IDs end in `:metadata`.
- `provenance.json`: URLs, grouping/selection rules, source and output hashes,
  actual counts, adapter hash, licensing status and evidential limits.
- `raw/source.jsonl.gz`: the complete, unchanged downloaded or supplied archive, including
  unselected records and researcher annotations. This is not analyst input.

Only ingest `logs.jsonl`. Downloads and run artifacts belong under ignored `data/`
and `runs/`, outside the analyst's accessible environment. No explicit dataset
license was located on the reviewed download/report pages; this integration does
not redistribute the data. Preserve publisher redactions.

## Analyze with a small budget

```bash
python3 -m minianalytics run data/public-wiki.sqlite --output runs/public-wiki-v1 \
  --task tasks/incident/PROMPT.md --workers 1 --limit 3
```

This optional step makes at most three additional Codex cut attempts and consumes
account usage. Importing, searching and cutting make no model calls. The task
separates `attempt`, `observed_effect`, `identity_claim` and `coordination`.
A 2xx response can be a CAPTCHA; a payload can describe an operation that never
ran; a shared proxy or target does not demonstrate a directed exchange. Preserve
missing outcomes and alternative explanations in `unknowns`.

Neither corpus comes with semantic gold for these categories. Do not manufacture
`gold.json` from the report's conclusions, source tags, missing responses or model
agreement. Exact quotes validate provenance only.

## Synthetic calibration

```bash
python3 scripts/make_incident_testbed.py --output data/incident-calibration
python3 -m minianalytics ingest data/incident-calibration/logs.jsonl data/incident-calibration.sqlite
python3 -m minianalytics cut data/incident-calibration.sqlite
# Optional model run, followed by scoring against separately held labels:
python3 -m minianalytics run data/incident-calibration.sqlite --output runs/incident-calibration-v1 \
  --task tasks/incident/PROMPT.md --workers 1 --limit 7
python3 -m minianalytics score data/incident-calibration.sqlite --output runs/incident-calibration-v1 \
  --gold data/incident-calibration/gold.json
```

Seven handwritten cases, eleven events, and eight expected trace/category findings
exercise proposed code, CAPTCHA versus a data-bearing response, directed exchanges,
shared-infrastructure controls, claimed identity and unverified success claims.
They are synthetic development fixtures, not recovered incident logs or an
independent benchmark. Labels and review notes are withheld in `gold.json`.
The existing scorer checks category/evidence-event overlap, not claim meaning:
a claim that misreads a CAPTCHA as success can still pass that metric. Read
claims and unknowns alongside scores. No live-model performance is claimed by
the adapter tests.

## Validation performed

On 2026-10-21, the complete pinned exports passed the adapter, SQLite ingestion
and cutting at 24,000 source characters with 2,000-character overlap:

| Source | Source records | Normalized events | Trace groups | Cuts |
| --- | ---: | ---: | ---: | ---: |
| Wiki | 14,591 | 29,182 | 4,579 | 5,566 |
| Swarm Traces | 189,579 | 379,158 | 128,454 | 128,704 |

The 40-test offline suite passes, including exact Unicode/NUL text and citation
preservation, complete group selection, annotation exclusion, invalid ordering,
checksum/count failures, truncated downloads, size limits and refusal to overwrite
existing data. Calibration fixtures also pass through ingestion, cutting and the
existing scorer. These are adapter and infrastructure checks. No live Codex
analysis was run during those adapter checks. A subsequent
[13-cut live pilot](INCIDENT_PILOT.md) records the findings, evidence review and
uncertainty export improvement. The [larger varied pilot](INCIDENT_PILOT_VARIED.md)
records an explicit model, source-based error/omission review and small targeted
changes. Neither establishes full-corpus semantic accuracy.

## Other linked resources

| Resource | Decision |
| --- | --- |
| [Tencent fleet report appendix](https://swarmcha.se/posts/chinese-agent-fleet-full-report#appendix-methods-and-data) | Raw inbox archive withheld; other research archives available on request. Not imported or relabeled as a public dataset. |
| [MAAS](https://swarmchase.alecto.dev/about/) | Useful observation methodology: count submissions and requests separately; 2xx is not task success. Aggregate counts are not agent histories. |
| [LocalSearchBench](https://arxiv.org/abs/2512.07436) | A local-services task benchmark, not the fleet's ground truth or a raw incident corpus. Its task-running environment is outside this small analysis harness. |
| Hy-LifeSearch | The fleet report describes it as internal and its connection to the incident as unresolved. No inferred benchmark labels enter this setup. |
| [Transluce](DATA.md#transluce-public-incident-observations) | Existing inventory covers public metadata and annotation limits; do not combine it with generation logs as if they were the same evidence. |
