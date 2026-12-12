using System.Reflection;

namespace AppCore;

/// <summary>
/// Lightweight MEF-compatible Export/Import attributes for offline plugin composition.
/// </summary>
[AttributeUsage(AttributeTargets.Class, AllowMultiple = true, Inherited = false)]
public sealed class ExportAttribute : Attribute
{
    public ExportAttribute(Type contractType)
    {
        ContractType = contractType ?? throw new ArgumentNullException(nameof(contractType));
    }

    public Type ContractType { get; }
}

[AttributeUsage(AttributeTargets.Property, AllowMultiple = false, Inherited = true)]
public sealed class ImportManyAttribute : Attribute
{
    public ImportManyAttribute(Type contractType)
    {
        ContractType = contractType ?? throw new ArgumentNullException(nameof(contractType));
    }

    public Type ContractType { get; }
}

public sealed class MefContainer
{
    private readonly Assembly[] _assemblies;

    public MefContainer(params Assembly[] assemblies)
    {
        _assemblies = assemblies;
    }

    public IReadOnlyList<T> GetExports<T>() where T : class
    {
        var results = new List<T>();
        foreach (var assembly in _assemblies)
        {
            foreach (var type in assembly.GetTypes())
            {
                if (type.IsAbstract || type.IsInterface)
                {
                    continue;
                }
                var exports = type.GetCustomAttributes<ExportAttribute>(inherit: false);
                if (exports.Any(attr => attr.ContractType == typeof(T)))
                {
                    if (Activator.CreateInstance(type) is T instance)
                    {
                        results.Add(instance);
                    }
                }
            }
        }
        return results;
    }

    public void ComposeParts(object target)
    {
        foreach (var prop in target.GetType().GetProperties(BindingFlags.Public | BindingFlags.Instance))
        {
            var import = prop.GetCustomAttribute<ImportManyAttribute>();
            if (import is null || !prop.CanWrite)
            {
                continue;
            }
            var method = typeof(MefContainer).GetMethod(nameof(GetExports))!.MakeGenericMethod(import.ContractType);
            var exports = method.Invoke(this, null);
            prop.SetValue(target, exports);
        }
    }
}
