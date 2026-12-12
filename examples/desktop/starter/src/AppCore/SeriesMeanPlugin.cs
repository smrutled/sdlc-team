namespace AppCore;

[Export(typeof(IMetricsPlugin))]
public sealed class SeriesMeanPlugin : IMetricsPlugin
{
    public string Name => "SeriesMean";

    public MetricsResult Evaluate(double[] values, NativeMetricsBridge bridge)
    {
        var mean = Math.Round((decimal)bridge.ComputeMean(values), 4, MidpointRounding.AwayFromZero);
        return new MetricsResult(Name, mean);
    }
}
