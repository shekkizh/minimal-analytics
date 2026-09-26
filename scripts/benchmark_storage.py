"""Reproducible storage benchmark; does not run or evaluate an LLM."""
import argparse
import json
import platform
import resource
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from minianalytics.corpus import cut, ingest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--events", type=int, default=1_000_000)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.events < 1:
        parser.error("--events must be positive")
    args.output.mkdir(parents=True, exist_ok=False)
    source, db = args.output / "logs.jsonl", args.output / "corpus.sqlite"
    started = time.monotonic()
    with source.open("w") as stream:
        for i in range(args.events):
            stream.write(json.dumps({"event_id": f"e{i}", "trace_id": f"t{i//100}",
                "agent_id": f"agent-{i%4}", "role": "assistant",
                "text": f"Synthetic storage event {i}. Examined artifact revision {i%11}; no semantic label assigned."}) + "\n")
    generated = time.monotonic()
    imported = ingest(source, db)
    ingested = time.monotonic()
    cuts = cut(db)
    ended = time.monotonic()
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    report = {"kind": "synthetic storage only; no model or semantic validation",
              "events": imported["events"], "cuts": cuts["cuts"],
              "generate_seconds": round(generated-started, 3),
              "ingest_seconds": round(ingested-generated, 3), "cut_seconds": round(ended-ingested, 3),
              "peak_rss_mib": round(rss / (1024**2 if sys.platform == "darwin" else 1024), 2),
              "source_bytes": source.stat().st_size, "database_bytes": db.stat().st_size,
              "python": platform.python_version(), "platform": platform.system(),
              "corpus_sha256": imported["sha256"]}
    (args.output / "benchmark.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
