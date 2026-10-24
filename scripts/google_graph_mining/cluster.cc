// Adapter for google/graph-mining at dca52ed1c35ca530d11ea7f76b0bf74634cdeb5c.
// Inputs are projected graphs, not raw transcripts or evaluation labels.
#include <algorithm>
#include <cmath>
#include <fstream>
#include <iostream>
#include <limits>
#include <memory>
#include <set>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "in_memory/clustering/config.pb.h"
#include "in_memory/clustering/correlation/parallel_correlation.h"
#include "in_memory/clustering/graph.h"
#include "in_memory/clustering/hac/parhac.h"
#include "in_memory/clustering/in_memory_clusterer.h"

namespace gm = graph_mining::in_memory;

int main(int argc, char** argv) {
  try {
    if (argc != 7) {
      throw std::runtime_error("usage: cluster ALGORITHM INPUT OUTPUT PARAMETER EPSILON ITERATIONS; ALGORITHM=parhac|correlation, PARAMETER=HAC cut threshold or correlation resolution; input N M followed by M rows: u v weight, u<v; output node cluster");
    }
    std::string algorithm = argv[1];
    auto number = [](const std::string& value) {
      size_t consumed = 0;
      double result = std::stod(value, &consumed);
      if (consumed != value.size() || !std::isfinite(result)) throw std::runtime_error("invalid finite numeric parameter");
      return result;
    };
    double parameter = number(argv[4]);
    double epsilon = number(argv[5]);
    double iterations_value = number(argv[6]);
    if (parameter < 0 || epsilon <= 0 || iterations_value < 1 || iterations_value > 10000 || std::floor(iterations_value) != iterations_value) {
      throw std::runtime_error("parameter must be nonnegative, epsilon positive, iterations integer 1..10000");
    }
    gm::ClustererConfig config;
    std::unique_ptr<gm::InMemoryClusterer> clusterer;
    if (algorithm == "parhac") {
      clusterer = std::make_unique<gm::ParHacClusterer>();
      config.mutable_parhac_clusterer_config()->set_weight_threshold(parameter);
      config.mutable_parhac_clusterer_config()->set_epsilon(epsilon);
    } else if (algorithm == "correlation") {
      clusterer = std::make_unique<gm::ParallelCorrelationClusterer>();
      auto* cc = config.mutable_correlation_clusterer_config();
      cc->set_resolution(parameter);
      cc->set_edge_weight_offset(0);
      cc->set_use_synchronous(true);
      cc->set_use_auxiliary_array_for_temp_cluster_id(false);
      cc->set_use_refinement(false);
      cc->set_clustering_moves_method(gm::CorrelationClustererConfig::LOUVAIN);
      cc->mutable_louvain_config()->set_num_iterations(static_cast<int>(iterations_value));
      cc->mutable_louvain_config()->set_num_inner_iterations(static_cast<int>(iterations_value));
    } else {
      throw std::runtime_error("unknown algorithm");
    }
    std::ifstream input(argv[2]);
    long long n, m;
    if (!(input >> n >> m) || n < 0 || n > std::numeric_limits<int>::max() || m < 0 || m > n * (n - 1) / 2) {
      throw std::runtime_error("invalid N M graph header");
    }
    gm::SimpleUndirectedGraph graph;
    graph.SetNumNodes(static_cast<int>(n));
    std::set<std::pair<int, int>> seen;
    for (long long i = 0; i < m; ++i) {
      long long u, v;
      double weight;
      if (!(input >> u >> v >> weight) || u < 0 || u >= v || v >= n || !std::isfinite(weight) || weight <= 0 || weight > std::numeric_limits<float>::max() || static_cast<float>(weight) <= 0) {
        throw std::runtime_error("invalid undirected edge: require 0<=u<v<N, finite positive float weight");
      }
      if (!seen.insert({static_cast<int>(u), static_cast<int>(v)}).second) throw std::runtime_error("duplicate edge");
      auto status = graph.AddEdge(static_cast<int>(u), static_cast<int>(v), weight);
      if (!status.ok()) throw std::runtime_error(status.ToString());
    }
    std::string extra;
    if (input >> extra) throw std::runtime_error("unexpected data after M edges");
    if (!input.eof()) throw std::runtime_error("graph input read failed");
    std::vector<std::vector<int>> clusters;
    if (n > 0) {
      auto status = gm::CopyGraph(graph, clusterer->MutableGraph());
      if (!status.ok()) throw std::runtime_error(status.ToString());
      auto result = clusterer->Cluster(config);
      if (!result.ok()) throw std::runtime_error(result.status().ToString());
      clusters = *result;
    }
    for (auto& members : clusters) std::sort(members.begin(), members.end());
    std::sort(clusters.begin(), clusters.end());
    std::vector<int> assignments(n, -1);
    for (size_t id = 0; id < clusters.size(); ++id) {
      if (clusters[id].empty()) throw std::runtime_error("backend returned empty cluster");
      for (int node : clusters[id]) {
        if (node < 0 || node >= n || assignments[node] != -1) throw std::runtime_error("backend returned invalid partition");
        assignments[node] = static_cast<int>(id);
      }
    }
    if (std::find(assignments.begin(), assignments.end(), -1) != assignments.end()) throw std::runtime_error("backend omitted a node");
    std::ofstream output(argv[3]);
    if (!output) throw std::runtime_error("cannot open output");
    for (int node = 0; node < n; ++node) output << node << '\t' << assignments[node] << '\n';
    output.close();
    if (!output) throw std::runtime_error("cannot write output");
    std::cerr << "graph_mining_commit=dca52ed1c35ca530d11ea7f76b0bf74634cdeb5c algorithm=" << algorithm << " nodes=" << n << " undirected_edges=" << m << " clusters=" << clusters.size() << " parameter=" << parameter << " epsilon=" << epsilon << " iterations=" << iterations_value << '\n';
    return 0;
  } catch (const std::exception& error) {
    std::cerr << "error: " << error.what() << '\n';
    return 2;
  }
}
