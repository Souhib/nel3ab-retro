# AGENTS.md

Guidance for AI agents and humans working in this repository.

## Project

Self-hosted retro cloud-gaming rooms: one emulator instance per room, up to four
browser players, server-side GPU emulation and encoding. Read
[`docs/adr/0001-architecture.md`](docs/adr/0001-architecture.md) first — it holds
the decisions and their reasons.

[`docs/etat-du-projet.md`](docs/etat-du-projet.md) is the dated entry point for
resuming work: delivered features, evidence, replaced approaches and remaining
questions. Check the working tree as well as commits; an installed change may
still be uncommitted. Do not infer deployment or remote CI status from either.

The Switch 2 engine work was set aside on 2026-11-20; the console stays in the
rooms as experimental. To resume it, start with
[`docs/carnet-switch2.md`](docs/carnet-switch2.md): what is installed, every
candidate and its result, and how to rebuild from the archive, since the lab
folders were deleted on 2026-11-21. Then read the hand-off at the top of
[`docs/plan-60fps-switch2-2026-11-08.md`](docs/plan-60fps-switch2-2026-11-08.md).
Its last target was at least 40 constant game frames per second; confirm it
with the owner before any new engine work.

[`docs/carnet-de-bord.md`](docs/carnet-de-bord.md) is the same story told for a
human: how the project was built, what fought back, and what every acronym means.
Start there if you want the reasoning rather than the ruling.

[`docs/ecran-manettes.md`](docs/ecran-manettes.md) is a hand-off note for one
screen — the two live controller diagrams under `touches`. Read it before
touching `lib/padmap.ts`, `lib/wiring.ts` or `components/Wiring.tsx`: the invariant
it states (one frame, three readings) is not visible in any of them.

The worker reads each external room's script, and all it imports, from the
main working tree at every room start. Work in a separate git worktree; the main
tree changes only by `git merge --ff-only` while no room container runs. The
external rooms share `moteurs/socle/`, which never reads `consoles.json` (D27).

Work sites that run in parallel get each decision with one writer, named by
the file that holds it. On 2026-11-25, the room's and the controls'
end-of-track work each wrote the held place of the controls panel from the
same decision, with different numbers; git merged most of both without a
conflict, and the page mounted the panel twice. The other site waits for
its rectangle.

## The rules that matter

### 1. No rule without its reason — and the reason is measured

Every `#[allow(...)]`, every threshold in `clippy.toml`, every ignored advisory
carries a comment stating **what it costs and why it is safe**. A bare `allow` is
a defect. When a number is involved, record the measurement and the date.

### 2. `unsafe` is forbidden, except behind a proof

The ban is mechanical, and lives at each crate root: `protocol`, `emulator`,
`transport` and `worker` all carry `#![forbid(unsafe_code)]`. The workspace lint
is `deny` rather than `forbid` for one reason only — `forbid` cannot be lifted at
all, not even for the exception below.

**The exception is the GPU FFI, and only it.** Three modules of the `encoder`
crate carry it, which is `#![deny(unsafe_code)]` at the crate root and `#[allow]`
on those modules alone — never crate-wide:

| Module | Why it is unavoidable |
|---|---|
| `encoder::va` | libva: allocating and exporting the encode surface |
| `encoder::av` | the libavcodec shim (ADR D7) |
| `encoder::vulkan` | `ash`: importing the dma-buf and dispatching the shader (ADR D8) |

Adding a fourth is a decision, not a convenience: it needs an ADR entry saying
what was weighed. D8 is the worked example — it argues Vulkan *from* why D7
decided the opposite for ffmpeg.

Each block needs a `// SAFETY:` comment establishing the invariant, and a test
pinning it when the safety is not obvious.

Where the invariant is a **memory layout**, assert it at compile time rather than
in a test: `encoder::va::sys` pins every size and offset against measurements
taken from the real headers (`spikes/m2-vaapi-export/va_layout.c`), so a
mis-declared struct fails the build instead of returning plausible garbage.

Where the layout is one **we** define across a language boundary, ask the other
side rather than assuming: `encoder::av`'s shim exports `n3_layout()`, and a test
compares *every field* — not just the size, since two compensating padding errors
would leave the size right and every value wrong. That test needs no GPU, because
a mismatch is a defect of the binding rather than of the machine.

Note what `just miri` can actually do: Miri cannot execute foreign functions, so
it will never validate a libva or Vulkan call. Run it on the pointer and slice
arithmetic *around* the calls, where a mistake would be ours.

### 3. Make invalid states unrepresentable

Prefer the type system over a runtime check, and a runtime check over a comment.
`PlayerSlot` cannot hold `0`; a caller therefore cannot pass a bad slot, and no
test needs to prove it. This is the strongest form of "the rule lives in the
machine".

### 4. A test must be able to fail for the right reason

- **A new merge is not necessarily a new experiment.** On 2026-11-11, the merge
  of PR1095 was initially treated as a new lead although its exact head had
  already been tested on 2026-11-09 without repeatable gain. Search the reports
  and logbook by PR number and head hash before preparing a port. Retain the
  earlier result and name the changed baseline or implementation that justifies
  a bounded retry.
- **Red-first for every bug fix.** Verify by reintroducing the bug, not by reasoning.
- **A reintroduced bug must still let its regression test run.** On 2026-11-11,
  restoring an entire old identity module removed an export used by the new
  tests. Type checking stopped before the browser exercised the missing menu
  refresh. Retain the fixture's callable interface, reintroduce the missing
  application action, and require the named behavioural failure. A failed build
  is not that evidence. Browser proofs do it with `*-rouge` recipes.
- **A negative twin for every positive assertion.** "Accepts 1..=4" is worthless
  without "rejects 0 and 5".
- **A twin acts on the object the test then checks.** On 2026-12-02 the
  shadPS4 twin "a file named `-UPDATE` is not an update" wrote that file
  beside one game, then prepared another game with no neighbour: the
  adapter's `is_dir()` turned into `exists()` stayed green. Alter the
  context you prepare, and see that mutant red.
- **Never assert behind a condition that can silently be false.** Assert the
  precondition instead of branching on it.
- **A precondition must not silence a fault already seen.** On 2026-11-24,
  `mascotte-hors-image` collected three real faults (Aïn's tag on « 2P
  libre »), then a twin that required a quiet page 300 ms after entry threw
  its precondition before the verdict, for two integration waves. Give the
  verdict of the faults seen first; a failed twin is a precondition only
  when nothing was seen. A twin that needs a quiet page waits for one.
- **An extracted callback needs the same explicit dependencies and module context.**
  On 2026-11-11, a browser callback fixture omitted its `assert` dependency and
  stopped before checking activation. Its first repair runner used Node's
  `--eval`, which exposed that name and hid the reintroduced defect. Execute the
  fixture as a real module, require the expected failure, and keep missing-fixture
  errors separate from a rejected application action.
- **A screenshot name does not prove its scene.** Read the game's location.
  On 2026-11-08, `resumed-house` still showed « Kokiri Forest »: the save
  roundtrip proved a restored position, not the claimed zone transition.
  A fixed startup delay does not prove readiness either: on 2026-11-08 a
  20-second audio/video driver captured the title menu after sending input
  during loading. Observe the expected screen and exercise its black/loading
  and unrelated-scene negative twins before accepting a capture.
  A visible menu can still ignore input during its fade. On 2026-11-10,
  a matching Continue screen accepted by an image classifier ignored a requested
  180 ms press. Keep that transition as a negative fixture, require the observed
  contrast and consecutive stable recognitions, and observe the resulting screen
  before sending the next command. Matching text alone does not prove input readiness.
  The same timed inputs do not prove the same route. On 2026-11-10, one private
  cache trial entered a furnished room while its counterpart stayed outside the
  door. Both completed normally. Their images invalidated the comparison, so the
  remaining phases were stopped and no cache performance gain was claimed.
- **Keep a guard and its dependent action in one checked transaction.** On
  2026-11-10, a failed Python budget assertion did not stop the next shell line
  from sending a private game input. A newline is not an execution dependency.
  Run the action inside the checked controller or explicitly require success.
  Derive a trial label from its actual directory and test every bootstrap through
  the real seed copy before starting a cohort. A copied literal `A1` stopped B1
  before emulator launch that day; reintroducing it must fail the ownership check.
- **Coverage is a signal, never confidence.** It measures "executed by a test",
  not "reached by the app".
- **Publish success only after the last required check.** On 2026-11-11, a CPU
  profiler probe wrote `passed=true` before its independent decoder failed.
  The process exit and missing final check invalidated that flag. Keep an
  incomplete result false, and require both the final receipt and process status.
- **Relocating a bank must account for data and historical evidence too.** On
  2026-11-11, a script-only copy omitted the loader's `policy.json`. The next
  copy retained that input but rewrote twenty historical evidence paths to
  nonexistent files in the new bank. Both were caught before measurement.
  Enumerate copy, rebind or retained-external dispositions from the frozen
  manifest. Exercise the actual dependency closure and freeze before admitting
  a room. File extensions do not define the inputs, and historical evidence
  must keep its original path and expected content hash.
- **A live measurement on a drifting machine ALTERNATES.** Two successive phases
  never prove anything there: whatever runs second inherits a warmer cache, a
  fuller shader store, a calmer scene. On 2026-09-16 that mistake was made twice
  in one evening, once in each direction, before four alternating phases of three
  minutes settled the question. Alternate, or say plainly that the result is a
  trend and not a comparison.
- **A silent control proves nothing for the treated arm.** On 2026-11-19, a
  retention-margin trial had 48 routes without a freeze, but its control had
  almost stopped freezing for four hours: the defect's frequency changes by
  period, from 5 % to 44 % of routes. Keep the arm known to show the defect
  in the same alternation and require it to show the defect before counting
  the treated arm. One control that night was not one: the engine lowered its
  own retention limit mid-run after a foreign GPU client appeared. Verify a
  setting over the whole run, not only its startup line. The route counter
  also looked only at the second where the first freezes fell, and counted
  an unread last route as clean. Count from a per-frame trace, and report an
  uncovered route separately.
- **Do not measure a machine while loading it.** The same evening, a comparison
  ran with the profiler still recording and a `perf report` started in the middle
  of it; the freezes of that window were partly mine.
  Include automatic observers in that check. On 2026-11-10 the black box
  profiled a private shader warm-up and triggered its interference guard.
  Controlled runs pause that observer only after verifying no live game,
  restore its initial state in every exit path, and start from a clean seed
  after an interrupted compile. Never reuse its partial cache as a completed
  preparation or stop an unidentified external profiler.
  CI is not the only competing load. On 2026-11-10, Jellyfin used Vulkan and
  VAAPI on the same render node during all four CPU-affinity phases. The
  compiler/emulator process guard missed it, so the comparison was withdrawn.
  Check actual GPU descriptor ownership before and during trials, including
  private browser descendants. A reused PID is not an ownership proof. A name
  can change during the same process, so identity uses PID and start time only. Keep
  driver fdinfo statistics outside timed trials until their cost is qualified;
  the periodic guard uses descriptor metadata and sysfs device identity only.
  A polling guard still cannot exclude work created and closed between scans.
  A load average is not the processor's load. On 2026-11-25 it read 63 for
  12 cores while the processor was 98 % idle: 62 threads of other services
  slept uninterruptibly, several waiting on an NFS mount, and three
  end-of-track reports had blamed timing failures on a load of 62 to 83.
  Read idle time and `/proc/pressure/cpu` before calling a machine loaded.
- **A worker gap does not prove an empty CI queue.** On 2026-11-09, a new
  worker entered the first Zelda comparison after the previous one exited.
  Check active and waiting work that can run here for every repository registered
  by local runners, then check local processes again. A remote-only workflow may
  be excluded only after its actual job placement and remaining job routing are
  proved; on the same day a hosted Souverain job exposed an overbroad queue guard.
  Pin that proof to its workflow revision and attempt; unknown routing still blocks.
  Keep monitoring
  during the phase: a new workflow can still arrive after an empty-queue check.
  Stop and exclude an affected phase, and prove actual process cleanup.
- **Compare effective settings as well as raw configuration.** On 2026-11-09,
  saving Game0 normalized its derived `default` flag to true while NoSharpening1
  kept false. Preserve the raw difference and trace both loading and saving:
  metadata normalization alone does not establish a second changed parameter.
- **The last log timestamp is not the current time.** On 2026-11-08 it lagged
  seven seconds and admitted a preparation window into a gameplay measurement.
  Bound the observed phase with its recorded wall time and the process or
  container start, then retain only complete presentation windows inside it.
  A message saying "last 10 seconds" is not evidence of that duration either.
  On 2026-11-10, runtime pipeline totals were emitted only when another build
  completed; one summary covered about 60.21 seconds. Derive its bounds from
  the actual counter initialization/reset and emissions. Do not assign an
  aggregate wait to a single observed freeze without an event identifying it.
  A profiler timestamp may use a different clock too. On 2026-11-11, direct
  comparison of default perf timestamps with Python's monotonic ACKs selected
  no samples from a valid CPU probe. Pin `CLOCK_MONOTONIC` and verify both
  `use_clockid` and `clockid` in the actual recorded attributes. The black
  box's rolling `perf` was not pinned until 2026-12-06: after six hours of
  uptime, its samples ended 0.22 to 0.30 s later than the pages' freezes. Then filter by
  the actual ACK bounds: five of 159 samples in the corrected CPU probe still
  preceded its enable acknowledgement. A decoder/count agreement does not
  establish the clock domain or the observed interval.
- **The input driver needs its own evidence.** On 2026-11-10, the browser
  movement driver exited 143 while the emulator kept running; its final report
  and buffered directions were lost. Record commands and phase bounds as they
  happen, release inputs on handled signals, and reject an incomplete phase.
  A healthy emulator or a midpoint image does not prove the driver finished.
  Later that evening, an interference guard closed the browser while its detached
  input controller continued. Signal the identified controller, wait and reap it,
  then close its page. Verify actual key-up delivery separately from CPU doubles.
  Audit only recorded own process identities and pad tokens: four pads from a
  real user room are not leaked test resources.
- **CPU doubles do not prove platform-header compatibility.** On 2026-11-09,
  the WSI producer fixture passed while the real Vulkan translation unit failed:
  X11's `Success` macro replaced a helper enum. Keep the full platform build,
  reproduce such collisions in a header test, and preserve the platform macro
  rather than hiding it with a global undefinition.
  The final link also belongs to that proof. On 2026-11-11, all changed native
  translation units compiled, then ThinLTO aborted because its cache inherited
  the read-only parent mount. Derive writable cache mounts from the actual
  compiler and linker commands. Reintroduce the missing mount with unique real
  inputs so a warm cached object cannot hide the failure.
- **Prove that the tested executable contains the changed code.** On 2026-11-08,
  copying prepared sources with preserved timestamps made Ninja reuse older
  GPU objects. The new helper's unit test passed while the emulator still ran
  its original wait. Give changed inputs fresh timestamps, inspect the rebuilt
  translation units, and require a runtime activation marker or equivalent
  code evidence. A changed executable hash alone can come from version metadata.
  All runtime helpers take their expected executable identity from the same
  frozen package manifest. On 2026-11-10, a new candidate loaded correctly but
  an affinity helper still carried the previous ELF hash and stopped the trial
  before measurement. Exercise every helper against the selected executable,
  including rejection of the old hash before its dependent action. A successful
  seed-copy bootstrap does not cover these later runtime guards.
  The same per-trial selection supplies configuration identity. Later that day,
  the runtime reader still opened the common A file while B had its own package.
  The identity guard stopped B before measurement. Exercise each actual reader
  through every real bootstrap's files, including the opposite-arm file; a
  validator given already-selected JSON cannot prove its caller selects it.
  The first reader fixture covered candidate selection but omitted the initial
  policy read, and the next B stopped for that second shared-file lookup. Cover
  policy, candidate and package together. Remove common native configuration
  fallbacks when arms differ so even A exposes a stale shared reader.
  On 2026-11-11, a fresh inventory still accepted all 757 old paths while a
  newer user profile and the installed shader cache lay outside its selected
  roots. Derive protected roots from the current installed title, including
  sibling profiles and caches, and exercise file creation as well as changed
  bytes. Rehash before and after a trial, never during its timed phase.
  The five seed-copy bootstraps still missed later spawned dependencies that
  day: an affinity negative called a missing script and F1 started B1's watchdog.
  Exercise the actual helper argv and dependencies for every trial, including
  failure teardown. Require a real watchdog readiness receipt before starting
  the worker; successful seed copying and syntax checks do not establish it.
  The loader-call fixture still began after its top-level namespace check:
  moving v2 to v3 left a basename regex behind and stopped the real entry.
  Derive a cohort's identity from its actual module path. Exercise both the
  ordinary entry and any validation mode through that same early guard,
  before admitting a room, rather than testing only a later block of calls.
  Relocating a candidate that contains absolute paths changes its digest too.
  The next copy still carried a constructor's old literal digest. Bind candidate
  path, digest, trial and revision in the selected package, and exercise the
  actual constructor on those current bytes before creating any private room.
  Unchanged source after path substitution does not prove its literals remain valid.
  The next runtime reader retained that old digest after the constructor passed.
  Re-exercise every complete reader against all current per-trial files after
  relocation, with explicit external-system doubles and stale-digest mutants.
  Compile an extracted or mutated Python body under its actual archived source
  path and record its hash; using the current file's name can print unrelated
  current lines in the mutant traceback and misidentify the failure.
- **Speculative compilation must preserve the instruction page cache too.** On
  2026-11-10, extracted real callback bodies returned an old instruction after
  a page-fill interleaving and a consumed JIT invalidation in a CPU double.
  Purging translated blocks did not refresh their source page. Exercise that
  interleaving and completed invalidations, then check actual callers and locks.
  A deterministic double does not prove occurrence in a game or a complete
  correction of mapping, full-cache and backing-memory lifetime cases.
- **Count which GPU programs were actually timed.** On 2026-11-08, rotating an
  index over a changing program list left a frequent program untimed after 128
  captures, despite only 77 programs being observed. Report observed and timed
  identifiers separately, and target persistent gaps before ranking costs.
- **A zero-valued environment flag may still be active.** On 2026-11-09,
  Lichii tested `getenv("EDEN_NX2_NO_MESH") != nullptr`, so `=0` still skipped
  mesh draws. Omit presence-based flags to disable them. Verify the actual
  process environment and exercise both presence and absence before accepting
  a negative control. Scalar settings such as split mode keep their zero value.
- **Zero disagreements require exercised comparisons.** On 2026-11-09,
  Lichii mode 0 reported no uniform disagreements because its delta paths
  require GPUBack. Require positive verified counts in the observed phase.
  Also check whether a verifier replaces the candidate with the reference:
  `UBO_KEEP_VERIFY` does, so it cannot certify execution of a corrected keep.
  On 2026-11-09, `GPU_PROFILE` also disabled Maxwell3D's fast dispatch, bypassing
  the state-write branch under test. Require actual candidate activation with
  compatible diagnostics; a slow-path profile is not its unprofiled cost budget.
- **A diagnostic summary may omit another class of disagreement.** On 2026-11-09,
  Lichii's front verifier reported zero ordinary-register differences while
  warning about sixteen shadow-register differences. Shadow warnings then
  reached their process-wide limit. Check every class and retain uncapped
  cumulative totals; silence after the warning limit cannot prove recovery.
  The same verifier resynchronized against shadow state before pending writes,
  making a later macro produce zero instead of `0x1234` in a real-queue fixture.
  When a verifier changes state, exercise both its comparison and the later
  use of that state, with pending work and an intentionally wrong value.
- **No lost samples does not prove complete call stacks.** On 2026-11-09,
  a CPU profile lost no samples but lacked a usable DWARF chain for 75.26%
  of sampled cycles, including 89.83% on GPUBack. Report leaf-symbol and
  call-chain coverage separately. Do not infer a caller from a resolved leaf
  or rename unknown library instructions as a known function.
  On 2026-11-10, `addr2line` on stripped libc assigned internal addresses to
  the nearest exported `__nss_database_lookup`; those labels were withdrawn.
  Require matching debug information or a proven function range before naming
  an unresolved instruction. Keep the actual mapped libraries and guest JIT
  map before container cleanup. An optional perf header warning also requires
  an independent data-record audit before accepting the decoded samples.
  Capture scheduler switches with their counters: a later disabled switch does
  not erase observed earlier counter increments or prove no scheduling delay.
  A short user stack is not an unwound call chain. On 2026-11-11, eight captured
  bytes identified copy return sites only after proving the exact library's
  stack invariant, matching sampled user IP and registers, and checking the
  actual CALL instructions. Keep valid ABI entry and an intact return slot as
  explicit preconditions; a tail call can preserve an earlier caller's return.
  Read actual perf attributes and event IDs: the stack option added a tracking
  event and moved the identifier ahead of IP. Its real game capture also emitted
  298,960 MMAP2 records, absent from the CPU fixture. A whole-phase remap guard
  may merge their exact address union by PID, but must preserve holes and compare
  the result with an independent endpoint calculation before dropping repetitions.
  Keep that profiling cost separate from an uninstrumented performance claim.
  Validate full-size metadata costs too. On 2026-11-11 a context fixture kept five
  maps, while the real snapshots contained over 26,000; rebuilding their identity
  index for every map made offline analysis quadratic. Require one identity
  evaluation per input map and compare selection with an independent sorted join.
  A sampled size is not a byte counter: the same 64 KiB copy can be sampled more
  than once. Name it as the current segment request, not total copied bytes.
- **Bound an observer failure by its whole invocation, not just its final error.**
  On 2026-11-11, an inventory failed on a vanished private browser after its
  timed phase. The observer began 1.406 seconds after the recorded phase end;
  the generic error did not establish a foreign GPU client during measurement.
  Keep the failed global gate and raw files unchanged. A separate adjudication
  must bind the actual inputs and process identities, reject overlapping or
  missing bounds and recycled PIDs, and state its narrower scope. An explicit
  browser-close receipt may come after a launcher's automatic signal handler
  has already closed it; that receipt alone does not bound the actual close.
- **A warm-up must not make the timed write optional.** On 2026-11-11, removing
  every timed memcpy still passed a real GPU post-readback because the warm-up
  already held the expected pattern. Change the checked source blocks after
  prevalidation and before timing; reintroduce the skipped-copy mutant and require
  its rejection after the timed loop for every accepted memory policy. Keep the
  mutant's byte counters and rates excluded even when the old validator says pass.
- **Measure a read bound on the longest legal message.** On 2026-11-21, the
  control port still read 320 bytes while a legal launch line, once it carried
  the launcher's identity, reached 358. The cut line still parsed and named a
  truncated identity, so a personal save could land in the wrong folder.
  Derive the bound from the longest legal message, and refuse a message that
  reaches the bound without its terminator.
- **A new dependency must reach the interpreter the service actually runs.**
  On 2026-11-21, `cryptography` was in the repository's `.venv`, but a drop-in
  from another project (`nel3ab-control.service.d/90-souverain.conf`) ran the
  lobby in its own environment, frozen on 2026-11-11. The unit files matched,
  `deploy-check` passed, and the lobby failed eighteen starts. Read the
  effective `ExecStart` and import the app with it before restarting:
  `deploy/salon-importable.sh` does, in `deploy-check` and before every restart
  in `deploy/mettre-en-service.sh`.
- **A freshness guard reads the code where the service takes it.** Until
  2026-11-25, `deploy-check` dated the lobby's code in the tree it was run
  from. From a worktree it went red for every branch that touched the lobby,
  on code no service runs, and it could stay green there while `main` had
  changed after the start. `deploy/services-a-jour.sh` reads each unit's
  `WorkingDirectory` and `ExecStart`, names the newest file, and says when it
  runs from another tree. A green gate in a worktree means the running code
  is `main`'s, not that the branch runs.
- **Archive a lab by inventory before deleting it, not by file extension.**
  On 2026-11-21, an extension filter kept every report but dropped four
  Dockerfiles, and their images were removed in the same hour. Only the
  Docker build cache still held their steps, without order or base image.
  Keep every file that describes a recipe, and delete a built product only
  after its recipe is in the archive.
- **A console's identifier shape belongs to the console, in one place.** On
  2026-11-21, making the Xbox 360 playable met the Switch's 16-digit title rule
  copied into the worker, the unlocked-save module, the adapter and the lobby.
  Sonic's title has 8 digits. `Console::valid_title` now holds each family's
  shape; a new console adds its arm there and its negative twins (a Switch
  title refused for it, its title refused for the Switch).
- **A game's frame counter does not prove the picture players see.** On
  2026-11-21, Xenia's log gave Sonic 59.5 game frames a second while the room
  had sent no new picture for minutes: the emulator had stopped presenting,
  not the game. Read the compositor side too (`capture_quiet` and the capture
  `frames` in the room's journal) before calling a run fluid.
- **A helper's error goes to the save slot, never to /dev/null.** The same
  day, every screenshot of a three-minute game was missing: the image's
  `grim` cannot write JPEG, and its message was discarded. Keep the stderr of
  every periodic helper next to its output, and test that a failing helper
  leaves its reason.
- **What a crash said must survive the relaunch.** On 2026-11-30 Smash
  stopped on code 134 twice in 22 minutes, and each relaunch rewrote the
  room's `emulator.log`: the engine's error output of both stops was lost,
  and Ryubing's own log said nothing about the first. The Switch room and
  the socle's rooms now keep the output and exit state of any game that does
  not end on a known 0, under its start hour (`plantages/`). .NET's JSON crash report refuses a
  single-file program such as Ryubing, and an external SIGABRT writes
  nothing: read the kept output before guessing at a cause.
- **Silence must arrive as zero.** On 2026-11-30 Smash asked for no
  vibration at the character screen, Ryubing filled each Pro Controller side
  the game did not name with its neutral amplitude 0.01, `pads.py` turned
  that into level 2, and a phone, which has no strength, played it as a
  full-strength pulse 120 times a second. Each stage looked right alone.
  Read what a stream carries when nothing happens, at every stage to the
  device, and floor it where the engine's value enters (ADR D67).
- **A filter does not shorten the kernel's walk.** On 2026-12-06, asking
  netlink `sock_diag` for every TCP connection, to keep the players'
  fourteen, cost the black box 21 ms of processor a reading for 85
  connections: the dump walks the kernel's whole connection table. Asking
  each known connection by its exact identity cost 0.28 ms; an inventory
  every 30 s brings the average to 2 ms. Time an observer's new reading on
  the live machine before it ships.
- **A machine-wide wait is not the room's wait.** On 2026-11-30 the
  machine's I/O pressure rose during a 56 s freeze, and Linux counts a
  process waiting on the NAS's NFS mount the same as one waiting on the
  SSD. Read the room's own cgroup (`io.pressure`, `io.stat`), which the
  black box records since D70, before blaming the disk; and an observer's
  loop over millions of items is a cost to measure (a Python count of
  Smash's 3.6 million pages took 650 ms).
- **An I/O wait is not a disk read.** On 2026-12-01 the room's
  `io.pressure` counted 135 and 502 ms during two Smash freezes, and the
  chronology wrote « a attendu le disque »; the room had read nothing in the
  first and one 128 KiB block in the second, on an SSD answering in 1 ms.
  Linux counts a locked page and a page being migrated as I/O: a forced
  compaction gave a program 73 ms of I/O wait for zero bytes (D71). Put the
  bytes and operations next to the wait, and name no cause the readings do
  not show. The first wording, « sans rien lire ni écrire », was itself
  wrong for the second freeze; only the replay on the real readings found
  its one read.
- **A driver step gives back the browser it changed.** On 2026-11-30 two
  new steps changed settings the browser remembers for every page of a
  driver: one left the effects level at « sobre », and Aïn stayed silent in
  a later lobby step; one left the column folded, and the next step found no
  fiche on the old page, a precondition instead of its defect. A step that
  sets a remembered setting starts from the value it needs and restores it,
  in a `finally`, before it closes its page.
- **A compositor rule can cancel an application's own transition.** Sway's
  "every window full screen" told wxWidgets it already was, so Xenia's own
  request, the one that hides its menu bar, returned early. Before forcing a
  window state from outside, check what the application does on entering it.
- **A fallback must not travel as a measurement.** The page's `jeuHz` falls
  back to the display's rate when it has fewer than thirty frame gaps, and
  the black box printed it as « pages 250 img/s » while Sonic's picture was
  frozen (2026-11-21). A zero worst gap from a page that received one image
  read as « reçue 0 ms ». Report an unmeasured value as absent, and count
  events (images received per second) where a rate is claimed.
- **A failed action must not start the cooldown of a successful one.** The
  same night, a black box drop on the first, unmeasured sample of a game was
  logged « capture impossible » yet silenced the trigger for five minutes;
  the real freeze four seconds later was captured at the sixth minute.
- **A new room starts from its sibling's measured settings, not from code
  defaults.** The Xbox 360 room was written with `refresh_hz: 60` on
  2026-11-21, although the Switch rooms had run at 120 since 2026-09-10,
  when 60 Hz was measured to drop a frame twice a second (wlroots' headless
  output waits whole milliseconds: 16 ms, not 16.67). Diff a new room's
  configuration against an existing one and justify every difference.
- **A wrapper's own exit codes must not overlap the tool it wraps.** On
  2026-11-21, the backup script's "NAS missing" code 3 was restic's "file
  unreadable" code 3, and the journal named the wrong cause. Pick codes the
  wrapped tool does not use. Nor may a code that claims work was done. On
  2026-11-27 the capture exited 1 after sending a picture, and python3 exits 1
  on any uncaught exception: a crash before any picture armed the room's
  restart rule. The capture now exits 3 or 4, and any other status is a doubt
  that arms nothing.
- **Run a script as its real caller does, and keep a fake as strict as the
  real thing.** On 2026-11-22, an in-process `runpy` golden test passed a
  wrapper that the worker's fresh `python3` refused; golden files kept the
  machine's `1000:1000`; a fake selector told a room that never listened that
  stdin had closed; a fake lobby answered inside `send()` and lost every event.
  `just salles-dore` runs each room fresh, under two accounts and on a copy.
  A fake tool also writes only where the real one would: since 2026-11-27 the
  fake `docker logs` writes its error into the log file only when the room
  sends stderr there, so removing `stderr=subprocess.STDOUT` turns the test red.
- **Measure the product, not a sign of it, and survive its rounding.**
  Keep-alives kept a socket open through twenty minutes of frozen picture; a
  Caddy 502 read as "the site answers"; `systemctl is-active` exits 3 both when
  stopped and `activating`; a median of 16.67 ms ticks read a 45 fps game as
  60. Time the images, count only a 2xx with its body, read the state word,
  and date simulated frames from the wall clock, not from timer firings.
- **A field is tested on every path that carries it, filled.** On
  2026-11-23, `dernier_jeu` entered the room state with a date. Its test read
  the Python object. FastAPI writes dates for the HTTP route, but the socket
  sent `model_dump()`, which keeps them as objects, and socket.io's encoder
  refused every page of a room that had launched a game, from 25 to 26
  November. The socket tests served a library without keys, so the field
  stayed empty, and the browser proofs play against a simulated lobby. Send
  a model with `model_dump(mode="json")`, and read a new field through the
  route and the socket.
- **A box does not prove what receives the point.** A touch key had its own
  box while « cacher » lay over it. Hit-test with `elementFromPoint`, drive
  real clicks rather than `element.click()`, and return numbers, not a DOMRect,
  from `page.evaluate` (it arrives as `{}`). Name a sweep's unit and domain:
  "2,000 sizes" counted poses, and never went below 320 px, where they broke.
  A closed `<details>` keeps its box in Chrome (its content is hidden by
  `content-visibility`): on 2026-11-23 the mascot's planner took a folded
  microphone button for an obstacle on the logo and refused every scene.
  Code that reads obstacles skips that content, as the probes already did.
- **A layout model reads the rule that sizes the element.** On 2026-11-25 a
  guard modelled the state pastille as 240 px wide and centred without limit;
  `.n3-pastille` has `max-width: 100%`, so the guard refused the right pad
  cluster and `salle-telephone` found no pastille at three sizes. Read the
  stylesheet before modelling a box, and check the model on one real
  measurement. Read the layout viewport (`documentElement.clientWidth`), not
  `innerWidth`: an overflowing element widens it under Chrome's mobile
  emulation, and the room then laid itself out too wide. And a cover lifted
  early shows what it hid: the first images appeared stretched in a canvas
  React had not sized yet. Measure the rendered box against the pixels.
  A box read too early points to a place that moves. On 2026-11-24,
  `place-suit-adresse` failed one run in five: it clicked « Autres réglages »
  as soon as a seat read, and the first picture moved it under the column's
  sticky foot 450 ms later. Wait for the state that changes the layout (the
  frame's `data-etat`), bring the target into view and hit-test its centre
  before a real click. Scroll it into view on every frame until it stops
  moving, not once: on 2026-11-28 the same step still fell on its
  precondition three runs in six on the live page, because the column grew
  after the one scroll and left « Autres réglages » 28 px under the foot.
- **Start a clock before the gesture it times.** On 2026-11-24,
  `focus-navigateur-rouge` fell on a precondition one run in three. The
  bench logs a frame only when its buttons change, and the old page sent its
  one frame 4 to 12 ms after the click returned; the driver read the clock
  after the click, and a loaded machine delayed that read past the frame. A
  slow driver must not move the start of what it measures.
  Nor may a gesture that comes before the screen being timed. On 2026-11-25,
  `arrivee-courte` read a lost arrival 15.5 s after the click on « Entrer »,
  the very instant the page declares it, because the lobby's transition
  delays the room's arrival; with the document timeline slowed four and ten
  times over CDP, it fell on its precondition both times. Start from the screen
  the page shows, and wait for the state with a bound rather than sleep to
  an instant.
- **Read what was done, not what was asked.** On 2026-11-23, `jouer()`
  returned the version a caller ASKED for; the mascot's board driver reported
  every black-screen scene complete while half fell back. The logo now
  carries the version the planner chose (`data-version`). The same day, a
  page-wide count of animation frames at rest found 125 in two seconds: the
  pad pump, not the mascot. Attribute a count to its source before judging
  it, and keep the twin that proves the filter still sees the source.
- **What a planner checked holds for one layout.** On 2026-11-24, the
  mascot's sprites, placed once in window coordinates, stayed on the picture
  that Ctrl had enlarged, and outside a window that had shrunk; the probe
  looked only during a scene and saw neither. Anything left on screen after
  a check is checked again when the layout changes (window, scroll, root
  attributes, a resized or removed home, a control mounted underneath), and
  a probe watches between scenes too. A sticky element hides what scrolls
  under it, but the hidden boxes still report their rectangles: clip them,
  and let the probe ask `elementFromPoint` instead of sharing that rule.
  A scrolling ancestor cuts too: on 2026-12-03 a fourth shelf pushed the
  last cartridge 12 px under the shelves' visible bottom, and the planner
  refused Aïn's full scene for a bubble that touched only that hidden part.
  Clip by every ancestor whose `overflow` is not `visible`.
- **Two green branches do not make a green merge.** On 2026-11-24, three
  workstreams merged with only end-of-file text conflicts, and three browser
  steps went red: the invite panel unfolded under the column's sticky foot,
  and two mascot steps assumed a quiet page that the arrival scene no longer
  gave them. Run every browser proof after each merge, not only those of the
  files in conflict: the gate does when the merge touches what any of them
  reads (ADR D82), and `N3_EPREUVES=toutes just` forces them; the steps the
  gate leaves out run with `just navigateur-hors-porte`. A step that needs a quiet page waits for it and checks
  it at the start of its window as well as at the end. An end-of-file union
  can also leave a block open: git took the two `});` that ended both
  `describe` blocks out of the conflict as a shared tail.
- **A timed step starts its clock at what it waits for.** On 2026-11-24,
  `arrivee-sans-image` clicked « Entrer », waited 15 s, and expected the
  lost-arrival gestures, whose limit is 15 s of arrival. The lobby then
  entered through a transition that starts the room half a second after
  the click, and the merged page went red while doing what ADR D40 says.
  Start the clock from the observed event and keep a margin from the
  threshold.
- **A function asked of another workstream may come back written twice.**
  The same day, states and menus both wrote the spoken loading sentence
  from the same base. Only the menus one knew the measured start habit,
  so the states one would have said « 20 s » to a player whose screen
  waited 35. At the merge, keep the owner's form, carry in what the other
  side measures, and run both sides' tests on the merged body.
- **The end of a media session is final.** On 2026-11-26, leaving
  « manette seule » rebuilt the session. An effect of the same render still
  called `video.start()` on the old one, and its sound wake-up listener
  restarted its sound on the click. The volume reached only the new session,
  so at 0 % the room still played, and the worker counted two pages for one.
  `Session.stop()` now closes for good (`VideoStream.fermer`, a final
  `SoundStream.stop`). Test a stopped object against every call that can
  still reach it, and count sockets on the server side, as the worker does.
- **Mutate the wiring, not only the pure functions.** On 2026-11-22, `App.tsx`
  mutants passed over a thousand unit tests and every browser step. Assert the
  state the wiring creates (`document.activeElement`, the URL). Two guards that
  each suffice hide each other's mutant: give each its own test. A recipe's
  wiring is run, not read: on 2026-12-07 the test of `local`'s Chrome switch
  checked that its body named the rule and the proofs, and a `case` that
  always skipped stayed green. It now runs that body under the real `just`.
  The same day, the eleven C# mutants of our Refresh all touched pure code:
  every test brought its own database provider, so the server's default
  provider, the variable it reads and its exit on a refused file ran in no
  test. When the wiring lives in a program's start, start the real program
  as a child process (`ArchiveStartupTests`), and keep the twin that shows
  the observation can see the event.
- **The dev server and the built page differ both ways.** Vite sends no CSP,
  so `data:` fonts loaded there and the worker refused them; a stale `close`
  event under React StrictMode broke dialogs only in development. Verify under
  the policy read from `page.rs`, and under both `prefers-color-scheme` values.
- **Retiring a name means searching every consumer, drivers included.** On
  2026-11-22, renamed saves broke five real-room drivers, and `manette-garde`
  kept setting seven theme names that no selector matches any more: it
  measured one palette seven times. A guard that loops over variants requires
  them to give different results (`--panel` differs between `nuit` and `jour`).
  The preview entries (`front/*.entry.tsx`) sit outside `tsc -b`: on
  2026-11-24 one still imported two deleted menus while the type check, the
  unit tests and the page build were green, and only the Vite server of
  `salle-telephone` failed. Search the whole repository for a retired module.
- **The host never follows a link in a folder a container writes.** On
  2026-11-22, the final review found the room scripts writing `docker logs`,
  `exit.json` and the lock, and copying saves, through links an engine could
  leave in its read-write slot; a defect from `main` that the socle had copied
  faithfully, while the lobby had learnt it the day before. Open from a folder
  descriptor with `O_NOFOLLOW` (`moteurs/socle/emplacement.py`), copy a link
  as a link, and test a link for each host-written file with its ordinary
  twin (ADR D36).
- **A page and its lobby ship in order.** A page that sends a message an older
  lobby refuses stops every room while the two differ. Restart the lobby
  first, rebuild the worker second, and make the page survive the old answer
  when it can (`lancerEnChef`).
- **Read a driver's fallback before blaming the page.** On 2026-11-24, the
  `place-tenu` step stopped at 1024 × 768 on « Vérifier les boutons n'ouvre
  aucune feuille », and the page was blamed for two passes. That tablet has
  no band, so no such button: the fallback had touched the sheet's
  « manette » entry, which hides the touch pad, and the button appeared only
  afterwards. Check that the element a precondition names exists before the
  gesture, and make each fallback open what its name says.
- **A guard's floor follows what it reads.** Removing 38 dead classes left
  `index.css` with 19, under the 50 that `classes.test.ts` required before
  judging. Widen what the guard reads (the panel's sheets joined it) rather
  than lowering the floor until it passes on nothing.
- **A layout height is measured in the render, not derived from CSS.** On
  2026-11-24, one more row of the room sheet was reckoned at 48 px from a
  44 px `min-height` and a 4 px gap; the browser measured 72 to 78, because
  each entry's detail wraps on a phone. No tried size fell in the gap, so
  no gate would have said it. Take the number from a driver's measurement
  and pin both sides of it in a test.
- **A test socket sends the way the real client does.** On 2026-11-27, the
  transport tests' tungstenite client left Nagle on. A press and its release
  meant to travel in one burst left 40 ms apart, behind the server's delayed
  acknowledgement, and the burst test passed on the code that lost the press.
  A browser sets TCP_NODELAY. Set it on every test socket that times or
  bunches frames, and see the test red on the old code before trusting it.
- **A socket read after the gesture dates every event at the read.** The same
  day, the twin "a 100 ms press is told on time" read the pads' datagram
  socket after sending the release, and found the press 100 ms late. Read on
  a thread started before the gesture, and date each event as it arrives.
- **A clock is tested against its producer, not against itself.** The same
  day, the ingress age test stamped its packets with the very function it
  judged. Switched to CLOCK_REALTIME, the worker agreed with itself and the
  test stayed green. Stamp the way the producer does: for `capture.py`,
  `time.monotonic_ns() // 1000` in a fresh `python3`.
- **A fake set before a program's imports changes what its libraries detect.**
  On 2026-12-07, the golden bench replaced `os.stat` before the room script
  imported `shutil`, which decides at import whether it can remove a tree
  from a folder descriptor. On the bench `rmtree(dir_fd=)` raised
  `NotImplementedError`; in the real room it works. Load such libraries
  before installing the fake, or install it after the program's imports,
  and check the real interpreter's answer once.
- **A test that copies the production loop tests its copy.** The same day,
  the two-capture test rebuilt the accept loop of `Ingress::bind` around
  `receive`, release included. Removing the release from the real loop passed
  every test. Connect to the real socket instead.
- **A count across two threads follows the state it announces.** The same
  day, the pad-frame counter rose before the frame was dated and stored, and a
  test that waited for it found an empty slot once in eight runs: bump it last
  with `Release`, read it with `Acquire`. A queue test that wanted 16 lines
  after 5,000 puts was red 4 times in 10 with no defect, because the writer
  took its first line before or after the queue filled: bring the other
  thread to its state first, then count exactly.
  On 2026-11-29 the same mistake came back in a new test: it read a seat's
  arrival stamp after the room's announcement, which the room sends before
  stamping, and failed 16 times in 100 on a loaded core. A test waits for a
  message sent after the state it reads.
- **A timing test must not share its period with the wait it guards.** On
  2026-11-27, a fake writer slept 20 ms, four times the 5 ms sleep under
  test, and woke with the reader: the old capture loop passed 8 runs out of 8.
  Draw the gaps at random, and run the old code several times before trusting
  its red.
- **A blocked-pipe test fills the pipe first.** The same day, a test sent 110
  vibration lines a second to a stdout nobody read, and the old `pads.py`
  looked fine: 64 KiB take about 8.5 s to fill at that rate, longer than the
  test. Fill the pipe before the phase, check that a one-byte write is
  refused, then measure.
- **A screen recorder's first packet is what the screen already showed.** On
  2026-11-26, wlroots handed each new wf-recorder one copy of Sway's empty
  output. The room took it for Smash's first picture (4.5 s instead of about
  38 s), and the 30-second guard started from it and killed a healthy capture
  during shader loading. Count a stream, a start time and a silence guard from
  the first picture after that copy, and keep a still first screen as the
  negative twin.
- **A detector's pause hides the next real event.** On 2026-11-27, the black
  box's capture of Smash's loading silenced it for five minutes, and the
  game's only real freeze went uncaptured. Removing the false trigger alone
  was not enough: the next real gap would have silenced it too. Replay the
  real evening through the real loop and require the second real event, not
  only the absence of the false one.
- **A room rule is replayed with several pages.** The same day, the black box
  closed a game's start-up at the first page's first picture. Replayed for
  three pages, Smash's measures gave two 33 s « gel » captures, and the
  minute's pause silenced the real 1,488 ms freeze. Replay a room rule with
  the four pages a room can hold, each on its own window phase.
- **A fake /proc must have the service's access.** The black box service has
  CAP_DAC_READ_SEARCH: it lists a root process's fd folder, but the kernel
  still refuses its links. Run from a shell, the test saw that process
  refused at the folder; the service would have counted it as holding
  nothing. Model that access: a folder that can be listed but not searched.
- **A label comes only from a measurement that overlaps its window.** The
  same day, a plan expected « chargement » on a window whose black box sample
  ended 0.36 s before it. Keep the strict rule and report the gap rather than
  widening the rule until it reaches the expected number.
- **A queue's target is not its content.** On 2026-11-27, the page's report
  published `son.avance`, the target of the next re-anchoring, and every
  sound test counted gaps. None read what was queued. After a 300 ms stop and
  its burst, the real queue stayed at 320 ms for the whole session while the
  target read 10. Publish and test the measured quantity (`son.file`,
  `playAt − currentTime`), and keep the target beside it under its own name.
- **A recovery's negative twin is the event coming back.** The same day, the
  sound catch-up gave back the queue that a link stall had added. Its twin was
  a link with ±8 ms of jitter and no stall, while the remote player's link
  stalled 117 to 166 ms in every ten-second window. In simulated time, stalls
  of 100 to 160 ms every 0.7 to 1.3 s made 31 sound gaps in ten minutes with
  the catch-up and 2 without; regular 130 ms stalls, the only shape its tests
  knew, made no extra gap. Test a mechanism that undoes an event's effect
  against that event recurring, with varying sizes and intervals.
- **A mutant called equivalent needs its proof.** The same day, judging the
  half-format switch on the smooth margin instead of the old-rule margin
  survived every test, and the branch report called the mutant equivalent. It
  was not: three catch-up windows without starvation pulled the smooth margin
  to the floor, starvation windows without drops then raised both margins with
  that gap, and the switch fell one window later. Look for the sequence that
  separates the two before calling a mutant equivalent, and make the decision
  a pure function a test can drive (`pasDeMarge`).
- **A gate's list is the `check` line, not memory.** The same day, a branch
  reported its front half green after typecheck, lint, format, vitest and the
  stamp. `readouts-check`, also in `check`, refused three new counters that
  nothing displayed. Read the recipe line, and run every recipe it names that
  reads the files you changed.
- **A container outlives the process that started it.** On 2026-11-27 a
  session cut killed a bench worker and its room script, and the emulator ran
  six hours under dockerd. A room now holds `salles/N/salle-externe.lock` and
  stops its labelled orphans before its first container (ADR D55). A bench
  phase runs detached (`setsid`) and refuses to start beside a bench room
  still running (`banc-stabilite/nettoyer.sh`).
  On 2026-12-07 a LittleBigPlanet room script held its person's account
  lock, a `flock`, and the kernel released it when that script was killed
  by SIGKILL, while its engine stayed logged in to RPCN under dockerd. A
  second room of the same person went online, then crashed. What a script
  holds does not cover its containers: mark the container itself with a
  label, and ask Docker (ADR D81).
- **Never edit a shell script while bash runs it.** Bash rereads a script by
  byte offset: the same evening, a line inserted above a running `sleep` would
  have made it resume in the middle of earlier lines. Run a frozen copy.
- **A setting works only where its code reads it.** On 2026-11-28, Ryubing's
  `GCLowLatency` turned out to be read by the windowed host alone, and the room
  runs `--no-gui`; .NET reads `DOTNET_GCLatencyMode` only in debug runtimes.
  Find the line that reads a knob, in the exact version the room runs, before
  measuring it (ADR D56).
- **A server's command line is a second instance of that server.** On
  2026-12-07, Refresh v3.7.2's `--new-user` built a whole server. Its start
  registered a new background worker, and the running Refresh saw that it
  had been replaced and stopped its own (`WorkerManager.cs:32` and `:97`,
  `GameDatabaseContext.Workers.cs:12`): no cleanup, statistics or Cool
  Levels until a restart. The fake Refresh had no worker, so no test could
  see it. Before running a server's command line beside it, read what its
  start registers (ADR D81).
- **A class one module adds to another's element must not override its
  layout.** On 2026-11-29, Aïn's host class (`position: relative`) beat the
  panel edge's own `position: absolute` at equal specificity, later in the
  page: at the first arrival the edge entered the flow and pushed the seats
  75 px out of the bottom panel, for good. A shared class that only supplies
  a default is written under `:where()`, and a test reads the built page's
  cascade for every element it can land on.
- **A function the rooms share changes every room.** The same day, a .NET
  setting first went into `engine_environment`, which the Switch 2 and Xbox 360
  adapters call too. Their golden files went red at once. An engine's own
  setting goes in its own launch (`ryubing_launch`), with a twin proving the
  other engines do not get it.
- **A kernel lock lives with the open file, and a child shares it until its
  exec.** On 2026-11-29 `main`'s CI fell on « new save busy »: a test released
  a `flock` and took it back while another test thread spawned a process, and
  the child's copy of the file kept the lock a few milliseconds. The emulator's
  test binary failed 10 times in 300 (4 in 300 before that day's changes), 0 on
  one thread, 0 in 3,000 runs of the lock tests alone. `lock::hold` now asks
  again for 250 ms; a test hands the lock's file to a child to make the case
  certain rather than rare. Code that releases a lock and takes it back, in a
  process that spawns from other threads, must expect it held for a moment.
- **A name in a report comes from the step that did the work.** On
  2026-12-06, the CI's last gate counted `front-test` as run because a
  closing job wrote its name with an `echo`, while the shards ran Vitest
  without the recipe; a failing line added to `front-test` left a throwaway
  run green. The same review found 22 of the lobby's page tests skipping
  silently once Node left the Python job. A step publishes only what its own
  command ran, and a skip that CI relies on is an error there.
- **An inode number names a file only while something holds it.** On
  2026-12-07 the seat follower told a replaced RPCS3.log from the old one by
  `(st_dev, st_ino)`, compared after closing the file. Its test deleted and
  recreated the log, the temporary file system gave the new file the number
  it had just freed, and the follower read the new log from the old offset.
  Keep the file open while comparing (`JournalSuivi` in
  `spikes/switch-room/manettes_branchees.py`), and test a replacement where
  numbers are reused.
- A test that cannot fail is worse than no test: it advertises coverage that does
  not exist.

### 5. Orchestration only in the binary

`crates/worker` wires crates together. Any behaviour belongs in a library crate
so it is testable without a process, a GPU or a network. (This is the transposition
of "no logic in routes".)

### 6. The worker must not panic

A panic kills a live game session. `unwrap`, `expect` and `panic!` are denied
outside tests. Errors are typed with `thiserror`; `anyhow` is allowed only in the
binary, at the boundary.

### 7. A task is not done until CI is green — and CI cannot see the GPU

Run **`just`** (which is `check` + `gpu-test` + `clip-audio-test` +
`switch-saves-test` + `switch-capture-test` + `xbox360-test` +
`playstation-test` + `abri-test` + `deploy-check`, then the Chrome proofs of
`navigateur-porte`: `focus-navigateur`, `etats-navigateur`,
`parcours-navigateur`, `salle-telephone`, `reglage-navigateur`,
`salon-navigateur` and `cadre-navigateur`, each with `--porte`) locally, then
watch the run. A failing early step means the later gates were **skipped, not
passed**.

Since 2026-12-07 (ADR D82, the owner's decision), the local gate is lighter.
CI runs the same jobs; `outils-test`, in `check`, gained the rule's tests and
the drivers' step choice:

- **The Chrome proofs are skipped when the branch touches nothing they read**,
  and the gate says so in a line that starts `ÉPREUVES CHROME SAUTÉES`, with
  the base, the number of changed files and the command that forces them:
  `N3_EPREUVES=toutes just`. `tools/epreuves-navigateur.py` decides. It skips
  only if every file changed since `git merge-base HEAD main`, uncommitted and
  untracked files included, is in its `SURS` list; any other path runs them.
  On `main` itself that base would be HEAD, so the base there is taken
  against `origin/main`: unpushed commits count, and without `origin/main`
  the proofs run. A `justfile` change runs them only when `navigateur-porte`
  or a recipe it depends on, `local` or `default` (which route through the
  rule), or anything outside the recipes (variables, settings, `unexport`)
  changes. `test_epreuves_navigateur.py` runs `local`'s real body under the
  real `just` in a throwaway repository: a test that read its text stayed
  green on a `case` that always skipped. A green gate that skipped them has not run a browser:
  read the line before calling a page change proven. An untracked file counts:
  in a fresh clone the drivers' `node_modules` link is one, and the proofs run
  until it is excluded as the main repository excludes it
  (`.git/info/exclude`). When a new driver, or a driver that starts reading
  a new folder, joins the gate, check `SURS` against what it reads; `test_epreuves_navigateur.py` re-traces the lobby's
  assembly and the paths written in the page and the drivers at every `check`.
- **The gate runs the steps whose subject is the desk.** Each driver of the gate tags every
  step in its `SORTES` table (`spikes/m3-browser-drive/porte.mjs`): `bureau`
  and `partout` run in the gate, `tenu` (phone, tablet, touch) and `ain` (the
  mascot's scenes) do not, `mesure` runs only by name. A driver refuses to
  start when a step has no tag. A new step gets its tag in the same change.
  `just navigateur-hors-porte` runs everything the gate left out, with
  `manette-garde` and `planche-garde` whole: run it when a change touches the
  phone, the tablet or the mascot. The cut is by step, not by size: a desk
  step that also measures a phone (`mascotte-hors-image`, the `arrivee` part,
  `menu-en-colonne`) keeps that size, so a phone-only defect there still
  turns the gate red. Three steps read only at a phone size stay in the gate
  as `partout`, because nothing else guards what the desk also shows:
  `arrivee-refusee` (« La salle 1 ne répond pas. »), `entete` and `places`.
  `outils-test` pins the owner's two (`theme` and `mascotte-hors-image`)
  to a launched tag.

`playstation-test` joined on 2026-12-02 with the three PlayStation rooms: the
in-container launchers of `spikes/playstation/` (pad order, the watchdog that
stops a start-up box, logs kept per start, MangoHud on request) are tested by
no other recipe; it needs only bash and python3, and took about 4 s of tests
that day (11 launcher tests in 2.8 s, 75 module tests in 0.9 s).

The five browser proofs entered the local gate on 2026-11-22: jsdom has no
layout, no modal dialog and no real focus. They need Chrome and ffmpeg, touch no
live room, and took about nine minutes together. `check` gained `salles-dore`
and `moteurs-test` the same day: no CI recipe tested the external adapters.
`reglage-navigateur` and its negative control joined on 2026-11-24, when the
controllers track merged: the « Touches et manettes » panel lives in the
column, which jsdom does not lay out (43 s and 42 s measured that day).
`salon-navigateur` and its negative control joined the same day: the lobby's
home page ran in jsdom only, which passed a 31 px logo link and a credit line
that pushed the page 37 px wider than a 320 px phone.
`cadre-navigateur` joined the same day at the owner's request: nothing on the
picture in every state and size, the room frame, the mascot's steps (about
4 min 35 s of steps measured on 2026-11-24 up to `mascotte-hors-image`).
At the final integration of the retro theme, the same day, `planche-garde`
joined (every mascot scene plays in full with nothing on the picture, a
control or a word; 2 min 36 s measured on 2026-11-23) and the two negative
controls left. On 2026-12-07, `manette-garde` and `planche-garde` left the gate
whole, and the other drivers' phone, tablet and mascot steps with them
(ADR D82). A `-rouge` recipe proves that a step can fail, against pages
frozen in history: only a change to its driver can change its colour, so it
runs with that change (rule 4), not at every commit.

Every browser driver that serves its own page (a bench or Vite), and every
`-rouge` recipe, takes `--port N` (5400 to 5999). Without it, the driver listens on a free port that the system picks
(`spikes/m3-browser-drive/port.mjs`). Until 2026-11-24 each driver had a fixed
port, and two worktrees running the same gate collided: in the B2 wave,
`etats-navigateur-rouge` could not take 5473 and had to be rerun by hand.

The local gate also runs `switch-saves-test` and `switch-capture-test`. The adapter
and capture now serve the main room; their filesystem and packet tests must not
remain optional prototype checks. `switch-controls-test` additionally verifies
four disposable kernel controllers and browser inputs when that path changes.

The local gate also runs `clip-audio-test`, which requires ffmpeg and ffprobe.
The CI runner has neither. On 2026-09-06 the existing clip driver was found to
accept a video-only MP4: checking that an image opens does not prove sound.
The fixture must decode known stereo audio and verify its start and its signal.

Two halves, and neither covers the other:

- **`just check`** is the shared code-quality recipe, and CI runs all of it,
  split across parallel jobs since 2026-12-06 (ADR D78): `rust`, `python`,
  `page`, and three Vitest shards that Bunpō balances by each file's last
  time. Each job runs `just` on the recipes of its `RECETTES:` line in
  `ci.yml`, and each Vitest shard runs `just front-test` on its part
  (`RECETTES_EN_TRANCHES:`); each publishes its recipes only once `just` has
  passed. The last job, `porte`, refuses the run if any job did not end
  `success` (skipped and cancelled are not a pass), if a recipe of `check`,
  down to the last dependency, was run by no job, if a declared recipe takes
  parameters, or if a sharded recipe has a dependency (`tools/porte-ci.py`,
  which reads the tree from `just --dump`). `outils-test` checks the same
  lines locally, that each step carrying one runs `just` on it, and
  `porte`'s `needs`, so a recipe added to `check` and forgotten in `ci.yml`
  turns the local gate red too. `N3_EXIGER_PAGE=1` in `ci.yml` makes the
  lobby's page tests fail instead of skipping when Node or jsdom is
  missing. Read `porte` for the verdict. CI
  also scans secrets and runs separate documentation and supply-chain jobs;
  those are not included in `check`. A `workflow_dispatch` makes gitleaks
  read the whole history, unlike a push: the first one, on 2026-12-06, found
  three old false positives that no push had read. Run `just docs` for prose and
  `just audit` for the Rust advisory and licence checks. A local pass is not a
  remote CI result. Never put `check` in the same command as `git push`: the push
  has to be a decision taken *after* reading the result. That rule exists because the output
  was ignored three times, the third after an earlier spurious red had taught
  the eye to skip it. Nor pipe a gate: on 2026-11-22, `just moteurs-test | grep
  … && git commit` committed a ruff failure, because a pipe returns `grep`'s status.
- **`just gpu-test`** covers the GPU paths CI structurally cannot prove. The runner has
  no GPU, so the dma-buf import, the compute pass and the encode are invisible
  to it — a green pipeline says nothing about the half of this project that
  matters most.

Tests must never inherit the live worker control address or persistent state.
Every new setting whose default is a production path (a state, save or journal
directory) gets an override in the autouse fixture of `control/tests/conftest.py`
in the same change. On 2026-11-21, a socket test built its own `Settings`
without naming the new play-journal folder and wrote five test identities into
the real `~/.local/state/nel3ab/parties`.
Worker fixtures also override `NEL3AB_PERSONAL_SAVE_ROOT`: since 2026-11-10,
personal Dolphin saves can live outside the numbered room. Test new-game and
resume with two authenticated identities whose cleaned names collide, and the
same nickname. A pending new-game request must name its game and account,
must not reset either on mismatch, and must be consumed before a process restart
can repeat it. Keep and test the previous progression's history.
Save-menu changes additionally run `just save-options-test`: four console
menus read real import receipts and lose the unlocked option when payloads are
removed, without booting a game. A directory name or an ordinary played save is
not proof of a complete import.
Integration fixtures override `NEL3AB_WORKER_CONTROL` before constructing settings
and use temporary storage. Tests that exercise TCP bind an ephemeral loopback
port. On 2026-09-06, a mock HTTP worker was found alongside the real default
control port: mocking `/roms` alone does not isolate owner announcements.
An isolated lobby must also replace the numbered-room registry before its
background watcher starts. `Salons` derives 8110/8111 for room one and overrides
the supplied worker addresses. On 2026-11-07 this made a private browser driver
query the installed room while its media test passed. Assert the lobby's actual
game, named seat and spectator as well as the worker's catalogue. Disable
installed service lifecycle commands in that fixture.
HTTP tests must include long cookies and fragmented headers. Read through the
header terminator before routing or closing a response; a single socket read
does not prove the request is complete. On 2026-10-16, reading only 2048 bytes
left cookies unread and reset the connection before the room page arrived.
Short requests from a clean browser had hidden the blank page seen by a user.
Browser network tests must prove the input socket has actually disconnected.
An offline toggle or a throttle setting alone is not that proof. A close handshake
without its reply must be exercised: it exposed a stale local seat on 2026-09-06.
An isolated real room also gives its proxy separate configuration and data
directories, with automatic config persistence disabled. A separate listening
port does not prevent Caddy from overwriting the user's restart configuration.

Media-load comparisons must preserve actual server subscription counts and
validate each role. On 2026-11-10, the spectator deliberately opened no input
socket and did not request sound before an in-room gesture. Check the exposed
test API: its audio object is narrower than internal `SoundStats`. Preserve
encoded pictures during decoder-free phases and decode them outside the phase.
Use the last picture's timestamp, not a later header-only packet's timestamp.
On 2026-11-11, a reconnected page held its local seat while the lobby still
announced that seat without its player name. Wait for the actual server's
chosen game, named seat and spectator state within a bounded deadline; a local
socket and seat alone do not prove that announcement has arrived. Validate a
manual visual-review receipt through the actual consumer guard before
publishing it: a missing room path stopped another launch that day.

Register a new emulator's actual kernel process name with the black box as well
as its console with the room. On 2026-11-07, `eden-cli` was absent from the
observer: Zelda was marked idle, its metrics lost, and GPU allocator reads
allowed during play. Exercise the real process scanner through the service
with fake system files, including an unrelated process as the negative twin.
Also cover engine-specific capture branches. A mocked engine list cannot
prove that the installed emulator will ever reach those branches.

An image that runs the emulator may still fail its room adapter. On
2026-11-10, the qualified native image lacked `evdev` in the Python environment
selected by the real pad command. The browser waited 120 seconds without any
emulator starting. Before using a new image in a room, exercise that exact
helper command with production permissions and disposable controllers; prove
their kernel state and disappearance after stop. A host import or a different
Python interpreter does not cover this path.
Frozen launch artefacts also record executable permissions, not just content
hashes. On 2026-11-10, a private `run-cli.sh` retained mode 0664 and failed with
errno 13 before the native client. Exercise direct subprocess launch under the
real container UID and mounts; a syntax check or reading the script cannot
prove the kernel will execute it.

A stopped `docker exec` client does not prove its container process has exited.
On 2026-09-08, capture restarts left four producers mixing video and sound in the
Switch prototype and invalidated the measurements. Capture services must stop
and wait for the process inside Docker, refuse a second producer, and verify
that no recorder or audio reader survives their stop before a new measurement.
Recovery tests must suspend both video and sound producers, not only kill an
encoder. On 2026-09-08, the audio watchdog reached its deadline but a blocking
read still prevented shutdown. Pipe reads must let the stop request through,
and tests must prove this while the writer remains alive and silent.


Switch controller changes also run `just switch-controls-test`. It creates four
isolated virtual devices and reads their kernel state after real browser input.
Kernel state is not what the game receives. On 2026-09-11 the test expected the
same wrong code as the helper, and the page's X reached every game as Y. A
button change is also checked in a game that shows which button it read.
Checking a serialized message alone does not prove its axis scale survives the
bridge: on 2026-09-08 an extra multiplication saturated already 16-bit sticks.
Its individual setup must block game input and accept the first new key after
closing at rest. Test this through the native dialog: its asynchronous close
event once cleared that key a second time after the unit-tested reader accepted it.
The same driver exercises real force-feedback events for all four players,
then refuses vibration delivery and verifies that buttons still work. Use the
production helper launch arguments and ingress, including their permissions.
On 2026-09-09 the test helper had DAC_OVERRIDE, unlike the installed helper;
it hid a permission failure that destroyed all four pads on the first vibration.

Hence the split between the `vaapi` feature (compiles the FFI, needs only
headers) and `gpu-tests` (needs a real device). They were one flag until the
worker depended on `vaapi` for real: Cargo unifies features across a workspace,
so `cargo test --workspace` started running GPU tests on a runner that has none.

The way to close the gap properly is a self-hosted runner on lgf. Worth doing
when more than one person commits.

### 8. The page is a committed artefact, and it can go stale

`core/crates/worker/src/page/index.html` is built from `front/` and compiled into the
binary. Change anything under `front/src` and you must run `just front-build`
and commit the result, or the worker ships yesterday's page.

`just check` catches it through a stamp over the build inputs plus the hash of
the page that build produced (`front/stamp.mjs`, ADR D13). Do not replace that
with a rebuild-and-diff: the minifier renames locals differently between runs of
identical sources, so it goes red for no reason, and a check that is red for no
reason is a check people learn to skip. Its inputs come from git's file list
since 2026-11-22: a directory walk hashed an ignored vitest cache, and `check`
was green in one worktree, red on a clean copy. Re-run a gate on a clean clone.

Browser drivers against a temporary worker compare its served HTML hash with
this artefact before exercising the page. Building the front end and running
`cargo test` does not rebuild the executable in `target/debug`. On 2026-09-07,
a direct driver invocation tested the previous controller screen until a new
assertion exposed it. Use the `just` recipe that builds the worker first.

The other half of the rule: **React must never end up on the frame path.** The
media loop lives in `front/src/media/` as plain modules that own the canvas and
paint on `requestAnimationFrame`. React reads a snapshot twice a second. A
component that wants to read the picture is a component to rewrite as a module.

Page conventions since 2026-11-22 (ADR D26 to D35): colours live in
`front/src/regie.css`, and no page redeclares a token; the game keyboard lives
in the game zone (`lib/focus-jeu.ts`); a full-screen layer is a `<dialog>`
opened by `showModal()` whose cursor is the focus, and what must stay above it
goes through `Surcouche`; the room menu is not such a layer since 2026-11-24
(D30 amended): a non-modal section beside the picture, never on a visible
picture (sideways with no readable band, it takes the screen's place and the
picture hides until it closes); visible words come from `lib/mots.ts`.

Since 2026-11-23 (ADR D37), a retro effect is an `rt-…` class of
`front/src/effets.css`, lit or not by the device's level (`fx-<id>` on
`<html>`, `lib/effets.ts`, one key `nel3ab:effets` for the room and the lobby).
Its off state must stay flat and readable. Nothing passes over the game
picture: layers live inside a UI surface, and every helper in `front/src/retro/`
and `front/src/mascotte/` refuses an element that touches the game zone
(`retro/image.ts`). The lobby receives the sheet, the head script, the logo,
the setting and its words as generated copies (`routes/retro/`,
`N3_SALON_ECRIRE=1 npx vitest run src/lib/salon-retro.test.ts`); edit the
source, never the copy. Since 2026-11-24 the lobby pages' words live in
`lib/mots.ts` too (`SALON_*` tables, `retro/mots.json`): a page writes
`<!--MOT:groupe.cle-->` or `mots("groupe.cle", { trou })`, never the text, and
`test_mots_salon.py` refuses a text or a sentence written in the page.

### 9. The logbook is part of the work, not a write-up afterwards

[`docs/carnet-de-bord.md`](docs/carnet-de-bord.md) is written **for a human who
is not in the terminal**. It explains, in French, how the project was built:
what was tried, what fought back, which options were weighed, what was chosen and
why — defining every acronym and piece of jargon on the way.

Update it in the **same change** that earns the entry. It is not a summary
generated at the end; a decision explained a week later has already lost the
reasoning that made it. Add an entry whenever any of these happens:

- a decision is taken, changed or reversed — mirror the ADR entry, but say it in
  plain words and explain the terms it uses;
- **an option is killed by an experiment** — record what the experiment was and
  how long it took. These are the entries that save the most time later;
- a trap costs real time — the symptom, the cause, and the general lesson, so the
  lesson outlives the trap;
- a number is measured that changes what we do — with its date and its caveats;
- a test is found to pass while broken — those entries are the most valuable in
  the document, and this project has produced several.

Two things it must keep doing:

- **Explain the vocabulary.** Any acronym introduced in the narrative gets a line
  in the glossary at the end. A reader who does not know what DCC, dma-buf or ABI
  means must still be able to follow.
- **Stay honest about what is not proven.** Where a measurement is a floor, a
  best case, or taken on unrealistic input, say so next to the number rather than
  letting the table imply more than it showed.

When a later experiment replaces a conclusion, retain the dated account and add
a pointer to the replacement. Update the current entry pages and hand-off notes
in the same change. On 2026-09-09, the logbook described an installed Switch
integration while the study still presented it as future work. History and a
current setup guide must not give contradictory instructions to the next reader.
Building `just docs` refreshes the `site/` directory served by Caddy; editing
Markdown alone does not update the site.

## Commands

| | |
|---|---|
| **`just`** | **the gate before a commit: `check` + `gpu-test` + `clip-audio-test` + `switch-saves-test` + `switch-capture-test` + `xbox360-test` + `playstation-test` + `abri-test` + `deploy-check`, then `navigateur-porte` unless the branch touches nothing the Chrome proofs read (ADR D82; `N3_EPREUVES=toutes just` forces them)** |
| `just navigateur-porte` | the gate's Chrome proofs: seven drivers with `--porte`, their desk steps, the built page under the worker's CSP (`salle-telephone`, step 19) and `mascotte-hors-image` |
| `just navigateur-hors-porte` | what the gate left out: each driver with `--hors-porte` (phone, tablet, touch and mascot steps), then `manette-garde` and `planche-garde` whole |
| `just abri-test` | the encrypted NAS copy of the saves, restored from a throwaway repository (needs restic) |
| `just playstation-test` | the PS2, PS3 and PS4 rooms without an emulator or a GPU: the three engine modules, the disc reader, the title shapes tied to the shared vectors, the engine installer, and the in-container launchers against fake engines (in `local`, not in CI) |
| `just refresh-essais` | our Refresh's C# tests and their sixteen mutants in the pinned .NET SDK container, against a test PostgreSQL with no network (ADR D84); outside `local`: it needs Docker and network for the NuGet restore; run it with any change to the patch, its tests, the shared vectors or the runner |
| `just check` | Rust + Python + page, with `salles-dore`, `moteurs-test` and `outils-test` (the Switch shader-compilation counter's own test, since 2026-11-27, the CI gate's own test, since 2026-12-06, and the local gate's Chrome rule with the drivers' step choice, since 2026-12-07): the shared code-quality recipe, run by CI in parallel jobs that `porte` checks against this recipe's whole tree (ADR D78) |
| `just front-static`, `just front-test` | the two halves of `front` (types, lint and format; Vitest), split on 2026-12-06 so CI runs the second in Bunpō shards; `just front` runs both, in that order |
| `just salles-dore` | every external room script run as the worker runs it, under the machine's account, under another account and on a copy, compared with `docker/dore/*.json` (in `check`) |
| `just salles-dore-ecrire` | rewrites the golden files and prints each changed line; refuses while any file outside `docker/dore/` is modified |
| `just moteurs-test` | `moteurs/` under `/usr/bin/python3`, ruff with PLC0415 (no import inside a function) and format (in `check`) |
| `just focus-navigateur` | focus, keyboard ownership and modal menus of the committed page in a real browser, against a simulated room and lobby (needs Chrome and ffmpeg) |
| `just etats-navigateur` | the room's link states (frozen picture, silent socket, 502, restart, stalling link) against a simulated room and lobby with a real H.264 stream; one picture and one sound socket per page, closed by the mute (`sourdine-une-session`); the column dragged between its bounds (`colonne-tiree`, `browser-colonne` until 2026-11-27) |
| `just parcours-navigateur` | the room's routes: entry in the URL, reload, invite, exit, closing by the owner, preparation names |
| `just salle-telephone` | the room on phones and tablets: drawer, bottom sheet, 44 px targets, safe areas, the built page under the worker's CSP; the gate runs its desk parts and the CSP step (`--porte`) |
| `just manette-garde` | touch pad hit-tests, closing-notice stacking and label contrast in both régies, in four rooms at seven sizes, served by Vite without relays; out of `local` since 2026-12-07 |
| `just planche-garde` | the mascot's board in Chrome: every room and lobby scene plays its full version, no sprite box on the picture, a control or a word, and no animation frame for two seconds after a scene (Vite without relays); out of `local` since 2026-12-07 |
| `just ain-salon` | builds the mascot bundle for the lobby pages (`retro/ain.js` and its stamp `ain.SOURCES`); `front-build` runs it, `salon.test.ts` refuses a stale one |
| `just cadre-navigateur` | the room frame in Chrome: nothing on the picture or over it in every state and at seven desk sizes, phones and tablets held both ways, the column, the cabinet, the play time, the label in the touch pad, the cursor in the half-height sheet, the mascot's scenes; `--etapes a,b`; the gate runs its desk steps (`--porte`) |
| `just cadre-navigateur-rouge` | negative control: the page of 03b21c0, then six pages of the room track and the page of 97a2318 for the later steps, must fail each step on its named defect; the guard itself must stay green on 03b21c0 |
| `just mascotte-navigateur-rouge` | negative control of the mascot's `cadre-navigateur` steps: the page before the 2026-11-24 review must fail `maison-en-vue`, `ain-mise-en-page`, `ain-pose-cle` and `mascotte-hors-image` on their named defects, and the integration page 4ecbc23 must fail `mascotte-hors-image` (the tag of `depart` on « 2P libre ») |
| `just focus-navigateur-rouge`, `just etats-navigateur-rouge`, `just parcours-navigateur-rouge` | negative controls: the earlier pages must fail each step on its named defect, not on a precondition; run with any change to their driver, outside `local` |
| `just reglage-navigateur` | « Touches et manettes » in the column: never on the picture at desk and narrow sizes, its entries and focus, the Pro frame in the controller view (K34), a step-by-step run on a simulated pad, the corners and dotted line of an answer painted while the next step is framed, the focus kept in the panel through the step-by-step with Escape going back one level at a time, the part being changed kept on screen (thumbnail), the controller's numbers moving with it; held in hand, the panel below or beside the picture (`place-tenu`), the column row and the sheet entry that open it, your typed label under « Ta manette »; the gate runs its desk steps (`--porte`) |
| `just salon-navigateur` | the lobby's three pages in Chrome, assembled by the lobby's own modules and served by a bench with simulated APIs (no lobby, no room): header targets, Aïn in the logo, the test card at zero rooms, one filled button in both colour schemes, places hit-tested, 44 px targets, no scroll at 320 px, opening without leaving, the frozen list, Enter and a pad's Start at zero rooms, the return banner, the announcement line, the credit, the logbook and upload steps; the gate runs its desk steps (`--porte`) |
| `just salon-navigateur-rouge` | the pages of a32de82 (no Aïn), 2a98279 (old home), 84b969f (before the two browser fixes), cb0909b and 5fae6b0, assembled from an archive of `control/`, must fail each step on its named defect |
| `just reglage-navigateur-rouge` | the page of 9fb659e (old modal dialog), then those of bc72ba9, e62f583, 842e4c9, 9b1c8e8, 928bd03 (the panel over the picture held in hand, no row, no sheet entry, no label) for the later steps, must fail each step on its named defect; `reglage-navigateur` is in `local`, its control left it on 2026-11-24 |
| `--port N` | every browser driver that serves its own page, and every `-rouge` recipe: a port from 5400 to 5999; without it, a free port picked by the system (`port.mjs`) |
| `just regie-visuel` | the régie's layout fixes (Switch dialog, lobby gauge, preparation, black picture area) measured in Chrome, with its own Vite and no live room |
| `just docs` | strict documentation build, ADR numbering, and every heading of the logbook, the ADR and the state rendered (`tools/titres-rendus.py`); also refreshes the site served by Caddy |
| `just gpu-test` | the tests only this machine can run (no GPU on CI) |
| `just front-build` | rebuilds the page into the worker's source tree, and stamps it; then the lobby's mascot bundle |
| `just browser-watch` | what the page renders over a minute, without restarting anything |
| `just boite-noire` | reads the black box: machine and page cadence per ten seconds, then the day's captures |
| `just end-to-end` | the whole chain against a real Dolphin and ROM |
| `just fix` | auto-format, auto-fix lints |
| `just audit` | advisories + licences (blocking) |
| `just clip-audio-test` | exports a real MP4 and decodes its audio with ffmpeg, without a running room |
| `just miri` | CPU bitstream/parser tests under Miri; the GPU FFI feature is not enabled |

## Conventions

- **Prose**: plain words, active voice, one idea per sentence. No em dashes, no
  decorative emoji in headings, no metaphor where a concrete word exists
  ("ratchet", "harness", "surface" as nouns). This applies to comments, the
  logbook and commit messages. It does not license writing less: rule 1 still
  wants the reason, stated plainly.
- **Commits**: Conventional Commits with an emoji, subject states the intent
  (`fix(input): 🎮 reject unknown button bits instead of masking them`).
  **Never** add AI attribution or `Co-Authored-By`.
- **Never commit unless explicitly asked.**
- Keep this file current: when a rule is corrected, strengthen it here so the
  mistake cannot recur.
