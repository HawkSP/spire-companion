using System.Globalization;
using System.Reflection;
using System.Text.Json.Nodes;
using Godot;
using HarmonyLib;

namespace SpireCompanion;

/// <summary>
/// Rest sites: a tag under each option (Rest, Smith, Dig, Hatch, Cook, Lift...) with your chance to beat this act's
/// boss if you take it now, ★ on the best. With Miniature Tent (any number of options) every option worth taking gets
/// ★. Asks again after each choice, since the options and your HP change.
/// </summary>
internal static class RestAdvice
{
    private static int _generation;

    private sealed record Choice(Control Button, string Id);

    public static void Show(Control room)
    {
        int gen = ++_generation;
        if (R.Get(room, "_choicesContainer") is not Control box)
            return;
        var choices = new List<Choice>();
        object? owner = null;
        foreach (var b in box.GetChildren().OfType<Control>().Where(c => !c.IsQueuedForDeletion()))
        {
            object? opt = R.Get(b, "Option");
            if (opt == null || R.Get(opt, "IsEnabled") is false)
                continue;
            owner ??= R.Get(opt, "Owner");
            choices.Add(new Choice(b, R.Get(opt, "OptionId") as string ?? ""));
        }
        if (choices.Count < 2)
            return;

        var payload = new JsonObject
        {
            ["kind"] = "rest",
            ["options"] = new JsonArray(choices.Select(c => (JsonNode?)JsonValue.Create(c.Id)).ToArray()),
            ["heal"] = HealAmount(owner),
            ["live"] = Game.Live(owner),
        };
        Note(room, box, "Spire Companion is weighing your options…", Ui.Dim);

        bool IsCurrent() => gen == _generation && GodotObject.IsInstanceValid(room) && room.IsVisibleInTree()
                            && choices.All(c => GodotObject.IsInstanceValid(c.Button));

        Advice.Ask("rest site " + string.Join("/", choices.Select(c => c.Id)), payload, IsCurrent,
            p => Note(room, box, Ui.Short(p), Ui.Dim),
            (result, message) => Apply(room, box, choices, result, message));
    }

    /// <summary>What Rest heals in this game right now (relics like Regal Pillow included).</summary>
    private static int HealAmount(object? player)
    {
        try
        {
            var m = AccessTools.Method("MegaCrit.Sts2.Core.Entities.RestSite.HealRestSiteOption:GetHealAmount");
            return player != null && m?.Invoke(null, new[] { player }) is decimal d ? (int)d : 0;
        }
        catch
        {
            return 0;
        }
    }

    private static void Note(Control room, Control box, string text, Color color)
    {
        var at = box.GlobalPosition - room.GlobalPosition;
        Ui.Note(room, text, color, new Vector2(at.X + box.Size.X / 2, at.Y + box.Size.Y + 64), 1100, 24);
    }

    private static void Apply(Control room, Control box, List<Choice> choices, JsonNode? result, string? message)
    {
        if (result == null)
        {
            if (message != null)
                Note(room, box, message, Ui.Dim);
            else
                Ui.Remove(room, Ui.NoteName);
            return;
        }
        var plan = (result["plan"] as JsonArray)?.OfType<JsonObject>().ToList() ?? new List<JsonObject>();
        var rows = (result["rows"] as JsonArray)?.OfType<JsonObject>().ToList() ?? new List<JsonObject>();
        string best = Ui.Str(result["best"]);
        bool any = result["any_number"]?.GetValue<bool>() ?? false;
        foreach (var c in choices)
        {
            var pl = plan.FirstOrDefault(x => Ui.Str(x["key"]) == c.Id);
            var ev = rows.FirstOrDefault(x => Ui.Str(x["key"]) == c.Id);
            if (pl == null && ev == null)
            {
                Tag(c.Button, "not simulated", Ui.Dim, false);
                continue;
            }
            bool take = any ? (ev != null && Ui.Num(ev["value"]) > 0) : c.Id == best;
            string what = pl != null
                ? (Ui.Num(pl["p_win"]) * 100).ToString("0", CultureInfo.InvariantCulture) + "% boss win"
                : Ui.Signed(Ui.Num(ev!["value"]), "0") + " HP value";
            Tag(c.Button, (take ? "★ " : "") + what, take ? Ui.Gold : Ui.Text, take);
        }
        string bestName = Title(best);
        Note(room, box, any
            ? "Spire Companion: Miniature Tent lets you take every option. Take the ones marked ★."
            : $"Spire Companion: {bestName}. The % is your chance to beat this act's boss if you take that option now "
              + "(from your HP and the fights ahead).", Ui.Gold);
    }

    private static void Tag(Control button, string text, Color color, bool best) =>
        Ui.Badge(button, text, color, best, new Vector2(button.Size.X / 2, button.Size.Y + 6), 0, 22);

    private static string Title(string id) => id switch
    {
        "HEAL" => "Rest",
        "SMITH" => "Smith",
        _ => CultureInfo.InvariantCulture.TextInfo.ToTitleCase(id.ToLowerInvariant()),
    };
}

[HarmonyPatch]
internal static class RestSitePatch
{
    private static MethodBase? TargetMethod() => AccessTools.Method("MegaCrit.Sts2.Core.Nodes.Rooms.NRestSiteRoom:UpdateRestSiteOptions");

    private static bool Prepare(MethodBase? original) => original != null || Plugin.Found("rest site", TargetMethod());

    private static void Postfix(object __instance)
    {
        if (__instance is not Control room)
            return;
        Callable.From(() =>
        {
            try
            {
                if (GodotObject.IsInstanceValid(room))
                    RestAdvice.Show(room);
            }
            catch (Exception e)
            {
                Plugin.Log("rest site advice failed: " + e);
            }
        }).CallDeferred();
    }
}
