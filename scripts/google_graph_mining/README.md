# Optional native Google Graph Mining backend

`cluster.cc` calls the actual Google implementations of ParHAC or parallel
correlation clustering at upstream commit
`dca52ed1c35ca530d11ea7f76b0bf74634cdeb5c`. It does not reimplement them in Python.
Keep the downloaded source, dependencies, compiler outputs and graphs outside
version control. The Python analytics runtime does not need Bazel or this binary.

## Build

Obtain the pinned archive from
`https://codeload.github.com/google/graph-mining/tar.gz/dca52ed1c35ca530d11ea7f76b0bf74634cdeb5c`.
Its SHA-256 for this run is
`1a11bcd2a8dc577691a9ae87206ac326dc06a48a26e5308cdcfc9768f3332688`.
Verify it before extracting. Copy this directory into the extracted workspace as
`swarm_adapter`, then build `//swarm_adapter:cluster` with Bazel.

The verified macOS arm64 build used Bazel 8.3.1, Apple Clang 15.0.0,
`--jobs=4`, and default `fastbuild` mode (not an optimized performance build),
with the following arguments in addition to the target:

```text
--macos_minimum_os=11.0
--host_copt=-mmacosx-version-min=11.0
--host_linkopt=-mmacosx-version-min=11.0
--repo_env=CC=/usr/bin/clang
--repo_env=CXX=/usr/bin/clang++
--cxxopt=-std=c++17
--host_cxxopt=-std=c++17
```

C++17 overrides the upstream C++20 setting for these selected targets because
this machine's Apple Clang/libc++ failed to constant-initialize protobuf's empty
string under C++20. No upstream algorithm source was modified. Other upstream
targets may require C++20. Bazel's output root and repository cache were placed
under `/private/tmp`; these flags are toolchain-specific, not portable defaults.
The standalone Bazel binary downloaded for this run had SHA-256
`0cac3a67dc5429c68272dc6944104952e9e4cf84b29d126a5ff3fbaa59045217`.

## Input and invocation

The graph file contains `N M` followed by exactly `M` whitespace-separated rows
`u v weight`. IDs are integers `0..N-1`; each unordered edge occurs once with
`u < v` and a finite positive weight representable as a positive float. Self-loops,
duplicates and trailing records are rejected. A node can be isolated. The adapter
constructs both directions and uses default unit node weights.

```bash
PARLAY_NUM_THREADS=1 /path/to/cluster parhac graph.tsv clusters.tsv 0.3 0.1 10
PARLAY_NUM_THREADS=1 /path/to/cluster correlation graph.tsv clusters.tsv 0.1 0.1 10
```

Positional arguments are algorithm, graph file, output file, main parameter,
epsilon, and iterations. The main parameter is the ParHAC cut threshold or
correlation resolution. Epsilon controls ParHAC and is unused for correlation;
iterations controls correlation's outer and inner Louvain round limits and is
unused for ParHAC. Parameters must be finite; main parameter is nonnegative,
epsilon positive, iterations an integer from 1 through 10,000.

Correlation uses offset zero, synchronous moves, no auxiliary temporary-cluster
array, no refinement and Louvain moves. Positive resolution implies an absent-pair
penalty; it is not evidence of observed disagreement. ParHAC may be randomized;
record repeated-run stability. `PARLAY_NUM_THREADS` bounds the native scheduler.

The output has one `node_id<TAB>cluster_id` row per node, including isolates.
Clusters are sorted by member IDs for canonical numbering. The adapter validates
that the returned partition includes every node exactly once. It writes summary
metadata to stderr; upstream may also print diagnostic messages. Do not parse
stdout as assignments. Use a fresh output path and check exit status before
reading it. This format is our adapter contract, not an upstream file standard.

The exported graph must be constructed without evaluation labels. Tuning and
quality assessment belong to the separate evaluation harness. Build success and
small contract checks do not establish semantic quality or production scalability.

## Contract verification

```bash
python3 scripts/google_graph_mining/check_contract.py /path/to/cluster
```

The verified build passed 26 native cases across both algorithms: separated
communities plus an isolate; empty, singleton and edgeless graphs; rejection of
duplicate/self/out-of-range edges, negative/nonfinite weights, missing/trailing
records, and float underflow/overflow. These are adapter mechanics checks.
