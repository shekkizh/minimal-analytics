"""Stream JSONL into a searchable corpus; cuts are references, never summaries."""
import hashlib
import json
import sqlite3
from pathlib import Path


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def fingerprint(events):
    """Hash normalized event envelopes in import order, excluding evaluation fields."""
    digest = hashlib.sha256()
    for event in events:
        body = {key: event[key] for key in ("event_id", "trace_id", "agent_id", "role", "text")}
        digest.update((encode(body) + "\n").encode())
    return digest.hexdigest()


class Connection(sqlite3.Connection):
    def __exit__(self, *error):
        try:
            return super().__exit__(*error)
        finally:
            self.close()


def connect(path, readonly=False):
    target = Path(path).resolve().as_uri() + "?mode=ro" if readonly else path
    db = sqlite3.connect(target, factory=Connection, uri=readonly)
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
