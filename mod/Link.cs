using System.Net;
using System.Text;
using System.Text.Json.Nodes;

namespace SpireCompanion;

/// <summary>
/// Talks to the Spire Companion app on this PC. Each launch the app writes its port and a fresh random token to
/// spire-companion.link in this mod's own folder and to %LOCALAPPDATA%\SpireCompanion\link.json; every request
/// carries the token, and nothing leaves 127.0.0.1.
/// </summary>
internal static class Link
{
    // straight to 127.0.0.1: never through a system proxy
    private static readonly HttpClient Http = new(new SocketsHttpHandler { UseProxy = false, Proxy = null })
    {
        Timeout = TimeSpan.FromSeconds(8),
    };

    private record Info(int Port, string Token);

    private static IEnumerable<string> Places()
    {
        string? own = Path.GetDirectoryName(typeof(Link).Assembly.Location);
        if (!string.IsNullOrEmpty(own))
            yield return Path.Combine(own, "spire-companion.link");    // the game can always read its own mods folder
        yield return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "SpireCompanion", "link.json");
    }

    private static Info? ReadInfo()
    {
        var problems = new List<string>();
        foreach (string path in Places())
        {
            try
            {
                var j = JsonNode.Parse(File.ReadAllText(path));
                int port = j?["port"]?.GetValue<int>() ?? 0;
                string token = j?["token"]?.GetValue<string>() ?? "";
                if (port > 0 && token.Length > 0)
                    return new Info(port, token);
                problems.Add(path + ": incomplete");
            }
            catch (Exception e) when (e is FileNotFoundException or DirectoryNotFoundException)
            {
                problems.Add(path + ": not there");
            }
            catch (Exception e)
            {
                problems.Add($"{path}: {e.GetType().Name}: {e.Message}");    // e.g. access denied: say so
            }
        }
        Plugin.Log("Spire Companion isn't running, or its link can't be read (" + string.Join("; ", problems) + ")");
        return null;
    }

    private static HttpRequestMessage Request(Info info, HttpMethod method, string path, JsonNode? body = null)
    {
        var req = new HttpRequestMessage(method, $"http://127.0.0.1:{info.Port}/api/link/{path}");
        req.Headers.Add("X-Spire-Link", info.Token);
        if (body != null)
            req.Content = new StringContent(body.ToJsonString(), Encoding.UTF8, "application/json");
        return req;
    }

    private static async Task<JsonNode?> Send(Info info, HttpMethod method, string path, JsonNode? body = null)
    {
        using var res = await Http.SendAsync(Request(info, method, path, body)).ConfigureAwait(false);
        string text = await res.Content.ReadAsStringAsync().ConfigureAwait(false);
        if (res.StatusCode == HttpStatusCode.Forbidden)
            Plugin.Log($"Spire Companion refused the request ({text.Trim()})");
        return JsonNode.Parse(text);
    }

    public const string NotRunning = "Open Spire Companion to see its advice here.";

    /// <summary>
    /// Ask the app about the screen in payload ("kind": offer, shop, event, blessings or map), report progress, and
    /// return the finished result (or a message to show instead). Gives up when isCurrent() turns false (the screen
    /// closed, the cards were rerolled, an item was bought...).
    /// </summary>
    public static async Task<(JsonNode? result, string? message)> Ask(JsonObject payload, Func<bool> isCurrent,
        Action<string> progress)
    {
        var info = ReadInfo();
        if (info == null)
            return (null, NotRunning);
        var until = DateTime.UtcNow.AddMinutes(5);
        string last = "";
        while (DateTime.UtcNow < until)
        {
            JsonNode? start;
            try
            {
                start = await Send(info, HttpMethod.Post, "ask", payload).ConfigureAwait(false);
            }
            catch (Exception e)
            {
                Plugin.Log($"couldn't reach Spire Companion on port {info.Port}: {e.GetType().Name}: {e.Message}"
                           + (e.InnerException != null ? $" ({e.InnerException.GetType().Name}: {e.InnerException.Message})" : ""));
                return (null, NotRunning);
            }
            string? error = start?["error"]?.GetValue<string>();
            string? job = start?["job"]?.GetValue<string>();
            if (error != null || job == null)
                return (null, "Spire Companion: " + (error ?? "no answer"));

            bool again = false;
            while (DateTime.UtcNow < until && !again)
            {
                await Task.Delay(400).ConfigureAwait(false);
                if (!isCurrent())
                    return (null, null);
                JsonNode? j;
                try
                {
                    j = await Send(info, HttpMethod.Get, "job/" + job).ConfigureAwait(false);
                }
                catch (Exception e)
                {
                    Plugin.Log("lost touch with Spire Companion: " + e.GetType().Name + ": " + e.Message);
                    return (null, "Lost touch with Spire Companion.");
                }
                string status = j?["status"]?.GetValue<string>() ?? "";
                if (status == "done")
                    return (j, null);
                if (status == "error")
                    return (null, "Spire Companion: " + (j?["error"]?.GetValue<string>() ?? "the simulation failed"));
                if (status == "stale")
                {
                    // the app's save is a step behind the game (it is written a moment after you move): ask again
                    progress("waiting for the game to save…");
                    await Task.Delay(2000).ConfigureAwait(false);
                    again = true;
                    continue;
                }
                string p = j?["progress"]?.GetValue<string>() ?? "";
                if (p.Length > 0 && p != last)
                {
                    last = p;
                    progress(p);
                }
            }
        }
        return (null, "Spire Companion is taking too long; see the app for the result.");
    }
}
