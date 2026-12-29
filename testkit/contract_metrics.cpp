// SPDX-License-Identifier: BSD-3-Clause
#include "contract_metrics.h"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <limits>

std::vector<MetricRecord> g_metrics;

Metrics imageMetrics(const std::vector<float>& dst, const std::vector<float>& golden,
                     int width, int height) {
  Metrics m;
  const size_t pixels = static_cast<size_t>(width) * static_cast<size_t>(height);
  if (width <= 0 || height <= 0 || dst.size() != pixels * 4 || golden.size() != pixels * 3) {
    return m;
  }
  std::vector<double> got(pixels);
  std::vector<double> want(pixels);
  double peak = 1.0;
  double squared = 0.0;
  double absolute = 0.0;
  double channel_abs[3] = {0.0, 0.0, 0.0};
  double channel_sq[3] = {0.0, 0.0, 0.0};
  double channel_peak[3] = {1.0, 1.0, 1.0};
  double alpha_abs = 0.0;
  double alpha_sq = 0.0;
  double alpha_max = 0.0;
  for (size_t i = 0; i < pixels; ++i) {
    double lumaGot = 0.0;
    double lumaWant = 0.0;
    static const double weights[3] = {0.299, 0.587, 0.114};
    for (int c = 0; c < 3; ++c) {
      const double a = dst[i * 4 + static_cast<size_t>(c)];
      const double b = golden[i + static_cast<size_t>(c) * pixels];
      if (!std::isfinite(a) || !std::isfinite(b)) return m; // valid stays false
      lumaGot += weights[c] * a;
      lumaWant += weights[c] * b;
      channel_peak[c] = std::max(channel_peak[c], std::max(std::abs(a), std::abs(b)));
      peak = std::max(peak, std::max(std::abs(a), std::abs(b)));
      const double delta = a - b;
      squared += delta * delta;
      absolute += std::abs(delta);
      channel_abs[c] += std::abs(delta);
      channel_sq[c] += delta * delta;
      const double diff = std::abs(a - b);
      m.channels[c].max_abs = std::max(m.channels[c].max_abs, diff);
    }
    const double alpha = dst[i * 4 + 3];
    if (!std::isfinite(alpha)) return m; // valid stays false
    const double alphaDelta = std::abs(alpha - 1.0);
    alpha_abs += alphaDelta;
    alpha_sq += alphaDelta * alphaDelta;
    alpha_max = std::max(alpha_max, alphaDelta);
    got[i] = lumaGot;
    want[i] = lumaWant;
  }
  const double components = static_cast<double>(pixels) * 3.0;
  m.mse = squared / components;
  m.rmse = std::sqrt(m.mse);
  m.mae = absolute / components;
  m.peak = peak;
  m.psnr = m.mse == 0.0 ? std::numeric_limits<double>::infinity()
                        : 10.0 * std::log10(peak * peak / m.mse);
  for (int c = 0; c < 3; ++c) {
    m.channels[c].mae = channel_abs[c] / static_cast<double>(pixels);
    const double channelMse = channel_sq[c] / static_cast<double>(pixels);
    m.channels[c].rmse = std::sqrt(channelMse);
    m.channels[c].psnr_infinite = channel_sq[c] == 0.0;
    m.channels[c].psnr =
        m.channels[c].psnr_infinite
            ? std::numeric_limits<double>::infinity()
            : 20.0 * std::log10(channel_peak[c] /
                                m.channels[c].rmse); // 10*log10(peak^2/mse)
  }
  m.alpha_mae = alpha_abs / static_cast<double>(pixels);
  m.alpha_max = alpha_max;
  m.channels[3].mae = m.alpha_mae;
  m.channels[3].rmse = std::sqrt(alpha_sq / static_cast<double>(pixels));
  m.channels[3].max_abs = alpha_max;
  m.channels[3].psnr_infinite = alpha_sq == 0.0;
  m.channels[3].psnr = m.channels[3].psnr_infinite
                           ? std::numeric_limits<double>::infinity()
                           : 20.0 * std::log10(1.0 / m.channels[3].rmse);
  const double c1 = (0.01 * peak) * (0.01 * peak);
  const double c2 = (0.03 * peak) * (0.03 * peak);
  const int window = std::min(8, std::min(width, height));
  const int step = std::max(1, window / 2);
  double sum = 0.0;
  int windows = 0;
  for (int y = 0; y + window <= height; y += step) {
    for (int x = 0; x + window <= width; x += step) {
      double meanGot = 0.0;
      double meanWant = 0.0;
      for (int dy = 0; dy < window; ++dy) {
        for (int dx = 0; dx < window; ++dx) {
          const size_t index = static_cast<size_t>(y + dy) * static_cast<size_t>(width) +
                               static_cast<size_t>(x + dx);
          meanGot += got[index];
          meanWant += want[index];
        }
      }
      const double n = static_cast<double>(window) * window;
      meanGot /= n;
      meanWant /= n;
      double varGot = 0.0;
      double varWant = 0.0;
      double cov = 0.0;
      for (int dy = 0; dy < window; ++dy) {
        for (int dx = 0; dx < window; ++dx) {
          const size_t index = static_cast<size_t>(y + dy) * static_cast<size_t>(width) +
                               static_cast<size_t>(x + dx);
          const double a = got[index] - meanGot;
          const double b = want[index] - meanWant;
          varGot += a * a;
          varWant += b * b;
          cov += a * b;
        }
      }
      varGot /= n;
      varWant /= n;
      cov /= n;
      sum += ((2.0 * meanGot * meanWant + c1) * (2.0 * cov + c2)) /
             ((meanGot * meanGot + meanWant * meanWant + c1) * (varGot + varWant + c2));
      ++windows;
    }
  }
  if (windows == 0) return m;
  m.ssim = sum / windows;
  m.valid = true;
  return m;
}

bool writeFrameFile(const std::string& path, const std::vector<float>& rgba,
                    int width, int height) {
  std::FILE* file = std::fopen(path.c_str(), "wb");
  if (file == nullptr) return false;
  const bool wrote =
      std::fprintf(file, "PFRAME 1\n%d %d 4 float32\n", width, height) > 0 &&
      std::fwrite(rgba.data(), sizeof(float), rgba.size(), file) == rgba.size();
  std::fclose(file);
  return wrote;
}

// dst is the rendered frame, RGBA-interleaved, width*height*4 floats.
// golden is the reference, planar RGB, width*height*3 floats.
GoldenVerdict compareGolden(const std::vector<float>& dst, const std::vector<float>& golden,
                            int width, int height, double tolerance) {
  GoldenVerdict verdict;
  const size_t pixels = static_cast<size_t>(width) * static_cast<size_t>(height);
  if (dst.size() != pixels * 4) {
    verdict.problem = "the frame holds " + std::to_string(dst.size()) + " floats, expected " +
                      std::to_string(pixels * 4);
    return verdict;
  }
  if (golden.size() != pixels * 3) {
    verdict.problem = "the reference holds " + std::to_string(golden.size()) +
                      " floats, expected " + std::to_string(pixels * 3) +
                      " for " + std::to_string(width) + "x" + std::to_string(height);
    return verdict;
  }
  for (size_t i = 0; i < pixels; ++i) {
    for (int c = 0; c < 3; ++c) {
      const float got = dst[i * 4 + static_cast<size_t>(c)];
      const float want = golden[i + static_cast<size_t>(c) * pixels];
      std::uint32_t gotBits = 0;
      std::uint32_t wantBits = 0;
      std::memcpy(&gotBits, &got, sizeof gotBits);
      std::memcpy(&wantBits, &want, sizeof wantBits);
      if (gotBits == wantBits) continue;
      verdict.identical = false;
      double diff = std::abs(static_cast<double>(got) - static_cast<double>(want));
      // A non-finite value has no magnitude to report. Report it as unbounded,
      // so no finite bound can call it small.
      if (!std::isfinite(static_cast<double>(got)) || !std::isfinite(static_cast<double>(want))) {
        diff = std::numeric_limits<double>::infinity();
      }
      if (diff > verdict.worst || verdict.where.empty()) {
        verdict.worst = diff;
        verdict.where = "pixel " + std::to_string(i % static_cast<size_t>(width)) + "," +
                        std::to_string(i / static_cast<size_t>(width)) + " channel " +
                        std::to_string(c) + ": " + std::to_string(got) + " vs " +
                        std::to_string(want);
      }
    }
  }
  verdict.metrics = imageMetrics(dst, golden, width, height);
  verdict.pass = verdict.identical || verdict.worst <= tolerance;
  return verdict;
}
