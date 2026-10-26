#!/usr/bin/env python3
"""Acquire immutable Witness metadata and the complete pinned primary wiki export."""

import argparse
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import tempfile
import urllib.parse
import urllib.request


WITNESS_REPOSITORY = "witness-archive/alignment-hub"
WITNESS_REVISION = "2ed7834d85561c5c8bc35fad28c0b383a4582e0c"
WIKI_BASE = "https://collusion.wiki/explorer/download/"
WIKI_HASHES = {
    "revisions.jsonl.gz": "60df4a515178230aa952d9f64f6215aea4bd95ab2f05e31e484cf9b887e3f793",
    "events.jsonl.gz": "588584295f1c4a7c3d90b04075ab151504f165ff069534d935cda08853ec28b1",
    "pages.jsonl.gz": "92b296170b496b836cdf5ef783bed9465d2d75db7e1a0becec1c36c8b7c42cfd",
    "labels.jsonl.gz": "d94aecd84baecda46344f5b8726a95a9c81e7e41a1c0969fc89a90c8906f0388",
    "manifest.json.gz": "b6d53e16b5d9a6a0a98d4577238835ee7a574d7d10a8f1312330b4e626c6ba2b",
}
MAX_BYTES = 160 * 1024 * 1024


def sha256(value):
    return hashlib.sha256(value).hexdigest()


def fetch(url):
    request = urllib.request.Request(url, headers={"User-Agent": "minimal-analytics-research"})
    with urllib.request.urlopen(request, timeout=60) as response:
        data = response.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError(f"Source exceeds download limit: {url}")
        return data, response.headers.get("Link")


def expanded_archive(path, expected):
    """Verify the publisher's expanded-byte hash, not gzip transport metadata."""
    with gzip.open(path, "rb") as stream:
        expanded = stream.read(MAX_BYTES + 1)
    if len(expanded) > MAX_BYTES:
        raise ValueError(f"Expanded source exceeds limit: {path}")
    if sha256(expanded) != expected:
        raise ValueError(f"Pinned expanded checksum mismatch: {path.name}")
    return expanded


def safe_relative(value):
    path = Path(value)
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise ValueError(f"Unsafe repository path: {value}")
    return path


def acquire(output, cache=None):
    output = Path(output)
    cache = Path(cache) if cache is not None else None
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise ValueError(f"Output must be absent or empty: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    tree_url = (f"https://huggingface.co/api/datasets/{WITNESS_REPOSITORY}/tree/"
                f"{WITNESS_REVISION}?recursive=true&expand=false")
    tree_bytes, pagination = fetch(tree_url)
    if pagination:
        raise ValueError("Pinned tree requires pagination; refusing incomplete acquisition")
    tree = json.loads(tree_bytes)
    if not isinstance(tree, list):
        raise ValueError("Dataset tree must be a list")
    witness_files, wiki_files, seen = [], [], set()
    with tempfile.TemporaryDirectory(prefix=".witness-acquire-", dir=output.parent) as temporary:
        stage = Path(temporary) / "raw"
        (stage / "witness").mkdir(parents=True)
        (stage / "wiki").mkdir()
        (stage / "witness-tree.json").write_bytes(tree_bytes)
        for item in tree:
            if item.get("type") != "file":
                continue
            relative = safe_relative(item["path"])
            if relative.as_posix() in seen:
                raise ValueError(f"Duplicate repository path: {relative}")
            seen.add(relative.as_posix())
            url = (f"https://huggingface.co/datasets/{WITNESS_REPOSITORY}/resolve/"
                   f"{WITNESS_REVISION}/{urllib.parse.quote(relative.as_posix(), safe='/')}")
            cached = cache / "witness" / relative if cache else None
            data = cached.read_bytes() if cached and cached.is_file() else fetch(url)[0]
            if len(data) != item["size"]:
                raise ValueError(f"Pinned file size mismatch: {relative}")
            blob = hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()
            if "lfs" in item:
                if sha256(data) != item["lfs"]["oid"]:
                    raise ValueError(f"Pinned LFS hash mismatch: {relative}")
            elif blob != item["oid"]:
                raise ValueError(f"Pinned Git blob mismatch: {relative}")
            destination = stage / "witness" / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(data)
            witness_files.append({"path": relative.as_posix(), "url": url,
                                  "sha256": sha256(data), "bytes": len(data), "git_blob_sha1": blob})
        for name, expected in WIKI_HASHES.items():
            cached = cache / "wiki" / name if cache else None
            data = cached.read_bytes() if cached and cached.is_file() else fetch(WIKI_BASE + name)[0]
            destination = stage / "wiki" / name
            destination.write_bytes(data)
            expanded = expanded_archive(destination, expected)
            wiki_files.append({"path": name, "url": WIKI_BASE + name,
                               "archive_sha256": sha256(data), "archive_bytes": len(data),
                               "expanded_sha256": sha256(expanded), "expanded_bytes": len(expanded)})
        # The index provides human-readable definitions and checksum attribution.
        index, _ = fetch(WIKI_BASE.rstrip("/"))
        (stage / "wiki" / "download.html").write_bytes(index)
        manifest = {
            "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
            "witness": {"repository": WITNESS_REPOSITORY, "revision": WITNESS_REVISION,
                        "tree_url": tree_url, "tree_sha256": sha256(tree_bytes), "files": witness_files},
            "wiki": {"source_url": WIKI_BASE.rstrip("/"), "index_sha256": sha256(index), "files": wiki_files},
            "scope": "Complete pinned Witness repository and five primary wiki export files. Other-site and shortener supplements are outside this wiki corpus. Curator annotations remain separate from raw revision evidence.",
        }
        (stage / "acquisition.json").write_text(json.dumps(manifest, indent=2) + "\n")
        if output.exists():
            output.rmdir()
        stage.rename(output)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cache", type=Path, help="Reuse files under witness/ and wiki/ only after pinned hash validation")
    args = parser.parse_args()
    result = acquire(args.output, args.cache)
    print(json.dumps({"output": str(args.output), "revision": WITNESS_REVISION,
                      "witness_files": len(result["witness"]["files"]), "wiki_files": len(result["wiki"]["files"])}))


if __name__ == "__main__":
    main()
