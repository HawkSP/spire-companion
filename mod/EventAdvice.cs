using System.Reflection;
using System.Text.Json.Nodes;
using Godot;
using HarmonyLib;

namespace SpireCompanion;

/// <summary>
/// Events and Ancient blessings: a tag beside each option ("★ Best +8.5") for the options on the current page.
/// Values are HP-equivalent points over the rest of the run, the same scale as the app's Events page.
/// </summary>
internal static class EventAdvice
{
    private static int _generation;

    private sealed record Choice(Control Button, string Key);

    public static void Show(Control layout)
    {
        int gen = ++_generation;
        object? evt = R.Get(layout, "_event");
        var buttons = R.Items(R.Get(layout, "OptionButtons")).OfType<Control>().Where(b => !b.IsQueuedForDeletion()).ToList();
        var choices = new List<Choice>();
        var relics = new List<string>();
        foreach (var b in buttons)
        {
            object? opt = R.Get(b, "Option");
            if (opt == null || R.Get(opt, "IsProceed") is true || R.Get(opt, "IsLocked") is true)
                continue;
            if (R.Get(opt, "Relic") is { } relic)
            {
                relics.Add(R.Id(relic));
                choices.Add(new Choice(b, R.Id(relic)));
            }
            else
            {
                // "ABYSSAL_BATHS.pages.INITIAL.options.IMMERSE" -> IMMERSE (the key the app's event data uses)
                string textKey = R.Get(opt, "TextKey") as string ?? "";
                int i = textKey.LastIndexOf(".options.", StringComparison.Ordinal);
                if (i >= 0)
                    choices.Add(new Choice(b, textKey[(i + 9)..]));
            }
        }
        if (choices.Count < 2)
            return;                                      // one way forward: nothing to choose

        bool ancient = relics.Count == choices.Count;
        var payload = new JsonObject
        {
            ["kind"] = ancient ? "blessings" : "event",
            ["live"] = Game.Live(R.Get(evt, "Owner")),
        };
        if (ancient)
            payload["relics"] = new JsonArray(relics.Select(r => (JsonNode?)JsonValue.Create(r)).ToArray());
        else
        {
            payload["event"] = R.Id(evt);
            payload["options"] = new JsonArray(choices.Select(c => (JsonNode?)JsonValue.Create(c.Key)).ToArray());
        }

        var top = choices[0].Button;
        Note(top, ancient ? "Spire Companion is weighing the blessings…" : "Spire Companion is simulating the options…", Ui.Dim);

        bool IsCurrent() => gen == _generation && GodotObject.IsInstanceValid(layout) && layout.IsVisibleInTree()
                            && choices.All(c => GodotObject.IsInstanceValid(c.Button));

        Advice.Ask(ancient ? "Ancient blessing" : "event " + R.Id(evt), payload, IsCurrent,
            p => Note(top, Ui.Short(p), Ui.Dim),
            (result, message) => Apply(top, choices, result, message));
    }

    private static void Note(Control top, string text, Color color) =>
        Ui.Note(top, text, color, new Vector2(top.Size.X / 2, -44), Math.Max(top.Size.X, 700), 22);

    private static void Apply(Control top, List<Choice> choices, JsonNode? result, string? message)
    {
        if (result == null)
        {
            if (message != null)
                Note(top, message, Ui.Dim);
            else
                Ui.Remove(top, Ui.NoteName);
            return;
        }
        var rows = (result["rows"] as JsonArray)?.OfType<JsonObject>().ToList() ?? new List<JsonObject>();
        string best = Ui.Str(result["best"]);
        int shown = 0;
        foreach (var c in choices)
        {
            var r = rows.FirstOrDefault(x => Ui.Str(x["key"]) == c.Key);
            if (r == null || Ui.Str(r["locked"]).Length > 0)
                continue;
            double v = Ui.Num(r["value"]);
            bool isBest = c.Key == best;
            // to the right of the option button, vertically centred
            Ui.Badge(c.Button, (isBest ? "★ Best  " : "") + Ui.Signed(v, "0"), isBest ? Ui.Gold : v < 0 ? Ui.Bad : Ui.Text, isBest,
                new Vector2(c.Button.Size.X + 14, c.Button.Size.Y / 2 - 22), 0, 26, centreX: false);
            shown++;
        }
        Note(top, shown > 0
            ? "Spire Companion: value of each option in HP over the rest of the run."
            : "Spire Companion doesn't model these options.", Ui.Dim);
    }
}

[HarmonyPatch]
internal static class EventOptionsPatch
{
    private static MethodBase? TargetMethod() => AccessTools.Method("MegaCrit.Sts2.Core.Nodes.Events.NEventLayout:AddOptions");

    private static bool Prepare(MethodBase? original) => original != null || Plugin.Found("events", TargetMethod());

    private static void Postfix(object __instance)
    {
        if (__instance is not Control layout)
            return;
        // the buttons are laid out on the next frame; read them then
        Callable.From(() =>
        {
            try
            {
                if (GodotObject.IsInstanceValid(layout))
                    EventAdvice.Show(layout);
            }
            catch (Exception e)
            {
                Plugin.Log("event advice failed: " + e);
            }
        }).CallDeferred();
    }
}
