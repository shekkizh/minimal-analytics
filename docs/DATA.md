# Research testbeds

## Who&When: real multi-agent trajectories

[Who&When](https://github.com/ag2ai/Agents_Failure_Attribution) is the starter
generation-log corpus. The downloader pins revision
`f4d2b6da464a826580e59b3a0eae15ea2d642d7c`: 184 JSON traces, totaling 6,785,232
source bytes, from the `Who&When/Algorithm-Generated` and `Who&When/Hand-Crafted`
directories. The repository describes failed tasks from systems using GAIA and
AssistantBench queries. These are research agent runs, not OpenAI incident logs.

```sh
python3 scripts/fetch_who_when.py --output data/who-when --limit 3
# Fetch the complete pinned corpus when needed:
python3 scripts/fetch_who_when.py --output data/who-when-full --limit 184
```

The default alternates systems in numerical filename order: Algorithm-Generated
1, Hand-Crafted 1, Algorithm-Generated 2. This is a reproducible smoke-test sample,
not a random or representative evaluation split. The destination must be empty;
use a new directory to retain previous versions. Downloads use only Python's
standard library. Public GitHub requests can be rate-limited; retry later into an
empty destination. Source bytes are checked against Git blob hashes from the
pinned tree; every selected source gets a SHA-256 in `provenance.json`.

The upstream repository is [MIT licensed](https://github.com/ag2ai/Agents_Failure_Attribution/blob/f4d2b6da464a826580e59b3a0eae15ea2d642d7c/LICENSE),
copyright © 2025 Ming Yin. The downloader preserves the complete notice as
`UPSTREAM_LICENSE`. Original task sources may have their own terms; this project
downloads separately into ignored local data instead of publishing their corpus.

Output files:

- `logs.jsonl`: allowlisted analyzer input (`event_id`, `trace_id`, `agent_id`,
  `role`, `text`). A missing exact question event is prepended under a distinct ID.
  History events keep their original zero-based indices; no event is summarized.
  Agent identity uses `name` where supplied, otherwise the original `role`.
- `attribution.json` and `gold.json`: isolated evaluation labels. The latter uses
  kind `failure` and the upstream decisive event as expected evidence.
- `raw/`: unchanged annotated sources, **not analyzer input**.
- `provenance.json` and `UPSTREAM_LICENSE`: source URLs, revision, hashes,
  normalization description, and license notice.

Only ingest `logs.jsonl`. Do not place the raw corpus, answer labels, or reference
files in a Codex worker's accessible workspace. Withholding labels only from the
prompt does not prevent leakage through filesystem tools. Source `system_prompt`
fields are omitted in this first adapter; this limits role-instruction analysis.
Task ground-truth answers, `mistake_*` fields, and other top-level annotations are
not copied into logs. A literal label appearing in an agent's own generation is
still original evidence and is not textually censored.

The failure prompt is `tasks/failure/PROMPT.md`. Exact decisive-event agreement
with upstream annotation is useful for iteration, but **does not establish causal
truth, complete extraction, or resistance to persuasive narratives**. Cases
contain multiple interacting errors; labels and rationales can be contestable.
The failure-only corpus cannot estimate a false-positive rate on successful
traces. Pair it with synthetic unchanged-action/different-rationalization cases
for monitor susceptibility testing; report those separately from real traces.

## Transluce: public incident observations

[Transluce's agent-activity report](https://transluce.org/agent-activity) links an
[explicit public dataset download](https://transluce.org/data/urlquery-agent-activity-2026-09-23.zip).
Verified on 2026-09-25: 4,570,708 bytes; SHA-256
`969a13fbd7d80d7e1556eef58a347f52ecdd85661c541f6c0d1d6f5e2a86570d`.
The archive root is `urlquery-agent-activity-2026-09-22-v5/`.

Its `all-reports.csv` contains 38,160 public URLQuery report references and
research annotations. Columns are `report_id`, `report_url`, `report_date_utc`,
`timestamp_precision`, `disposition`, `confidence`, `broad_class`,
`why_included`, and `caveat`. The 37,649 included records comprise 6,467 with
significant and 31,182 with suggestive evidence of agent-like activity. There are
79 background controls and 432 review-required rows. Those confidence categories
are not calibrated probabilities or authenticated agent identities.

The archive explicitly excludes full report JSON, response bodies, screenshots,
submitted code, credentials, and private documents. `why_included` is an existing
analyst's interpretation; treating it as raw generation would overstate what an
extraction experiment demonstrates. The public artifacts are incomplete, and
probe activity does not prove successful exploitation.

For a future adapter, download locally, verify the checksum, preserve report IDs
and timestamps, and keep analyst annotations separate from observations. Use
`all-reports.csv` alone rather than concatenating it with its component catalogs.
No license grant was found in the archive; keep fetched data untracked and review
the publisher's terms before redistribution. This repo does not vendor it.

## METR: investigation context, no public raw corpus located

The [METR/OpenAI–Hugging Face incident investigation](https://metr.org/blog/2026-08-26-openai-hugging-face-incident-investigation/)
is motivating research context. No downloadable raw transcript corpus was found
in the report during this review. Its published quotations are not the original
incident dataset. Do not represent synthetic examples, report excerpts, or
Who&When traces as those private incident logs. If an authorized corpus becomes
available, add an adapter preserving original provenance and separately held
investigator labels.

## Public incident reconstructions linked by Swarm Chase

The [public incident guide](PUBLIC_INCIDENTS.md) provides runnable imports for
[Collusion Wiki's published revisions](https://collusion.wiki/explorer/download)
and [Swarm Traces' reconstructed evidence](https://swarmtraces.org/). This adds
external incident evidence alongside Who&When's agent histories. Swarm Traces
is a public reconstruction related to the Hugging Face incident; it does not
supply the private agent transcripts discussed in the METR section above.

The [Tencent fleet report](https://swarmcha.se/posts/chinese-agent-fleet-full-report)
links both sources, but its own raw inbox archive is withheld and its research
archives are available on request. We do not claim to have imported them.
Neither imported public corpus supplies semantic gold labels for this harness.
