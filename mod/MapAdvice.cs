using System.Collections;
using System.Globalization;
using System.Reflection;
using System.Text.Json.Nodes;
using Godot;
using HarmonyLib;

namespace SpireCompanion;

/// <summary>
/// The map: a tag under each room you can travel to next, from the app's route strategy (your chance to beat this
/// act's boss if you go there and play on well). The best one is marked.
/// </summary>
internal static class MapAdvice
{
    private static int _generation;

    private sealed record Room(Control Point, int Col, int Row);

    public static void Show(Control map)
    {
        int gen = ++_generation;
        if (R.Get(map, "_mapPointDictionary") is not IDictionary dict)
            return;
        var rooms = new List<Room>();
        foreach (DictionaryEntry kv in dict)
        {
            if (kv.Value is not Control point || R.Get(point, "State")?.ToString() != "Travelable")
                continue;
            if (R.Get(kv.Key, "col") is int col && R.Get(kv.Key, "row") is int row)
                rooms.Add(new Room(point, col, row));
        }
        foreach (DictionaryEntry kv in dict)
            Ui.Remove(kv.Value as Control);
        if (rooms.Count == 0)
            return;                                       // looking at the map mid-room: nothing to choose yet

        var payload = new JsonObject
        {
            ["kind"] = "map",
            ["travelable"] = new JsonArray(rooms.Select(r => (JsonNode?)new JsonObject { ["col"] = r.Col, ["row"] = r.Row }).ToArray()),
        };
        foreach (var r in rooms)
            Tag(r.Point, "…", Ui.Dim, false);

        bool IsCurrent() => gen == _generation && GodotObject.IsInstanceValid(map) && map.IsVisibleInTree();

        Advice.Ask("map", payload, IsCurrent, p => { }, (result, message) => Apply(rooms, result, message));
    }

    private static void Tag(Control point, string text, Color color, bool best)
    {
        // normal rooms are drawn centred on their position; the boss and Ancient icons from their top-left corner
        bool centred = point.GetType().Name == "NNormalMapPoint";
        var at = centred ? new Vector2(0, 42) : new Vector2(point.Size.X / 2, point.Size.Y + 8);
        Ui.Badge(point, text, color, best, at, 0, 20);
    }

    private static void Apply(List<Room> rooms, JsonNode? result, string? message)
    {
        if (result == null)
        {
            foreach (var r in rooms)
                Ui.Remove(r.Point);
            if (message != null && message != Link.NotRunning && rooms.Count > 0)
                Tag(rooms[0].Point, message.Length > 60 ? message[..60] + "…" : message, Ui.Dim, false);
            return;
        }
        var rows = (result["rows"] as JsonArray)?.OfType<JsonObject>().ToList() ?? new List<JsonObject>();
        var best = result["best"] as JsonArray;
        int bestRow = best?[0]?.GetValue<int>() ?? -1, bestCol = best?[1]?.GetValue<int>() ?? -1;
        // only star a room that is clearly better (a point of win chance or more); otherwise they're equal picks
        var wins = rows.Where(x => rooms.Any(r => r.Row == (x["row"]?.GetValue<int>() ?? -1) && r.Col == (x["col"]?.GetValue<int>() ?? -1)))
            .Select(x => Ui.Num(x["p_win"])).OrderByDescending(x => x).ToList();
        bool clear = wins.Count > 1 && wins[0] - wins[1] >= 0.01;
        foreach (var room in rooms)
        {
            var r = rows.FirstOrDefault(x => (x["row"]?.GetValue<int>() ?? -1) == room.Row && (x["col"]?.GetValue<int>() ?? -1) == room.Col);
            if (r == null)
            {
                Ui.Remove(room.Point);
                continue;
            }
            // short, so neighbouring rooms' tags don't overlap: the % is your chance to beat this act's boss
            string win = (Ui.Num(r["p_win"]) * 100).ToString("0", CultureInfo.InvariantCulture) + "% win";
            bool isBest = clear && room.Row == bestRow && room.Col == bestCol;
            Tag(room.Point, (isBest ? "★ " : "") + win, isBest ? Ui.Gold : Ui.Text, isBest);
        }
    }
}

[HarmonyPatch]
internal static class MapOpenPatch
{
    private static MethodBase? TargetMethod() => AccessTools.Method("MegaCrit.Sts2.Core.Nodes.Screens.Map.NMapScreen:Open");

    private static bool Prepare(MethodBase? original) => original != null || Plugin.Found("map", TargetMethod());

    private static void Postfix(object __instance)
    {
        if (__instance is not Control map)
            return;
        Callable.From(() =>
        {
            try
            {
                if (GodotObject.IsInstanceValid(map))
                    MapAdvice.Show(map);
            }
            catch (Exception e)
            {
                Plugin.Log("map advice failed: " + e);
            }
        }).CallDeferred();
    }
}
