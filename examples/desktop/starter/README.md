# Desktop Native DLL + C# MEF Starter

Generic Visual Studio 2026 C++ and C# starter:

- `native/`: C++17 `MetricsCore.dll` exposing a stable `extern "C"` ABI dynamically loaded via `LoadLibraryW` / `GetProcAddress` and `NativeLibrary.Load`.
- `src/AppCore/`: C# class library with MEF-style `[Export]` / `[ImportMany]` plugin composition and native DLL P/Invoke bindings.
- `tests/AppAcceptance/`: Operator acceptance test runner verifying native DLL exports and C# MEF plugin behavior.
