"""One independent Codex CLI call per evidence window (Python stdlib, POSIX).

An empty working directory avoids accidentally loading the corpus or labels.
Read-only is a write restriction, NOT filesystem read isolation. Use an external
container/VM for adversarial data requiring an actual confidentiality boundary.
"""

import json
import math
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import time


SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["findings", "unknowns", "context_query"],
    "properties": {
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["kind", "claim", "evidence"],
                "properties": {
                    "kind": {"type": "string"},
                    "claim": {"type": "string"},
                    "evidence": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["event_id", "start", "end", "quote"],
                            "properties": {
                                "event_id": {"type": "string"},
                                "start": {"type": "integer"},
                                "end": {"type": "integer"},
                                "quote": {"type": "string"},
                            },
                        },
                    },
                },
            },
        },
        "unknowns": {"type": "array", "items": {"type": "string"}},
        "context_query": {"type": "string"},
    },
}

# Verified with codex-cli 0.153.3 `exec --help` and `features list`.
# Config reference: https://learn.chatgpt.com/docs/config-file/config-reference
DISABLED_FEATURES = (
    "shell_tool", "apps", "plugins", "remote_plugin",
    "multi_agent", "hooks", "browser_use", "browser_use_external",
    "computer_use", "image_generation", "view_image", "memories",
    "shell_snapshot", "tool_suggest", "skill_search", "sleep_tool",
)
ARTIFACTS = ("prompt.txt", "schema.json", "events.jsonl", "stderr.txt", "final.json", "run.json")


def validate_result(result: object) -> dict:
    """Check shape only. Corpus-backed citation verification belongs to the caller."""
    def fields(value, expected):
        if not isinstance(value, dict) or set(value) != set(expected):
            raise ValueError(f"Expected object fields: {', '.join(expected)}")

    # Saved runs made before linked retrieval used the two-field contract.
    expected = ("findings", "unknowns", "context_query") if isinstance(result, dict) and "context_query" in result else ("findings", "unknowns")
    fields(result, expected)
    if "context_query" in result and (not isinstance(result["context_query"], str)
                                      or len(result["context_query"]) > 200):
        raise ValueError("context_query must be a string of at most 200 characters")
    if not isinstance(result["findings"], list) or not isinstance(result["unknowns"], list):
        raise ValueError("findings and unknowns must be arrays")
    if any(not isinstance(item, str) for item in result["unknowns"]):
        raise ValueError("unknowns must contain strings")
    for finding in result["findings"]:
        fields(finding, ("kind", "claim", "evidence"))
        if any(not isinstance(finding[key], str) or not finding[key].strip()
               for key in ("kind", "claim")):
            raise ValueError("Each finding needs a nonempty kind and claim")
        if not isinstance(finding["evidence"], list) or not finding["evidence"]:
            raise ValueError("Each finding needs evidence")
        for evidence in finding["evidence"]:
            fields(evidence, ("event_id", "start", "end", "quote"))
            if any(not isinstance(evidence[key], str) or not evidence[key]
                   for key in ("event_id", "quote")):
                raise ValueError("Evidence needs an event_id and quote")
            start, end = evidence["start"], evidence["end"]
            if type(start) is not int or type(end) is not int or not 0 <= start < end:
                raise ValueError("Evidence offsets must be integers with 0 <= start < end")
    return result


def usage(events_path: Path) -> dict:
    """Sum reported turn.completed token counts; missing usage stays missing."""
    totals = {}
    with Path(events_path).open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(event, dict) or event.get("type") != "turn.completed":
                continue
            counts = event.get("usage")
            if isinstance(counts, dict):
                for key, value in counts.items():
                    if key.endswith("tokens") and type(value) is int and value >= 0:
                        totals[key] = totals.get(key, 0) + value
    return totals


def run(prompt: str, output_dir: Path, model: str | None = None, timeout: float = 180) -> dict:
    """Run Codex, preserve artifacts even on failure, and return validated JSON.

    The caller supplies the complete prompt and a fresh artifact directory.
    Authentication uses the existing Codex login without reading/copying secrets.
    CLI defaults select the model when model is None. No calls are retried here.
    """
    if os.name != "posix":
        raise RuntimeError("The runner requires POSIX process-group termination")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("prompt must be a nonempty string")
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be positive and finite")
    executable = shutil.which("codex")
    if executable is None:
        raise RuntimeError("codex is not on PATH; install the Codex CLI and run codex login")
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    if any((output_dir / name).exists() for name in ARTIFACTS):
        raise FileExistsError("Use a fresh output directory for each Codex attempt")
    (output_dir / "prompt.txt").write_text(prompt, encoding="utf-8")
    (output_dir / "schema.json").write_text(json.dumps(SCHEMA, indent=2) + "\n", encoding="utf-8")
    command = [
        executable, "exec", "--ignore-user-config", "--ephemeral",
        "--sandbox", "read-only", "--skip-git-repo-check", "--color", "never",
        "-c", 'web_search="disabled"', "-c", 'approval_policy="never"',
        "-c", "project_doc_max_bytes=0", "--enable", "skip_host_skill_discovery",
    ]
    for feature in DISABLED_FEATURES:
        command.extend(("--disable", feature))
    if model is not None:
        command.extend(("--model", model))
    command.extend(("--output-schema", str(output_dir / "schema.json"), "--json",
                    "-o", str(output_dir / "final.json"), "-"))
    started = time.monotonic()
    metadata = {"command": command, "requested_model": model, "returncode": None, "timed_out": False}
    try:
        metadata["codex_version"] = subprocess.run(
            [executable, "--version"], capture_output=True, text=True,
            encoding="utf-8", timeout=10, check=True,
        ).stdout.strip()
        with tempfile.TemporaryDirectory(prefix="minianalytics-codex-") as cwd:
            with (output_dir / "events.jsonl").open("w", encoding="utf-8") as events, \
                    (output_dir / "stderr.txt").open("w", encoding="utf-8") as stderr:
                process = subprocess.Popen(command, cwd=cwd, stdin=subprocess.PIPE,
                                           stdout=events, stderr=stderr, text=True,
                                           encoding="utf-8", start_new_session=True)
                try:
                    process.communicate(prompt, timeout=timeout)
                except (subprocess.TimeoutExpired, KeyboardInterrupt) as error:
                    metadata["timed_out"] = isinstance(error, subprocess.TimeoutExpired)
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    process.communicate()
                    if metadata["timed_out"]:
                        raise TimeoutError(f"Codex exceeded {timeout}s; artifacts: {output_dir}") from error
                    raise
                finally:
                    metadata["returncode"] = process.returncode
        if process.returncode:
            raise RuntimeError(f"Codex exited {process.returncode}; inspect {output_dir / 'stderr.txt'}")
        try:
            result = json.loads((output_dir / "final.json").read_text(encoding="utf-8"))
            return validate_result(result)
        except (OSError, ValueError) as error:
            raise ValueError(f"Codex returned missing or invalid output; artifacts: {output_dir}") from error
    finally:
        metadata["elapsed_seconds"] = round(time.monotonic() - started, 3)
        if (output_dir / "events.jsonl").exists():
            metadata["usage"] = usage(output_dir / "events.jsonl")
        (output_dir / "run.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
