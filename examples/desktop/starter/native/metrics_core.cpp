#include "metrics_core.h"

#include <cmath>

namespace {

bool is_valid_series(const double* values, int32_t count) {
    if (values == nullptr || count <= 0) {
        return false;
    }
    for (int32_t i = 0; i < count; ++i) {
        if (!std::isfinite(values[i])) {
            return false;
        }
    }
    return true;
}

} // namespace

extern "C" {

METRICS_API int32_t __cdecl series_mean(const double* values, int32_t count, double* out_mean) {
    if (!is_valid_series(values, count) || out_mean == nullptr) {
        return METRICS_ERR_INVALID_ARG;
    }
    double sum = 0.0;
    for (int32_t i = 0; i < count; ++i) {
        sum += values[i];
    }
    *out_mean = sum / static_cast<double>(count);
    return METRICS_OK;
}

} // extern "C"
