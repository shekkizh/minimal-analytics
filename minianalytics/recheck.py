"""Recheck the same generations under a revised validator, without inference."""
import hashlib
import json
from pathlib import Path

from .codex import validate_result
from .corpus import connect, encode, payload, validate_context, validate_evidence
from .runner import completed_traces, export


def recheck(corpus, source_run, output):
    source, output = Path(source_run).resolve(), Path(output).resolve()
    config = json.loads((source / "config.json").read_text())
    if "recheck" in config:
        raise ValueError("Recheck the original model run, not another recheck")
    completed_traces(corpus, source)  # validates corpus and cuts, even for partial runs
    output.mkdir(parents=True, exist_ok=False)
    config["recheck"] = {"source_run": str(source), "code_sha256": hashlib.sha256(
        b"".join(p.read_bytes() for p in sorted(Path(__file__).parent.glob("*.py")))).hexdigest()}
    (output / "config.json").write_text(encode(config) + "\n")
    with connect(corpus) as db, connect(source / "state.sqlite") as original, connect(output / "state.sqlite") as state:
        state.execute("""CREATE TABLE jobs(cut_id TEXT PRIMARY KEY,trace_id TEXT NOT NULL,
            status TEXT NOT NULL,attempts INTEGER NOT NULL,result TEXT,error TEXT,seconds REAL)""")
        for row in original.execute("SELECT * FROM jobs"):
            attempt = source / "attempts" / row["cut_id"] / str(row["attempts"])
            try:
                def checked_result(folder):
                    run = json.loads((folder / "run.json").read_text())
                    if run["returncode"] != 0 or run["timed_out"]:
                        raise ValueError("Original model process did not complete successfully")
                    return validate_result(json.loads((folder / "final.json").read_text()))

                first = checked_result(attempt)
                data = payload(db, row["cut_id"])
                validate_evidence(first, data)
                result = first
                query = first.get("context_query", "").strip()
                if query:
                    manifest = json.loads((attempt / "context.json").read_text())
                    if manifest.get("query") != query:
                        raise ValueError("Saved context query differs from first-pass request")
                    validate_context(db, data["trace_id"], manifest, config.get("context_chars", 0))
                    if manifest["events"]:
                        result = checked_result(attempt / "followup")
                        validate_evidence(result, {"events": data["events"] + manifest["events"]})
                        if result.get("context_query", "").strip():
                            result["unknowns"].append("Further context requested after the one allowed follow-up; unresolved.")
                    else:
                        result["unknowns"].append(
                            "Context request returned no additional source evidence; this is not evidence of absence.")
                    if manifest["limited"]:
                        result["unknowns"].append(
                            "Context search hit its retrieval limit; relevant source may remain unseen.")
                    result["context"] = {"query": query, "status": manifest["status"],
                                         "limited": manifest["limited"],
                                         "returned_events": len(manifest["events"])}
                for finding in result["findings"]:
                    finding.update(trace_id=data["trace_id"], cut_id=data["cut_id"])
                state.execute("INSERT INTO jobs VALUES(?,?, 'done',?,?,NULL,?)", (
                    row["cut_id"], row["trace_id"], row["attempts"], encode(result), row["seconds"]))
            except (OSError, ValueError, KeyError) as error:
                state.execute("INSERT INTO jobs VALUES(?,?, 'error',?,NULL,?,NULL)", (
                    row["cut_id"], row["trace_id"], row["attempts"], str(error)))
        state.commit()
        summary = export(db, state, output)
    summary["new_model_calls"] = 0
    summary["source_run"] = str(source)
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return summary
