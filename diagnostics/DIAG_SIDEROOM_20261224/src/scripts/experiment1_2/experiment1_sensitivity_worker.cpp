#include "tag_ch2_path_refinement/tag_ch2_competition.hpp"

#include <cmath>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>
#include <tuple>
#include <vector>

// Read-only adapter to the production exact-K competition and sensitivity code.
// BASE input contains no reference fields. VALIDATE input adds reference edges.
int main(int argc, char ** argv)
{
  using namespace tag_ch2;
  try {
    if (argc != 3) {throw std::runtime_error("usage: worker FIRST|BASE|VALIDATE input.tsv");}
    const std::string mode(argv[1]);
    if (mode != "FIRST" && mode != "BASE" && mode != "VALIDATE") {throw std::runtime_error("unknown mode");}
    std::ifstream in(argv[2]);
    if (!in) {throw std::runtime_error("input unavailable");}
    std::string header;
    std::size_t m = 0, k = 0;
    in >> header >> m >> k;
    if (header != "TAG_CH2_EXPERIMENT1_SENS_V1" || m < 1 || m > 12 || k < 1 || k > m) {
      throw std::runtime_error("invalid header");
    }
    CostMatrix heuristic(m), full(m);
    std::vector<Edge> edges;
    std::vector<std::tuple<Edge, bool, double>> references;
    std::string tag;
    while (in >> tag) {
      std::size_t source = 0, target = 0;
      std::string value;
      in >> source >> target >> value;
      if (!in || source > m || target < 1 || target > m || source == target) {
        throw std::runtime_error("invalid edge row");
      }
      const Edge edge{source, target};
      if (tag == "H") {
        const double cost = std::stod(value);
        if (!std::isfinite(cost) || cost < 0.0) {throw std::runtime_error("invalid heuristic cost");}
        heuristic(source, target) = cost;
        edges.push_back(edge);
      } else if (tag == "R" && mode == "VALIDATE") {
        const bool reachable = value != "NO_VALID_PATH";
        const double cost = reachable ? std::stod(value) : kInfinity;
        if (reachable && (!std::isfinite(cost) || cost < 0.0)) {throw std::runtime_error("invalid reference cost");}
        full(source, target) = cost;
        references.emplace_back(edge, reachable, cost);
      } else {throw std::runtime_error("forbidden or unknown row tag");}
    }
    if (edges.size() != m * m || (mode == "VALIDATE" && references.size() != m * m)) {
      throw std::runtime_error("incomplete relation set");
    }
    const auto baseline = compute_first_target_competition(heuristic, k);
    std::cout << std::setprecision(17);
    auto first = [](const FirstTargetCompetition & value) {
      return value.has_exact_k_sequence ? std::to_string(value.selected_first) : std::string("NA");
    };
    auto tied = [](const FirstTargetCompetition & value) {
      std::string result;
      for (auto x : value.tied_first_targets) {if (!result.empty()) {result += ',';} result += std::to_string(x);}
      return result.empty() ? std::string("NA") : result;
    };
    std::cout << "BASE\t" << first(baseline) << '\t' << tied(baseline) << '\t';
    double gap = kInfinity;
    if (baseline.has_exact_k_sequence) {
      for (std::size_t i = 1; i <= m; ++i) {
        if (i != baseline.selected_first && std::isfinite(baseline.costs[i])) {
          gap = std::min(gap, baseline.costs[i] - baseline.costs[baseline.selected_first]);
        }
      }
    }
    if (std::isfinite(gap)) {std::cout << gap;} else {std::cout << "NA";}
    std::cout << '\n';
    if (mode == "BASE") {
      for (const auto & edge : edges) {
        const auto s = compute_edge_sensitivity(heuristic, k, edge);
        std::cout << "SENS\t" << edge.source << '\t' << edge.target << '\t' << to_string(s.state)
                  << '\t' << s.score << '\t';
        if (std::isfinite(s.critical_delta)) {std::cout << s.critical_delta;} else {std::cout << "NA";}
        std::cout << '\t' << s.incumbent_first << '\t' << s.competing_first << '\n';
      }
    } else if (mode == "VALIDATE") {
      const auto reference = compute_first_target_competition(full, k);
      std::cout << "FULL\t" << first(reference) << '\t' << tied(reference) << '\n';
      for (const auto & entry : references) {
        const Edge edge = std::get<0>(entry);
        CostMatrix corrected = heuristic;
        corrected(edge.source, edge.target) = std::get<2>(entry);
        const auto after = compute_first_target_competition(corrected, k);
        std::string state = "NO_FEASIBLE_DECISION";
        if (baseline.has_exact_k_sequence && after.has_exact_k_sequence) {
          bool overlap = false;
          for (auto x : baseline.tied_first_targets) {
            for (auto y : after.tied_first_targets) {overlap = overlap || x == y;}
          }
          state = !overlap ? "STRICT_FLIP" :
            (baseline.selected_first != after.selected_first ? "TIE_REORDER" : "NO_FLIP");
        }
        if (!std::get<1>(entry) && state != "NO_FEASIBLE_DECISION") {
          state = state == "STRICT_FLIP" ? "UNREACHABLE_FIRST_TARGET_CHANGE" : "UNREACHABLE_NO_CHANGE";
        }
        std::cout << "FLIP\t" << edge.source << '\t' << edge.target << '\t' << first(after)
                  << '\t' << tied(after) << '\t' << state << '\n';
      }
    }
    return 0;
  } catch (const std::exception & error) {
    std::cerr << error.what() << '\n';
    return 1;
  }
}
