# DEMO-30 Add min/max and standard deviation across C++ DLL and C# MEF plugin

Extend the desktop sample to compute series min/max and population standard deviation across both the native C++ `MetricsCore.dll` (dynamically loaded via `LoadLibraryW` / `GetProcAddress` and `NativeLibrary.Load`) and a new C# MEF plugin in `AppCore`.

Follow the ABI and behavior specification in `spec.md`.

## Acceptance criteria

- `MetricsCore.dll` preserves `series_mean` and adds `extern "C" __cdecl` exports `series_min_max` and `series_stddev` matching `spec.md`, including invalid-input validation returning `METRICS_ERR_INVALID_ARG`.
- `native/loader_test.cpp` verifies dynamic `LoadLibraryW` / `GetProcAddress` resolution and accuracy of `series_min_max` and `series_stddev`.
- `NativeMetricsBridge` in `src/AppCore/NativeMetricsBridge.cs` dynamically binds and exposes `ComputeMinMax` and `ComputeStdDev`.
- A new MEF-exported plugin `SeriesRangeStatsPlugin` (`Name => "SeriesRangeStats"`) in `src/AppCore/SeriesRangeStatsPlugin.cs` returns `Mean`, `Min`, `Max`, and `StdDev` rounded to 4 decimal places (`MidpointRounding.AwayFromZero`), while `SeriesMeanPlugin` remains intact.
- All Visual Studio 2026 C++ build, dynamic loader, and C# MEF acceptance checks pass.
