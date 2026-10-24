#!/usr/bin/env python3
"""Exercise the optional native adapter; no models, downloads or Python deps."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    args = parser.parse_args()
    binary = str(args.binary.resolve(strict=True))
    valid = [
        ("empty", "0 0\n", []),
        ("isolates", "3 0\n", [(0, 0), (1, 1), (2, 2)]),
        ("one", "1 0\n", [(0, 0)]),
        ("groups", "6 5\n0 1 0.9\n0 2 0.9\n1 2 0.8\n2 3 0.1\n3 4 0.9\n",
         [(0, 0), (1, 0), (2, 0), (3, 1), (4, 1), (5, 2)]),
    ]
    invalid = [
        ("duplicate", "3 2\n0 1 1\n0 1 1\n"),
        ("loop", "3 1\n1 1 1\n"),
        ("endpoint", "3 1\n0 3 1\n"),
        ("negative", "3 1\n0 1 -1\n"),
        ("nonfinite", "3 1\n0 1 nan\n"),
        ("truncated", "3 1\n"),
        ("trailing", "3 0\n0 1 1\n"),
        ("float_underflow", "3 1\n0 1 1e-100\n"),
        ("float_overflow", "3 1\n0 1 1e100\n"),
    ]
    count = 0
    with tempfile.TemporaryDirectory(prefix="graph-mining-contract-") as temporary:
        folder = Path(temporary)
        for algorithm in ("parhac", "correlation"):
            cases = valid + [(name, content, None) for name, content in invalid]
            for name, content, expected in cases:
                source = folder / f"{algorithm}-{name}.tsv"
                output = folder / f"{algorithm}-{name}.out"
                source.write_text(content, encoding="utf-8")
                parameter = "0.3" if algorithm == "parhac" else "0.1"
                result = subprocess.run(
                    [binary, algorithm, str(source), str(output), parameter, "0.1", "10"],
                    env={**os.environ, "PARLAY_NUM_THREADS": "1"},
                    capture_output=True, text=True, timeout=30,
                )
                if expected is None:
                    if result.returncode == 0 or output.exists():
                        raise RuntimeError(f"{algorithm}/{name}: invalid input accepted")
                else:
                    if result.returncode != 0:
                        raise RuntimeError(f"{algorithm}/{name}: {result.stderr}")
                    actual = [tuple(map(int, row.split())) for row in
                              output.read_text(encoding="utf-8").splitlines()]
                    if actual != expected:
                        raise RuntimeError(f"{algorithm}/{name}: {actual} != {expected}")
                count += 1
    print(f"{count} native contract cases passed")


if __name__ == "__main__":
    main()
