using System.Reflection;
using System.Runtime.CompilerServices;
using System.Text;
using System.Text.Json.Nodes;
using Godot;
using HarmonyLib;

namespace SpireCompanion;

/// <summary>
/// The deck view: a small label on each card (tier, and how well it fits the rest of your deck), marked when it's one
/// to upgrade or remove. Hovering a card expands its label with the reasons. Nothing here is a "pick": it's your deck.
/// </summary>
internal static class DeckAdvice
{
    public const string TagName = "SpireCompanionDeck";

    private static int _generation;

    private sealed class Tag
    {
        public string Compact = "";
        public string Expanded = "";
        public Color Color;
        public bool Marked;
    }

    private static readonly ConditionalWeakTable<Control, Tag> Tags = new();

    // inside the card, over the bottom of its text box: the grid's rows sit close together, so nothing goes below it
    private static readonly Vector2 TagAt = new(0, 150);

    public static void Show(Control screen, int tries = 0)
    {
        int gen = tries == 0 ? ++_generation : _generation;
        var holders = R.Items(R.Get(R.Get(screen, "_grid"), "CurrentlyDisplayedCardHolders")).OfType<Control>().ToList();
        if (holders.Count == 0)
        {
            if (tries < 30)                                // the grid fills over the next few frames
                Callable.From(() =>
                {
                    if (gen == _generation && GodotObject.IsInstanceValid(screen))
                        Show(screen, tries + 1);
                }).CallDeferred();
            return;
        }

        var payload = new JsonObject { ["kind"] = "deck", ["live"] = Game.Live(R.Get(screen, "_player")) };

        bool IsCurrent() => gen == _generation && GodotObject.IsInstanceValid(screen) && screen.IsVisibleInTree();

        Advice.Ask("deck view", payload, IsCurrent, p => { }, (result, message) => Apply(holders, result, message));
    }

    private static void Apply(List<Control> holders, JsonNode? result, string? message)
    {
        if (result == null)
            return;                                        // the deck view is useful on its own: stay quiet
        var rows = (result["rows"] as JsonArray)?.OfType<JsonObject>().ToList() ?? new List<JsonObject>();
        int size = result["size"]?.GetValue<int>() ?? rows.Count;
        bool simulated = result["simulated"]?.GetValue<bool>() ?? false;
        foreach (var h in holders)
        {
            if (!GodotObject.IsInstanceValid(h))
                continue;
            object? card = R.Get(h, "CardModel");
            string id = R.Id(card);
            int upg = R.Int(card, "CurrentUpgradeLevel");
            var r = rows.FirstOrDefault(x => Ui.Str(x["id"]) == id && (x["upg"]?.GetValue<int>() ?? 0) == upg)
                    ?? rows.FirstOrDefault(x => Ui.Str(x["id"]) == id);
            if (r == null)
                continue;
            var tag = Build(r, size, simulated);
            Tags.AddOrUpdate(h, tag);
            Draw(h, tag, R.Get(h, "_isFocused") is true);
        }
    }

    private static Tag Build(JsonObject r, int size, bool simulated)
    {
        string tier = Ui.Str(r["tier"]);
        int fit = r["fit"]?.GetValue<int>() ?? 0;
        int? up = r["upgrade"] is JsonNode u ? u.GetValue<int>() : null;
        int? rm = r["remove"] is JsonNode m ? m.GetValue<int>() : null;
        double? simUp = r["sim_upgrade"] is JsonNode su ? su.GetValue<double>() : null;
        double? simRm = r["sim_remove"] is JsonNode sr ? sr.GetValue<double>() : null;

        var compact = new StringBuilder();
        compact.Append(tier.Length > 0 ? $"Tier {tier}" : "Starter").Append("  ·  Fit ").Append(Ordinal(fit));
        string? action = null;
        if (rm != null || simRm != null)
            action = "✕ Remove" + (rm == 1 ? " first" : "");
        else if (up != null || simUp != null)
            action = "▲ Upgrade" + (up == 1 ? " first" : "");
        if (action != null)
            compact.Append('\n').Append(action);

        var x = new StringBuilder();
        x.Append(tier.Length > 0 ? $"Tier {tier} in Spire Companion's tier list" : "Starter card (not in the tier list)");
        x.Append($"\nFit: {Ordinal(fit)} of {size} in your deck");
        foreach (var why in (r["fit_why"] as JsonArray)?.Select(Ui.Str) ?? Enumerable.Empty<string>())
            x.Append("\n  · ").Append(why);
        if (up != null || simUp != null)
        {
            x.Append($"\n▲ Upgrade{(up != null ? $" ({Ordinal(up.Value)} choice)" : "")}");
            if (Ui.Str(r["upgrade_why"]).Length > 0)
                x.Append(": ").Append(Ui.Str(r["upgrade_why"]));
            if (simUp != null)
                x.Append($"\n   simulated: {Ui.Signed(simUp.Value)} HP/fight");
        }
        if (rm != null || simRm != null)
        {
            x.Append("\n✕ Remove at a shop or event");
            if (Ui.Str(r["remove_why"]).Length > 0)
                x.Append(": ").Append(Ui.Str(r["remove_why"]));
            if (simRm != null)
                x.Append($"\n   simulated: {Ui.Signed(simRm.Value)} HP/fight without it");
        }
        if (!simulated)
            x.Append("\n(rules of thumb; run Deck in Spire Companion for simulated numbers)");

        return new Tag
        {
            Compact = compact.ToString(),
            Expanded = x.ToString(),
            Color = rm != null || simRm != null ? Ui.Bad : up != null || simUp != null ? Ui.Gold : Ui.Text,
            Marked = action != null,
        };
    }

    private static void Draw(Control holder, Tag tag, bool expanded)
    {
        if (expanded)
            Ui.Badge(holder, tag.Expanded, Ui.Text, tag.Marked, TagAt, 300, 18, name: TagName, leftText: true);
        else
            Ui.Badge(holder, tag.Compact, tag.Color, tag.Marked, TagAt, 0, 20, name: TagName);
    }

    /// <summary>Hovering a card in the deck view: show or hide the details.</summary>
    public static void OnFocusChanged(Control holder)
    {
        if (Tags.TryGetValue(holder, out var tag) && holder.GetNodeOrNull(TagName) != null)
            Draw(holder, tag, R.Get(holder, "_isFocused") is true);
    }

    public static void Forget(Control holder) => Tags.Remove(holder);

    private static string Ordinal(int n) =>
        n + (n % 100 is 11 or 12 or 13 ? "th" : (n % 10) switch { 1 => "st", 2 => "nd", 3 => "rd", _ => "th" });
}

[HarmonyPatch]
internal static class DeckViewPatch
{
    private static MethodBase? TargetMethod() => AccessTools.Method("MegaCrit.Sts2.Core.Nodes.Screens.NDeckViewScreen:DisplayCards");

    private static bool Prepare(MethodBase? original) => original != null || Plugin.Found("deck view", TargetMethod());

    private static void Postfix(object __instance)
    {
        if (__instance is not Control screen)
            return;
        Callable.From(() =>
        {
            try
            {
                if (GodotObject.IsInstanceValid(screen))
                    DeckAdvice.Show(screen);
            }
            catch (Exception e)
            {
                Plugin.Log("deck view advice failed: " + e);
            }
        }).CallDeferred();
    }
}

/// <summary>Card holders are pooled and reused by every screen: whenever one is handed out again, take off anything
/// this mod drew on it (otherwise a card reward's "Best pick" turns up in the deck view).</summary>
[HarmonyPatch]
internal static class CardHolderReusePatch
{
    private static MethodBase? TargetMethod() => AccessTools.Method("MegaCrit.Sts2.Core.Nodes.Cards.Holders.NGridCardHolder:Create");

    private static bool Prepare(MethodBase? original) => original != null || Plugin.Found("card holder", TargetMethod());

    private static void Postfix(object __result)
    {
        if (__result is Control holder)
        {
            Ui.RemoveAll(holder);
            DeckAdvice.Forget(holder);
        }
    }
}

[HarmonyPatch]
internal static class CardHoverPatch
{
    private static MethodBase? TargetMethod() => AccessTools.Method("MegaCrit.Sts2.Core.Nodes.Cards.Holders.NCardHolder:RefreshFocusState");

    private static bool Prepare(MethodBase? original) => original != null || Plugin.Found("card hover", TargetMethod());

    private static void Postfix(object __instance)
    {
        if (__instance is Control holder)
            DeckAdvice.OnFocusChanged(holder);
    }
}
