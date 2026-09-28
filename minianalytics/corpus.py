"""Stream JSONL into a searchable corpus; cuts are references, never summaries."""
import hashlib
import json
import re
import sqlite3
from pathlib import Path


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class Connection(sqlite3.Connection):
    def __exit__(self, *error):
        try:
            return super().__exit__(*error)
        finally:
            self.close()


def connect(path):
    db = sqlite3.connect(path, factory=Connection)
    db.row_factory = sqlite3.Row
    return db


def ingest(source, destination):
    destination = Path(destination)
    if destination.exists():
        raise ValueError(f"Corpus already exists: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    db = connect(destination)
    try:
        db.executescript("""
        CREATE TABLE events(event_id TEXT PRIMARY KEY, trace_id TEXT NOT NULL,
          agent_id TEXT NOT NULL, role TEXT NOT NULL, text TEXT NOT NULL, seq INTEGER NOT NULL);
        CREATE INDEX trace_order ON events(trace_id, seq);
        CREATE VIRTUAL TABLE search USING fts5(event_id UNINDEXED, text);
        CREATE TABLE cuts(cut_id TEXT PRIMARY KEY, trace_id TEXT NOT NULL, spans TEXT NOT NULL);
        CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        """)
        digest = hashlib.sha256()
        count = 0
        with Path(source).open(encoding="utf-8") as stream:
            for line in stream:
                if not line.strip():
                    continue
                row = json.loads(line)
                for key in ("event_id", "trace_id", "agent_id", "role", "text"):
                    if not isinstance(row.get(key), str) or (key != "text" and not row[key]):
                        raise ValueError(f"Event {count}: expected string {key}")
                event = {key: row[key] for key in ("event_id", "trace_id", "agent_id", "role", "text")}
                digest.update((encode(event) + "\n").encode())
                db.execute("INSERT INTO events VALUES(?,?,?,?,?,?)", (*event.values(), count))
                db.execute("INSERT INTO search VALUES(?,?)", (event["event_id"], event["text"]))
                count += 1
                if count % 10000 == 0:
                    db.commit()
        metadata = {"sha256": digest.hexdigest(), "events": count, "source": str(Path(source).resolve())}
        for key, value in metadata.items():
            db.execute("INSERT INTO meta VALUES(?,?)", (key, encode(value)))
        db.commit()
        return metadata
    except BaseException:
        db.close()
        destination.unlink(missing_ok=True)
        raise
    finally:
        db.close()


def metadata(db):
    return {row["key"]: json.loads(row["value"]) for row in db.execute("SELECT * FROM meta")}


def cut(path, chars=12000, overlap=1000):
    if chars < 64 or not 0 <= overlap < chars:
        raise ValueError("Require chars >= 64 and 0 <= overlap < chars")
    db = connect(path)
    count, spans, size, trace = 0, [], 0, None
    digest = hashlib.sha256()

    def save():
        nonlocal count
        body = encode({"trace_id": trace, "spans": spans})
        cut_id = hashlib.sha256(body.encode()).hexdigest()
        db.execute("INSERT INTO cuts VALUES(?,?,?)", (cut_id, trace, encode(spans)))
        digest.update(cut_id.encode())
        count += 1

    try:
        db.execute("DELETE FROM cuts")
        for row in db.execute("SELECT event_id,trace_id,text FROM events ORDER BY trace_id,seq"):
            # SQLite length(TEXT) stops at NUL; Python offsets must include it.
            event = {"event_id": row["event_id"], "trace_id": row["trace_id"], "n": len(row["text"])}
            if trace != event["trace_id"]:
                if spans:
                    save()
                trace, spans, size = event["trace_id"], [], 0
            start = 0
            # Empty messages remain represented in the corpus but carry no excerpt.
            while start < event["n"]:
                if size == chars:
                    save()
                    tail, remaining = [], overlap
                    for old in reversed(spans):
                        take = min(remaining, old["end"] - old["start"])
                        if take:
                            tail.insert(0, {**old, "start": old["end"] - take})
                            remaining -= take
                    spans, size = tail, overlap - remaining
                end = min(event["n"], start + chars - size)
                if spans and spans[-1]["event_id"] == event["event_id"] and spans[-1]["end"] == start:
                    spans[-1]["end"] = end
                else:
                    spans.append({"event_id": event["event_id"], "start": start, "end": end})
                size += end - start
                start = end
        if spans:
            save()
        for key, value in {"cut_sha256": digest.hexdigest(), "cut_chars": chars, "overlap": overlap, "cuts": count}.items():
            db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (key, encode(value)))
        db.commit()
        return {"cuts": count, "chars": chars, "overlap": overlap, "sha256": digest.hexdigest()}
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def payload(db, cut_id):
    row = db.execute("SELECT * FROM cuts WHERE cut_id=?", (cut_id,)).fetchone()
    if row is None:
        raise ValueError(f"Unknown cut: {cut_id}")
    events = []
    for span in json.loads(row["spans"]):
        event = dict(db.execute("SELECT * FROM events WHERE event_id=?", (span["event_id"],)).fetchone())
        events.append({**span, "agent_id": event["agent_id"], "role": event["role"],
                       "text": event["text"][span["start"]:span["end"]]})
    return {"cut_id": cut_id, "trace_id": row["trace_id"], "events": events}


def search_context(db, data, query, chars):
    """Return at most four source excerpts from this cut's trace, never labels.

    Analyst text is converted to quoted FTS terms; it is never SQL or FTS syntax.
    Search is selective, so a missing match is not evidence of absence.
    """
    if not 0 <= chars <= 12000:
        raise ValueError("context chars must be between 0 and 12000")
    terms = re.findall(r"\w+", query, flags=re.UNICODE)[:4]
    manifest = {"query": query, "terms": terms, "events": [], "status": "no_search_terms",
                "limited": False, "candidate_limit": 64}
    if not terms or chars == 0:
        if chars == 0:
            manifest["status"] = "disabled"
        return manifest
    supplied = {}
    for event in data["events"]:
        supplied.setdefault(event["event_id"], []).append((event["start"], event["end"]))
    expression = " OR ".join('"' + term + '"' for term in terms)
    # A cut can contain many matching events. Allow those already supplied to be
    # skipped without consuming the candidate budget for linked evidence.
    rows = db.execute("""SELECT e.event_id,e.trace_id,e.agent_id,e.role,e.text
      FROM search JOIN events e ON e.event_id=search.event_id
      WHERE search MATCH ? AND e.trace_id=?
      ORDER BY bm25(search),e.seq LIMIT ?""",
      (expression, data["trace_id"], len(supplied) + manifest["candidate_limit"] + 1))
    spent = 0
    pattern = re.compile(r"(?<!\w)(?:" + "|".join(re.escape(term) for term in terms) +
                         r")(?!\w)", re.IGNORECASE)
    candidates = 0
    for row in rows:
        text = row["text"]
        match = next((m for m in pattern.finditer(text) if not any(
            start <= m.start() and m.end() <= end for start, end in supplied.get(row["event_id"], []))), None)
        if match is None:
            continue
        candidates += 1
        if candidates > manifest["candidate_limit"]:
            manifest["limited"] = True
            break
        grant = min(3000, chars - spent)
        if grant <= 0 or len(manifest["events"]) == 4:
            manifest["limited"] = True
            break
        start = max(0, match.start() - grant // 4)
        end = min(len(text), start + grant)
        start = max(0, end - grant)
        manifest["events"].append({"event_id": row["event_id"], "start": start,
                                   "end": end, "agent_id": row["agent_id"],
                                   "role": row["role"], "text": text[start:end]})
        spent += end - start
    manifest["status"] = "selected" if manifest["events"] else "no_additional_evidence"
    return manifest


def validate_context(db, trace_id, manifest, chars):
    """Recheck saved retrieval against the immutable corpus before using citations."""
    if not isinstance(manifest, dict) or manifest.get("status") not in (
            "selected", "no_additional_evidence", "no_search_terms", "disabled"):
        raise ValueError("Invalid saved context status")
    events = manifest.get("events")
    if (not isinstance(events, list) or len(events) > 4 or
            any(not isinstance(e, dict) or not isinstance(e.get("text"), str) for e in events) or
            sum(len(e["text"]) for e in events) > chars):
        raise ValueError("Saved context exceeds budget")
    if bool(events) != (manifest["status"] == "selected"):
        raise ValueError("Saved context status disagrees with events")
    for event in events:
        if not isinstance(event, dict) or set(event) != {"event_id", "start", "end", "agent_id", "role", "text"}:
            raise ValueError("Invalid saved context event")
        row = db.execute("SELECT trace_id,agent_id,role,text FROM events WHERE event_id=?",
                         (event["event_id"],)).fetchone()
        if (row is None or row["trace_id"] != trace_id or
                row["agent_id"] != event["agent_id"] or row["role"] != event["role"] or
                type(event["start"]) is not int or type(event["end"]) is not int or
                not 0 <= event["start"] < event["end"] <= len(row["text"]) or
                row["text"][event["start"]:event["end"]] != event["text"]):
            raise ValueError("Saved context does not match same-trace source")


def validate_evidence(result, data):
    """Validate verbatim evidence; audit uniquely resolvable offset corrections.

    Search only supplied excerpts of the cited event. Never change a quote, event
    identity, or interpretation. The caller retains the original model output.
    """
    for finding in result["findings"]:
        if not finding["evidence"]:
            raise ValueError("Finding has no evidence")
        for cite in finding["evidence"]:
            if not cite["quote"] or cite["end"] <= cite["start"]:
                raise ValueError("Empty or reversed evidence span")
            matches = [e for e in data["events"] if e["event_id"] == cite["event_id"]
                       and e["start"] <= cite["start"] < cite["end"] <= e["end"]]
            if any(e["text"][cite["start"]-e["start"]:cite["end"]-e["start"]] == cite["quote"] for e in matches):
                continue
            occurrences = set()
            for event in data["events"]:
                if event["event_id"] != cite["event_id"]:
                    continue
                position = event["text"].find(cite["quote"])
                while position != -1:
                    start = event["start"] + position
                    occurrences.add((start, start + len(cite["quote"])))
                    if len(occurrences) > 1:
                        raise ValueError(f"Ambiguous evidence offsets: {cite['event_id']}")
                    position = event["text"].find(cite["quote"], position + 1)
            if not occurrences:
                raise ValueError(f"Evidence does not match supplied source: {cite['event_id']}")
            original = {key: cite[key] for key in ("event_id", "start", "end")}
            cite["start"], cite["end"] = next(iter(occurrences))
            resolved = {key: cite[key] for key in ("event_id", "start", "end")}
            result.setdefault("citation_corrections", []).append({"original": original, "resolved": resolved})
