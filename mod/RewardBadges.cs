using System.Collections;
using System.Globalization;
using System.Text.Json.Nodes;
using Godot;

namespace SpireCompanion;

/// <summary>
/// Card rewards: a badge under each card ("★ Best pick +3.2 HP/fight") and one line above the row. The badges ignore
/// the mouse, so clicking and inspecting cards works as before.
/// </summary>
internal static class RewardBadges
{
    private static int _generation;

    private sealed record Offer(Control? Holder, object Card, string Id, int Upg);

    // the card (300 x 422) is centred on its holder: badges sit just under its bottom edge, the note above the row
    private static readonly Vector2 BadgeAt = new(0, 226);
    private static readonly Vector2 NoteAt = new(0, -232);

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

        var payload = new JsonObject
        {
            ["kind"] = "offer",
            ["cards"] = Game.Cards(offers.Select(o => (o.Id, o.Upg))),
            ["live"] = Game.Live(R.Get(cards[0], "Owner")),
        };

        Ui.Note(row, "Spire Companion is rating these cards…", Ui.Dim, NoteAt);
        foreach (var o in offers)
            Ui.Badge(o.Holder, "…", Ui.Dim, false, BadgeAt, 300);

        bool IsCurrent() => gen == _generation && GodotObject.IsInstanceValid(screen) && screen.IsInsideTree();

        Advice.Ask("card reward " + string.Join(", ", offers.Select(o => o.Id + (o.Upg > 0 ? "+" : ""))), payload, IsCurrent,
            p => Ui.Note(row, Ui.Short(p), Ui.Dim, NoteAt),
            (result, message) => Apply(row, offers, result, message));
    }

    private static void Apply(Control row, List<Offer> offers, JsonNode? result, string? message)
    {
        if (result == null)
        {
            foreach (var o in offers)
                Ui.Remove(o.Holder);
            if (message != null)
                Ui.Note(row, message, Ui.Dim, NoteAt);
            else
                Ui.Remove(row, Ui.NoteName);
            return;
        }

        string verdict = Ui.Str(result["verdict"]);
        string pick = Ui.Str(result["pick"]);
        var ties = (result["ties"] as JsonArray)?.Select(Ui.Str).ToHashSet() ?? new HashSet<string>();
        // HP per fight couldn't separate them: the chance to beat this act's boss decides (if it can)
        string tbPick = Ui.Str(result["tiebreak"]?["pick"]);
        var tbWin = (result["tiebreak"]?["rows"] as JsonArray)?.OfType<JsonObject>()
            .ToDictionary(x => Ui.Str(x["name"]), x => Ui.Num(x["p_win"])) ?? new Dictionary<string, double>();
        if (tbPick.Length > 0)
        {
            if (tbPick == "Skip")
                verdict = "skip";
            else
            {
                verdict = "take";
                pick = tbPick;
                ties.Clear();
            }
        }
        var rows = (result["rows"] as JsonArray)?.OfType<JsonObject>().ToList() ?? new List<JsonObject>();

        foreach (var o in offers)
        {
            var r = rows.FirstOrDefault(x => Ui.Str(x["id"]) == o.Id && (x["upg"]?.GetValue<int>() ?? 0) == (o.Upg > 0 ? 1 : 0))
                    ?? rows.FirstOrDefault(x => Ui.Str(x["id"]) == o.Id);
            if (r == null)
            {
                Ui.Remove(o.Holder);
                continue;
            }
            double sim = Ui.Num(r["sim"]);
            double noise = Ui.Num(r["noise"]);
            string name = Ui.Str(r["name"]);
            string value = $"{Ui.Signed(sim)} HP/fight"
                           + (tbWin.TryGetValue(name, out var w) ? $" · {(w * 100).ToString("0", CultureInfo.InvariantCulture)}% boss" : "");
            if (verdict == "take" && name == pick)
                Ui.Badge(o.Holder, "★ Best pick   " + value, Ui.Gold, true, BadgeAt, 300);
            else if (verdict == "take" && ties.Contains(name))
                Ui.Badge(o.Holder, "★ About as good   " + value, Ui.Gold, true, BadgeAt, 300);
            else if (verdict == "close" && name == pick)
                Ui.Badge(o.Holder, "≈ Slightly ahead   " + value, Ui.Text, false, BadgeAt, 300);
            else
                Ui.Badge(o.Holder, value + (noise >= 0.05 ? $"  ±{noise.ToString("0.0", CultureInfo.InvariantCulture)}" : ""),
                    sim < -Math.Max(0.5, noise) ? Ui.Bad : Ui.Text, false, BadgeAt, 300);
        }

        string summary = tbPick.Length > 0
            ? $"Close on HP saved, so your chance to beat this act's boss decides: {(tbPick == "Skip" ? "skip" : tbPick)}."
            : verdict switch
        {
            "skip" => "Skip: none of these makes your deck better.",
            "close" => "Too close to call: pick what fits your plan, or skip.",
            _ => "HP saved per fight if you add the card (Spire Companion's simulation).",
        };
        Ui.Note(row, summary, verdict == "skip" ? Ui.Bad : Ui.Dim, NoteAt);
    }
}
