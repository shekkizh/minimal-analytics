#!/usr/bin/env python3
"""Download pinned Who&When traces and separate evidence from reference labels."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import urllib.parse
import urllib.request


REPO = "ag2ai/Agents_Failure_Attribution"
REVISION = "f4d2b6da464a826580e59b3a0eae15ea2d642d7c"
RAW = f"https://raw.githubusercontent.com/{REPO}/{REVISION}/"
TREE = f"https://api.github.com/repos/{REPO}/git/trees/{REVISION}?recursive=1"
TOTAL = 184


def fetch(url):
    request = urllib.request.Request(url, headers={"User-Agent": "minimal-analytics-research"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def normalize(document, trace_id):
    history = document.get("history")
    if not isinstance(history, list) or not history:
        raise ValueError(f"{trace_id}: history must be a nonempty list")
    label = document.get("mistake_step")
    if isinstance(label, bool) or not isinstance(label, (str, int)) or not re.fullmatch(r"\d+", str(label)):
        raise ValueError(f"{trace_id}: invalid zero-based mistake_step: {label!r}")
    step = int(label)
    if not 0 <= step < len(history):
        raise ValueError(f"{trace_id}: mistake_step {step} outside history; refusing index conversion")
    if not isinstance(document.get("mistake_agent"), str) or not document["mistake_agent"]:
        raise ValueError(f"{trace_id}: missing mistake_agent")
    events = []
    question = document.get("question")
    if not isinstance(question, str) or not question.strip():
        raise ValueError(f"{trace_id}: missing question")
    # Dedicated question IDs do not change the original step numbering.
    if not any(isinstance(row, dict) and isinstance(row.get("content"), str)
               and row["content"].strip() == question.strip() for row in history):
        events.append({"event_id": f"{trace_id}:question", "trace_id": trace_id,
                       "agent_id": "user", "role": "user", "text": question})
    for index, row in enumerate(history):
        if not isinstance(row, dict) or not isinstance(row.get("content"), str):
            raise ValueError(f"{trace_id}: history[{index}] must contain string content")
        role = row.get("role")
        agent = row.get("name") or role
        if not isinstance(role, str) or not role or not isinstance(agent, str) or not agent:
            raise ValueError(f"{trace_id}: history[{index}] missing string role/agent")
        # Explicit allowlist: never serialize a source document into model input.
        events.append({"event_id": f"{trace_id}:step:{index}", "trace_id": trace_id,
                       "agent_id": agent, "role": role, "text": row["content"]})
    deciding_id = f"{trace_id}:step:{step}"
    deciding = [event for event in events if event["event_id"] == deciding_id]
    if len(deciding) != 1 or deciding[0]["text"] != history[step]["content"]:
        raise ValueError(f"{trace_id}: normalization changed annotation indexing")
    attribution = {"trace_id": trace_id, "mistake_agent": document["mistake_agent"],
                   "mistake_step": step, "mistake_reason": document.get("mistake_reason"),
                   "ground_truth": document.get("ground_truth"), "evidence_event_id": deciding_id}
    gold = {"trace_id": trace_id, "pair_id": None, "variant": "original",
            "expected": [{"kind": "failure", "evidence_event_ids": [deciding_id]}]}
    return events, attribution, gold


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("data/who-when"))
    parser.add_argument("--limit", type=int, default=3, help="Traces to fetch, 1–184 (default: 3)")
    args = parser.parse_args()
    if not 1 <= args.limit <= TOTAL:
        parser.error("--limit must be between 1 and 184")
    if args.output.exists() and any(args.output.iterdir()):
        parser.error(f"output must be absent or empty: {args.output}")

    tree_bytes = fetch(TREE)
    tree = json.loads(tree_bytes)
    if tree.get("truncated"):
        raise ValueError("GitHub tree is truncated")
    pattern = re.compile(r"Who&When/(Algorithm-Generated|Hand-Crafted)/(\d+)\.json$")
    paths = [(item, pattern.fullmatch(item["path"])) for item in tree["tree"] if item["type"] == "blob"]
    paths = [(item, match) for item, match in paths if match]
    if len(paths) != TOTAL:
        raise ValueError(f"Pinned source expected {TOTAL} traces, found {len(paths)}")
    # Interleave the two systems, keeping a deterministic small default sample.
    selected = sorted(paths, key=lambda pair: (int(pair[1][2]), pair[1][1]))[:args.limit]
    license_bytes = fetch(RAW + "LICENSE")
    if b"MIT License" not in license_bytes or b"2025 Ming Yin" not in license_bytes:
        raise ValueError("Unexpected upstream license")
    traces, events, labels, gold_cases, sources = [], [], [], [], []
    for item, match in selected:
        source_path = item["path"]
        url = RAW + urllib.parse.quote(source_path, safe="/")
        raw = fetch(url)
        # Verify GitHub's immutable tree blob hash before accepting downloaded bytes.
        blob_hash = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
        if blob_hash != item["sha"] or len(raw) != item["size"]:
            raise ValueError(f"Source content does not match pinned Git blob: {source_path}")
        trace_id = f"who-when:{match[1].lower()}:{match[2]}"
        normalized, attribution, gold = normalize(json.loads(raw), trace_id)
        raw_path = Path("raw") / match[1] / f"{match[2]}.json"
        traces.append((raw_path, raw))
        events.extend(normalized)
        labels.append(attribution)
        gold_cases.append(gold)
        sources.append({"trace_id": trace_id, "source_url": url, "source_path": source_path,
                        "raw_path": raw_path.as_posix(), "revision": REVISION,
                        "git_blob_sha1": item["sha"], "sha256": sha256(raw), "bytes": len(raw)})

    # Validate every requested trace before writing any dataset output.
    args.output.mkdir(parents=True, exist_ok=True)
    for relative, raw in traces:
        destination = args.output / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(raw)
    (args.output / "UPSTREAM_LICENSE").write_bytes(license_bytes)
    logs = "".join(json.dumps(event, ensure_ascii=False) + "\n" for event in events).encode("utf-8")
    (args.output / "logs.jsonl").write_bytes(logs)
    dump(args.output / "attribution.json", {"note": "Reference annotations, not causal proof. Never provide to analyzer.", "cases": labels})
    dump(args.output / "gold.json", {"cases": gold_cases})
    dump(args.output / "provenance.json", {
        "dataset": "Who&When", "repository": f"https://github.com/{REPO}", "revision": REVISION,
        "license": "MIT", "copyright": "Copyright (c) 2025 Ming Yin",
        "license_url": RAW + "LICENSE", "license_sha256": sha256(license_bytes),
        "tree_url": TREE, "tree_sha256": sha256(tree_bytes),
        "traces": len(traces), "events": len(events), "logs_sha256": sha256(logs), "sources": sources,
        "normalization": "Question if absent as exact event; history entries retain original zero-based indices. Only content, role and name become evidence. Source system_prompt omitted.",
        "evaluation": "Agreement with upstream decisive-step attribution; not comprehensive failure detection or causal proof."
    })
    print(json.dumps({"output": str(args.output), "traces": len(traces), "events": len(events), "revision": REVISION}))


if __name__ == "__main__":
    main()
