using System.Globalization;
using System.Text.Json.Nodes;
using Godot;

namespace SpireCompanion;

/// <summary>Drawing shared by every screen: small slate-and-gold badges and one-line notes that ignore the mouse.</summary>
internal static class Ui
{
    public static readonly Color Slate = new(0.06f, 0.09f, 0.11f, 0.92f);
    public static readonly Color Gold = new(0.93f, 0.78f, 0.42f);
    public static readonly Color Text = new(0.90f, 0.92f, 0.90f);
    public static readonly Color Dim = new(0.66f, 0.71f, 0.72f);
    public static readonly Color Bad = new(0.93f, 0.52f, 0.47f);

    public const string BadgeName = "SpireCompanionBadge";
    public const string NoteName = "SpireCompanionNote";

    /// <summary>A badge as a child of parent. pos is its top-left; with centreX it is centred on pos.X once sized.</summary>
    public static void Badge(Control? parent, string text, Color color, bool best, Vector2 pos, float minWidth = 0,
        int fontSize = 26, bool centreX = true, string name = BadgeName, bool leftText = false)
    {
        if (parent == null || !GodotObject.IsInstanceValid(parent))
            return;
        if (parent.GetNodeOrNull<PanelContainer>(name) is not PanelContainer panel)
        {
            // drawn in tree order with the node it belongs to, so the game's own overlays (deck view...) cover it
            panel = new PanelContainer { Name = name, MouseFilter = Control.MouseFilterEnum.Ignore };
            var label = new Label
            {
                Name = "Text",
                HorizontalAlignment = HorizontalAlignment.Center,
                MouseFilter = Control.MouseFilterEnum.Ignore,
            };
            label.AddThemeConstantOverride("outline_size", 6);
            label.AddThemeColorOverride("font_outline_color", new Color(0, 0, 0, 0.8f));
            panel.AddChild(label);
            parent.AddChild(panel);
        }
        var box = new StyleBoxFlat
        {
            BgColor = Slate,
            BorderColor = best ? Gold : new Color(Gold, 0.35f),
            ContentMarginLeft = 12, ContentMarginRight = 12, ContentMarginTop = 5, ContentMarginBottom = 5,
        };
        box.SetBorderWidthAll(best ? 3 : 1);
        box.SetCornerRadiusAll(6);
        panel.AddThemeStyleboxOverride("panel", box);
        var l = panel.GetNode<Label>("Text");
        l.AddThemeFontSizeOverride("font_size", fontSize);
        l.AddThemeColorOverride("font_color", color);
        l.HorizontalAlignment = leftText ? HorizontalAlignment.Left : HorizontalAlignment.Center;
        l.Text = text;
        panel.CustomMinimumSize = new Vector2(minWidth, 0);
        panel.ResetSize();
        panel.Position = centreX ? new Vector2(pos.X - panel.GetCombinedMinimumSize().X / 2, pos.Y) : pos;
    }

    /// <summary>A line of text centred on pos.X, as a child of parent.</summary>
    public static void Note(Control? parent, string text, Color color, Vector2 pos, float width = 1000, int fontSize = 22,
        string name = NoteName)
    {
        if (parent == null || !GodotObject.IsInstanceValid(parent))
            return;
        if (parent.GetNodeOrNull<Label>(name) is not Label label)
        {
            label = new Label
            {
                Name = name,
                HorizontalAlignment = HorizontalAlignment.Center,
                AutowrapMode = TextServer.AutowrapMode.WordSmart,
                MouseFilter = Control.MouseFilterEnum.Ignore,
            };
            label.AddThemeConstantOverride("outline_size", 5);
            label.AddThemeColorOverride("font_outline_color", new Color(0, 0, 0, 0.85f));
            parent.AddChild(label);
        }
        label.AddThemeFontSizeOverride("font_size", fontSize);
        label.CustomMinimumSize = new Vector2(width, 0);
        label.Position = new Vector2(pos.X - width / 2, pos.Y);
        label.Text = text;
        label.AddThemeColorOverride("font_color", color);
    }

    public static void Remove(Node? parent, string name = BadgeName)
    {
        if (parent != null && GodotObject.IsInstanceValid(parent) && parent.GetNodeOrNull(name) is Node n)
        {
            parent.RemoveChild(n);                         // gone at once, so a new one can take the name this frame
            n.QueueFree();
        }
    }

    /// <summary>Everything this mod drew on a node (used when the game reuses a node for another screen).</summary>
    public static void RemoveAll(Node? parent)
    {
        if (parent == null || !GodotObject.IsInstanceValid(parent))
            return;
        foreach (var n in parent.GetChildren().Where(c => c.Name.ToString().StartsWith("SpireCompanion")).ToList())
        {
            parent.RemoveChild(n);
            n.QueueFree();
        }
    }

    /// <summary>Run on Godot's main thread, and only if the screen is still the one we asked about.</summary>
    public static void OnMain(Func<bool> isCurrent, Action action) =>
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

    public static string Signed(double v, string format = "0.0") =>
        (v >= 0 ? "+" : "−") + Math.Abs(v).ToString(format, CultureInfo.InvariantCulture);

    public static string Short(string s) => "Spire Companion: " + (s.Length > 90 ? s[..90] + "…" : s);

    public static double Num(JsonNode? n) => n?.GetValue<double>() ?? 0;

    public static string Str(JsonNode? n) => n?.GetValue<string>() ?? "";
}

/// <summary>Asks the app in the background and hands the answer back on the main thread.</summary>
internal static class Advice
{
    public static void Ask(string what, JsonObject payload, Func<bool> isCurrent, Action<string> progress,
        Action<JsonNode?, string?> done)
    {
        payload["mod"] = Plugin.Version;
        payload["game"] = "sts2";
        Plugin.Log($"{what}: asking Spire Companion");
        Task.Run(async () =>
        {
            try
            {
                var (result, message) = await Link.Ask(payload, isCurrent, p => Ui.OnMain(isCurrent, () => progress(p)));
                Plugin.Log($"{what}: " + (result != null ? "advice received" : message ?? "screen closed"));
                Ui.OnMain(isCurrent, () => done(result, message));
            }
            catch (Exception e)
            {
                Plugin.Log($"{what} advice failed: " + e);
                Ui.OnMain(isCurrent, () => done(null, "Spire Companion: something went wrong (see the game's log)."));
            }
        });
    }
}

/// <summary>Reading the game's objects into what the app understands.</summary>
internal static class Game
{
    public static JsonArray Cards(IEnumerable<(string id, int upg)> cards) =>
        new(cards.Select(c => (JsonNode?)new JsonObject { ["id"] = c.id, ["upg"] = c.upg }).ToArray());

    /// <summary>Your deck, relics, HP and gold right now (what the save file may not have yet).</summary>
    public static JsonObject? Live(object? player)
    {
        try
        {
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
}
