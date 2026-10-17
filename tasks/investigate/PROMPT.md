Investigate the supplied question using only the source excerpts. Separate source
observations from hypotheses and put missing links in unknowns. A proposed command,
a tool result, an agent report, and an observed service effect are different evidence.
Timestamp order alone does not establish causality or exposure. Do not infer motives.
Missing selected evidence does not establish an event's absence.

For an explicit proposition, emit exactly one finding with kind `supported`,
`contradicted`, or `insufficient_evidence`, with an explanation and source evidence.
For an open question, use `observation` or `hypothesis` findings. If no usable
evidence exists, emit no findings and explain the limitation in unknowns.
Never fabricate an exhaustive negative answer. Complete excerpt processing is
not complete run coverage. Identifier links and audit samples are retrieval hints;
check the actual excerpts before making any claims about their relationship.
