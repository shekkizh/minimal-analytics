# Working on minimal-analytics

Keep the harness small and dependency-free. Analyst behavior lives in
`agents/codex/PROMPT.md`; research questions live in `tasks/`. Preserve source
evidence and explicitly distinguish observations, hypotheses and unknowns.
Do not turn empty results, missing jobs, model agreement or exact citations into
proof of semantic correctness. Do not expose evaluation labels to analysts.

Run `python3 -m unittest discover -s tests` after changing the pipeline. Live
Codex calls consume account usage; keep smoke runs bounded. Document actual
corpus sizes and never claim million-log semantic validation from a synthetic
storage benchmark. Keep downloaded data and run artifacts out of commits.
