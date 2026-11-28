// jitmon : chaque compilation .NET de l'émulateur, son fil, sa durée, son niveau.
//
// jitmon DUREE_S                                      (lignes JSON sur stdout)
//
// Comme gcmon, il tourne DANS le conteneur de l'émulateur (docker exec) et se
// connecte à la prise de diagnostic que le runtime publie dans le /tmp du
// conteneur. Aucun réglage n'est ajouté à l'émulateur pour le suivre.
//
// Une session EventPipe, mot-clé JIT (0x10) au niveau Verbose, donne pour
// chaque méthode compilée MethodJittingStarted puis MethodLoadVerbose, sur le
// fil qui compile. La durée est l'écart entre les deux sur ce fil, pour cette
// méthode : c'est le temps pendant lequel ce fil ne fait rien d'autre. Le
// niveau (OptimizationTier) dit si la méthode est compilée vite (Tier0),
// optimisée d'emblée (Optimized, ce que fait QuickJit=false), ou recompilée
// plus tard en arrière-plan (Tier1).
//
// Une ligne par compilation d'au moins 1 ms, une par arrêt du runtime, et à la
// fin, par fil, le nombre et
// le total de toutes les compilations, petites comprises. Le nom d'un fil est
// lu dans /proc/<pid>/task/<tid>/comm à sa première compilation.
//
// L'horloge : `qpc_ns` est l'horodatage EventPipe de l'événement. Sous Linux le
// runtime le prend à CLOCK_MONOTONIC en nanosecondes. Pour le vérifier plutôt
// que le supposer, chaque ligne porte aussi `recu_ns`, CLOCK_MONOTONIC lu par
// jitmon quand il reçoit l'événement : l'écart doit être positif et petit.
#pragma warning disable CS0618 // TimeStampQPC : l'horloge brute, voulue ici (voir plus haut).
using System.Diagnostics.Tracing;
using System.Text.Json;
using Microsoft.Diagnostics.NETCore.Client;
using Microsoft.Diagnostics.Tracing;
using Microsoft.Diagnostics.Tracing.Parsers;
using Microsoft.Diagnostics.Tracing.Parsers.Clr;

if (args.Length < 1)
{
    Console.Error.WriteLine("jitmon DUREE_S");
    return 2;
}
var inv = System.Globalization.CultureInfo.InvariantCulture;
double duree = double.Parse(args[0], inv);

var verrou = new object();
var sortie = new StreamWriter(Console.OpenStandardOutput()) { AutoFlush = true };
void Ecrire(Dictionary<string, object?> ligne)
{
    lock (verrou) { sortie.WriteLine(JsonSerializer.Serialize(ligne)); }
}
string Maintenant() => DateTime.UtcNow.ToString("o");
// CLOCK_MONOTONIC en nanosecondes : Stopwatch le lit sous Linux, à la nanoseconde.
long Mono() => (long)(System.Diagnostics.Stopwatch.GetTimestamp() * (1e9 / System.Diagnostics.Stopwatch.Frequency));

// L'émulateur, et pas un autre outil de mesure lancé à côté (gcmon, un second
// jitmon) : le 28 novembre, jitmon et gcmon lancés ensemble se voyaient l'un
// l'autre et refusaient tous les deux.
var moi = Environment.ProcessId;
string Nom(int p) { try { return File.ReadAllText($"/proc/{p}/comm").Trim(); } catch (Exception) { return "?"; } }
var publies = DiagnosticsClient.GetPublishedProcesses()
    .Where(p => p != moi && Nom(p) is not ("gcmon" or "jitmon")).ToList();
if (publies.Count != 1)
{
    Ecrire(new() { ["evt"] = "refus", ["t"] = Maintenant(), ["publies"] = publies });
    return 3;
}
int pid = publies[0];
var client = new DiagnosticsClient(pid);
var env = client.GetProcessEnvironment()
    .Where(kv => kv.Key.StartsWith("DOTNET_", StringComparison.Ordinal))
    .ToDictionary(kv => kv.Key, kv => (object?)kv.Value);
Ecrire(new() { ["evt"] = "connexion", ["t"] = Maintenant(), ["pid"] = pid, ["env"] = env, ["mono_ns"] = Mono() });

var fournisseur = new EventPipeProvider("Microsoft-Windows-DotNETRuntime", EventLevel.Verbose,
    (long)ClrTraceEventParser.Keywords.Jit);
var session = client.StartEventPipeSession(new[] { fournisseur }, requestRundown: false, circularBufferMB: 256);
var source = new EventPipeEventSource(session.EventStream);

var noms = new Dictionary<int, string>();
string Fil(int tid)
{
    if (!noms.TryGetValue(tid, out var nom))
    {
        try { nom = File.ReadAllText($"/proc/{pid}/task/{tid}/comm").Trim(); }
        catch (Exception) { nom = "?"; }
        noms[tid] = nom;
    }
    return nom;
}
// Les compilations en cours, par fil et par méthode.
var debuts = new Dictionary<(int, long), (long qpc, int il, string nom)>();
var totaux = new Dictionary<string, (int n, double ms, int n1, double ms1)>();

source.Clr.MethodJittingStarted += e =>
{
    debuts[(e.ThreadID, e.MethodID)] = (e.TimeStampQPC, e.MethodILSize, $"{e.MethodNamespace}.{e.MethodName}");
};
source.Clr.MethodLoadVerbose += e =>
{
    if (!debuts.Remove((e.ThreadID, e.MethodID), out var d)) return;
    double ms = (e.TimeStampQPC - d.qpc) / 1e6;
    string fil = Fil(e.ThreadID);
    string niveau = e.OptimizationTier.ToString();
    var cle = $"{fil}|{niveau}";
    var t = totaux.GetValueOrDefault(cle);
    totaux[cle] = (t.n + 1, t.ms + ms, t.n1 + (ms >= 1 ? 1 : 0), t.ms1 + (ms >= 1 ? ms : 0));
    if (ms >= 1)
    {
        Ecrire(new()
        {
            ["evt"] = "jit",
            ["qpc_ns"] = d.qpc,
            ["recu_ns"] = Mono(),
            ["tid"] = e.ThreadID,
            ["fil"] = fil,
            ["ms"] = Math.Round(ms, 3),
            ["niveau"] = niveau,
            ["il"] = d.il,
            ["methode"] = d.nom,
        });
    }
};
// Une seconde session, mot-clé GC au niveau Informational, pour chaque arrêt du
// runtime (GCSuspendEEStart → GCRestartEEStop) et sa raison : un ramasse-miettes,
// mais aussi le runtime qui s'arrête pour changer du code compilé (le niveau
// supérieur d'une méthode, les compteurs d'appels). Verbose sur GC noierait la
// session sous les AllocationTick ; d'où deux sessions.
var sessionGc = client.StartEventPipeSession(new[] { new EventPipeProvider("Microsoft-Windows-DotNETRuntime",
    EventLevel.Informational, (long)ClrTraceEventParser.Keywords.GC) }, requestRundown: false, circularBufferMB: 64);
var sourceGc = new EventPipeEventSource(sessionGc.EventStream);
(long qpc, string raison)? arret = null;
sourceGc.Clr.GCSuspendEEStart += e => arret = (e.TimeStampQPC, e.Reason.ToString());
sourceGc.Clr.GCRestartEEStop += e =>
{
    if (arret is not { } a) return;
    Ecrire(new()
    {
        ["evt"] = "arret_runtime",
        ["qpc_ns"] = a.qpc,
        ["recu_ns"] = Mono(),
        ["ms"] = Math.Round((e.TimeStampQPC - a.qpc) / 1e6, 3),
        ["raison"] = a.raison,
    });
    arret = null;
};
var lecteurGc = Task.Run(() => sourceGc.Process());
var lecteur = Task.Run(() => source.Process());
try { await Task.Delay(TimeSpan.FromSeconds(duree)); } catch (TaskCanceledException) { }
Ecrire(new() { ["evt"] = "arret", ["t"] = Maintenant(), ["mono_ns"] = Mono() });
try { session.Stop(); sessionGc.Stop(); } catch (Exception ex) { Ecrire(new() { ["evt"] = "erreur_arret", ["message"] = ex.Message }); }
await lecteur.WaitAsync(TimeSpan.FromSeconds(30));
await lecteurGc.WaitAsync(TimeSpan.FromSeconds(30));
foreach (var (cle, t) in totaux.OrderByDescending(kv => kv.Value.ms))
{
    var parts = cle.Split('|');
    Ecrire(new()
    {
        ["evt"] = "total",
        ["fil"] = parts[0],
        ["niveau"] = parts[1],
        ["n"] = t.n,
        ["ms"] = Math.Round(t.ms, 1),
        ["n_1ms"] = t.n1,
        ["ms_1ms"] = Math.Round(t.ms1, 1),
    });
}
return 0;
