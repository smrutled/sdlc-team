namespace AppCore;

public sealed record MetricsResult(
    string PluginName,
    decimal Mean,
    decimal? Min = null,
    decimal? Max = null,
    decimal? StdDev = null);

public interface IMetricsPlugin
{
    string Name { get; }
    MetricsResult Evaluate(double[] values, NativeMetricsBridge bridge);
}
