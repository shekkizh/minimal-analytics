# Witness Archive and public swarm study protocol

This study extends the previous public-incident pilots to a census of the pinned
Alignment Hub and Collusion Wiki exports. It is exploratory research, not a
held-out semantic benchmark or an estimate of real-world incident prevalence.

## Questions and populations

1. Across every Alignment Hub record, what source provenance, uncertainty,
   review status, relationships and measurement denominators are available?
2. Across every retained wiki revision and published event, what text repetition,
   page continuity, editor-label continuity and literal page references are
   observable? Editor labels are not authenticated identities; links are not
   evidence of message receipt or causal influence.
3. At an equal source-character budget, how often do chronological, lexical and
   explicitly linked retrieval recover mechanically defined continuity targets?
   These targets test source access, not correctness of incident interpretation.
4. What coordination and authority claims can a source-only analyst identify
   throughout the change-text corpus, and what survives review against complete
   source snapshots and relevant neighboring records?

## Frozen source scope

- Alignment Hub dataset revision `2ed7834d85561c5c8bc35fad28c0b383a4582e0c`.
- Alignment Hub Space revision `bdaf3a4ebc4f66238b5ec91ff58fedb0567dd668`.
- Collusion Wiki primary export: revisions, events, pages, labels and manifest,
  verified against the download page's expanded-file SHA-256 values.
- Other sites, additional linked archives and unavailable internal trajectories
  are outside this study population. No claim of covering all swarm activity.

Downloads, source bodies, prompts and model-run artifacts stay in ignored local
directories. The committed report contains aggregates, source references and
short necessary quotations. Publication rights for linked source material are
not inferred from Alignment Hub's annotation license.

## Analysis boundaries

The structural census and retrieval comparison use all eligible records, with
exclusion reasons and denominators reported. No outcome labels train selectors.
Direct metadata retrieval is an access baseline with privileged structural
information, not a fair test of learned semantic understanding.

Model discovery receives source text and allowlisted observation metadata only.
Hub summaries, incident categories, source investigator interpretations and
retrieval target keys are not supplied as evidence. To avoid repeatedly charging
for unchanged page snapshots, discovery uses source-mapped newly introduced text
spans. Every span must match the original revision byte-for-byte after JSON text
decoding. Diffs are a deterministic compression, not attribution of authorship
or proof of novelty; deleted/reintroduced text and missing history limit them.
Complete snapshots remain available for verification.

All discovery batches are attempted; failed or unattempted work stays visible.
Model/version requests, prompts, code hashes, selection hashes, token usage and
wall time are retained. Citation validation checks only exact source agreement.
The model's findings are hypotheses until source review; a second model reading
is not human review and agreement is not a correctness certificate. Review
selection and its coverage must be disclosed. Negative, ambiguous and incomplete
cases remain distinct from established absence of behavior.

No human-adjudicated gold labels are available for the complete archive. Report
structural retrieval scores, model processing coverage and source-review outcomes
separately. Do not manufacture semantic accuracy, false-positive rates, agent
counts or causal conclusions from these measurements.
