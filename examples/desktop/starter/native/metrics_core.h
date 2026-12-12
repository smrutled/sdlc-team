#pragma once

#include <cstdint>

#ifdef _WIN32
#  ifdef METRICS_CORE_EXPORTS
#    define METRICS_API __declspec(dllexport)
#  else
#    define METRICS_API __declspec(dllimport)
#  endif
#else
#  define METRICS_API
#endif

extern "C" {

constexpr int32_t METRICS_OK = 0;
constexpr int32_t METRICS_ERR_INVALID_ARG = -1;

// Computes arithmetic mean of a non-empty array of finite doubles.
METRICS_API int32_t __cdecl series_mean(const double* values, int32_t count, double* out_mean);

} // extern "C"
