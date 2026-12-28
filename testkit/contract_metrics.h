// SPDX-License-Identifier: BSD-3-Clause
// Golden comparison and metrics for the contract harness.
#ifndef TESTKIT_CONTRACT_METRICS_H
#define TESTKIT_CONTRACT_METRICS_H

#include <cmath>
#include <string>
#include <vector>

struct Metrics {
  bool valid = false;
  double psnr = 0.0; // +inf for an identical frame, -inf when not comparable
  double ssim = 0.0; // 1.0 for an identical frame, -inf when not comparable
  double mse = 0.0;
  double peak = 1.0;

  std::string text() const {
    if (!valid) return "metrics: not comparable (a non-finite value)";
    std::string value = std::isinf(psnr) ? std::string("psnr inf dB")
                                         : "psnr " + std::to_string(psnr) + " dB";
    return value + ", ssim " + std::to_string(ssim);
  }
};

struct MetricRecord {
  std::string golden;
  Metrics metrics;
};

extern std::vector<MetricRecord> g_metrics;

Metrics imageMetrics(const std::vector<float>& dst, const std::vector<float>& golden,
                     int width, int height);

struct GoldenVerdict {
  bool pass = false;
  bool identical = true;
  double worst = 0.0;
  std::string where;
  std::string problem; // set when no comparison could be made
  Metrics metrics;

  std::string text() const {
    if (!problem.empty()) return problem;
    if (identical) return "identical, " + metrics.text();
    return "max deviation " + std::to_string(worst) + " at " + where + "; " + metrics.text();
  }
};

bool writeFrameFile(const std::string& path, const std::vector<float>& rgba,
                    int width, int height);

GoldenVerdict compareGolden(const std::vector<float>& dst, const std::vector<float>& golden,
                            int width, int height, double tolerance);

#endif
