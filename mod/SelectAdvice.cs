using System.Reflection;
using System.Text.Json.Nodes;
using Godot;
using HarmonyLib;

namespace SpireCompanion;

/// <summary>
/// "Choose a card to remove" and Smith's "choose a card to upgrade": a ★ on the card to pick. In a shop, the removal
/// is the one the shop's simulation chose (it tested removing each card); elsewhere (events, Cook, Smith) it comes from
/// the deck advice: rules of thumb, plus the Deck simulation's numbers if you've run it in the app for this save.
/// </summary>
internal static class SelectAdvice
{
    public const string TagName = "SpireCompanionPick";
    private static readonly Vector2 TagAt = new(0, 150);    // inside the card, like the deck view's labels
    private static int _generation;

    public static void Show(Control screen, string mode, int tries = 0)
    {
        int gen = tries == 0 ? ++_generation : _generation;
        var holders = screen.IsInsideTree()
            ? R.Items(R.Get(R.Get(screen, "_grid"), "CurrentlyDisplayedCardHolders")).OfType<Control>().ToList()
            : new List<Control>();
        if (holders.Count == 0)
        {
            if (tries < 60)                                 // the screen is pushed and its grid filled over a few frames
                Callable.From(() =>
                {
                    if (gen == _generation && GodotObject.IsInstanceValid(screen))
                        Show(screen, mode, tries + 1);
                }).CallDeferred();
            return;
        }

        if (mode == "remove" && ShopAdvice.PlannedRemoval() is { } plan)
        {
            Plugin.Log($"removal menu: the shop's plan says {plan.Id}");
            var h = Find(holders, plan.Id, plan.Upg ? 1 : 0);
            if (h != null)
                Ui.Badge(h, plan.Buy ? "★ Remove this" : "Least needed", plan.Buy ? Ui.Gold : Ui.Text, plan.Buy, TagAt, 0, 22,
                    name: TagName);
            return;
        }

        object? owner = R.Get(R.Get(holders[0], "CardModel"), "Owner");
        var payload = new JsonObject { ["kind"] = "deck", ["live"] = Game.Live(owner) };

        bool IsCurrent() => gen == _generation && GodotObject.IsInstanceValid(screen) && screen.IsVisibleInTree();

        Advice.Ask(mode == "remove" ? "removal menu" : "upgrade menu", payload, IsCurrent, p => { },
            (result, message) => Apply(holders, mode, result));
    }

    private static Control? Find(List<Control> holders, string id, int upg) =>
        holders.FirstOrDefault(h => GodotObject.IsInstanceValid(h) && R.Id(R.Get(h, "CardModel")) == id
                                    && R.Int(R.Get(h, "CardModel"), "CurrentUpgradeLevel") == upg)
        ?? holders.FirstOrDefault(h => GodotObject.IsInstanceValid(h) && R.Id(R.Get(h, "CardModel")) == id);

    private static void Apply(List<Control> holders, string mode, JsonNode? result)
    {
        if (result == null)
            return;
        var rows = (result["rows"] as JsonArray)?.OfType<JsonObject>().ToList() ?? new List<JsonObject>();
        string rank = mode == "remove" ? "remove" : "upgrade";
        string sim = mode == "remove" ? "sim_remove" : "sim_upgrade";
        // simulated numbers first when the Deck simulation has been run, the rules' ranking otherwise
        var ranked = rows.Where(r => r[sim] is JsonNode).OrderByDescending(r => Ui.Num(r[sim])).ToList();
        if (ranked.Count == 0)
            ranked = rows.Where(r => r[rank] is JsonNode).OrderBy(r => Ui.Num(r[rank])).ToList();
        var marked = new HashSet<Control>();
        for (int i = 0; i < Math.Min(2, ranked.Count); i++)
        {
            var r = ranked[i];
            var h = Find(holders.Where(x => !marked.Contains(x)).ToList(), Ui.Str(r["id"]), r["upg"]?.GetValue<int>() ?? 0);
            if (h == null)
                continue;
            marked.Add(h);
            string what = mode == "remove" ? "Remove" : "Upgrade";
            string why = r[sim] is JsonNode v ? $"  {Ui.Signed(Ui.Num(v))} HP/fight" : "";
            Ui.Badge(h, i == 0 ? $"★ {what} this{why}" : $"2nd choice{why}", i == 0 ? Ui.Gold : Ui.Text, i == 0, TagAt, 0, 22,
                name: TagName);
        }
    }
}

[HarmonyPatch]
internal static class RemoveMenuPatch
{
    private static MethodBase? TargetMethod() =>
        AccessTools.Method("MegaCrit.Sts2.Core.Nodes.Screens.CardSelection.NDeckCardSelectScreen:Create");

    private static bool Prepare(MethodBase? original) => original != null || Plugin.Found("card removal", TargetMethod());

    private static void Postfix(object __result, object __1)
    {
        try
        {
            // only "choose a card to remove" (the same screen also asks for other things)
            if (__result is Control screen && R.Get(R.Get(__1, "Prompt"), "LocEntryKey") as string == "TO_REMOVE")
                Callable.From(() => SelectAdvice.Show(screen, "remove")).CallDeferred();
        }
        catch (Exception e)
        {
            Plugin.Log("removal advice failed: " + e.Message);
        }
    }
}

[HarmonyPatch]
internal static class UpgradeMenuPatch
{
    private static MethodBase? TargetMethod() =>
        AccessTools.Method("MegaCrit.Sts2.Core.Nodes.Screens.CardSelection.NDeckUpgradeSelectScreen:ShowScreen");

    private static bool Prepare(MethodBase? original) => original != null || Plugin.Found("card upgrade", TargetMethod());

    private static void Postfix(object __result)
    {
        try
        {
            if (__result is Control screen)
                Callable.From(() => SelectAdvice.Show(screen, "upgrade")).CallDeferred();
        }
        catch (Exception e)
        {
            Plugin.Log("upgrade advice failed: " + e.Message);
        }
    }
}
