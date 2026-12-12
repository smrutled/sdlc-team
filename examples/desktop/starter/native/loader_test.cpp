#include "metrics_core.h"

#include <cmath>
#include <iostream>
#include <windows.h>

using SeriesMeanFn = int32_t(__cdecl*)(const double*, int32_t, double*);

int wmain(int argc, wchar_t* argv[]) {
    if (argc < 2) {
        std::cerr << "Usage: LoaderTest <path-to-MetricsCore.dll>\n";
        return 2;
    }
    HMODULE dll = LoadLibraryW(argv[1]);
    if (!dll) {
        std::cerr << "LoadLibraryW failed with error " << GetLastError() << "\n";
        return 1;
    }
    auto mean_fn = reinterpret_cast<SeriesMeanFn>(GetProcAddress(dll, "series_mean"));
    if (!mean_fn) {
        std::cerr << "GetProcAddress(series_mean) failed\n";
        FreeLibrary(dll);
        return 1;
    }

    const double sample[] = {2.0, 4.0, 4.0, 4.0, 5.0, 5.0, 7.0, 9.0};
    double mean = 0.0;
    if (mean_fn(sample, 8, &mean) != METRICS_OK || std::fabs(mean - 5.0) > 1e-9) {
        std::cerr << "Unexpected mean: " << mean << "\n";
        FreeLibrary(dll);
        return 1;
    }
    if (mean_fn(nullptr, 0, &mean) != METRICS_ERR_INVALID_ARG) {
        std::cerr << "Expected METRICS_ERR_INVALID_ARG for empty series\n";
        FreeLibrary(dll);
        return 1;
    }

    FreeLibrary(dll);
    std::cout << "Dynamic DLL loader smoke test passed.\n";
    return 0;
}
