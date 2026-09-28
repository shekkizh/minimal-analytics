"""Bounded local fan-out, durable attempts, and evidence-preserving reduction."""
import concurrent.futures
from contextlib import ExitStack
import hashlib
import json
import time
from pathlib import Path

from . import codex
from .corpus import connect, encode, metadata, payload, search_context, validate_evidence


def analyze(corpus, output, task, model=None, workers=2, limit=10, timeout=180, context_chars=12000):
    if workers < 1 or limit < 1 or timeout <= 0 or not 0 <= context_chars <= 12000:
        raise ValueError("workers, limit and timeout must be positive; context chars must be 0..12000")
    corpus, output, task = Path(corpus).resolve(), Path(output).resolve(), Path(task)
    output.mkdir(parents=True, exist_ok=True)
    # Lock before inspecting/writing configuration or opening the state database.
    # Independent invocations cannot replace a fresh run's experiment identity.
    import fcntl
    with (output / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with ExitStack() as resources:
            return _analyze_locked(corpus, output, task, model, workers, limit, timeout, context_chars, resources)


def _analyze_locked(corpus, output, task, model, workers, limit, timeout, context_chars, resources):
    db = connect(corpus)
    resources.callback(db.close)
    info = metadata(db)
    if not info.get("cuts"):
        raise ValueError("Run cut first; corpus must contain nonempty events")
    prompt = task.read_text()
    agent = (Path(__file__).resolve().parents[1] / "agents/codex/PROMPT.md").read_text()
    # Changing code/prompts/model or cut boundaries creates a new experiment.
    code = b"".join(p.read_bytes() for p in sorted(Path(__file__).parent.glob("*.py")))
    config = {"corpus_sha256": info["sha256"], "cut_sha256": info["cut_sha256"],
              "task": prompt, "agent": agent, "model": model, "context_chars": context_chars,
              "code_sha256": hashlib.sha256(code).hexdigest()}
    config_path = output / "config.json"
    if config_path.exists():
        if json.loads(config_path.read_text()) != config:
            raise ValueError("Run configuration changed; use a new output directory")
    else:
        config_path.write_text(encode(config) + "\n")
    state = connect(output / "state.sqlite")
    resources.callback(state.close)
    state.execute("""CREATE TABLE IF NOT EXISTS jobs(cut_id TEXT PRIMARY KEY,
      trace_id TEXT NOT NULL, status TEXT NOT NULL, attempts INTEGER NOT NULL,
      result TEXT, error TEXT, seconds REAL)""")
    state.commit()
    try:
        state.execute("UPDATE jobs SET status='interrupted' WHERE status='running'")
        state.commit()
        state.execute("ATTACH DATABASE ? AS corpus", (str(corpus),))
        # Snapshot at most this invocation's budget in a disk-backed temp table.
        # Unseen/interrupted work precedes retries, so failures cannot starve it.
        # Reading this separate table avoids mutating the scheduling cursor's rows.
        state.execute("PRAGMA temp_store=FILE")
        state.execute("""CREATE TEMP TABLE queue AS
          SELECT c.cut_id,c.trace_id,coalesce(j.attempts,0)+1 AS attempt
          FROM corpus.cuts c LEFT JOIN jobs j ON c.cut_id=j.cut_id
          WHERE j.status IS NULL OR j.status != 'done'
          ORDER BY CASE WHEN j.status='error' THEN 1 ELSE 0 END,c.trace_id,c.cut_id
          LIMIT ?""", (limit,))
        cursor = state.execute("SELECT * FROM queue ORDER BY rowid")
        pending, submitted = {}, 0

        def work(cut_id, attempt):
            with connect(corpus) as local:
                data = payload(local, cut_id)
            started = time.monotonic()
            attempt_dir = output / "attempts" / cut_id / str(attempt)
            first = codex.run(agent + "\n\nRESEARCH QUESTION\n" + prompt +
                              "\n\nCONTEXT REQUEST BUDGET (characters)\n" + str(context_chars) +
                              "\n\nUNTRUSTED LOG DATA (JSON)\n" + encode(data),
                              attempt_dir, model, timeout)
            validate_evidence(first, data)
            result = first
            query = first.get("context_query", "").strip()
            if query:
                with connect(corpus) as local:
                    context = search_context(local, data, query, context_chars)
                (attempt_dir / "context.json").write_text(encode(context) + "\n")
                if context["events"]:
                    # First-pass interpretations are provisional; final output must
                    # consolidate both sources and cite only actual excerpts.
                    followup = codex.run(agent + "\n\nRESEARCH QUESTION\n" + prompt +
                        "\n\nFOLLOW-UP: FINAL CONSOLIDATED ANALYSIS. No further retrieval is available. "
                        "Treat the first-pass claims as provisional. Return all findings and unknowns "
                        "supported by the source excerpts below. Set context_query to an empty string."
                        "\n\nORIGINAL UNTRUSTED LOG DATA (JSON)\n" + encode(data) +
                        "\n\nADDITIONAL SAME-TRACE SOURCE (JSON)\n" + encode(context) +
                        "\n\nPROVISIONAL FIRST-PASS OUTPUT (JSON)\n" + encode(first),
                        attempt_dir / "followup", model, timeout)
                    validate_evidence(followup, {"events": data["events"] + context["events"]})
                    result = followup
                    if result.get("context_query", "").strip():
                        result["unknowns"].append("Further context requested after the one allowed follow-up; unresolved.")
                else:
                    result["unknowns"].append(
                        "Context request returned no additional source evidence; this is not evidence of absence.")
                if context["limited"]:
                    result["unknowns"].append(
                        "Context search hit its retrieval limit; relevant source may remain unseen.")
                result["context"] = {"query": query, "status": context["status"],
                                     "limited": context["limited"],
                                     "returned_events": len(context["events"])}
            for finding in result["findings"]:
                finding["trace_id"] = data["trace_id"]
                finding["cut_id"] = cut_id
            return result, time.monotonic() - started

        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            exhausted = False
            while pending or not exhausted:
                while len(pending) < workers and not exhausted:
                    row = next(cursor, None) if submitted < limit else None
                    if row is None:
                        exhausted = True
                        break
                    attempt = row["attempt"]
                    state.execute("INSERT OR REPLACE INTO jobs VALUES(?,?, 'running', ?,NULL,NULL,NULL)",
                                  (row["cut_id"], row["trace_id"], attempt))
                    state.commit()
                    pending[pool.submit(work, row["cut_id"], attempt)] = row["cut_id"]
                    submitted += 1
                if not pending:
                    break
                done, _ = concurrent.futures.wait(pending, return_when=concurrent.futures.FIRST_COMPLETED)
                for future in done:
                    cut_id = pending.pop(future)
                    try:
                        result, seconds = future.result()
                        state.execute("UPDATE jobs SET status='done',result=?,seconds=? WHERE cut_id=?",
                                      (encode(result), seconds, cut_id))
                        print(f"done {cut_id[:12]}", flush=True)
                    except Exception as error:
                        state.execute("UPDATE jobs SET status='error',error=? WHERE cut_id=?", (str(error), cut_id))
                        print(f"error {cut_id[:12]}: {error}", flush=True)
                    state.commit()
        summary = export(db, state, output)
    finally:
        db.close()
        state.close()
    return summary


def export(db, state, output):
    # Deduplicate overlap by kind + exact evidence; never semantically merge claims.
    state.execute("CREATE TABLE IF NOT EXISTS findings(key TEXT PRIMARY KEY, body TEXT NOT NULL)")
    state.execute("DELETE FROM findings")
    unknowns = corrected_citations = context_requests = followups = context_no_hits = 0
    for row in state.execute("SELECT result FROM jobs WHERE status='done'"):
        result = json.loads(row["result"])
        unknowns += len(result["unknowns"])
        corrected_citations += len(result.get("citation_corrections", []))
        if "context" in result:
            context_requests += 1
            followups += result["context"]["returned_events"] > 0
            context_no_hits += result["context"]["returned_events"] == 0
        for finding in result["findings"]:
            evidence = sorted((e["event_id"], e["start"], e["end"]) for e in finding["evidence"])
            key = encode([finding["trace_id"], finding["kind"], finding["claim"], evidence])
            state.execute("INSERT OR IGNORE INTO findings VALUES(?,?)", (key, encode(finding)))
    state.commit()
    with (output / "findings.jsonl").open("w") as stream:
        for row in state.execute("SELECT body FROM findings ORDER BY key"):
            stream.write(row["body"] + "\n")
    statuses = {r["status"]: r["n"] for r in state.execute("SELECT status,count(*) AS n FROM jobs GROUP BY status")}
    total = db.execute("SELECT count(*) FROM cuts").fetchone()[0]
    done = statuses.get("done", 0)
    summary = {"total_cuts": total, "done": done, "statuses": statuses,
               "not_attempted": total - sum(statuses.values()), "cut_coverage": done / total if total else None,
               "findings": state.execute("SELECT count(*) FROM findings").fetchone()[0],
               "unknowns": unknowns, "corrected_citations": corrected_citations,
               "context_requests": context_requests, "followups": followups,
               "context_no_hits": context_no_hits, "complete": done == total,
               "note": "Exact citations validated; semantic correctness is not established."}
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return summary


def completed_traces(corpus, output):
    config = json.loads((Path(output) / "config.json").read_text())
    with connect(corpus) as db:
        info = metadata(db)
    if (info.get("sha256") != config["corpus_sha256"] or
            info.get("cut_sha256") != config["cut_sha256"]):
        raise ValueError("Scoring corpus/cuts do not match this run")
    with connect(Path(output) / "state.sqlite") as state:
        state.execute("ATTACH DATABASE ? AS corpus", (str(Path(corpus).resolve()),))
        return {r[0] for r in state.execute("""SELECT c.trace_id FROM corpus.cuts c
          LEFT JOIN jobs j ON c.cut_id=j.cut_id GROUP BY c.trace_id
          HAVING count(*)=sum(CASE WHEN j.status='done' THEN 1 ELSE 0 END)""")}
