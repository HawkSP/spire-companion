using System.Collections;
using System.Collections.Concurrent;
using System.Reflection;
using Godot;
using HarmonyLib;

namespace SpireCompanion;

/// <summary>
/// No [ModInitializer] on purpose: the game's loader then runs Harmony.PatchAll on this assembly, which applies the
/// patch below. Game classes are found by name, so a game update that renames one just turns the mod off (with a line
/// in the game's log) instead of crashing it.
/// </summary>
public static class Plugin
{
    public const string Version = "0.5.0";

    private static MethodInfo? _log;

    public static void Log(string message)
    {
        try
        {
            _log ??= AccessTools.TypeByName("MegaCrit.Sts2.Core.Logging.Log")
                ?.GetMethod("Info", BindingFlags.Public | BindingFlags.Static, new[] { typeof(string), typeof(int) });
            if (_log != null)
            {
                _log.Invoke(null, new object[] { "[Spire Companion] " + message, 2 });
                return;
            }
        }
        catch
        {
            // fall through to Godot's own log
        }
        GD.Print("[Spire Companion] " + message);
    }

    /// <summary>For a patch's Prepare: is the game method there? Logs when it isn't, so a game update shows up clearly.</summary>
    public static bool Found(string what, MethodBase? target)
    {
        if (target == null)
            Log($"this game version's {what} screen isn't recognised, so advice there is off.");
        return target != null;
    }
}

/// <summary>The card reward screen: RefreshOptions runs when it opens and again when the cards are rerolled.
/// (The shop, event and map patches live next to their advice classes.)</summary>
[HarmonyPatch]
internal static class CardRewardPatch
{
    private const string Target = "MegaCrit.Sts2.Core.Nodes.Screens.CardSelection.NCardRewardSelectionScreen:RefreshOptions";

    private static MethodBase? TargetMethod() => AccessTools.Method(Target);

    private static bool Prepare(MethodBase? original)
    {
        if (original != null)
            return true;
        bool found = TargetMethod() != null;
        Plugin.Log(found
            ? $"v{Plugin.Version} loaded: card rewards, shops, events, Ancients, rest sites, the map and your deck will show Spire Companion's advice."
            : $"v{Plugin.Version}: this game version's card reward screen isn't recognised, so the mod stays off.");
        return found;
    }

    private static void Postfix(object __instance, object __0)
    {
        try
        {
            if (__instance is Control screen && __0 is IEnumerable options)
                RewardBadges.Show(screen, options);
        }
        catch (Exception e)
        {
            Plugin.Log("card reward advice failed: " + e);
        }
    }
}

/// <summary>Read public properties and private fields of game objects by name.</summary>
internal static class R
{
    private static readonly ConcurrentDictionary<(Type, string), Func<object, object?>?> Getters = new();

    public static object? Get(object? o, string name)
    {
        if (o == null)
            return null;
        var get = Getters.GetOrAdd((o.GetType(), name), key =>
        {
            var p = AccessTools.Property(key.Item1, key.Item2);
            if (p?.GetMethod != null)
                return x => p.GetValue(x);
            var f = AccessTools.Field(key.Item1, key.Item2);
            return f != null ? x => f.GetValue(x) : null;
        });
        return get?.Invoke(o);
    }

    public static int Int(object? o, string name) => Get(o, name) is int i ? i : 0;

    /// <summary>"CARD.ZAP", "RELIC.CRACKED_CORE", "CHARACTER.DEFECT": the same ids as the save file.</summary>
    public static string Id(object? model) => Get(model, "Id")?.ToString() ?? "";

    public static IEnumerable<object> Items(object? list) =>
        list is IEnumerable e ? e.Cast<object?>().Where(x => x != null).Cast<object>() : Enumerable.Empty<object>();
}
