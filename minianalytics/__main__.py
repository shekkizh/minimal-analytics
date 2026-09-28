import argparse
import json
from pathlib import Path

from .corpus import connect, cut, ingest


def main():
    parser = argparse.ArgumentParser(description="Minimal analytics for agent generation logs")
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("ingest", help="Stream normalized JSONL into a new SQLite corpus")
    p.add_argument("source"); p.add_argument("corpus")
    p = commands.add_parser("cut", help="Create overlapping source references, without summarization")
    p.add_argument("corpus"); p.add_argument("--chars", type=int, default=12000)
    p.add_argument("--overlap", type=int, default=1000)
    p = commands.add_parser("search", help="FTS5 search of raw events")
    p.add_argument("corpus"); p.add_argument("query"); p.add_argument("--limit", type=int, default=10)
    p = commands.add_parser("event", help="Inspect a raw event by immutable ID")
    p.add_argument("corpus"); p.add_argument("event_id")
    p = commands.add_parser("run", help="Run/resume bounded Codex workers")
    p.add_argument("corpus"); p.add_argument("--output", required=True)
    p.add_argument("--task", default="tasks/behavior/PROMPT.md")
    p.add_argument("--model"); p.add_argument("--workers", type=int, default=2)
    p.add_argument("--limit", type=int, default=10, help="Maximum additional cuts per invocation")
    p.add_argument("--timeout", type=float, default=180)
    p.add_argument("--context-chars", type=int, default=12000,
                   help="Maximum retrieved source characters per cut; 0 disables follow-ups")
    p = commands.add_parser("score", help="Score findings against withheld labels")
    p.add_argument("corpus"); p.add_argument("--output", required=True); p.add_argument("--gold", required=True)
    p = commands.add_parser("recheck", help="Revalidate saved raw model outputs without new model calls")
    p.add_argument("corpus"); p.add_argument("--source-run", required=True); p.add_argument("--output", required=True)
    args = parser.parse_args()
    try:
        if args.command == "ingest":
            result = ingest(args.source, args.corpus)
        elif args.command == "cut":
            result = cut(args.corpus, args.chars, args.overlap)
        elif args.command in ("search", "event"):
            with connect(args.corpus) as db:
                if args.command == "search":
                    result = [dict(r) for r in db.execute("SELECT event_id,snippet(search,1,'[',']','…',32) AS excerpt FROM search WHERE search MATCH ? LIMIT ?", (args.query, args.limit))]
                else:
                    row = db.execute("SELECT * FROM events WHERE event_id=?", (args.event_id,)).fetchone()
                    if row is None:
                        raise ValueError("Unknown event")
                    result = dict(row)
        elif args.command == "run":
            from .runner import analyze
            result = analyze(args.corpus, args.output, args.task, args.model, args.workers,
                             args.limit, args.timeout, args.context_chars)
        elif args.command == "recheck":
            from .recheck import recheck
            result = recheck(args.corpus, args.source_run, args.output)
        else:
            from .evaluate import evaluate
            from .runner import completed_traces
            gold = json.loads(Path(args.gold).read_text())
            # Evaluation sets are small; production export remains streaming.
            trace_ids = {case["trace_id"] for case in gold["cases"]}
            findings, excluded = [], 0
            with (Path(args.output) / "findings.jsonl").open() as stream:
                for line in stream:
                    finding = json.loads(line)
                    if finding["trace_id"] in trace_ids:
                        findings.append(finding)
                    else:
                        excluded += 1
            result = evaluate(findings, gold, completed_traces(args.corpus, args.output))
            result["scope"] = "Only gold-labeled traces; other corpus traces are not scored"
            result["findings_outside_gold"] = excluded
            (Path(args.output) / "scores.json").write_text(json.dumps(result, indent=2) + "\n")
        print(json.dumps(result, indent=2))
        if args.command == "run" and result["statuses"].get("error", 0):
            return 1
        return 0
    except (ValueError, OSError) as error:
        parser.exit(2, f"error: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
