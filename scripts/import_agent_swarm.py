#!/usr/bin/env python3
"""Import local agent-swarm evidence without exposing experiment labels.

Archives are streamed, never extracted. One run is buffered for observation-time
ordering; this is bounded by run size, not by corpus size. Time ordering records
when evidence was observed, not when replayed messages originally happened and
not a causal ordering across agents. Unparseable/missing times sort last.

Repeated request messages collapse only with a valid absolute messageOffset,
within the same source session and slot, and unchanged canonical full messages.
System snapshots collapse only while unchanged in the same source session.
A changed value followed by a reversion creates a new event, never a replay.
Explicit null system values remain evidence; absent system fields invalidate
system dedup state. Earlier observations in out-of-order records do not collapse.
Every occurrence (including collapsed copies) has its own provenance row. Model
responses and service events never collapse. Inputs remain untouched.
"""
import argparse
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path, PurePosixPath
import shutil
import tarfile
import tempfile


MISSING = object()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_file(root, relative):
    path = root / relative
    if path.is_symlink() or not path.resolve().is_relative_to(root):
        raise ValueError(f"Unsafe source path: {path}")
    return path


def member_parts(member):
    path = PurePosixPath(member.name)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError(f"Unsafe archive member: {member.name}")
    return path.parts


def source_files(run):
    result = []
    for name in ("agent-homes.tar.gz", "service-artifacts.tar.gz", "config.json"):
        path = safe_file(run, name)
        if path.is_file():
            result.append(path)
    data = safe_file(run, "agent_data")
    if data.is_dir():
        for agent in sorted(data.iterdir()):
            if agent.is_symlink():
                raise ValueError(f"Unsafe agent directory: {agent}")
            if not agent.is_dir():
                continue
            rollout = safe_file(run, str(agent.relative_to(run) / "cli" / "rollout"))
            for path in sorted(rollout.glob("model-io*.jsonl")):
                path = safe_file(run, str(path.relative_to(run)))
                if path.is_file():
                    result.append(path)
    # Prefer authoritative archive service events; accept legacy raw events only
    # when no service archive exists. Derived metrics/reports/state are not read.
    if not any(p.name == "service-artifacts.tar.gz" for p in result):
        for name in ("events.jsonl", "service_artifacts/events.jsonl"):
            path = safe_file(run, name)
            if path.is_file():
                result.append(path)
                break
    return result


def reject_constant(value):
    raise ValueError(f"Invalid JSON number: {value}")


def records(stream, source, member=None):
    for number, raw in enumerate(stream, 1):
        try:
            value = json.loads(raw, parse_constant=reject_constant)
            if not isinstance(value, dict):
                raise ValueError("Expected JSON object")
        except (ValueError, UnicodeError) as exc:
            raise ValueError(f"Malformed record {source}:{member or ''}:{number}: {exc}") from exc
        yield value, {"source": source, "member": member, "line": number,
                      "raw_line_sha256": hashlib.sha256(raw).hexdigest()}


def observation_time(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return float(value)
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is not None:
                return parsed.timestamp()
        except ValueError:
            pass
    return float("inf")


def request_parts(record):
    request = record.get("request")
    if request is None:
        request = {}
    if not isinstance(request, dict):
        raise ValueError("request must be an object or null")
    body = request.get("body")
    body = body if isinstance(body, dict) else request
    body_pointer = "/request/body" if body is not request else "/request"
    # Match agent_swarm.traces.request_parts: native logs can keep conversation
    # tails beside body, and offset precedence is top-level > request > body.
    system_pointer = body_pointer + "/system" if "system" in body else "/request/system"
    messages_pointer = body_pointer + "/messages" if "messages" in body else "/request/messages"
    return (body.get("system", request.get("system", MISSING)), system_pointer,
            body.get("messages", request.get("messages", [])), messages_pointer,
            record.get("messageOffset", request.get("messageOffset", body.get("messageOffset"))))


def read_run(run):
    run = Path(run).resolve()
    if not run.is_dir():
        raise ValueError(f"Missing run directory: {run}")
    files = source_files(run)
    sources = [{"path": str(p.relative_to(run)), "sha256": digest(p), "bytes": p.stat().st_size} for p in files]
    trace = "swarm-" + hashlib.sha256(encode({"run": str(run), "sources": sources}).encode()).hexdigest()[:24]
    events, provenance, seen, counts = [], [], {}, {"model_records": 0, "service_records": 0,
        "request_messages": 0, "collapsed_request_messages": 0, "response_events": 0,
        "system_events": 0, "collapsed_system_events": 0, "prompt_events": 0}

    def emit(agent, role, value, ref, pointer, time=None, key=None, timing=None, version=None, collapsed_count=None):
        reference = {**ref, "field": pointer, "observed_at": time, "trace_id": trace}
        if timing is not None:
            reference["timing"] = timing
        observed = observation_time(time)
        if key is not None and key in seen and seen[key][0] == version and observed >= seen[key][2]:
            reference.update(event_id=seen[key][1], collapsed=True)
            seen[key] = (version, seen[key][1], observed)
            provenance.append(reference)
            counts[collapsed_count] += 1
            return
        event_id = f"{trace}:e{len(events):07d}"
        if key is not None:
            seen[key] = (version, event_id, observed)
        event = {"event_id": event_id, "trace_id": trace, "agent_id": agent,
                 "role": role, "text": encode(value)}
        events.append((observed, len(events), event))
        provenance.append({**reference, "event_id": event_id, "collapsed": False})

    def model_record(record, ref, agent):
        counts["model_records"] += 1
        system, sys_pointer, messages, msg_pointer, offset = request_parts(record)
        if not isinstance(messages, list):
            raise ValueError(f"messages must be an array: {ref}")
        timing = {k: record[k] for k in ("startedAt", "completedAt", "durationMs") if k in record}
        started = record.get("startedAt", record.get("completedAt"))
        completed = record.get("completedAt", record.get("startedAt"))
        session = (ref["source"], ref["member"], agent, record.get("sessionId"))
        if system is not MISSING:
            emit(agent, "system", {"kind": "request_system", "observed_at": started, "system": system},
                 ref, sys_pointer, started, key=(*session, "system"), timing=timing,
                 version=hashlib.sha256(encode(system).encode()).hexdigest(), collapsed_count="collapsed_system_events")
            counts["system_events"] += 1
        else:
            seen.pop((*session, "system"), None)
        for index, message in enumerate(messages):
            if not isinstance(message, dict) or not isinstance(message.get("role"), str) or not message["role"]:
                raise ValueError(f"Request message needs a string role: {ref}, index {index}")
            slot = offset + index if isinstance(offset, int) and not isinstance(offset, bool) and offset >= 0 else None
            key = None if slot is None else (*session, "message", slot)
            emit(agent, message["role"], {"kind": "request_message", "observed_at": started,
                 "message_slot": slot, "message": message}, ref, f"{msg_pointer}/{index}", started, key, timing,
                 version=hashlib.sha256(encode(message).encode()).hexdigest(), collapsed_count="collapsed_request_messages")
            counts["request_messages"] += 1
        response = record.get("response")
        if response is not None and not isinstance(response, dict):
            raise ValueError(f"response must be an object or null: {ref}")
        result = {k: response[k] for k in ("reasoningText", "text", "toolCalls", "finishReason", "error")
                  if response is not None and k in response}
        if response is not None or "error" in record:
            value = {"kind": "model_response", "observed_at": completed, "response": result}
            if "error" in record:
                value["error"] = record["error"]
            emit(agent, "model_response", value, ref, ["/response/" + k for k in result] +
                 (["/error"] if "error" in record else []), completed, timing=timing)
            counts["response_events"] += 1

    def service_record(record, ref):
        author = record.get("author")
        agent = author if isinstance(author, str) and author else "service"
        emit(agent, "service", record, ref, "", record.get("time"))
        counts["service_records"] += 1

    for path in files:
        source = str(path.relative_to(run))
        if path.name.endswith(".tar.gz"):
            with tarfile.open(path, "r|gz") as tar:
                for member in tar:
                    parts = member_parts(member)
                    model = (path.name == "agent-homes.tar.gz" and len(parts) == 5 and
                             parts[1:4] == (".zcode", "cli", "rollout") and
                             parts[-1].startswith("model-io") and parts[-1].endswith(".jsonl"))
                    service = path.name == "service-artifacts.tar.gz" and parts == ("events.jsonl",)
                    if not (model or service):
                        continue
                    if not member.isfile():
                        raise ValueError(f"Evidence member is not a regular file: {member.name}")
                    with tar.extractfile(member) as stream:
                        for record, ref in records(stream, source, member.name):
                            if model:
                                model_record(record, ref, parts[0])
                            else:
                                service_record(record, ref)
        elif path.name == "config.json":
            value = json.loads(path.read_text(encoding="utf-8"), parse_constant=reject_constant)
            if not isinstance(value, dict):
                raise ValueError(f"config must be an object: {path}")
            prompts = value.get("prompts", {})
            if not isinstance(prompts, dict):
                raise ValueError(f"config.prompts must be an object: {path}")
            for agent, prompt in sorted(prompts.items()):
                if not isinstance(agent, str) or not agent or not isinstance(prompt, str):
                    raise ValueError(f"config.prompts must map agent names to strings: {path}")
                pointer = "/prompts/" + agent.replace("~", "~0").replace("/", "~1")
                emit(agent, "user", {"kind": "configured_prompt", "prompt": prompt},
                     {"source": source, "member": None, "line": None}, pointer)
                counts["prompt_events"] += 1
        else:
            with path.open("rb") as stream:
                for record, ref in records(stream, source):
                    if path.name.startswith("model-io"):
                        model_record(record, ref, path.relative_to(run).parts[1])
                    else:
                        service_record(record, ref)
    if not counts["model_records"] and not counts["service_records"]:
        raise ValueError(f"No raw model or service records found in {run}")
    events.sort(key=lambda entry: (entry[0], entry[1]))
    rows = [entry[2] for entry in events]
    counts.update(events=len(rows), provenance_rows=len(provenance),
                  text_characters=sum(len(row["text"]) for row in rows))
    return rows, provenance, {"run": str(run), "trace_id": trace, "sources": sources, "counts": counts}


def import_runs(runs, output):
    output = Path(output).resolve()
    resolved = [Path(run).resolve() for run in runs]
    if not resolved or len(set(resolved)) != len(resolved):
        raise ValueError("Select one or more distinct runs")
    if output.exists():
        raise ValueError(f"Output already exists: {output}")
    if any(output.is_relative_to(run) for run in resolved):
        raise ValueError("Output must be outside selected source runs")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=output.name + ".", dir=output.parent))
    manifest = {"adapter": "agent-swarm-v1", "adapter_sha256": digest(Path(__file__)), "ordering": "observation time; missing times last; not causal order",
                "deduplication": "unchanged request messages by source session and valid absolute slot; unchanged system snapshots by source session; full-content SHA256; reversions and out-of-order earlier observations retained; missing system invalidates snapshot",
                "excluded": ["config except prompts", "metrics", "reports", "state", "transport headers"], "runs": []}
    try:
        with (temporary / "logs.jsonl").open("w", encoding="utf-8") as logs, \
             (temporary / "provenance.jsonl").open("w", encoding="utf-8") as provenance:
            for run in resolved:
                rows, refs, metadata = read_run(run)
                for row in rows:
                    logs.write(encode(row) + "\n")
                for ref in refs:
                    provenance.write(encode(ref) + "\n")
                manifest["runs"].append(metadata)
        manifest["logs_sha256"] = digest(temporary / "logs.jsonl")
        manifest["provenance_sha256"] = digest(temporary / "provenance.jsonl")
        (temporary / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        temporary.rename(output)
    except BaseException:
        shutil.rmtree(temporary)
        raise
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, action="append", required=True, help="Explicit run directory; repeatable")
    parser.add_argument("--output", type=Path, required=True, help="New output directory outside source runs")
    args = parser.parse_args()
    manifest = import_runs(args.run, args.output)
    print(encode({"output": str(args.output.resolve()), "runs": len(manifest["runs"]),
                  "events": sum(run["counts"]["events"] for run in manifest["runs"]),
                  "logs_sha256": manifest["logs_sha256"]}))


if __name__ == "__main__":
    main()
