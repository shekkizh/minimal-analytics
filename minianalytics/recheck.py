"""Recheck the same generations under a revised validator, without inference."""
import hashlib
import json
from pathlib import Path

from .codex import validate_result
from .corpus import connect, encode, payload, validate_evidence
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
                run = json.loads((attempt / "run.json").read_text())
                if run["returncode"] != 0 or run["timed_out"]:
                    raise ValueError("Original model process did not complete successfully")
                result = validate_result(json.loads((attempt / "final.json").read_text()))
                data = payload(db, row["cut_id"])
                validate_evidence(result, data)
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
