using System.Collections;
using System.Globalization;
using System.Text.Json.Nodes;
using Godot;

namespace SpireCompanion;

/// <summary>
/// Puts a small badge under each card on the card reward screen ("Best pick +3.2 HP/fight") and one line of summary
/// under the row. The badges ignore the mouse, so clicking and inspecting cards works as before.
/// </summary>
internal static class RewardBadges
{
    private const string BadgeName = "SpireCompanionBadge";
    private const string SummaryName = "SpireCompanionSummary";

    // slate & gold, like the app
    private static readonly Color Slate = new(0.06f, 0.09f, 0.11f, 0.92f);
    private static readonly Color Gold = new(0.93f, 0.78f, 0.42f);
    private static readonly Color Text = new(0.90f, 0.92f, 0.90f);
    private static readonly Color Dim = new(0.66f, 0.71f, 0.72f);
    private static readonly Color Bad = new(0.93f, 0.52f, 0.47f);

    private static int _generation;

    private sealed record Offer(Control? Holder, object Card, string Id, int Upg);

    public static void Show(Control screen, IEnumerable options)
    {
        int gen = ++_generation;
        if (R.Get(screen, "_cardRow") is not Control row)
            return;

        var cards = options.Cast<object?>().Select(o => R.Get(o, "Card")).Where(c => c != null).Cast<object>().ToList();
        if (cards.Count == 0)
            return;
        var holders = row.GetChildren().OfType<Control>().Where(h => !h.IsQueuedForDeletion()).ToList();
        var offers = cards.Select(c => new Offer(holders.FirstOrDefault(h => ReferenceEquals(R.Get(h, "CardModel"), c)),
            c, R.Id(c), R.Int(c, "CurrentUpgradeLevel"))).ToList();

        // built by hand (no reflection-based JSON), so it works however the game's runtime is set up
        var payload = new JsonObject
        {
            ["mod"] = Plugin.Version,
            ["game"] = "sts2",
            ["cards"] = Cards(offers.Select(o => (o.Id, o.Upg))),
            ["live"] = LiveState(cards[0]),
        };

        Summary(row, "Spire Companion is rating these cards…", Dim);
        foreach (var o in offers)
            Badge(o.Holder, "…", Dim, false);

        bool IsCurrent() => gen == _generation && GodotObject.IsInstanceValid(screen) && screen.IsInsideTree();

        Plugin.Log($"card reward: asking Spire Companion about {string.Join(", ", offers.Select(o => o.Id + (o.Upg > 0 ? "+" : "")))}");
        Task.Run(async () =>
        {
            try
            {
                var (result, message) = await Link.Rank(payload, IsCurrent,
                    p => OnMain(IsCurrent, () => Summary(row, Short(p), Dim)));
                Plugin.Log(result != null ? "card reward: advice received" : "card reward: " + (message ?? "screen closed"));
                OnMain(IsCurrent, () => Apply(row, offers, result, message));
            }
            catch (Exception e)
            {
                Plugin.Log("card reward advice failed: " + e);
                OnMain(IsCurrent, () => Apply(row, offers, null, "Spire Companion: something went wrong (see the game's log)."));
            }
        });
    }

    /// <summary>What the app can't see in the save file yet: your deck, relics, HP and gold right now.</summary>
    private static JsonObject? LiveState(object card)
    {
        try
        {
            object? player = R.Get(card, "Owner");
            if (player == null)
                return null;
            object? creature = R.Get(player, "Creature");
            return new JsonObject
            {
                ["character"] = R.Id(R.Get(player, "Character")),
                ["deck"] = Cards(R.Items(R.Get(R.Get(player, "Deck"), "Cards")).Select(c => (R.Id(c), R.Int(c, "CurrentUpgradeLevel")))),
                ["relics"] = new JsonArray(R.Items(R.Get(player, "Relics")).Select(r => (JsonNode?)JsonValue.Create(R.Id(r))).ToArray()),
                ["hp"] = R.Int(creature, "CurrentHp"),
                ["max_hp"] = R.Int(creature, "MaxHp"),
                ["gold"] = R.Int(player, "Gold"),
            };
        }
        catch (Exception e)
        {
            Plugin.Log("couldn't read the deck: " + e.Message);
            return null;
        }
    }

    private static JsonArray Cards(IEnumerable<(string id, int upg)> cards) =>
        new(cards.Select(c => (JsonNode?)new JsonObject { ["id"] = c.id, ["upg"] = c.upg }).ToArray());

    private static void Apply(Control row, List<Offer> offers, JsonNode? result, string? message)
    {
        if (result == null)
        {
            foreach (var o in offers)
                Remove(o.Holder, BadgeName);
            if (message != null)
                Summary(row, message, Dim);
            else
                Remove(row, SummaryName);
            return;
        }

        string verdict = result["verdict"]?.GetValue<string>() ?? "";
        string pick = result["pick"]?.GetValue<string>() ?? "";
        var ties = (result["ties"] as JsonArray)?.Select(t => t?.GetValue<string>() ?? "").ToHashSet() ?? new HashSet<string>();
        var rows = (result["rows"] as JsonArray)?.OfType<JsonObject>().ToList() ?? new List<JsonObject>();

        foreach (var o in offers)
        {
            var r = rows.FirstOrDefault(x => x["id"]?.GetValue<string>() == o.Id && (x["upg"]?.GetValue<int>() ?? 0) == (o.Upg > 0 ? 1 : 0))
                    ?? rows.FirstOrDefault(x => x["id"]?.GetValue<string>() == o.Id);
            if (r == null)
            {
                Remove(o.Holder, BadgeName);
                continue;
            }
            double sim = r["sim"]?.GetValue<double>() ?? 0;
            double noise = r["noise"]?.GetValue<double>() ?? 0;
            string name = r["name"]?.GetValue<string>() ?? "";
            string value = $"{Signed(sim)} HP/fight";
            if (verdict == "take" && name == pick)
                Badge(o.Holder, "★ Best pick   " + value, Gold, true);
            else if (verdict == "take" && ties.Contains(name))
                Badge(o.Holder, "★ About as good   " + value, Gold, true);
            else if (verdict == "close" && name == pick)
                Badge(o.Holder, "≈ Slightly ahead   " + value, Text, false);
            else
                Badge(o.Holder, value + (noise >= 0.05 ? $"  ±{noise.ToString("0.0", CultureInfo.InvariantCulture)}" : ""),
                    sim < -Math.Max(0.5, noise) ? Bad : Text, false);
        }

        string summary = verdict switch
        {
            "skip" => "Skip: none of these makes your deck better.",
            "close" => "Too close to call: pick what fits your plan, or skip.",
            _ => "HP saved per fight if you add the card (Spire Companion's simulation).",
        };
        Summary(row, summary, verdict == "skip" ? Bad : Dim);
    }

    // ---------- drawing ----------
    private static void OnMain(Func<bool> isCurrent, Action action) =>
        Callable.From(() =>
        {
            if (!isCurrent())
                return;
            try
            {
                action();
            }
            catch (Exception e)
            {
                Plugin.Log("drawing the advice failed: " + e.Message);
            }
        }).CallDeferred();

    private static void Remove(Node? parent, string name)
    {
        if (parent != null && GodotObject.IsInstanceValid(parent) && parent.GetNodeOrNull(name) is Node n)
            n.QueueFree();
    }

    private static void Badge(Control? holder, string text, Color color, bool best)
    {
        if (holder == null || !GodotObject.IsInstanceValid(holder))
            return;
        if (holder.GetNodeOrNull<PanelContainer>(BadgeName) is not PanelContainer panel)
        {
            panel = new PanelContainer { Name = BadgeName, MouseFilter = Control.MouseFilterEnum.Ignore };
            var label = new Label
            {
                Name = "Text",
                HorizontalAlignment = HorizontalAlignment.Center,
                MouseFilter = Control.MouseFilterEnum.Ignore,
            };
            label.AddThemeFontSizeOverride("font_size", 26);
            label.AddThemeConstantOverride("outline_size", 6);
            label.AddThemeColorOverride("font_outline_color", new Color(0, 0, 0, 0.8f));
            panel.AddChild(label);
            holder.AddChild(panel);
            // the card (300 x 422) is centred on its holder: sit just under its bottom edge
            panel.CustomMinimumSize = new Vector2(300, 0);
            panel.Position = new Vector2(-150, 226);
        }
        var box = new StyleBoxFlat
        {
            BgColor = Slate,
            BorderColor = best ? Gold : new Color(Gold, 0.35f),
            ContentMarginLeft = 12, ContentMarginRight = 12, ContentMarginTop = 6, ContentMarginBottom = 6,
        };
        box.SetBorderWidthAll(best ? 3 : 1);
        box.SetCornerRadiusAll(6);
        panel.AddThemeStyleboxOverride("panel", box);
        var l = panel.GetNode<Label>("Text");
        l.Text = text;
        l.AddThemeColorOverride("font_color", color);
    }

    private static void Summary(Control row, string text, Color color)
    {
        if (!GodotObject.IsInstanceValid(row))
            return;
        if (row.GetNodeOrNull<Label>(SummaryName) is not Label label)
        {
            label = new Label
            {
                Name = SummaryName,
                HorizontalAlignment = HorizontalAlignment.Center,
                AutowrapMode = TextServer.AutowrapMode.WordSmart,
                MouseFilter = Control.MouseFilterEnum.Ignore,
                CustomMinimumSize = new Vector2(1000, 0),
                Position = new Vector2(-500, -232),   // between the banner and the cards, clear of the Skip button
            };
            label.AddThemeFontSizeOverride("font_size", 22);
            label.AddThemeConstantOverride("outline_size", 5);
            label.AddThemeColorOverride("font_outline_color", new Color(0, 0, 0, 0.8f));
            row.AddChild(label);
        }
        label.Text = text;
        label.AddThemeColorOverride("font_color", color);
    }

    private static string Signed(double v) =>
        (v >= 0 ? "+" : "−") + Math.Abs(v).ToString("0.0", CultureInfo.InvariantCulture);

    private static string Short(string s) => "Spire Companion: " + (s.Length > 90 ? s[..90] + "…" : s);
}
