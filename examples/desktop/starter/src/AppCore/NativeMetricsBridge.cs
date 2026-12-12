using System.Runtime.InteropServices;

namespace AppCore;

/// <summary>
/// Dynamically loads MetricsCore.dll at runtime via NativeLibrary.Load (mirroring LoadLibrary/GetProcAddress).
/// </summary>
public sealed class NativeMetricsBridge : IDisposable
{
    public const int MetricsOk = 0;
    public const int MetricsErrInvalidArg = -1;

    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    private delegate int SeriesScalarFn(double[] values, int count, out double output);

    private readonly nint _handle;
    private readonly SeriesScalarFn _mean;

    public NativeMetricsBridge(string dllPath)
    {
        if (string.IsNullOrWhiteSpace(dllPath) || !File.Exists(dllPath))
        {
            throw new FileNotFoundException("MetricsCore native DLL not found.", dllPath);
        }
        _handle = NativeLibrary.Load(dllPath);
        _mean = LoadExport<SeriesScalarFn>("series_mean");
    }

    private TDelegate LoadExport<TDelegate>(string exportName) where TDelegate : Delegate
    {
        if (!NativeLibrary.TryGetExport(_handle, exportName, out var symbol))
        {
            throw new EntryPointNotFoundException($"Native export '{exportName}' was not found in MetricsCore.dll.");
        }
        return Marshal.GetDelegateForFunctionPointer<TDelegate>(symbol);
    }

    public double ComputeMean(double[] values)
    {
        if (values is null || values.Length == 0)
        {
            throw new ArgumentException("values must be non-empty.", nameof(values));
        }
        var status = _mean(values, values.Length, out var result);
        if (status != MetricsOk)
        {
            throw new ArgumentException($"series_mean failed with status {status}.");
        }
        return result;
    }

    public void Dispose()
    {
        if (_handle != nint.Zero)
        {
            NativeLibrary.Free(_handle);
        }
    }
}
