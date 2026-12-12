# Desktop MetricsCore & AppCore Specification

## 1. Native C++ DLL ABI (`native/metrics_core.h`, `native/metrics_core.cpp`)

Preserve the existing status codes (`METRICS_OK = 0`, `METRICS_ERR_INVALID_ARG = -1`) and `series_mean` export verbatim so native hosts using `LoadLibraryW` / `GetProcAddress` remain binary-compatible.

Add two new `extern "C" __cdecl` exports in `MetricsCore.dll`:

```cpp
METRICS_API int32_t __cdecl series_min_max(const double* values, int32_t count, double* out_min, double* out_max);
METRICS_API int32_t __cdecl series_stddev(const double* values, int32_t count, double* out_stddev);
```

### Behavior

- Both functions validate `values != nullptr`, `count > 0`, all `values[i]` are finite (`std::isfinite`), and all output pointers are non-null. Otherwise return `METRICS_ERR_INVALID_ARG` without modifying outputs.
- `series_min_max` sets `*out_min` to the minimum and `*out_max` to the maximum element of `values`.
- `series_stddev` computes the **population** standard deviation:
  $\sigma = \sqrt{\frac{1}{N}\sum_{i=0}^{N-1}(x_i - \mu)^2}$
  where $\mu$ is the arithmetic mean of `values`. For `count == 1`, `*out_stddev = 0.0`.

## 2. Native Dynamic Loader Test (`native/loader_test.cpp`)

Extend `loader_test.cpp` to resolve `series_min_max` and `series_stddev` via `GetProcAddress` and verify valid series results as well as invalid-argument handling.

## 3. C# Native Bridge & MEF Plugin (`src/AppCore/`)

- Extend `NativeMetricsBridge` to dynamically bind `series_min_max` and `series_stddev` via `NativeLibrary.TryGetExport`, exposing:
  - `public (double Min, double Max) ComputeMinMax(double[] values)`
  - `public double ComputeStdDev(double[] values)`
  throwing `ArgumentException` when `values` is null/empty or the native status code is not `MetricsOk`.
- Keep `SeriesMeanPlugin` (`Name => "SeriesMean"`) intact.
- Add a new MEF plugin class `SeriesRangeStatsPlugin` in `src/AppCore/SeriesRangeStatsPlugin.cs` decorated with `[Export(typeof(IMetricsPlugin))]`, with `Name => "SeriesRangeStats"`.
- `SeriesRangeStatsPlugin.Evaluate` must call `bridge.ComputeMean`, `bridge.ComputeMinMax`, and `bridge.ComputeStdDev`, rounding each `decimal` value to 4 decimal places with `MidpointRounding.AwayFromZero`, and return `new MetricsResult(Name, mean, min, max, stdDev)`.
