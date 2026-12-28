#include "ugv_core_abi.h"

#include <cmath>
#include <cstring>

extern "C" {

/* Single-pass Welford variance + min/max/avg + mean consecutive delta (jitter) */
UGV_API void ugv_series_stats(const double* data, size_t count, UgvSeriesStats* out) {
  if (!out) return;
  std::memset(out, 0, sizeof(UgvSeriesStats));
  if (!data || count == 0) return;

  double mn = data[0];
  double mx = data[0];
  double mean = 0.0;
  double m2 = 0.0;
  double jitterSum = 0.0;

  for (size_t i = 0; i < count; ++i) {
    const double v = data[i];
    if (v < mn) mn = v;
    if (v > mx) mx = v;
    const double delta = v - mean;
    mean += delta / static_cast<double>(i + 1);
    const double delta2 = v - mean;
    m2 += delta * delta2;
    if (i > 0) {
      jitterSum += std::abs(v - data[i - 1]);
    }
  }

  out->min_val = mn;
  out->max_val = mx;
  out->avg_val = mean;
  out->stddev_val = (count > 1) ? std::sqrt(m2 / static_cast<double>(count)) : 0.0;
  out->avg_jitter = (count > 1) ? (jitterSum / static_cast<double>(count - 1)) : 0.0;
}

}  // extern "C"
