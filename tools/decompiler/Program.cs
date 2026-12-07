// sts-decompile: decompile one .NET assembly into a C# project folder, like `ilspycmd -p -o <dir> <dll>`.
// Spire Companion reads card, relic and enemy numbers from the decompiled game code of YOUR installed copy.
using ICSharpCode.Decompiler;
using ICSharpCode.Decompiler.CSharp.ProjectDecompiler;
using ICSharpCode.Decompiler.Metadata;

string? output = null, input = null;
for (int i = 0; i < args.Length; i++)
{
    switch (args[i])
    {
        case "-p": break;                                   // always a whole project (what ilspycmd -p does)
        case "-o": output = i + 1 < args.Length ? args[++i] : null; break;
        case "--version": Console.WriteLine(typeof(DecompilerSettings).Assembly.GetName().Version); return 0;
        default: input = args[i]; break;
    }
}
if (input is null || output is null || !File.Exists(input))
{
    Console.Error.WriteLine("usage: sts-decompile -p -o <output dir> <assembly.dll>");
    return 2;
}
try
{
    Directory.CreateDirectory(output);
    using var module = new PEFile(input);
    var resolver = new UniversalAssemblyResolver(input, false, module.Metadata.DetectTargetFrameworkId());
    var settings = new DecompilerSettings(ICSharpCode.Decompiler.CSharp.LanguageVersion.Latest) { ThrowOnAssemblyResolveErrors = false };
    var decompiler = new WholeProjectDecompiler(settings, resolver, null, null, null);
    decompiler.DecompileProject(module, output);
    return 0;
}
catch (Exception e)
{
    Console.Error.WriteLine(e);
    return 1;
}
