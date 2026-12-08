using System.Reflection;
using System.Text.Json.Nodes;
using Godot;
using HarmonyLib;

namespace SpireCompanion;

/// <summary>
/// The merchant: a tag under each price (★ Buy +15.8) for the best bundle you can afford, and one line naming it.
/// Buying something from that bundle keeps the advice (the bundle was tested as a whole for your gold, so the rest of
/// it still stands); buying anything else asks again, with the old tags left up until the new answer arrives.
/// </summary>
internal static class ShopAdvice
{
    private static int _generation;
    private static WeakReference<Control>? _open;
    private static WeakReference<Control>? _adviceFor;      // the shop the advice below belongs to

    // the advice on screen: its rows, and which entry each slot holds
    private static List<JsonObject> _rows = new();
    private static List<Item> _items = new();
    private static Item? _removal;

    private sealed record Item(Control Slot, object Entry, string Kind, string Id, int Upg, int Price);

    /// <summary>The shop opened (or reopened): same shop as the advice we have? Purchases are the only thing that
    /// changes in a shop and we followed them, so redraw it instead of simulating again.</summary>
    public static void Open(Control inv)
    {
        if (_adviceFor != null && _adviceFor.TryGetTarget(out var had) && ReferenceEquals(had, inv) && _rows.Count > 0
            && _items.All(i => GodotObject.IsInstanceValid(i.Slot)))
        {
            ++_generation;                                  // any request still running is no longer needed
            _open = new WeakReference<Control>(inv);
            Plugin.Log("shop: reopened, showing the advice from before");
            Draw(inv);
            return;
        }
        Show(inv);
    }

    public static void Show(Control inv, bool keepTags = false)
    {
        int gen = ++_generation;
        _open = new WeakReference<Control>(inv);
        object? inventory = R.Get(inv, "Inventory");
        if (inventory == null)
            return;
        var slots = R.Items(AccessTools.Method(inv.GetType(), "GetAllSlots")?.Invoke(inv, null)).OfType<Control>().ToList();
        var items = new List<Item>();
        Item? removal = null;
        foreach (var slot in slots)
        {
            object? entry = R.Get(slot, "Entry");
            if (entry == null)
                continue;
            int price = R.Int(entry, "Cost");
            switch (entry.GetType().Name)
            {
                case "MerchantCardEntry":
                    object? card = R.Get(R.Get(entry, "CreationResult"), "Card");
                    if (card != null)
                        items.Add(new Item(slot, entry, "card", R.Id(card), R.Int(card, "CurrentUpgradeLevel"), price));
                    break;
                case "MerchantRelicEntry":
                    if (R.Get(entry, "Model") is { } relic)
                        items.Add(new Item(slot, entry, "relic", R.Id(relic), 0, price));
                    break;
                case "MerchantPotionEntry":
                    if (R.Get(entry, "Model") is { } potion)
                        items.Add(new Item(slot, entry, "potion", R.Id(potion), 0, price));
                    break;
                case "MerchantCardRemovalEntry":
                    if (R.Get(entry, "Used") is not true)
                        removal = new Item(slot, entry, "removal", "", 0, price);
                    break;
            }
        }
        // tags only stay on slots that still hold something (and only if we're keeping the old advice up)
        var live = items.Select(i => i.Slot).Append(removal?.Slot).ToHashSet();
        foreach (var s in slots.Where(s => !keepTags || !live.Contains(s)))
            Ui.Remove(TagParent(s));
        if (items.Count == 0 && removal == null)
        {
            Ui.Remove(inv, Ui.NoteName);
            return;
        }

        var payload = new JsonObject
        {
            ["kind"] = "shop",
            ["items"] = new JsonArray(items.Select(i => (JsonNode?)new JsonObject
                { ["kind"] = i.Kind, ["id"] = i.Id, ["upg"] = i.Upg, ["price"] = i.Price }).ToArray()),
            ["removal_cost"] = removal?.Price,
            ["live"] = Game.Live(R.Get(inventory, "Player")),
        };
        if (keepTags)
            Note(inv, "Spire Companion is updating the advice after your purchase (the tags are the previous advice)…", Ui.Dim);
        else
        {
            Note(inv, "Spire Companion is working out what to buy…", Ui.Dim);
            foreach (var it in items.Append(removal).OfType<Item>())
                Tag(it.Slot, "…", Ui.Dim, false);          // working on it: visible at once, replaced by the answer
        }

        bool IsCurrent() => gen == _generation && GodotObject.IsInstanceValid(inv) && inv.IsVisibleInTree();

        Advice.Ask("shop", payload, IsCurrent, p => Note(inv, Ui.Short(p) + (keepTags ? " (previous advice shown)" : ""), Ui.Dim),
            (result, message) => Apply(inv, items, removal, result, message));
    }

    /// <summary>
    /// After a purchase. Something from the recommended bundle: the rest of the bundle still stands, so just take it
    /// off the list. Anything else changed the picture: ask again, leaving the current tags up meanwhile.
    /// </summary>
    public static void AfterPurchase(object? entry)
    {
        if (_open == null || !_open.TryGetTarget(out var inv) || !GodotObject.IsInstanceValid(inv) || !inv.IsVisibleInTree())
            return;
        var bought = _items.FirstOrDefault(i => ReferenceEquals(i.Entry, entry))
                     ?? (_removal != null && ReferenceEquals(_removal.Entry, entry) ? _removal : null);
        var row = bought == null ? null : RowFor(bought);
        bool planned = row?["buy"]?.GetValue<bool>() ?? false;
        Callable.From(() =>
        {
            if (!GodotObject.IsInstanceValid(inv) || !inv.IsVisibleInTree())
                return;
            if (planned && bought != null && row != null)
            {
                Plugin.Log($"shop: bought {Ui.Str(row["name"])} from the plan; the rest of the plan stands");
                _rows.Remove(row);
                _items.Remove(bought);
                if (ReferenceEquals(bought, _removal))
                    _removal = null;
                Ui.Remove(TagParent(bought.Slot));
                Summary(inv);
            }
            else
                Show(inv, keepTags: true);
        }).CallDeferred();
    }

    /// <summary>The card the shop's simulation says to remove, while that shop is open: (id, upgraded, worth it?).</summary>
    public static (string Id, bool Upg, bool Buy, double Value)? PlannedRemoval()
    {
        if (_adviceFor == null || !_adviceFor.TryGetTarget(out var inv) || !GodotObject.IsInstanceValid(inv) || !inv.IsInsideTree())
            return null;
        var r = _rows.FirstOrDefault(x => Ui.Str(x["kind"]) == "removal");
        if (r == null)
            return null;
        return (Ui.Str(r["id"]), (r["upg"]?.GetValue<int>() ?? 0) > 0, r["buy"]?.GetValue<bool>() ?? false, Ui.Num(r["value"]));
    }

    private static JsonObject? RowFor(Item it) => it.Kind == "removal"
        ? _rows.FirstOrDefault(x => Ui.Str(x["kind"]) == "removal")
        : _rows.FirstOrDefault(x => Ui.Str(x["kind"]) == it.Kind && Ui.Str(x["id"]) == it.Id);

    private static Control? TagParent(Control slot) => R.Get(slot, "_costLabel") as Control ?? slot;

    private static void Tag(Control slot, string text, Color color, bool best)
    {
        var parent = TagParent(slot);
        if (parent == null)
            return;
        // under the price; the slots are drawn at 65% scale, so the text is a little bigger than elsewhere
        Ui.Badge(parent, text, color, best, new Vector2(parent.Size.X / 2, parent.Size.Y + 4), 0, 30);
    }

    /// <summary>One line near the top of the screen, whatever size the shop node itself has.</summary>
    private static void Note(Control inv, string text, Color color)
    {
        var screen = inv.GetViewportRect().Size;
        var at = inv.GetGlobalTransform().AffineInverse() * new Vector2(screen.X / 2, 118);
        Ui.Note(inv, text, color, at, 1300, 24);
    }

    private static void Apply(Control inv, List<Item> items, Item? removal, JsonNode? result, string? message)
    {
        if (result == null)
        {
            if (message != null)
                Note(inv, message, Ui.Dim);
            else
                Ui.Remove(inv, Ui.NoteName);
            return;
        }
        _rows = (result["rows"] as JsonArray)?.OfType<JsonObject>().ToList() ?? new List<JsonObject>();
        _items = items;
        _removal = removal;
        _adviceFor = new WeakReference<Control>(inv);
        Draw(inv);
    }

    private static void Draw(Control inv)
    {
        foreach (var it in _items.Append(_removal).OfType<Item>())
        {
            var r = RowFor(it);
            if (r == null)
            {
                Ui.Remove(TagParent(it.Slot));
                continue;
            }
            double v = Ui.Num(r["value"]);
            bool buy = r["buy"]?.GetValue<bool>() ?? false;
            string text = it.Kind == "removal" ? Ui.Str(r["name"]) + "  " + Ui.Signed(v) : Ui.Signed(v);
            Tag(it.Slot, (buy ? (it.Kind == "removal" ? "★ " : "★ Buy  ") : "") + text,
                buy ? Ui.Gold : v < 0 ? Ui.Bad : Ui.Text, buy);
        }
        Summary(inv);
    }

    /// <summary>The line naming what's left of the plan.</summary>
    private static void Summary(Control inv)
    {
        var plan = _rows.Where(x => x["buy"]?.GetValue<bool>() ?? false).ToList();
        int cost = (int)plan.Sum(x => Ui.Num(x["price"]));
        Note(inv, plan.Count == 0
                ? "Spire Companion: nothing (more) here is worth your gold right now."
                : $"Spire Companion: buy {string.Join(", ", plan.Select(x => Ui.Str(x["name"])))} ({cost} gold). "
                  + "Values are HP over the rest of the run.",
            plan.Count == 0 ? Ui.Dim : Ui.Gold);
    }
}

[HarmonyPatch]
internal static class ShopOpenPatch
{
    private static MethodBase? TargetMethod() => AccessTools.Method("MegaCrit.Sts2.Core.Nodes.Screens.Shops.NMerchantInventory:Open");

    private static bool Prepare(MethodBase? original) => original != null || Plugin.Found("shop", TargetMethod());

    private static void Postfix(object __instance)
    {
        try
        {
            if (__instance is Control inv)
                ShopAdvice.Open(inv);
        }
        catch (Exception e)
        {
            Plugin.Log("shop advice failed: " + e);
        }
    }
}

[HarmonyPatch]
internal static class ShopPurchasePatch
{
    private static MethodBase? TargetMethod() =>
        AccessTools.Method("MegaCrit.Sts2.Core.Entities.Merchant.MerchantEntry:InvokePurchaseCompleted");

    private static bool Prepare(MethodBase? original) => original != null || Plugin.Found("shop purchases", TargetMethod());

    private static void Postfix(object __instance, object __0)
    {
        try
        {
            ShopAdvice.AfterPurchase(__0 ?? __instance);
        }
        catch (Exception e)
        {
            Plugin.Log("shop refresh failed: " + e.Message);
        }
    }
}
