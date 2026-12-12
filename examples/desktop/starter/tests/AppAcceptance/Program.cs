using System.Runtime.InteropServices;
using AppCore;

namespace AppAcceptance;

internal static class Program
{
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    private delegate int SeriesScalarFn(double[] values, int count, out double output);

    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    private delegate int SeriesPairFn(double[] values, int count, out double first, out double second);

    private static int Main(string[] args)
    {
        if (args.Length < 1)
        {
            Console.Error.WriteLine("Usage: AppAcceptance <path-to-MetricsCore.dll>");
            return 2;
        }
        var dllPath = args[0];
        if (!File.Exists(dllPath))
        {
            Console.Error.WriteLine($"MetricsCore.dll not found at: {dllPath}");
            return 2;
        }

        try
        {
            VerifyNativeExports(dllPath);
            VerifyMefPlugins(dllPath);
            Console.WriteLine("All Desktop C++/C# MEF acceptance checks passed.");
            return 0;
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine($"ACCEPTANCE FAILED: {ex.Message}");
            return 1;
        }
    }

    private static void AssertClose(string label, double actual, double expected, double tol = 1e-9)
    {
        if (Math.Abs(actual - expected) > tol)
        {
            throw new InvalidOperationException($"{label}: expected {expected:F9}, got {actual:F9}");
        }
    }

    private static void AssertDecimalEqual(string label, decimal? actual, decimal expected)
    {
        if (actual != expected)
        {
            throw new InvalidOperationException($"{label}: expected {expected}, got {actual?.ToString() ?? "<null>"}");
        }
    }

    private static T LoadExport<T>(nint handle, string name) where T : Delegate
    {
        if (!NativeLibrary.TryGetExport(handle, name, out var ptr))
        {
            throw new InvalidOperationException($"Missing required native DLL export '{name}'");
        }
        return Marshal.GetDelegateForFunctionPointer<T>(ptr);
    }

    private static void VerifyNativeExports(string dllPath)
    {
        var handle = NativeLibrary.Load(dllPath);
        try
        {
            var meanFn = LoadExport<SeriesScalarFn>(handle, "series_mean");
            var minMaxFn = LoadExport<SeriesPairFn>(handle, "series_min_max");
            var stdDevFn = LoadExport<SeriesScalarFn>(handle, "series_stddev");

            double[] sample = { 2.0, 4.0, 4.0, 4.0, 5.0, 5.0, 7.0, 9.0 };
            if (meanFn(sample, sample.Length, out var mean) != 0) throw new InvalidOperationException("series_mean failed");
            if (minMaxFn(sample, sample.Length, out var minVal, out var maxVal) != 0) throw new InvalidOperationException("series_min_max failed");
            if (stdDevFn(sample, sample.Length, out var stdDev) != 0) throw new InvalidOperationException("series_stddev failed");

            AssertClose("Mean", mean, 5.0);
            AssertClose("Min", minVal, 2.0);
            AssertClose("Max", maxVal, 9.0);
            AssertClose("Population StdDev", stdDev, 2.0);

            double[] single = { 42.5 };
            if (minMaxFn(single, 1, out var sMin, out var sMax) != 0) throw new InvalidOperationException("series_min_max failed on single element");
            if (stdDevFn(single, 1, out var sStd) != 0) throw new InvalidOperationException("series_stddev failed on single element");
            AssertClose("Single Min", sMin, 42.5);
            AssertClose("Single Max", sMax, 42.5);
            AssertClose("Single StdDev", sStd, 0.0);

            if (minMaxFn(sample, 0, out _, out _) != -1) throw new InvalidOperationException("series_min_max must reject count <= 0");
            if (stdDevFn(sample, 0, out _) != -1) throw new InvalidOperationException("series_stddev must reject count <= 0");
            double[] nanSeries = { 1.0, double.NaN };
            if (stdDevFn(nanSeries, 2, out _) != -1) throw new InvalidOperationException("series_stddev must reject NaN");
        }
        finally
        {
            NativeLibrary.Free(handle);
        }
    }

    private sealed class HostConsumer
    {
        [ImportMany(typeof(IMetricsPlugin))]
        public IReadOnlyList<IMetricsPlugin> Plugins { get; set; } = Array.Empty<IMetricsPlugin>();
    }

    private static void VerifyMefPlugins(string dllPath)
    {
        var container = new MefContainer(typeof(IMetricsPlugin).Assembly);
        var host = new HostConsumer();
        container.ComposeParts(host);

        var meanPlugin = host.Plugins.FirstOrDefault(p => p.Name == "SeriesMean")
            ?? throw new InvalidOperationException("Existing MEF plugin 'SeriesMean' must remain exported.");
        var rangePlugin = host.Plugins.FirstOrDefault(p => p.Name == "SeriesRangeStats")
            ?? throw new InvalidOperationException("Expected new MEF plugin 'SeriesRangeStats' exported as IMetricsPlugin.");

        using var bridge = new NativeMetricsBridge(dllPath);
        double[] sample = { 2.0, 4.0, 4.0, 4.0, 5.0, 5.0, 7.0, 9.0 };

        var meanRes = meanPlugin.Evaluate(sample, bridge);
        AssertDecimalEqual("SeriesMean Mean", meanRes.Mean, 5.0000m);

        var statsRes = rangePlugin.Evaluate(sample, bridge);
        AssertDecimalEqual("SeriesRangeStats Mean", statsRes.Mean, 5.0000m);
        AssertDecimalEqual("SeriesRangeStats Min", statsRes.Min, 2.0000m);
        AssertDecimalEqual("SeriesRangeStats Max", statsRes.Max, 9.0000m);
        AssertDecimalEqual("SeriesRangeStats StdDev", statsRes.StdDev, 2.0000m);

        double[] decimals = { 1.25, 2.75, 4.5 };
        var decRes = rangePlugin.Evaluate(decimals, bridge);
        AssertDecimalEqual("Decimals Mean", decRes.Mean, 2.8333m);
        AssertDecimalEqual("Decimals Min", decRes.Min, 1.2500m);
        AssertDecimalEqual("Decimals Max", decRes.Max, 4.5000m);
        AssertDecimalEqual("Decimals StdDev", decRes.StdDev, 1.3281m);
    }
}
