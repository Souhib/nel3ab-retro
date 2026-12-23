# ADR 0001 — Overall architecture

Status: **accepted** · Date: 2026-08-10

Reading note, 2026-09-09: the numbered decisions retain their original context.
Later dated amendments qualify them. D14 and D16 supersede D12's initial identity
and claimed-seat model; the Switch integration below qualifies D3's pipe-only
input path and the prototype-only restrictions. The
[current project state](../etat-du-projet.md) indexes implementation, evidence
and remaining work, including changes not yet committed to Git.

## Context

Self-hosted platform where a host opens a **room**, picks a console and a game,
and up to four players join **from their browser**, each with their own
controller. Emulation runs server-side on an AMD GPU.

Prior art was surveyed: **no open-source project combines libretro + hardware
GPU cores + zero-copy VAAPI on AMD.** `EmuStream` is closest but is NVENC/x264
only; `CloudRetro` has rooms but encodes in software and targets light retro.

## Decisions

### D1 — We do NOT write an emulator

Dolphin is ~500 k lines and 23 years of work (~65-70 person-years). A from-scratch
GameCube core is 3-8 person-years for a worse result — **and would fix none of the
problems actually observed**, which were all plumbing: SDL renaming devices,
unstable `js*` indices, browsers dropping non-standard gamepads, uinput.

### D2 — Rust for the worker, Python/TypeScript above it

Rust ONLY where latency and the GPU live. The control plane is not on the hot
path — an input never traverses it — so its language is chosen for velocity.
Every critical-path building block already exists in Rust (`wl-screenrec` is the
only published dma-buf→VAAPI zero-copy implementation, plus `webrtcsink`,
Smithay, `inputtino`).

**The line is the frame, not the protocol.** "WebSocket" appears on both sides of
it and that has caused the question to be asked twice, so state it once: a socket
carrying pad state or encoded frames is on the hot path and stays in the worker;
a socket carrying lobby events (who joined, which rooms exist, chat) fires a few
times a minute and belongs with the control plane, whatever that is written in.
The second kind never touches the first — it hands out a signed token and the
browser opens its own connection to the worker with it. Go is not considered: it
would add a third language to buy a control plane that is not measurably faster
than FastAPI at the rate this one runs.

### D3 — Controllers are normalised in the BROWSER

Each client converts its own pad (DualSense, Xbox, GameCube adapter, keyboard)
into one canonical GameCube state and sends 13 bytes. The worker writes it to a
Dolphin **named pipe**. No SDL, no uinput, no device index anywhere in between.

Scope amended 2026-09-09: this describes the Dolphin path. Switch retains browser
normalisation but uses its own typed frame and four private virtual Pro
Controllers because Ryubing consumes SDL devices, not Dolphin pipes. The
integration section records that additional lifecycle and its tests.

### D4 — Slot assignment is server state

The room decides that a member is player 2. It is never inferred from an
enumeration order.

### D5 — Sunshine's encode topology, not capture-then-import

Allocate the VAAPI surface first, export it, let a shader write NV12 into it.
Mesa rejects DCC modifiers for the video engine on everything before RDNA4 (the
target GPU is RDNA2), so a naive render→export→import pipeline fails or corrupts.

### D6 — Hey API for the generated TypeScript client (M4)

`utoipa` emits the OpenAPI document; **Hey API** (`@hey-api/openapi-ts`) generates
the typed client and TanStack Query hooks. Chosen over Kubb: more actively
maintained, first-class Query plugin. The committed snapshot is gated by a
deterministic contract check so the client cannot silently drift.

### D7 — libavcodec encodes; we do not write an H.264 encoder

Decided 2026-08-11, after writing most of one.

The hand-rolled libva path reached: config, context, all three parameter buffers,
packed SPS/PPS/slice headers byte-identical to ffmpeg's. Then radeonsi segfaults
inside `vaEndPicture`. Four differences against ffmpeg's traced call sequence were
found and matched — misc parameter buffers, `num_render_targets`, the profile,
GOP and reference counts — and none was it. The two `LIBVA_TRACE` logs now agree
on every field either prints.

But the crash is not really the reason. The reason is what was still missing even
if it had worked: our encoder is all-intra with no rate control, which is
unusable for a game stream. Finishing it means reference management, a DPB and
rate control — hundreds more lines at the same risk profile as the ones already
written, where a mistake looks almost right and returns success.

**This is D1 again.** We do not write an emulator; a conformant H.264 encoder is
an object of the same kind.

Measured before deciding
(`spikes/m2-vaapi-export/av_encode_our_surface.c`): a surface from libavcodec's
own pool exports as a dma-buf with **`DCC=0`, two layers, and the same modifier**
`0x0200000018601b03` we get allocating one ourselves. So **D5 is untouched** —
the compute shader still writes NV12 straight into the surface the encoder reads.
The encode produced 16903 bytes that ffprobe decodes back to the exact gradient
written in.

What this costs: a dependency on libavcodec (LGPL-2.1, compatible with AGPL), and
control over submission timing. The second is the only real one, and it is
measurable rather than unknown — `async_depth=1`, `max_b_frames=0` and a GOP with
no reordering give one frame in, one frame out.

**Measured 2026-08-11**, RX 6650 XT, Mesa 25.2.8, 240 frames after a 60-frame
warm-up (`cargo run --release --example encode_latency`):

| | p50 | p95 | p99 | held back |
|---|---|---|---|---|
| 640×480 | 1.00 ms | 1.13 ms | 1.45 ms | **0** |
| 1920×1088 | 2.65 ms | 3.05 ms | 4.98 ms | **0** |

Zero frames held back is the number that settles the trade: `async_depth=1`
really does return a packet per submitted frame, so libavcodec's queue adds no
frames of latency — only its own encode time. At 60 fps a frame is 16.7 ms, and
1080p costs 2.65 ms of it. **The concession D7 made is paid for.**

What the table does *not* say: these surfaces are unwritten, so they compress to
nothing and the encode is at its floor. It was re-measured.

**On real frames, 2026-08-11** — 900 frames out of a running Dolphin, 640×480,
the shader writing Melee into the surface the encoder reads:

| stage | p50 | p95 | p99 | max |
|---|---|---|---|---|
| RGBA→NV12 compute pass | 0.13 ms | 0.17 ms | 0.18 ms | 0.64 ms |
| H.264 encode | 1.14 ms | 1.25 ms | 1.46 ms | 4.19 ms |

The floor for this size was 1.00 ms, so a frame carrying a picture costs **14 %
more than an empty one** — the concession D7 made is not merely paid for, it is
cheap. Total GPU-side cost is about 1.3 ms of a 16.7 ms frame at 60 Hz.

The one number to watch is the encode's `max`: 4.19 ms against a 1.14 ms median.
It is a single frame in 900 and well inside the budget, but it is the shape a
stall would first appear as, so it is worth re-reading at 1080p and under a
four-player load rather than assumed away.

Kept from the hand-written work: `encoder::h264`, the bitstream writer. It is
tested against ffmpeg's own bytes and has a concrete future use — ffmpeg's SPS
declares `max_num_reorder_frames=1` and `max_dec_frame_buffering=2`, where a
latency-critical stream wants zero, and rewriting an SPS in flight is exactly
what that module is for.

### D8 — Vulkan is bound with `ash`, not through a shim

Decided 2026-08-11, the turn after D7 chose the opposite for libavcodec — so the
difference is the whole point.

D7 put a C shim in front of libavcodec because `AVCodecContext` has hundreds of
fields whose layout moves between ffmpeg major versions; measured offsets would
go silently wrong on a distro upgrade. **That reason does not transfer to
Vulkan.** Vulkan is a versioned C API designed to be bound: structures are
extended through `pNext` chains rather than by growing, and the ABI is stable by
specification. The hazard the shim exists to contain is absent here.

Against that, `ash` is the maintained standard, its bindings are pre-generated
(no bindgen, no libclang), and it loads `libvulkan` at runtime.

The deciding argument is not the binding, though — it is **where the bugs were**.
Both races M2 has already fixed were about *when* a frame is safe to touch, not
about calling Vulkan correctly. That logic is orchestration: which slot, whose
turn, when to submit. Rule 5 says orchestration belongs where it can be tested
without a process or a GPU, and Rust is where the slot lifetimes can be enforced
by the type system rather than by a comment. A shim would move exactly the risky
part into the one language that cannot check it.

What this costs: rule 2's `unsafe` exception now covers two modules instead of
one, and every Vulkan call is `unsafe` in `ash`. The rule is amended rather than
bent — see `CLAUDE.md`. In exchange, `just miri` gains something real to check:
Miri cannot execute a Vulkan call any more than a libva one, but the descriptor
and slot arithmetic around them is now Rust.

Reused rather than rediscovered: `spikes/m2-vaapi-export/vk_shader_writes_nv12.c`
(500 lines) and `rgba_to_nv12.comp` are the proven sequences to port. The spike
picks the first discrete GPU, which is fine for one card and wrong as a
component — the Rust version matches the **render node it encodes on**, via
`VK_EXT_physical_device_drm`.

### D9 — `WebCodecs` over a plain socket, not WebRTC

Decided 2026-08-12, after building it and running it.

The M3 plan wrote down, before measuring, what would make the answer WebRTC.
Against each:

- *"WebCodecs refuses our stream, or needs it reshaped"* — it takes the bytes
  `encoder::av` emits **unchanged**. No length prefixing, no `description`, no
  repackaging. 120 of 120 access units on the first run.
- *"the loss behaviour on a real Wi-Fi client is visibly worse and no cheap fix
  exists"* — the jitter is real (p95 36 ms of inter-arrival on a Mac over
  Tailscale, against 17 ms on the loopback) and the cheap fix worked: a queue
  presented one frame per refresh, with an adaptive depth. It cost 16.7 ms and
  took the gap between frames arrived and frames painted from 5-6/s to 0.6/s.
- *"the glass-to-glass difference is under a couple of milliseconds"* —
  **not measured.** WebRTC was never built, so there is no comparison. Said
  plainly rather than quietly dropped.

So the decision rests on two of three criteria and the honest absence of the
third. What it buys is visible in the code: the transport is a socket and a loop,
the page is one file, and *we* decide when a frame is submitted — the property
D7 fought to keep on the encode side, kept on the display side too.

What it costs, and what would justify revisiting: everything WebRTC gives free.
Loss recovery is ours (today: none — a lost frame is a broken picture until the
next IDR, and the encoder forces one when a viewer joins). Congestion control is
ours (today: none — frames are dropped for a client that falls behind, which is
backpressure, not control). Both are fine on a tailnet among people the host
knows, and neither is fine on the open internet. **If this ever leaves the
tailnet, D9 is the first decision to re-open.**

Input rides a second WebSocket rather than sharing the video's. That is a
latency decision: one TCP connection would put a 10 KB IDR being retransmitted
in front of every 13-byte pad frame behind it. It does not make input
*unreliable*, which is what it actually wants — a retransmitted input is already
stale. That needs WebTransport datagrams, and it is the one part of D9 already
known to be provisional.

### D10 — Sound travels as raw PCM, with no codec

Decided 2026-08-14, after measuring what it costs.

The sound leaves Dolphin through ALSA's `file` plugin into a pipe and reaches the
page as signed 16-bit samples, 48 kHz, two channels: 1.5 Mbit/s against sixteen
for the picture. Opus would carry the same sound in a tenth of that.

It is not taken because of what a codec adds on both ends. The worker would gain
a dependency and an encode stage on the audio thread; the page would gain a
second decoder, and this milestone has already spent days on the ways the FIRST
decoder can die — wedged, stalled, starved behind a hidden tab, each needing a
watchdog and a recovery path. One tenth of a stream that is a tenth of the video
is not worth a second copy of that machinery.

What would justify revisiting it: somebody playing over a link where 1.5 Mbit/s
is a material share of what is available. On a tailnet with the picture at 16 to
24 Mbit/s, it is noise.

**Downloadable clips, 2026-09-06:** D10 continues to describe live audio.
Clips now retain that PCM alongside video capture timestamps. At download,
ffmpeg copies H.264 and encodes only audio as stereo AAC at 192 kbit/s, following
its [stream selection](https://ffmpeg.org/ffmpeg.html#Stream-selection) and
[AAC encoder documentation](https://ffmpeg.org/ffmpeg-codecs.html#aac).
Forty seconds of PCM at 48 kHz, stereo i16, cost at most 7.68 MB of sample
storage. The encoded audio budget is about 720 kB per thirty seconds, calculated
on 2026-09-06, not a perceptual comparison of bitrates. No additional codec runs
on the live stream or in the browser. An absent audio interval is an explicit
export error, whereas recorded silence remains a valid audio track.

Clip snapshots share their stored video/audio chunks. Copying samples and
encoding the file happen after releasing the lock used by the live threads.
A local ffmpeg fixture decodes known stereo audio and verifies its delayed
start; it also rejects a missing audio track. It is part of `just`, separate
from CI's `check` because ffmpeg and ffprobe are not installed on that runner.

### D11 — Key frames are asked for, not scheduled

Decided 2026-08-14, measured before and after.

The encoder used to emit a key frame every second. A key frame is five to six
times the size of an ordinary picture — measured here: 8.2 KiB median against
53.7 KiB — so once a second every viewer had to absorb a burst, which on a
20 Mbit/s link takes 22 ms to transmit inside a 16.7 ms budget.

Nothing needed them. The stream rides TCP, so nothing is lost on the way; a
viewer that joins is given one; and a page whose decoder died, or that came back
from being hidden, asks for one with a single byte on the video socket. The
scheduled interval is now ten seconds and exists only as a backstop.

Measured, four interleaved runs: the frame-size tail (p99) fell from 77.8 and
78.0 KiB to 61.4 and 57.5, with no overlap between the arms. The average bitrate
did not move measurably — the scene varies more between runs than the effect —
and that part is reported as inconclusive.

What it costs: a request that is lost delays recovery to the next scheduled key
frame, up to ten seconds. The page re-asks every 500 ms until one arrives, and
the server grants at most two a second however many are asked for, because one
byte from anybody on the network would otherwise inflate the bitrate for
everybody.

### D12 — The control plane is FastAPI, and it never touches a frame

D2 drew the line and left the language open above it. It is FastAPI, laid out the
way the owner's other services are (`api/routes`, `api/controllers`,
`api/schemas`, with lobby events in `api/ws`), under `control/nel3ab_control`,
with their tooling: `uv`, `poe` tasks over `ruff`,
`ty` and `pytest`, and `python-socketio` mounted on the ASGI app for lobby
events. Copying a layout that is already maintained is worth more than a
marginally better one nobody else knows.

**What it owns:** who is here and what they are called, which room exists, which
game it runs, and who claims which pad. **What it must never own:** a frame, a
chunk of sound, or a pad state. Those stay on the worker's own sockets, and the
browser opens them itself.

That is the whole latency argument, and it is checkable rather than asserted: if
the control plane is stopped, a room already open keeps playing. Anything that
breaks when it stops was on the hot path and should not have been.

**Identity is a name, not an account.** Rooms are private and shared with people
who are already on the tailnet; a password would protect nothing that the network
does not already protect, and would be one more thing to lose. The name exists so
a seat can say "Souhib" rather than "player 2". When rooms become shareable
outside the tailnet, this is the decision that has to change first — and D2's
signed token is where it changes.

This was the initial identity model. D14 supplies authenticated Tailscale
identity; its September amendment distinguishes the two proxies. A signed
worker token remains unimplemented.

**The seats the control plane shows are CLAIMED, not held.** The worker is the
only thing that knows who really has a pad; the control plane knows what each
page told it. The two can disagree for a second after a reconnection, and the
page believes the worker, because the worker is the one applying the buttons.

D16 replaces this claimed-seat display with reconciliation against the worker's
assignment receipts. Presence and the player name still belong to the lobby;
the worker remains the authority on occupied ports.

**The room has a REFERENCE configuration, and one named person publishes it.**
Pads and keys are personal, but a room where everyone starts from nothing makes
every newcomer relearn sixteen controls. The control plane therefore holds one
reference set that every page reads, merged into each person's list as read-only
profiles under a prefixed name — a prefix rather than a flag because the
collisions are certain, not hypothetical, and a prefix removes the arbitration.

**Who may publish it is a login in the unit file, not the room's owner.** The
owner is built for deciding the running game: it changes when somebody leaves
or confirms a recovery (D19). The worker's three-minute override permits a game
change but does not transfer the named role. A reference one must be able to return to *whatever happens* cannot
depend on a title that rotates. Empty means nobody, which is the default: a fresh
deployment has no reference and behaves exactly as before.

**The reference is cached in the browser**, for the same reason the whole line
exists: a room already open keeps playing when the control plane stops. Reading
it over HTTP alone would make room profiles vanish mid-game, and take the keys
with them if one was in use.

**And who DECIDES is the worker's answer too.** The control plane elects an owner
— initially the first identified person in the room — until departure or an
explicit recovery (D19). A tab left open never drops. Independently of the named
role, the worker overrides the election: it stamps each seat when a
frame arrives that is not neutral, and once the owner has been silent for three
minutes anybody may change the game. The room message carries the answer as a
byte, so the page reads a verdict instead of computing one. This removes a second
authority as much as it removes the deadlock: the page used to compare its own
login against the control plane's owner, while the worker reasoned in seats, and
the two disagreed after every reconnection.

### D15 — The same picture is encoded twice, and each viewer picks

One Dolphin, one compute pass, **two encoders**: 1216x896 and 608x448. A page
opens `/video` or `/video?half=1` and the choice is its own.

The problem it answers is a measurement, not a hunch. During a race the stream
costs 14,3 Mbit/s; at half size, 5,6 Mbit/s. A viewer whose link cannot carry the
first was losing 12 % of frames in transit and the rest of the picture with them
(see D11 and the logbook, 7.29), while everybody else was fine. Every earlier
lever — the display schedule, the resync on a broken stream, the cheaper key
frame — is per-viewer and none of them can create bandwidth.

**What was rejected, and why the constraint made it easy.** The brief was "change
nothing for a good connection", and that kills every shared lever at once:

- a real rate control (CBR, VBR, QVBR) redistributes bits across ALL frames for
  ALL viewers. Measured on 2026-08-16: CBR at 12 Mbit/s moves p95 from 32 053 to
  29 114 bytes for everybody;
- dropping the room's internal resolution is the same objection with a bigger
  number: it works, and it takes the person with the good link down too;
- automatic adaptation without a second stream has nothing to adapt WITH.

**What makes it affordable.** The reduction is a specialisation constant on the
existing shader, so the full-size path compiles to exactly what it was — one
`texelFetch` per pixel — and the reduced one averages a 2x2 block. Measured on
lgf, 2026-08-17: the second stream costs **+1,2 ms per frame** (conversion 0,175
to 0,301 ms, encode 1,77 to 2,85 ms) inside a 16,7 ms budget, and the worker's
idle time only falls from 14,7 to 13,5 ms.

And it is **encoded only while somebody watches it**. A room where everybody has a
good link pays nothing at all: not a millisecond, not a byte. That is the
difference between honouring the constraint and approximating it.

**What has to stay separate, and why it is written down.** The two streams share
nothing: viewers, key-frame requests, arrival notifications. A key frame of one
does not repair the other, and a frame of one fed to a decoder started on the
other produces mush rather than an error — visible only to the person who just
switched. Two tests hold that line, one in the transport and one in a browser
driver with a witness page on the other stream.

Sound is not duplicated: reducing a picture changes what is seen, not what is
heard, and sound costs a hundredth of the video.

*Revisit*: when somebody wants the switch to be AUTOMATIC. The signal already
exists — the worker knows exactly when a viewer's queue overflows, which is what
sets `resyncing`. What is missing is a policy that does not oscillate, and that
wants a measurement on a real link rather than a rule invented here.

### D6 amended — the OpenAPI document comes from FastAPI

D6 chose Hey API for the generated TypeScript client and named `utoipa` as the
producer of the document. With the control plane in FastAPI, the document is
FastAPI's own `/openapi.json` and `utoipa` does not enter. The generator stays
Hey API rather than the Kubb used in the owner's other front ends: the practice
being copied is "the client is generated from the contract, never hand-written",
and which generator does it was already weighed here.

### D13 — The page is a build artefact, committed, and stamped

The worker serves its page from `include_str!`, so the page must exist as a file
in the source tree. Vite builds it there as a single self-contained HTML file.

The alternative was a build script invoking npm from `cargo build`. Rejected: it
makes every Rust build depend on node and a populated `node_modules`, including
on a CI runner that only wants to run clippy, and it makes a cargo build fail
for reasons that have nothing to do with Rust.

The cost of committing an artefact is that it can go stale. That is covered by a
stamp (`front/stamp.mjs`, checked in `just check`) over the build INPUTS plus the
hash of the page this build produced. Comparing two builds byte for byte does
not work: the minifier assigns short identifiers differently between runs of
identical sources, measured here at three lines of a 350 kB file.

**Amended 2026-11-22: the stamp reads git's list, not the directory.** A
directory walk hashed an 83-byte vitest cache under `front/src/node_modules`,
ignored by git: the stamp was right in one worktree and wrong in every clean
copy of the same commit, so `just check` passed there and CI would have failed
after the merge. The stamp's inputs are now the files git tracks or would track
under the input paths (`git ls-files --cached --others --exclude-standard`).
Untracked but not ignored files count, so a stamp written before `git add`
still matches after the commit; a tracked file deleted from disk is not read;
outside a git repository the stamp refuses instead of guessing.
`front/stamp.test.mjs` pins this in a throwaway repository.

### D14 — Identity comes from the Tailscale proxy, not from a login form

There is no signup, no password, no session cookie, and no plan to add one for a
tailnet-only room. `tailscale serve` terminates the WireGuard connection, knows
which authenticated peer is on the other end, and writes it into the request it
forwards:

```
Tailscale-User-Login: souhib@example.com
Tailscale-User-Name: Souhib Trabelsi
```

Three properties were MEASURED on 2026-08-16 rather than assumed, because the
whole design rests on them:

- the proxy **overwrites** what the client sends. A request carrying
  `Tailscale-User-Login: attaquant@example.com` reached the backend with the real
  address, exactly once;
- the header is present on a **WebSocket upgrade** too, so the lobby recognises
  somebody without a token travelling between an HTTP route and a socket;
- both services bind `127.0.0.1`, so the proxy is the only path. This is what
  turns the first point into a guarantee, and it is why that binding was chosen
  (see the comment in `worker/src/main.rs`).

Rejected: a shared room password (one more secret to leak, and it identifies
nobody), and real accounts (Argon2, sessions, recovery, for five people who are
already authenticated one layer down).

The **address** is the identity and is not editable. The **pseudonym** is chosen
by the person, editable at will, and stored server-side under that address, so it
follows them across browsers and machines. A room with no proxy in front still
works and simply does not know who anybody is; it falls back to a name kept in
the browser.

**Amended 2026-09-09 from the incidents of September 5 and 6.** The custom domain
uses Caddy, which strips client-supplied Tailscale identity headers. The service
then asks tailscaled who owns the peer address established through the trusted
loopback proxy. The `.ts.net:8443` path still uses tailscaled's identity headers.
Both exact game origins are allowed by the lobby service; unrelated origins
remain refused. Header precedence in the service still depends on these proxy
boundaries and is a remaining defence-in-depth question, not a closed finding.

Tailscale sharing access to TCP 8443 did not imply access to TCP 443. The
September 6 inspection found the latter absent for guests. A narrow grant for
443 was prepared without replacing the existing policy, and the owner later
confirmed access from friends. Neither the custom domain nor its DNS record
makes the application public. See the logbook for the observed filter and the
limits of that verification.

### D16: Seat names follow worker assignments, 2026-09-06

The worker remains the authority on occupied ports. An assignment receipt combines
a process generation and a connection counter. The control plane reads all four
receipts through `seats` on the unproxied control port and associates a browser's
name only with a matching assignment. Departed assignments lose their names.
A repeated announcement from an old connection cannot rename its successor.
Receipts identify assignments, not authenticated people, and are not secrets.
A current named assignment still refuses another present Socket.IO session.

Input clients request this metadata using `identity=1`. The existing seven-byte
room message stays unchanged; `seat <receipt>` and `pad <kind>` follow as text.
A reconnecting page prefers its previous port without stealing it or silently
moving to another prepared controller. Explicitly taking a port remains a
separate user action. The control plane reconciles once per second while people
are present, outside the image path. Existing workers that do not answer `seats`
retain the legacy announcement behavior until both services are upgraded.

A missing control reply retains the last complete observation; it does not mean
four free ports. A confirmed empty reply still releases names immediately.
A person without a matching assignment is pending, not a spectator. Only an
explicit null-seat announcement confirms watching, and a second tab cannot hide
another tab's active or pending pad. The sidebar leaves unnamed occupied slots
blank and lists pending people separately. Legacy pages need one reload for the
receipt protocol; restarting a worker does not reload JavaScript in open tabs.

### D17: Prepare Wii devices together, 2026-09-06

A Wii launch first opens a preparation for the occupied assignments. Each player
chooses one device for their port and confirms readiness. A new assignment must
confirm again; departing players stop blocking; departure of the initiator
cancels the preparation. Spectators see progress. Only the initiator confirms the
final launch, and the worker checks its current right to decide again.

The control command carries the game, save slot, four device choices and the
four expected assignment receipts in one message. The worker checks the complete
assignment snapshot before accepting. It consumes this prepared launch independently
of the old global `ChoosePad` and `ChooseSave` values. GameCube games retain their
single device and direct launch. Changing between a GameCube pad and a Wii Remote
in a running Wii game reopens preparation instead of immediately restarting it.

`PadSetup` writes mutually exclusive devices per port. Codes 0, 1, 2 and 3 mean
GameCube, Remote with Nunchuk, guitar, and Remote alone. The latter is needed for
Party games. Extension changes remain local to a port and are retained for the
current game. The full device setup is associated with the disc filename, so a
stale setup is not loaded for a different disc. The older launch files are still
read; replacing all persistent launch state by one transaction is separate work.

Named preparation profiles belong to the authenticated person's existing bindings
file. They capture a device kind, physical mapping and keyboard mapping. Loading
one changes only the current browser and its unconfirmed choice. Unknown adapters
must match their stored identifier; standard layouts may be transferred between
standard controllers. Saving an existing name requires an explicit update.
Mapping tests send neutral input to the running game while preparation is open.

Compatibility and game actions are small, sourced annotations on the catalogue.
Unknown titles expose their uncertainty. Nintendo manuals support the Kart,
Strikers and Party annotations; no claim is made that the emulated motion covers
every Party minigame. Protocol, configuration and isolated browser tests prove the
parts independently. A mixed-controller game session in Dolphin remains a release
validation, not a result inferred from those tests.

### D18: An open room can have no running game, 2026-09-06

Closing a game is distinct from leaving the room or pausing an emulator. The
chief may request it through the authenticated lobby even while spectating. With
no authenticated chief, a verified seat must have the worker's existing right to
decide. The private control port accepts `stop` with the four observed assignment
receipts; it refuses a changed occupation or an already pending launch.

The worker records `game-closed`, wakes Dolphin if necessary and uses its normal
shutdown path. Its existing supervisor restarts it in idle mode: the catalogue,
input seats and private control port stay available, with `current: null`, but
Dolphin and the GPU pipeline are not created. An explicit launch records the game
and devices, removes the marker and follows the existing startup path. Restarting
an idle worker cannot silently launch the previous game. No save is removed.

This retains the existing worker restart architecture instead of introducing a
second emulator lifecycle inside the process. The cost remains the short socket
reconnection on transitions. An isolated Chromium/Dolphin test measured 3396 ms
from confirmation to a room without a container on 2026-09-06, on the local
machine, not a remote link. It also restarted the idle worker, admitted a new
spectator and launched a Wii game after collective device confirmation.

While someone is present, the lobby reads the catalogue with the seat poll once
per second and broadcasts a changed game, including to spectators without input
sockets. The page stops its media loops while idle, retaining input seats and the
previous audio permission. The selector opens for everyone; gameplay remains a
separate, explicit launch.


### D19: Recover an absent person's role or pad, 2026-09-06

An open spectator tab is connectivity, not evidence of presence. It must not
retain the chief role indefinitely, and quiet spectators must not be removed
merely because they do not use a controller. Recovery is therefore requested
explicitly, with a warning to the current holder. Every connected device of the
chief can answer. A pad request is addressed to the session holding its receipt.

The recipient has 20 seconds to respond, then the requester can confirm. Consent
allows immediate confirmation; refusal cancels and prevents another request for
the same target for one minute. A request expires after one minute and only one
can be pending per room. These are interface choices, not measured thresholds
that claim to detect absence. Time uses the server's monotonic clock. Timeout
alone never transfers anything, and responses cannot be supplied by bystanders.

Role recovery selects a connected identity until it leaves. An old chief opening
another tab cannot preempt it. The selection lives with lobby presence, in memory;
restarting the control service begins a new election. Worker restarts do not.
The crown, permissions to close and the worker's owner seat follow the selection.
Pad recovery additionally carries the expected assignment into the input socket;
the worker compares it while locking its seats. A delayed confirmation cannot
take a replacement occupant, including after a game restart. No name is moved
before the new input connection proves its receipt. Neither recovery restarts the
game. Existing `ask`/`answer` remains for pages loaded before this change; new
pages use the same recovery dialog for both resources.

### D20: Cooperative shutdown and bounded silence, 2026-09-06

SIGTERM and SIGINT set an atomic flag through signal-hook's safe API. They never
invoke Docker from a signal handler. The worker polls frame reception with a
one-second read deadline, joins its input, audio and sleep threads on every
exit path, then Session wakes Dolphin before stopping it. The unit uses
KillMode=mixed so its initial signal reaches the worker alone; the final kill
still covers remaining children. The container exit status is logged.

Before opening FIFOs or save links, the Docker wrapper reclaims its own previous
container. It verifies the session mount before stopping anything with the same
name. This precedes the audio writer check; otherwise the orphan prevents the
very startup that would remove it. Docker control calls are bounded too.

Awake silence warns after three seconds and requests a clean restart after
thirty. Intentional sleep resets that deadline. These are recovery policy bounds,
not measured Dolphin startup times. The initial ring also has a five-second read
deadline. A timeout after partial protocol input is an error, never a reusable
empty read. A brand-new browser decoder starts its output deadline at first
submission; previously only a decoder that had already produced could recover.

Measured in an isolated Mario Kart Wii room on 2026-09-06: SIGTERM completed in
1.6 seconds awake and 1.5 seconds paused. Forced awake silence recovered images
in 36 seconds. A killed worker's paused orphan was reclaimed in a single restart.
`just resilience-test <rom>` repeats these scenarios without stopping the live
room. These observations do not prove recovery from a wedged kernel or GPU.

### D21: A black box records every game, and never touches one, 2026-09-14

On 2026-09-13 Mario Tennis fell from 60 to 40 frames per second after 45 minutes
of play. Finding the cause took a night of probes, and a rerun of the evening
could not reproduce the fragmented video memory that caused it. The data had to
exist before the complaint.

`nel3ab-boite-noire.service` samples the machine every two seconds while an
emulator runs, and every sixty at rest. A sample holds CPU time and frequency per
core, pressure stall figures, sensors, GPU load and clock, the emulator's
threads, their CPU share and wait counts, its GPU objects, disk and network
rates, and the service's own cost. It is written as one JSON line, one file per
day, next to the salon's session journal. It also follows that journal: when
the median page cadence of a room stays under 50 frames per second for thirty
seconds, it captures. It also captures every ten minutes of play, so a slow
capture can be compared with a normal one. A capture is a ten-second `perf`
profile of the busiest emulator threads, summarised to text at once, the count
of GPU object creations, the worker journal, the page measures, and for a slow
Switch room a screenshot. Seven days are kept, like the session journal.

Rejected: a time-series database with a dashboard, such as Prometheus and
Grafana. It would add two services to run and secure, and store counters that
are only read after a complaint. The questions asked after a complaint were not
known in advance. On 2026-09-13 the answer lay in one kernel function, which no
prepared metric would have contained. Plain files read by `just boite-noire`,
and by an agent, answer those questions without a query language.

The service runs as the user with three capabilities, not as root:
DAC_READ_SEARCH, PERFMON and SYSLOG. SYSLOG is needed because
`kptr_restrict = 1` otherwise hides kernel symbols from the profile. It is
scheduled `idle` for CPU and I/O, capped at 50% of a core and 512 MiB. Measured
on 2026-09-14: 0.1% of a core at rest and 0.5 to 1% in play. A sample takes 16
to 18 ms of that idle process, 4.2 kB every two seconds, about 7.5 MB per hour of
play. With captures, a four-hour evening is estimated at 100 to 220 MB, and a
week at 0.7 to 1.5 GB.

The idle scheduling did not make it harmless. An impact bench on a real
four-player match found that each read of the `amdgpu` debugfs files
`amdgpu_vram_mm` and `amdgpu_gem_info` stops the game's picture for about 100 ms.
The reads take a kernel lock that the render thread needs. Reading the allocator
every two seconds made 48 gaps over 33 ms in one minute, against none with the
service stopped. Sampling, `perf record`, `perf stat` and the profile summary
made none. So the allocator is read only when no emulator runs, and captures
copy nothing from debugfs, unless `NEL3AB_BOITE_NOIRE_DEBUGFS_EN_PARTIE` is set
for an investigation that accepts the gaps.

Verified on 2026-09-14 on the same match with these defaults: 57 frames per
second and no gap over 33 ms in every one-minute phase, with the service stopped,
with a periodic capture every twenty seconds, and during a real slowdown capture
with its screenshot. The largest interval was 25.2 ms, against 22.6 ms with the
service stopped. The bench does not prove the absence of subtler effects on a
longer evening, or on Dolphin, which was not measured.


### D22: One console manifest, read or checked by every layer, 2026-11-21

The audit of 2026-11-20 counted 28 places in 15 files to touch for one more
console, and the console list copied at least seven times. One boolean,
`Console::is_switch()`, carried five decisions: the input frame, the device
shown to the page, the external adapter path, the machine lock and the cover
art source. A retro console added by extending it would have taken the Switch
lock and been refused while another room played a Switch game.

`consoles/consoles.json`, at the repository root, is now the description of
each console. It lists engines (name, the role the black box records, kernel
process names of at most 15 characters) and consoles: code, label, short note,
player limit, engine, form (internal, or external with its default script, the
variable that replaces it and the variable naming its private configuration),
input frame (`dolphin` or `pro`), devices offered by a preparation, lock group,
art source (`banner`, `wii-save`, `sidecar`), media kind, folder, registration
(`dolphin-header`, `sidecar`, `none`), extensions, experimental and playable
flags. JSON has no comments, so each entry carries a `why` object for the values
that need a reason (rule 1).

Who reads it:

- the control plane, through `nel3ab_control.consoles`, which validates the file
  at import and derives the black box's engine processes and screen-capture
  roles, the preparable consoles, the devices offered, the one-player
  preparation and the Switch lock flag shown on the lobby list;
- the page, which imports it through Vite; the file is an input of the page
  stamp (D13), so editing it without `just front-build` turns `just check` red;
- the worker keeps its `Console` enum and `const fn` capabilities:
  `input_frame()`, `adapter()`, `lock_group()`, `art_source()`, plus
  `registration()`, `extensions()`, `folder()`, `playable()` and
  `experimental()`. A test reads the manifest and names every disagreement in
  both directions, field by field. Switch registration (`switch::registered`)
  and art gathering now ask these capabilities, and the lock follows the lock
  group rather than the adapter path.

Rejected: generating the enum in `build.rs`. Its variants are named across four
crates, its documentation would move into JSON, and a generated `match` reads
worse than a written one. `const fn` capabilities cannot fail at run time, so a
bad manifest stops the gate instead of a room (rule 6). The cost is two places
to edit for a capability Rust uses; the test names the field that differs.
Rejected: TOML, which has comments but needs a new Rust dependency to audit.

The guards that run in each layer: the Rust test above; Python tests that pin
today's black box processes, require every playable console's engine to have a
process (the `eden-cli` omission of 2026-11-07), and compare the worker unit's
`NEL3AB_ROM_DIR` folders and adapter configuration variables with the manifest;
page tests that require a distinct icon and a lobby label for every manifest
console. Adding a fake console to the manifest alone was shown to turn all
three red on 2026-11-21.

The Xbox 360 entry (`x360`, engine `xenia`, external, Pro frame, four players,
disc, folder `xbox360`, `iso` and `xex`) is described and not playable. Its
registration is `none`, so no scan files a game under it: its `.iso` would
otherwise leave the Dolphin path. A worker refuses to start a console that is
not playable and stays on its menu; the lobby does not prepare it; the page
greys it. Its adapter script and variables are reserved and read by nothing. Its
engine has no process name yet: none has been observed, and the manifest refuses
a playable console without one. GOD (Games on Demand) containers are described
as an extensionless header file next to a `<name>.data` directory, which Xenia
opens directly; the scan does not read them. Superseded the same day: see
« Xbox 360 room, 2026-11-21 » below, where it becomes playable, registered by
sidecar, with `iso` only.

Still written by hand, with their reason: Dolphin's own per-console behaviour in
the worker (Wii NAND against GameCube card, Wiimote devices), the Switch title
rules (16 hex digits, base `000`, Switch 2 family `0400`), the default ROM
folders when `NEL3AB_ROM_DIR` is unset (gc and wii only: deriving them would
make a development worker on this machine take the real Switch lock), the
black box's companion processes (`nel3ab-worker`, Sway, the recorders), the
`boite_noire_roulant_sauf` setting (checked against the manifest roles), the
guide tables (checked to name manifest consoles), the page's Wii-specific
device screens, and the icons (checked to be one per console).


**Amended 2026-11-22: title-id shapes, once per language.** The lobby still
copied « 16 hex digits » in three modules: the catalogue dropped Sonic's title
(`534507d6`), the profile listed no Xbox 360 save, and duplicate detection
ignored Xbox 360 sidecars. A console's title-id shape is now written once per
language and pinned by shared examples. Rust keeps `Console::valid_title`
(`core/crates/emulator/src/disc.rs`); the lobby keeps
`nel3ab_control.consoles.FORMES_TITRE` (switch and switch2: 16 hex digits
ending in `000`; x360: 8 hex digits). Both test suites read
`consoles/titres-vecteurs.json`: 32 vectors covering every manifest console,
cross-family negatives (a Switch title refused for the Xbox 360 and the
reverse), and Python-specific traps (full-width digits, `0x`, underscores,
signs, whitespace, a trailing newline). Weighed: moving the shape into
`consoles.json` (for example `title: {digits, suffix}`) would leave a single
source. Not done here, because `valid_title` was outside that change and the
Switch 2 `0400` prefix is a registration rule in `emulator::switch`, not a
shape; it is step E8 of the engine plan (D27), with the case question for the
owner. Hex case is still accepted on both sides; the lobby requires lower case
where it reads names the worker writes (save folders, catalogue). The lobby
also derives adapter save roots from the manifest: `form.config_env` maps to the
lobby setting with the same name minus `NEL3AB_` (`xbox360_config`), and a test
requires such a setting for every external console. The adapter scripts in
`docker/*-room.py` still carry their own copies.


### D23: A game is named by its file name, 2026-11-21

A page asked for a game by its position in a list sorted by name, on one byte.
A file that sorts earlier moves every later position, so a page or the lobby
holding the old list would start the neighbour. Positions stay valid today only
because the worker scans once per process and the seat receipts carry a process
generation; an import adding files while rooms run would break both.

Every catalogue entry served at `/roms` now has a `key`: the file name, which is
already what a room remembers its choice by and what Dolphin saves are keyed on,
and which the scan keeps unique. A key is resolved by EQUALITY against the names
the worker's own scan found, never joined to a path. `nel3ab_protocol::GameKey`
also refuses what a path needs (separators, `.`, `..`, empty, control
characters, more than 255 bytes), so `../x` cannot even be held.

Two routes carry it. On the input socket, a text frame `{"jeu":"<key>"}`. Binary
messages are told apart by length, and a key has none fixed; text frames were
ignored, so an older worker ignores this one and an older page never sends it.
It goes through the same owner rule as `SwitchRom`. A refusal is named back as a
text frame, `jeu refusé: <raison>` (invalid key, absent from this library, this
seat does not decide), and the connection stays open, as for a refused position.
Other text stays ignored. Through the lobby, the page sends `key` with its
preparation; the lobby finds the game by key in the library it just read, keeps
the key, and finds the game again by key at launch. The private control line
carries `k` followed by the key's UTF-8 bytes in hexadecimal, because the line
is split on spaces and file names contain them. The worker's browser server
reads the keys from the catalogue it serves and resolves them to a position in
its own library when it accepts the launch. The two-byte `SwitchRom`, the
numeric game field on the control line and the lobby's `game` index stay
accepted for a page, lobby or worker that has not restarted yet. Art is still
served by position, from the same process that served the list.

Rejected: a library generation sent with each position. It detects a changed
list and refuses, where a key finds the game. Rejected: a content hash, which
would cost a full read of files up to 24 GiB and names nothing a person can read.
Rejected: the displayed title, which is not unique and changes with the cleaning
rules.

Found while measuring the control line on 2026-11-21: its read bound of 320
bytes had been too small since the launcher's identity was added on 2026-09-12.
The longest legal line was 358 bytes. A longer line was cut inside its last
field, still parsed, and named a truncated identity, hence the wrong personal
save folder. Real seat receipts are shorter than their maximum, which hid it.
The bound is now the measured maximum with a key, 866 bytes, and a line that
reaches the bound without its newline is refused. Both halves were shown to fail
their regression test when reintroduced.


### D24: The library is a file the lobby can read without a room, 2026-11-21

The lobby needs the list of games (key, console, title, art available) for the
import and profile pages, including when no room runs. Asking a worker needs a
running room. Scanning in Python would copy the title cleaning written in Rust,
and asking a disc its console means starting the `dolphin-tool` container, which
the lobby must not do.

At each scan, which is each start, the worker writes `catalogue.json`:
`version`, `scanned_ms` (Unix milliseconds) and `roms`, whose entries are the
`/roms` entries written by the same function. It writes a temporary file in the
same directory, flushes it, then renames it over the old one, so a reader sees
the old file or the new one. The path is `NEL3AB_CATALOGUE`, by default inside
the room's own session directory, `salles/<N>/catalogue.json`. Inside and not
next to it: a test that gives the worker a temporary session directory writes
nothing outside it, and no unit file changes. A failed write is logged and does
not stop the room.

The lobby reads `salles_dir/<N>/catalogue.json` for each numbered room and keeps
the freshest by `scanned_ms`. A file that is unreadable, of an unknown version,
or with one malformed entry, a path-like key or a repeated key is set aside
whole, and the next freshest is used: half a list would hide games without
saying so. `GET /api/catalogue` serves it, and answers a named 404 when no room
has ever written one. A test proves the route asks no worker.

Limits: the file is as fresh as the last room start. A file added to `~/roms`
since then is not listed until a room starts again; the import will need a
rescan at rest. Art itself is still served by a room.

### D25: A durable play journal per person, and a private profile, 2026-11-21

The session journal is erased after seven days, names games by their displayed
title and does not record when a seat ends: it cannot say what someone played.
The lobby now keeps a second journal, `NEL3AB_PARTIES_DIR/<sha256>.jsonl`, one
append-only file per person, never swept, mode 0600. Lines are `place_debut`
(room, port, game key, console, title, launcher and save kind), `place_fin`
(same `id`, monotonic seconds, one of five reasons) and `lancement`. A seat whose
end was not seen stays unknown; nothing is extrapolated. Pages flagged as bench
drivers and pages without identity write nothing.

The file name is the SHA-256 of the login, the digest that already ends the
personal save folder names. This is pseudonymisation, not secrecy. Rejected: the
HMAC mark of D14's public payloads, because replacing its secret would orphan
every journal.

Ownership follows the owner's rule of 2026-11-21: a game's save belongs to the
person who launched it, except the shared « tout débloqué » import. Each seat
start records the last launch of THAT game in that room; a game already running
when the lobby started has no known launcher.

Only `RoomController` changes seats, so it alone writes seat ends, and
`release()` requires a reason. A seat lost to the worker after a launch or a
close ends as « game changed », otherwise as « replaced ». `Seat.premiere` tells
every page whether its holder had never held a seat in that room; the page keeps
its browser memory as a fallback.

`GET /api/me/{profil,jeux,parties,sauvegardes}` read only the caller's own data,
answer 401 without identity, and take no login parameter. Consecutive seats on
the same game, room, launcher and save within two minutes form one play; its
time is the union of its seats. Personal saves are found under the worker's three
roots only (`NEL3AB_PERSONAL_SAVE_ROOT`, and `state` of the two adapter
configurations), by `lstat`, without following links or opening files: Switch
slots contain named pipes. The folder name is recomputed in Python; Rust and
Python test the same vector file, `core/crates/emulator/person-key-vectors.json`.

Limits: Switch saves are not linked to their game until the catalogue publishes
the title identifier. Whether a save is in use is not shown, because testing its
lock could make another room's launch fail.


### D26: One régie for the room and the lobby: shared tokens, two themes that follow the system, 2026-11-22

The room page had its own identity: #08080a, an indigo accent, and the device's
font, measured as DejaVu Sans on lgf. The lobby pages used the graphite
"régie", Anybody and Departure. The visual audit of 2026-11-22 found that
moving from the lobby to the room felt like changing sites, and that one hue
meant different things on different pages.

**Tokens.** Colours live in one file, `front/src/regie.css`, in three layers:
primitives (raw values); roles (fond, plaque, creux, survol, encre, legende,
discret, trait, filet, signal, alerte, ok, p1 to p4 and their inks); component
tokens (ecran, buttons, field, focus, state bar, radius 0). The lobby receives
a byte-identical copy (`control/nel3ab_control/api/routes/regie.css`) through a
`/*__REGIE__*/` marker replaced at startup, and `front/src/lib/regie.test.ts`
compares the two copies. No page, component or preview may redeclare any token
of the sheet: `regie.test.ts` checks `front/src` and the previews, and
`control/tests/test_accueil.py` checks every served lobby page. Both read the
token names from the sheet itself, because a hand-written list of five roles
let a redeclared `--encre` through. Old Tailwind names (ink, panel, muted,
indigo...) remain as aliases of the roles, to avoid a mass rename while other
work touched the same components.

**Two themes replace seven.** Several of the seven "ambiances" did not keep
their promise, and none followed the system setting. Night is the default on
bare `:root`. Day applies under `prefers-color-scheme: light` unless
`data-theme="nuit"`, or explicitly with `data-theme="jour"`. The day block is
written twice, because a rule inside `@media` cannot share a selector with one
outside; a test requires the two copies to be identical, and requires the same
pairing for any other day rule (the Bobine console, for instance), so the lobby,
which reads no choice, gets it too. Stored legacy values map by the side they
painted: instrument-sombre, phosphore and ambre to nuit; instrument-clair,
indigo, famicom and gameboy to jour; anything else to auto. A test rejects any
`data-theme` selector naming a theme that no longer exists. Rejected:
`light-dark()`, which needs Safari 17.5 and cannot fall back inside a custom
property; a script that sets the attribute from `matchMedia`, which would paint
the wrong theme until the script runs.

First frame: the page's module script runs after the document is parsed, so an
explicit choice against the system painted the system's theme first (measured
in headless Chrome on the built page: "nuit" on a light system still had the
day background at the first animation frame in 5 loads of 6). Closed the same
day by D35, whose classic head script sets `data-theme` before first paint.

**Controls over the image.** `.regie-nuit` applies the night roles to a subtree,
for controls floating over the always-black image. A custom property is
computed where it is declared and inherited as a value, so every `:root` block
that derives a token from a role is also declared on `.regie-nuit`; a test
enforces it. The image area is painted by the `--ecran` token, black in both
themes, and a test requires it.

**One hue, one meaning.** The four player hues belong to players only. Each
player has a flat colour, unchanged and equal to `media/players.ts`, and a
per-theme ink for text, computed to at least 4.6:1 on every surface, including
the player's own 12 % tint. Rooms are identified by their number, consoles by
name and medium; violet only marks focus and selection. Drawn controllers are
objects: their pressed colour is a fixed object colour on `[data-padmap]`, not
the theme's signal, which fell to 2.06:1 on the Wiimote at night and 1.57:1 on
the standard pad by day.

**Fonts, and the policy they need.** The room embeds the lobby's Anybody (400,
600 and 700 wide) and Departure woff2 files from their single location, read at
build time and inlined as data URIs; `stamp.mjs` lists that folder as a page
input. This requires `font-src 'self' data:` in the worker's
Content-Security-Policy (`core/crates/transport/src/browser/page.rs`). Without
it the policy falls back to `default-src 'self'`, which refuses `data:` fonts:
the built page served with the old policy reported "Anybody 400 error" and fell
back to system fonts. Vite sends no policy, which is why the first verification
missed it. A font cannot execute; opening `data:` for fonts opens nothing else,
and `default-src` still closes other origins. Two Rust tests pin both halves.
Cost: 171,933 to 199,372 brotli bytes (budget 300,000). The policy lives in the
worker binary, so the worker must be rebuilt for the fonts to load in service.

**Digits.** The Anybody subsets have no `tnum` feature and proportional digits
(checked with fontTools), so `font-variant-numeric: tabular-nums` does nothing
on running text. Live numbers are written in `font-mono`, and `banc-visuel`
checks that the bench values keep their width. Deferred: adding tabular digit
glyphs and a `tnum` feature to the subsets with fontTools, as
`tools/polices-accents.py` already modifies their accents; it changes files
shared with the lobby.

### D27: An engine manager for external rooms, 2026-11-22

External rooms (Switch, Switch 2, Xbox 360) move to a shared lifecycle base,
`moteurs/socle/`, plus one folder per engine, `moteurs/<engine>/`: a minimal
card `moteur.json`, then an adapter module. The worker binary and every
`form.script` path stay unchanged during the migration. Each console switches
on its own, in the order Xbox 360, Switch 2, Switch. A console first gets a
canary script, which the owner wires to one chosen room through its
`script_env`; only after a real game on that room does the original path become
a thin wrapper that calls `principal("<code>")` (step E2c for the Xbox 360).
Steps E0 to E2b were built on `chantier/moteurs` and merged into
`chantier/integration` on 2026-11-22; nothing is in `main`, and no room runs the
canary.

**A room never reads the manifest at launch.** D22's reasoning applies to
adapters too: a wrong manifest must stop the gate, never every external room
(rule 6). The base keeps its own hand-written console table (code, label,
engine, script, script_env, config_env, players, extensions), and a test
compares it with `consoles/consoles.json` in both directions. An AST test
forbids any module a room loads from naming the manifest or `control/`, and a
fresh-interpreter test checks which modules are loaded when `serve` starts.
Comparing a card with the manifest (C1, C2, C8, C12) happens in a test module,
`conformite.py`, never at launch. At launch a room reads three things: the
base's table, which is code; its engine card; its configuration. `charger(code)`
reads all three before anything else.

**The golden test is the proof of identity.** `docker/test_salles_dore.py` runs
every room script in a fresh `/usr/bin/python3`, with the worker's script path,
a throwaway working directory and an environment built from scratch. A
bootstrap replaces only standard-library entry points and records argv, the
final error and the slot tree, for 50 scenarios. Every scenario runs three
times: under the machine's account, under another account (1001:118), and on a
copy of the files the scripts read. All three must equal `docker/dore/*.json`.
The fake selector reports the closure of stdin only to a room that registered
stdin, as a real selector does, because the worker stops a room by closing stdin
and then waits without a timeout. The bootstrap refuses a script folder that
would shadow a module it has already imported. Thirteen mutants must each be
seen by their named scenario. A migration commit keeps `docker/dore/*.json`
unchanged; a commit that changes them touches only `docker/dore/` and states
why, and `just salles-dore-ecrire` refuses to run while any other file is
modified.

**Cards grow with their readers.** A card has five fields: name, executable,
display (Wayland, or X11 through Xwayland), pad layout, and the reason for each
deviation. Saves, caches and versions arrive with their first reader, because an
unread field can be wrong without failing anything.

Rejected:

- reading the manifest at launch through `control/nel3ab_control/consoles.py`,
  which contradicts D22;
- an in-process golden test through `runpy`: it keeps the working directory at
  `sys.path[0]`, so it passed a wrapper with a wrong import path that the
  worker's launch refused (shown on a throwaway repository, and reproduced by a
  test);
- a full engine card in the first step;
- changing the Xbox 360 path directly instead of a canary that nobody runs
  until the owner wires one room.

Costs. `serve` and its helpers exist in two copies until the Switch switches
over. Two guards keep them equal: every golden scenario replayed with the
base's `serve`, and an AST comparison of every copied function, `serve`
included, statement by statement except for the one documented `launch = ...`
line. The golden bench takes 5.4 to 5.9 s, measured on 2026-11-22 over four
runs alternated with the previous layout (6.1 to 6.3 s), at load 4 to 5.6, so
this is a ceiling. It runs in `check` with `moteurs-test`, by the owner's
decision: until then no CI recipe tested the external adapters.

Deployment. `deploy-check` reads the effective `Environment` of
`nel3ab-worker@1` to `@3` without sudo (`deploy/salles-adaptateurs.sh`). It
names every `NEL3AB_*_ADAPTER` override, and fails if the override points to a
missing file or matches no console. A relative override is resolved from the
unit's `WorkingDirectory`. Each wrapper is loaded with `charger(code)` under the
`python3` that the unit gives the worker, with stdin closed: importing a wrapper
alone loads neither the engine module nor its card. The check does not see
`EnvironmentFile=`.

### D28: Touch pad geometry is computed, not styled, 2026-11-22

Amended on 2026-11-23 by D39 (step 4): a room held in hand gives the pad its
own box outside the picture (under it upright, two side clusters sideways),
sized from `placePad` itself (`encombrement`), and the page gesture is
« La salle », placed among the keys only when the bar is missing. The
overlay placement below survives only for a pad forced on at a fine pointer.
Amended again the same day (D39, pass 6): it no longer survives. The owner's
rule has no exception (nothing on a live picture), and a pad forced on at a
fine pointer put eleven pieces on the picture at 1280×720. The frame now
reserves its place at a fine pointer too: one cluster in a band on each side
of the picture, or the upright pose under it, whichever leaves the larger
picture (`manetteALaSouris`).

The on-screen pads placed their groups with CSS: corner anchors, a centred flex
row, and `bottom: 140px` for the Switch tool row. A phone-sized audit on
2026-11-22 found page gestures on top of game keys: a tap on R or Z hid the pad
in portrait and L pressed START; in landscape the top of Y hid the pad; the
Switch tool row covered L and L3. No test saw it: jsdom computes no layout, and
the browser driver compared eight boxes among themselves. In Xbox 360 rooms the
pad used Switch names. A review of the first fix found four more defects the
same night: gestures on the picture while the letterbox bands were free; the
gestures covering the room's closing notice (both layers at z-index 30, the pad
later in the page); `padLabel(4)` saying "appareil 4 inconnu" on every ready
player of a Switch preparation; inline Xbox letter colours at 1.05:1 on the
light panel.

Decision:

- `front/src/lib/faces.ts` holds one face per manifest console, and a test
  refuses a console without one. Pro inscriptions come from the
  `switch-labels.ts` names; the ABXY diamond is read from the `padmap` drawings
  (`diamondOf`), so the pad and the configurator cannot disagree.
- `placePad(face, box, bands)` is pure. It returns a `Pose`: one rectangle per
  piece, and `degraded`, which names in words what the pose could not hold, or
  is `null`. Groups go into their letterbox band when they fit, and otherwise
  hug the screen edge; short heights merge rows, short widths round the
  palettes, then shrink the sticks in 4 px steps down to 80 px.
- Page gestures take free slots inside the bands, at least 16 px from every game
  key. When no slot keeps 16 px, the pose says so instead of silently taking the
  least bad place.
- Both pads render the pose through one component, `Pave`, which writes
  `data-degradee` when the pose is degraded. CSS only styles.
- The pad box has z-index 29, so room overlays at 30 painted before it (closing
  notice, plug message) stay on top. Xbox letters sit on a fixed dark
  background; page gestures use the opaque theme panel.

Weighed:

1. Keep CSS and fix the offsets. Rejected: a CSS position cannot be checked
   without a browser, and pad groups had collided three times since 2026-08-18.
2. The audit's single "•••" button opening a sheet. Deferred here, because it
   adds a tap before sound can start on iOS and needed a sheet design. Adopted
   the same day by D35, which leaves the pad one gesture (`GESTES = ["feuille"]`).
3. Four 44 px d-pad buttons. Rejected: a 136 px cross plus the stick do not fit
   the bottom band of a 375x667 phone, and fingers missed in the gaps. The cross
   is one block read at the finger's angle.
4. Raise the closing notice to z-40 in `App`. Not done: lowering the pad to 29
   is local, and also lifts the plug message above the pad, which an alert
   wants. Cost: the plug message covers L for its five seconds.
5. A fully fixed dark pad in every theme. Rejected for plain keys, which hold
   their contrast on every theme; only the coloured letters needed a fixed
   background.

Consequences. A vitest sweep covers 1,267 sizes from 260 to 1,440 px, four
picture formats and three faces (15,204 poses), plus 50 real device sizes; it
requires no overlap, 44 px targets, 12 px gesture clearance and no degraded
pose. `just manette-garde` hit-tests every key with `elementFromPoint`, taps it
for real, checks the closing notice above the pad and measures label contrast,
at seven sizes in four rooms; it is part of `local`. Contrast over a bright
picture is not required: the GameCube A falls to 2.79:1 on white. The pad knows
only the side bands; using the top and bottom bands needs the placed picture
height from `App`. Found while integrating the documentation: the guard's
contrast loop still set `data-theme` to the seven names D26 retired, so it
measured the system's theme seven times. Fixed in the final review of
2026-11-22: it sets `nuit` then `jour` and requires two different `--panel`
values. A mutant that darkens the night ink passed the old loop and fails all
eight contrast cases of the new one.

### D29: One link state, computed in the media layer, shown in one place on the picture, 2026-11-22

On 2026-11-21 the picture froze for twenty minutes while sound continued. The
worker kept sending its 500 ms empty keep-alives, so the video socket stayed
connected. Every page detector keyed on connection state, and three overlays
disagreed: a full-page recovery screen, a boot screen, and a sidebar-only
proposal. None of them fired. Four of the audit's ten critical findings were
this one event, seen from four angles.

**Decision.** A pure function in `front/src/media/liaison.ts` maps signals the
page already has to exactly one of eleven link states. The signals: the time
since any video message and the time since an image-carrying message, measured
separately; the time since the last painted frame; socket open and down
durations, with down time counted from the last proof of life (last message, or
the open), not from the close; the last sound chunk and the last pad echo;
`navigator.onLine` and tab visibility; the boot and game context; a fresh
`/api/salles` probe. It keeps two memories, passed in and returned. A freeze is
left after one second in which every reading saw an image younger than 500 ms,
with at least two images per second; it never reads the measured source rate.
A fallen room is left only on an image received after the fall, and a freeze
survives a cut shorter than 3 s, so "Relancer l'image" does not flicker.

`VeilleLiaison` (`media/veille.ts`) gathers the signals and runs the probe.
Only a 2xx JSON list counts as "the site answers"; any other answer (Caddy's 502
when the lobby is down) is "relay"; no answer within 2.5 s is "silent".
"Closed" is believed only after two closed answers at least 2.5 s apart. The
lobby reads the word printed by `systemctl is-active`, not only its exit code,
exposes `Salle.redemarre` for `activating`, and `ouvrir()` never takes a slot
that systemd is restarting. The session publishes the result in its 500 ms
snapshot; React renders it once, inside `<main>`, anchored to the picture
rectangle (`EtatSalle`), and announces changes on a single `role=status` line.
Every overlay sits below the menus.

Weighed:

1. Deciding in React. Rejected: rule 8 keeps media logic out of components, and
   the state must be testable without a DOM.
2. A typed "capture stalled" message from the worker. Better evidence, and it
   would let the lobby say "everyone" versus "only you". Deferred: the page
   already had enough signals, and the change needed no protocol version.
3. The lobby socket as evidence that the site answers. Rejected: socket.io
   reports "connected" for up to 45 s after a Wi-Fi loss.
4. A probe answer as evidence that the link carries the stream. Rejected: on
   2026-09-22 a small request passed on a Wi-Fi that no longer carried the
   stream. The wording states only what the probe saw.
5. Gating the freeze exit on 90 % of the measured source rate (first version).
   Rejected after review: that rate is a median of compositor-aligned capture
   intervals, so a 45 fps game reads as 60 and never left the freeze.

**Reduced-format proposal.** `fenetrePourProposition` returns one verdict per
ten-second window: hold (a game is starting; the 30 s grace applies), ignore
(closed, restarting, decoder, hidden tab, arrival, or a freeze during which
every reading still had sound and pad echo; neither counted nor resetting the
run), or count (everything else, cuts included). The first version held the
proposal on every cut, and a link that stalled every 16 s was never offered the
reduced format.

Thresholds, with their rationale in the code: frozen at 2 s, banner at 5 s;
resume after 1 s without a 500 ms gap; freeze kept across a cut shorter than
3 s; freshness 1.5 s for messages and 2.5 s for echoes; "closed" confirmed after
2.5 s (RestartSec is 2 s); end of arrival at 15 s. None was confronted with real
Xenia or Eden pauses, nor with a Tailscale relay.

Consequences: a closed room is announced about 3 s later than before. A
whole-site outage that straddles two windows can still lead to a proposal,
because from the page it looks like the page's own Wi-Fi. Caddy still redirects
every gateway error under `/r/` to `/?salle=fermee`, and the lobby home does not
read `redemarre` yet. The browser proof is `just etats-navigateur`, with
`just etats-navigateur-rouge` requiring the two earlier pages to fail on each
named defect.

Amended 2026-11-22 (final review). The column's « Ta connexion » summary kept a
second state machine (`diagnose`), with its own freeze rule: during the
recovery after a freeze, the banner still said « image figée » while the column
said « aucune surcharge ». The column now reads the link state and says it with
the banner's words (`diagnostic(liaison, …)`); `diagnose` keeps only what the
link state does not know: the decode queue, reception pace, a screen slower
than the game. A closed room no longer offers « Inviter quelqu'un » or
« Prendre une place » (`etats.mjs`, `fermee-vraie`, with an open-room twin),
and the spoken line no longer says « Première image reçue. » before any picture
was painted.

Amended 2026-11-24 by D40. The one link state and its media-layer rule stay;
the « one place on the picture » does not. The state is now said off the
picture (a pastille, a sheet in the column or the phone's sheet, the
cabinet's full frame when there is no picture at all), and what covers the
picture is lifted by the paint loop on the first painted image. The banner
became the sheet, the curtain the full frame; the frozen, banner and arrival
thresholds above are unchanged.

Amended 2026-11-24 by the room (D39), with the state's paragraph (D40), at
the end of the room's track. The « one place » is now a place of the room's
frame, never on the picture, and the frame names it (`emplacementPastille`,
`lib/cadre.ts`; `placeDeLaPastille`, `lib/etat-place.ts`). A black band of
40 px or more takes the pastille first (the band above the picture, then the
right one). On a desk, the control panel under the picture comes next: the
pastille sits on it, before « Toutes les touches ». Otherwise it joins the
notice stack, at the head of the column. On a phone held upright without a
band, the room bar has a slot between the room name, which is always read
whole, and « La salle »; it needs 120 px, so a 375 px phone gets 138 px and
a bar without them gets nothing. Upright and short (390×664, 375×548 in
4:3), there is still no bar and no band: the spoken line says the state.
The state's paragraph: the pastille, the sheet in the column or the phone's
sheet and the cabinet's full frame keep their D40 rules; the loading
failure says to the person who chooses the game « Tu peux le relancer ou
choisir un autre jeu. », and to others who can relaunch it (decided by the
site lead, taking back the words the menus workstream had written). The 15 s end of arrival counts from the session start; the
browser proof (`arrivee-sans-image`) now counts from the full frame's
appearance and accepts the gestures between 12 and 18 s after it, because
the lobby's entry transition starts the arrival 0.5 s after the click.
Weighed for the phone: covering the room name and leaving it to screen
readers (what the pastille did until this amendment, ruled out by the site
lead), and shrinking « La salle » to its icon to give the pastille more room
(a change to the owner's gesture, not made).

### D30: The game keyboard lives in a focusable game zone; room menus are modal dialogs whose cursor is the focus, 2026-11-22

The accessibility audit of 2026-11-22 found two keyboard owners on the room
page. The input loop listened on the whole window and called `preventDefault`
on every bound key, so Enter on a column button reached the game as START and
the button never activated. The menu shells kept their own cursor, separate
from DOM focus, and took Enter and Space for the entry under that cursor: Enter
on the focused "resume" button opened the GameCube folder. The full-screen menu
was not modal: focus stayed on the hidden opener, and Tab walked through twelve
covered column buttons.

Decision:

1. **One focus model** (`front/src/lib/focus-jeu.ts`). A key goes to the game
   only when its target is inside `[data-zone-jeu]`, or when nothing holds focus.
   The zone is the picture box rendered by `Screen`: focusable,
   `role="application"`, `tabIndex` 0 during a game outside loading. The
   browser keeps Tab, Enter, Space and the arrows everywhere else. A `focusin`
   away from the zone releases held keys. The zone takes focus on room entry
   and whenever the menu closes during a game. A pointer click on a one-shot
   column button marked `data-rend-le-jeu` (seats, modes, clip, microphone)
   returns focus to the zone; keyboard activation keeps focus on the button.
   The zone's focus ring shows only on Tab arrival and clears on the first game
   key.
2. **Menus are `<dialog>` elements opened with `showModal()`**
   (`useMenuDialogue` in `components/shell.ts`). The cursor is the focus, with a
   roving tabindex: one entry has `tabIndex` 0 and carries `aria-current`;
   disabled entries use `aria-disabled`, so the cursor never lands on an
   unfocusable element. Enter and Space on a focused button are left to native
   activation. The keydown that opens the menu calls `preventDefault`: Chrome
   151 otherwise delivered that keypress's close request to the new dialog.
   `cancel` (Android back) maps to "back".
3. **Anything that must stay above an open menu renders through a portal** into
   a slot inside the dialog (`components/Surcouche.tsx`): Recovery, the launch
   error, the preparation status. The slot measures the shell footer and
   exposes `--pied-menu`, so notices sit above the exit. Keys and Android back
   that come from a notice never drive the menu, with two guards (`keydown` on
   Escape, and `onCancel`), each owned by its own jsdom test. State that must
   survive the portal remount lives in the parent.
4. **The menu list never narrows below `LISTE_MIN`** (480 px) in the wide layout
   (`lib/menu-xmb.ts`). Below 700 px, the categories split the width equally.

Weighed:

- Ignoring only Enter and Space on interactive targets (the audit's minimal
  fix). Rejected: arrows and letters on a focused control would still drive the
  game.
- Strict zone-only ownership. Rejected: a click on plain text leaves focus on
  `body`, and play would stop with nothing on screen to say why.
- Marking `<main>` and `<aside>` inert, with `role="dialog"` on a positioned
  div. It would keep `z-index` stacking and avoid the portal. Rejected: it
  rebuilds by hand what `showModal()` already gives (inertness, focus trap,
  focus restore, close requests), and the Bindings dialog already used
  `showModal()`.
- Returning focus to the zone after every column click. Rejected: a click that
  opens something must leave focus to what it opened.

Consequences. Outside the marked buttons, a click on a focusable column control
keeps the keyboard on the page; the picture then says "Le jeu ne reçoit plus tes
touches." with "Rendre les touches au jeu", in one top stack (`#avisDuHaut`).
While a menu is open, `<main>` is inert: the spoken status line is silent and
the seat-request banner cannot be answered. Loading and idle overlays are not
modal on purpose, so the column stays usable during an outage. The keyboard
card reads the seat's device: names from `controlsFor`, presence from the drawn
plan in `EMULATED` (one frame, three readings, `docs/ecran-manettes.md`). jsdom
has no `showModal`; the proof is `just focus-navigateur` (24 steps) and
`just focus-navigateur-rouge`, and both browser recipes run in `local`.

#### D30 amendment, 2026-11-24: one room menu, not modal, never on a visible picture

Amended by the menus work of the retro theme (K21 of its partition), for the
menu, the key settings panel and the place cards. Points 2, 3 and 4 above are
replaced; point 1 stands.

The three menu shells (the PlayStation 3 cross, the Wii channels, the Switch
home row) are retired with their `nel3ab:shell` key, which the page now erases
at start. One menu (`components/menu/Menu.tsx`) has four tabs, Jeux, Manettes,
Salle and Réglages, and full-width lines. Its pure half (`lib/menu.ts`) says
what each line draws (fiche, choice, slider, switch, disclosure, action), how
arrows move and where the menu goes.

Decision:

1. **The menu is a `<section id="menu">`, not a dialog.** On a desktop it takes
   the place of the column's rows (the role, people and panel blocks step
   aside while it is open; the place cards stay). Held in hand it is placed
   below the picture, or in the wider side band in landscape
   (`placeDuMenu`). The picture keeps its rectangle and nothing covers it.
   A landscape 16:9 picture leaves two 75 px bands: the menu then falls back to
   the room sheet's rectangle, which covers the picture's edge, and says so
   with `data-sur-image="oui"`. That case is a known defect for the room frame
   to settle. (Replaced the same day by the addendum « after the review »
   below: the fallback covered 42 to 48 % of the live picture, not its edge;
   the menu now takes the screen's place and hides the picture meanwhile.)
2. **Focus.** Opening puts focus on the first line. The cursor is the focus,
   with a roving tabindex inside the panel: one control has `tabIndex` 0 and
   its line carries `aria-current`. Up and down move between lines without
   wrapping; left and right change tab, except on a radio or a range, which
   keep them. Escape closes a fiche, then the menu. A `focusin` inside
   `[data-zone-jeu]` (a click on the picture, or Tab reaching it) closes the
   menu. On close, focus goes to the game zone during a game (point 1) and
   back to the opener otherwise.
3. **Decisions open a fiche inside the panel**: launching a game on a save,
   closing the game, closing the room. The fiche states the consequence above
   the button that acts, and a second button returns without doing anything.
   A refusal or notice born from a menu gesture is written inside the menu
   (`avis`), so `Surcouche` is no longer needed above the menu.
4. **Pad and footer.** The pad drives the same focus through
   `input.setMenu`; A activates, B goes back, Start returns to the game
   (`menupad` now reports `jeu` for Start). The footer appears only after a
   first keyboard or pad use: « ← → rubriques, Échap revenir au jeu » or
   « A valider, B revenir, Start au jeu »; none by touch.

Weighed:

- A dialog laid inside the column (the room frame's proposal). Rejected:
  `showModal()` makes the rest of the page inert, including the picture's
  zone, so a click on the picture could not return to the game.
- Keeping `showModal()` and shrinking the dialog to the column's rectangle.
  Rejected for the same reason, and because the place cards and the state
  block would have needed `Surcouche` again.
- Keeping the three shells as a setting. Rejected by the owner with the
  « Scotch et feutre » proposal: each shell indexed its selection on its own
  geometry, and three keyboard models had to be kept in agreement.

Consequences. The menu is no longer modal: Tab can leave it, into the column
or the picture, and the arrows do not wrap. `Surcouche` stays for the
preparation status outside the menu. The loading screen lost its « ouvrir le
menu » button; « Menu du jeu » in the column opens the menu beside it. A
desktop room whose column was folded by Ctrl unfolds it while the menu is open
and folds it back on close. Proof: `menu-en-colonne`, `une-seule-forme`,
`refus-dans-le-bloc`, `curseur-focus`, `aides-clavier` and `aides-manette` in
`just focus-navigateur`, `chargement-menu` in `just etats-navigateur`,
`fermer-salle` and `menu-chef` in `just parcours-navigateur`. The page lost
5 139 bytes in brotli 11 (281 760 to 276 621).


#### D30 addendum, 2026-11-24 evening: the idle room shows its games

The idle screen (`EcranEteint`, K23) now holds the library: one row per
console, one cartridge per game, its label being the game's art
(`components/Rayonnage.tsx`, `lib/bibliotheque.ts`). A cartridge opens the
game's fiche in place of the rows. The fiche is the menu's own
(`components/menu/Fiche.tsx`), with an id prefix so that the menu and the
idle screen can each hold one open on a desktop.

1. **Focus.** On entry, the chooser's focus goes to the first cartridge
   when nothing else has it. Arrows move between cartridges without moving
   anything; Enter opens the fiche with focus on the checked save; Escape
   closes it, returns focus to the cartridge and stops there, so it does not
   also open the menu. Escape without an open fiche still opens the menu.
   The pad drives the same focus through `input.setMenu` while the menu
   does not hold it.
2. **Saves and identity are read while idle**, not only while the menu is
   open; otherwise every fiche of the idle screen stayed disabled.
3. **What follows « Lancer »** is computed like the lobby's
   `Preparation.directe`, from the manifest's `devices` and `players`.
   Someone who does not choose reads the fiche without the button that acts.

Weighed: the fiche beside the rows on a desktop (the proposal). Deferred:
replacing the rows keeps one focus model for every size, and the side
layout needs the frame's measures.

#### D30 addendum, 2026-11-24 night: the preparation is a block, not a dialog

The multiplayer preparation left the keys dialogs (`Bindings`,
`SwitchBindings`) for a non-modal block, `#preparation`
(`components/Preparation.tsx`), for every console.

1. **Where.** Under the column header on a desktop (`Colonne`'s
   `preparation` prop), and in the expanded sheet of a hand-held room; the
   band of a hand-held room says who launches which game, and « Choisir ma
   manette » opens the sheet. The menu open in the column hides the block,
   like the role block.
2. **Input.** The block does not hold the game's input: only the keys
   panel, opened by « Essayer mes touches » (`ouvrirReglage`), blocks
   gameplay. « Plus tard » and the watching overlay are gone, since nothing
   needs to be put aside.
3. **Speech.** The room's spoken line stays the only polite region: a
   player who becomes ready is said once; the chief's countdown is silent;
   a refusal is written in the block, said, and plays Aïn's « refus » scene
   through the arbiter.
4. **Closing a game** is a state of its menu line and fiche
   (« fermeture… »), no longer a message in the error notice.

Weighed: a panel replacing the touch pad on a phone (the proposal, P8).
Deferred: the sheet already carries the column, and the band keeps the pad
mounted. `Bindings` and `SwitchBindings` are no longer mounted by the room;
their removal belongs to the controllers workstream.

#### D30 addendum, 2026-11-24 late night: the loading screen and the room section

1. **Loading steps** are three 22 px pixel boxes computed by
   `etapesAffichees` (`lib/booting.ts`): done, in progress with a counter
   written by the socle's digit display outside React, to come, unknown
   (« ? ») past the long-wait threshold, and failed (« ✕ ») when no picture
   came. A done box never goes back.
2. **Loading gestures depend on the role** (`gestesDuChargement`): none
   during a normal wait; past the threshold, whoever chooses the game can
   stop the launch (`closeGame` on the requested index), and, without a
   picture, choose another game; everyone can report. The report button is
   the people workstream's `Signaler`, and the column hides its own while
   the loading screen carries one (K25: never two on screen). « arrêter
   d'attendre », which removed the screen without stopping anything, is gone.
3. **Who launched, on which save** (`sauvegardeDuLancement`): the launcher
   reads « Sur ta sauvegarde. », others read the launcher's typed label at
   their seat's colour, and an unknown launcher falls back to the lobby's
   words without a label. The spoken line names the game and the crossed
   threshold; the counter never speaks.
4. **The start-up test card** is visible at every level, static; at
   « tout » one bar lights at a time, one step per second (K14), overriding
   the socle's 0.3 s offsets in `components/chargement.css`. The socle's
   tube layers sit inside `#booting`, under an opaque text plate.
5. **The room section** is built by `lignesSalle` (`lib/rubriques.ts`). Its
   head says who chooses the game with their label (`Rubrique.tete`). On a
   desktop the menu replaces the column's ranks, so `Signaler` becomes a
   line of the section (a « composant » line, the same component); a
   hand-held room or a speaking loading screen does not repeat it.

Weighed: a separate `RubriqueSalle` component, as the plan proposed. A pure
function of lines keeps the section testable without React, like the
controllers section, and the menu renders both the same way. Deferred: the
« coupure » snow on a game change waits for the states workstream's snow;
the « fier » scene for « all ready » is not in this workstream's arbiter
list, so « pret » in « tous » mode stays.

#### D30 addendum, 2026-11-24 end of night: the card beside the rows, and sticky bars

1. **Every card opening rereads the saves and a missing identity.** At rest
   the shelf stays on screen, so `/saves` and `/api/me` were read once on
   arrival. A read now carries a key (menu or rest, plus the card count);
   an answer for another key is ignored, so no render shows a stale choice
   as safe. While it reads, the card's choices are disabled and the focus
   waits on its title, then moves to the checked choice unless the user
   moved it. `save-options.mjs` drives the shelf and the menu.
2. **On a desktop the card sits beside the rows** (`cote`, from
   `modeSalle === "bureau"`); the rows stay visible and keyboard and pad
   still move between cartridges. On a phone, in landscape and in a narrow
   window, the card replaces the rows.
3. **Sticky bars never cover the focus.** The preparation's gesture row
   sticks above Aïn's corner and « Plus bas » (D46); a choice that takes the
   focus under that row scrolls above it, on focus and after every render,
   with a margin equal to the row's current height. A pastille is
   positioned, so its hidden absolute radio no longer belongs to the column
   and no longer stretches its scroll area.

Weighed: a fixed `scroll-margin` alone (the browser's focus scroll does not
move an element that fits in the column, even under a sticky bar), and a
column-level padding in `Colonne.tsx` (another workstream's file, and the
row's height varies from one to three lines). Not taken: the « ouvre » and
« fier » scenes, which the partition's scene table gives to the lobby and
to the controllers and room workstreams.

#### D30 addendum, 2026-11-24, after the review: never on a visible picture

An independent review of the menus work found seven defects; four change
what this entry says.

1. **No menu on a visible picture.** A phone held sideways with a 16:9
   picture and the Pro touch pad (Switch, Switch 2, Xbox 360) leaves two
   148 px bands, below the 150 px a menu needs (`BANDE_MIN`); without a touch
   pad, two 75 px bands. The fallback laid the menu on the sheet's 380 px:
   measured on the bench, it covered 42 % of the live picture at 844×390 and
   48 % at 780×360, while the page painted 60 pictures a second under it, and
   « La salle » (with Aïn's head) sat on one of its lines. The rule of the
   owner (K20: never anything on a live picture) applies to the menu too.
   `placeDuMenu` now tries a side band first, the left one, cut above or
   below « La salle » and the player's label; with none readable (150 px
   wide, 200 px high) it takes the screen's own rectangle (`lieu: "ecran"`)
   and the picture hides there for as long as the menu is open
   (`data-image-sous-menu`, `visibility: hidden`). The picture keeps its size
   and its pixels, the media loop keeps painting underneath, and closing the
   menu shows it again. A spectator's line says so (« Elle revient à la
   fermeture »). The menu's marker is its own: the snow of a lost connection
   sets and clears `IMAGE_CACHEE` of the socle, and the end of one must not
   show a picture the other still hides.
   **Owner decision, 2026-11-25:** accepted as is. On a phone held sideways
   with a 16:9 game, the open menu takes the screen and hides the picture
   until it closes.
2. **A greyed control never keeps the focus.** A fiche aims at its checked
   choice, then its acting button, then « Revenir », only if they take the
   focus; while it reads its saves, the focus waits on its title and moves
   to the checked choice when the answer comes. When « Fermer le jeu » turns
   to « Fermeture du jeu en cours… » under the focus, or the fiche's line
   leaves its tab, the focus goes back into the menu. Before, it fell on
   `<body>`, where Escape did nothing.
3. **The focus ring is whole.** `#menu` scrolls, and a scroll box clips what
   overflows it: the ring (3 px, 2 px outside) lost both sides of every
   full-width line. The menu now keeps 5 px of padding, and the shelf's
   rows too (a cartridge lost one pixel).
4. **« Plus bas » inside the menu** (M11). The menu scrolls in its own box,
   so the column's marker never saw it: Réglages hid eight lines at
   1280×720. The menu has its own sticky marker, outside the tab order.

Weighed for point 1: shrinking the picture to free a band, as the desktop
column does. Rejected: this entry promised that the picture keeps its
rectangle when the menu opens, a resize on every opening moves what the
others watch on that screen, and the room frame (`lib/cadre.ts`) belongs to
another workstream. Covering the picture and saying so (the first version)
is what the review refused.

Also from the review: the effects of the plan now run. A new refusal shakes
the block that writes it at the « tout » level (`secouer`); « Fermer le
jeu » plays the `quitter-partie` transition (iris) on the menu; the page of
whoever closes the room leaves only after the `fermer-salle` transition
(extinction) ends; the shelf's rows have a dithered plank, the pixel arrow
marks the shelf and an idle room's menu, and an open card's cartridge
stands out by 4 px. The Jeux and Réglages tabs, the game card, the saves'
reading key and the column unfolding moved out of `App.tsx` into
`components/menu/`.

Proof: `menu-en-colonne` (a 16:9 view on a second bench), `fermeture-en-cours`,
`anneau-menu` and `plus-bas-menu` in `just focus-navigateur`, red on the
reviewed page cd2d5b3 in `just focus-navigateur-rouge`; `fiche-a-cote` in
`just parcours-navigateur`; the menu of `salle-telephone` now also opens on a
16:9 picture.

**Amended 2026-11-24, at the wave B2 integration: the label the menu avoids.**
The room workstream replaced `Geometrie.etiquetteManette` (a rectangle under
« La salle ») with `Geometrie.etiquette: LieuEtiquette | null`, where only
the `cote` place carries a rectangle (`fente` lives in the pad, `bande` at
the head of the band). `placeDuMenu` read the old field and threw on
`undefined` when the menu opened lying down; four `menu.test.ts` tests went
red at the merge. The menu now avoids the `cote` rectangle, the case the old
field described; a mutant that ignores it turns the lying-down sweep red.
Whether the menu may cover the label in the band is not measured.

Amended 2026-11-24, end of the room's track: it is now. The frame gives the
band label its rectangle too (`LieuEtiquette` « bande », `BANDE_BORD`, the
band's 8 px and 12 px edges read back from `telephone.css` by a test), and
`placeDuMenu` avoids it like the side label. Today's geometry never puts
the two together (the band exists only when the picture spans it), so a
constructed case proves the avoidance, and `salle-telephone`
(`menu-etiquette`) measures the label's letters with the menu open at six
lying-down sizes, with a twin that pushes the label under the menu.

### D31: The player-facing vocabulary is a module, and a test holds it, 2026-11-22

The UI audit counted five names for one seat (manette, place, prise, port, P1),
three for the personal save and four for the light picture with two different
costs. Engine and protocol words (socket, worker, running, Dolphin, Xenia)
reached players.

`front/src/lib/mots.ts` holds the player-facing terms and gestures (`PLACE`,
`ENTREES`, `SORTIES`, `SAUVEGARDES`, `IMAGE`, and `LEXIQUE`, which lists them).
The menu writes a gesture in lower case through `enMenu`, always from the same
constant. `front/src/lib/mots.test.ts` extracts with the TypeScript compiler the
strings it can recognise as visible: JSX text, attributes a browser shows,
text-carrying props, menu items and notice arguments, constants whose use
reaches one of those, array elements rendered through `.map`, and templates read
twice (holes filled with "2" and with nothing). It rejects workshop words
outside a `<MesuresTechniques>` subtree, retired synonyms and em dashes
everywhere, and any lexicon phrase written as a literal outside `mots.ts`. The
one exception is `saves.ts`, which the lobby reads byte for byte and a test ties
to `SAUVEGARDES`.

Weighed: a text grep, rejected because it would refuse comments and comparisons
(`state === "running"`). The first extractor kept only upper-case constants,
skipped arrays and replaced template holes by an ellipsis; the review found
three visible strings it missed, and the widened extractor found a fourth.
Runtime values (device names, server messages) remain invisible to it and go
through lexicon functions tested on their own. Lobby pages (accueil, importer,
profil) are not covered and were corrected by hand.

Measured figures are shown only where they were measured. The light picture's
"2,6 times less bandwidth" comes from one Dolphin race (2026-08-17), so other
engines read "moins de débit" (`prixImageLegere(moteurDe(console))`).

Amended 2026-11-22 (final review). The measurement column still wrote « 2,6 »
for every console and the pad-only hint (mode removed by D47) « 13,6 Mbit/s » (a Dolphin p95 from
three days of logs, commit 6e0fd98): both now go through `mots.ts`
(`prixManetteSeule`), and a test refuses these figures anywhere else. One name
per thing joined the lexicon: `IMAGE.passer`, `SORTIES_MENU` and `sortieDuMenu`
for the three menu forms, `TACTILE` and `MANETTE_SEULE`; the old « en réduit »
is refused like « format réduit ». A new guard refuses a new `<button>` whose
written text starts in lower case (charter rule 5); eighteen older ones are
listed with their reason, since about twenty browser drivers read some of
those texts and none was rerun for them. The list can only shrink: an entry
that no longer matches fails the test.

### D32: A preparation accepts a direct launch, the starter's own choice, and launching without an absent player, 2026-11-22

Launching a game alone took seven actions and three confirmations of the same
decision, and one seated player who did not answer blocked everybody.

On the socket event `preparation`: `begin` accepts `direct: true` and launches
at once when `Preparation.directe()` holds (the starter is the only player and
the game offers one device); `launch` accepts `pad`, the starter's own device,
confirmed by launching; `launch` accepts `sans_attendre: true`, allowed
`ATTENTE_SANS` seconds (20 s, a chosen value, not measured) after the arrival of
the latest absent player, on the lobby's monotonic clock. Absent players keep
their seat with their chosen device, or the first allowed one. The page counts
the same delay from when it sees each player arrive, so it never offers the
gesture before the lobby would accept it. The `booting` announcement carries
`starter`, and slot 2 is announced as « la sauvegarde de <prénom> », with
elision rules shared by the page and the lobby through
`front/src/test/elisions.json`.

Rejected: counting the delay from the preparation's opening (first version), so
that a player seated at 19 s could be launched without at 20 s.

Amended 2026-11-22 (final review). A lobby from before this decision ignores
`pad` and refuses a starter who has not confirmed (« Chaque joueur doit
confirmer sa configuration. »); with a rebuilt worker in front of the old
lobby, no prepared game could start, since the starter no longer has a « Je
suis prêt » button. Two answers: the lobby restarts before the worker is
rebuilt (the hand-off in `etat-du-projet.md`), and the page meets that exact
refusal by confirming the starter's choice then launching again
(`lancerEnChef`), as an older page did. Today's lobby has already confirmed
that choice, so the second pass changes nothing there. « Sans attendre » does
not exist in an old lobby, and its refusal is shown as is.

A launch announcement on slot 2 (« ma sauvegarde ») was ignored, so a Wii
device change relaunched on the previous launch's slot. The page now keeps 2
only when it launched itself; for another person's launch it no longer knows
the slot and says so, since `save: 2` from this page would open its own
person's save (`sauvegardeRelancee`).

**Amended 2026-12-07 (defect 1.8 b of the multiple-saves proposal): the
relaunch after a new game.** With an identity, a new game (slot 0) creates
the launcher's own save: `folder_for` gives `joueur-…` for 0 as for 2. The
relaunch of a Wii device change sent 0 again, and the worker moved the game
just started into `history` and began another. `sauvegardeRelancee` now
takes whether the page knows its address (`login` of `/api/me`). After its
own new game, an identified page relaunches 2, the save it has just created.
Without an identity, 0 is the room's common new game, `neuve`, which nothing
resets, and it stays 0. After another page's new game, an identified page no
longer relaunches 0, which would start a game in its own name and move its
own save to `history`; it sends to the library, as for another page's slot 2.
Proof: `parcours-navigateur`'s step `relance-nouvelle-partie` (the three
cases), red on 74ec223's page and on both mutants of the wiring (identity
forced to false, then to true). (Replaced the next day, below: `/api/me` was
the wrong source.)

**Amended 2026-12-08 (review of the defects branch): the relaunch reads what
the lobby says of the running launch.** The lobby resolves the person of a
`begin` from the socket's session, and asks the proxy for the identity of the
route and of the socket separately, each with a one-second limit. A page
whose `/api/me` had no identity while its socket had one relaunched 0 in that
person's name, and the worker moved the game just started into `history`
again; a page without an identity relaunched 0 after an identified person's
new game, and the game moved to `neuve` without a word. The lobby already
publishes, per page and from that same session, the save the running game
writes to and whether this person launched it (`Room.lancement`, D38:
`sauvegarde` and `par.moi`), and who is `moi` in the room.
`sauvegardeRelancee(room)` reads them, and the page no longer keeps the slot
from the launch announcement. Exactly: `commune` relaunches 1; `lanceur`
relaunches 2 from the launcher's own pages (`par.moi`), any device of that
person included, and refuses elsewhere; `neuve` relaunches 0 only when the
lobby says this page has no identity (a non-empty `people` where nobody is
`moi`), and refuses from an identified page, where 0 would start a game in
its own name; `inconnue`, or no `lancement` (the lobby restarted, or the game
came back by another path), refuses. A refusal says to go through the
library (`PREPARATION.relanceRefusee`). The lobby is unchanged. One gap
stays: for a bench page (`banc`), the lobby journals no identity, so
`lancement` says `neuve` while the worker got the address, and an identified
bench page is refused, which is safe. Proof: Vitest of `sauvegardeRelancee`,
and `relance-nouvelle-partie` with six cases, each with the announcement a
real lobby would make: red on 74ec223's page (five cases), on 567d602's (the
review's two cases), and on four mutants (the room ignored, the refusal
ignored, `neuve` always 0, `lanceur` without `moi`).

### D33: The room entry mode lives in the URL and follows the session, 2026-11-22

`?entrer=jouer` and `?entrer=regarder` enter the room directly; the lobby cards
and the invitation link use these addresses. Inside the room, the address
follows the session's own intention (`InputStream.watching`), not the door used
to enter: `entreeDeLaSession`, then `retenirEntree` with `history.replaceState`.
Only the address changes, because changing the entry state would rebuild the
session. A reload returns to the room as a player or a watcher; it does not
guarantee the same seat, because the worker still hands the first free one.
Leaving goes to `/` when a lobby is above (`sortieVers`).

Rejected: writing the mode once, at entry (first version). A watcher who took a
seat lost it on reload, and a player who gave theirs up took it back.

Amended 2026-11-22 (final review, audit P9). The room knows a person by their
private-network address, with no cookie: a foreign page open on a member's
machine could navigate to `?entrer=jouer` and seat them without a gesture. The
worker now answers a request whose `Sec-Fetch-Site` is `cross-site` or
`same-site` with a 303 to the same address without `entrer` (a relative `?…`
reference, so the path behind the relay is kept). A reload (`same-origin`), a
link opened from another application (`none`) and a browser that sends no such
header keep the direct entry. Proved by the router's test, not behind the real
relay.

### D34: Page wiring is held by a committed route bench, 2026-11-22

Five mutants applied together to `App.tsx` left all unit tests and the type
check green: the entry read from the URL, the address rewrite, the invitation
link, the exit, and room closing. The browser routes that would have caught them
lived outside the repository.

`spikes/m3-browser-drive/parcours-banc.mjs` and `parcours.mjs` serve the
committed page against a simulated room and lobby. The simulated room gives the
first free seat to each input socket and frees it on close, with a settable
owner, a preparation, boot announcements and `DELETE /api/salles/1`. Twelve
steps, each with its twin, run as `just parcours-navigateur`, part of `local`,
in 24 s. `just parcours-navigateur-rouge` is the negative control: the page
before the work (528e870) must fail eleven steps on their defect, and the
refused page (e851a64) exactly the four steps of its review defects. Pure
functions carry the wiring that can be unit-tested (`lib/chef.ts`,
`consoleDesTouches`, `sauvegardeAnnoncee`, `entreeDeLaSession`).

Of ten defects reintroduced one by one into `App.tsx`, nine turn their step red.
The tenth removes the address write at entry and is equivalent under a lobby,
because the room rewrites the same address once started; it would show only on
a page served alone, which the bench cannot serve yet.

After a game upload, "Jouer maintenant" joins a room that is open or restarting
(`aRejoindre`) instead of opening a second room on the shared GPU, and its label
says what it does (`libelleJouer`), because the worker only reads its library at
start-up.

### D35: On a phone or tablet, the room column is a drawer, and page gestures live in a bottom sheet, 2026-11-22

Amended on 2026-11-23 by D39 (step 4): the drawer and the bottom sheet are
one `FeuilleSalle` with two heights, opened by « La salle » in the room bar;
the mode comes from `modeDuCadre` (`useEnTiroir` is gone), and a fine
pointer below 900 px puts the column under the picture instead of in a
drawer. The safe-area tokens are kept and subtracted by the frame.
Amended again on 2026-11-24 by D39 (end of the room's track): « Touches et
manettes » no longer opens in the enlarged sheet, which covered the picture;
the frame gives it its own place beside the picture, and the sheet closes
when it opens.

The mobile audit of 2026-11-22 found the column folded by default on phones. Its
functions (seats, ask for a seat, report, link diagnosis, spectators, leave)
existed nowhere else. Unfolded, it took half the width: the picture was 195 px
wide and touch keys were off screen. Three page gestures (sound, menu, hide) sat
among the game keys.

Decision:

- Below 900 px of width, or with a coarse pointer (`lib/disposition`, query
  `(max-width: 899.98px), (pointer: coarse)`), the same `<aside id="side">` is
  rendered inside a modal `<dialog id="tiroir">`: full width below 480 px, a
  420 px right panel otherwise, never beside the picture. Its top bar
  (`BarreDuTiroir`, "Revenir au jeu") is sticky. At 900 px the default 304 px
  column still leaves two thirds of the window to the picture.
- One pure function, `couchesDeLaSalle`, decides every overlay mount: the drawer
  exists only in compact mode; the touch pad is unmounted under the drawer and
  the sheet, which releases held keys; the standalone `•••` stays mounted under
  the sheet so focus can return to it. "La salle" opens the drawer in compact
  mode and unfolds the column otherwise (`ouvrirLaSalle`): a drawer flag set on
  a wide screen used to unmount the pad and open nothing.
- The pad keeps one page gesture, `•••`, placed by `placePad` (D28) at least
  16 px from every game key. It opens a modal bottom sheet (`lib/feuille`,
  `FeuilleDuBas`): sound, game menu, the room, show or hide the pad, fullscreen
  or home-screen advice, report. A mouse press on `•••` does not take focus,
  because the keyboard-paused notice used to appear under the pointer and
  swallow the click. Without a pad, or under a full-picture overlay, a
  standalone `•••` sits top right in the safe area.
- (Removed by D47, 2026-11-27.) A pad-only page is never veiled by loading: its loading clears when the lobby
  announces the requested game (`suiteDuChargement`).
- Fullscreen is offered wherever the API exists; home-screen advice only to
  Apple devices without it. The page sets `viewport-fit=cover` and exposes
  `--zone-*` tokens that the menus, the seat request, the recovery panel and the
  Pro configurator honour.
- A classic head script sets `data-theme` before first paint (closing D26's
  first-frame gap). The worker's CSP already hashes every inline script
  (`script_policy`), and its test now checks every script hash, not only the
  first.

Weighed: putting seats back in the XMB menu (gamepad-friendly, but two places
for one gesture); a non-modal drawer, which would keep the seat-request banner
live but loses the focus trap and inertness. Instead, a seat request or opening
the menu closes the drawer and the sheet; the request lasts ten seconds and
keeps your seat when unanswered.

Proof: `just salle-telephone`, six phone and tablet sizes with simulated iPhone
safe areas, then a desktop, on the built page served with the worker's policy;
51 cases green, 24 red on the tree before review (fbb3bcc). Not tried on a real
phone: home-screen launch, sound after a call, and Android fullscreen from the
home screen remain open, as do an app manifest (it needs `manifest-src` in the
worker's policy), a landscape lock and Wake Lock.

Amended 2026-11-22 (final review). Held in low landscape (height under 500 px),
the antechamber puts its card and its two buttons side by side: in one column,
« Rejoindre » ended at 438 px on a 390 px screen. `salle-telephone` now
measures the bottom of `#enter` at every size; it failed at 844x390, 932x430
and 667x375 before the change.

Amended 2026-11-24 (manettes, the key settings). Held in hand, the
"Touches et manettes" panel is not a layer of the room sheet: the frame
gives it a rectangle of its own (`Geometrie.reglage`), below the picture
held upright and right of it held sideways, and opening it closes the
sheet. The touch pad is not mounted while it is open, and its place goes to
the panel. The sheet at mid height carries a "Touches et manettes" entry
after the game menu only when its row fits: three rows of two entries fit
in `FEUILLE_MI_MIN`, and each extra row costs 80 px, measured at 390 × 844
(a fourth row took the content from 275 to 347 and 353 px; `lib/feuille.ts`).
Held sideways, its single column would scroll, so the entry lives at the
head of the whole room's column, as the clip already does.

### D36: The host never follows a link inside a folder a container writes, 2026-11-22

Each engine container mounts its save slot read-write, under the host's own
account (`-v {slot}:/run-data`, `--user` equal to the host user), and the
worker shares the controller folder (`/pads`) the same way. The final review of
the integration branch found that the host followed symbolic links there: a
compromised engine (a trapped game plus an emulator flaw) could leave a link
to a host file it cannot read, and the host would then write `docker logs`
into it through `emulator.log`, overwrite it through `exit.json`, `pads.log`
or `seats.tmp`, empty it through `running.lock`, or copy host files back into
the mount through a save copy. The defect came from `main`; the socle had
copied it faithfully.

Decision:

- Every file the host writes in a slot is opened from a descriptor of its
  folder, each folder level opened from the previous one, all with
  `O_NOFOLLOW` (`emplacement.ouvrir_sans_lien`, `dossier_sans_lien`). A link
  is refused, even one that appeared between two levels; a named pipe is
  refused at once instead of blocking the host (`O_NONBLOCK`, then only a
  regular file is accepted).
- A copy keeps a link as a link (`copytree(symlinks=True)`), and the path to
  what it copies is checked first (`sans_lien`). Copies run with the engine
  container stopped, before the launch or after `docker stop`, so no link can
  appear between that check and the copy.
- The three primitives live in `moteurs/socle/emplacement.py` and are copied
  verbatim into `docker/switch-room.py`, which `switch2-room.py`,
  `xbox360-room.py` and `switch-saves.py` load; `test_differentiel.py`
  compares their syntax trees.
- The worker removes `seats.tmp`, then creates it with `create_new`
  (`O_CREAT | O_EXCL`), which never follows a link; `rename` replaces a link at
  `seats` itself.

Weighed:

1. Keep host-written files outside the mounted tree (a sibling folder the
   container cannot see). Simplest to reason about, and still the better end
   state, but the black box and the measurement readers find `emulator.log` and
   `exit.json` in the slot today: moving them means changing every reader at
   once.
2. Refuse any copy that contains a link. Rejected: a game or its runtime may
   create one legitimately, and a refusal at stop would lose the post-game
   copy.

Proof: `moteurs/socle/test_liens.py` and `docker/test_switch_liens.py` place a
link for each host-written file and require its target intact, with an
ordinary twin still written; 23 and 15 failures on the code before, and the
Rust test read « 1 3 » written into the host file. `just salles-dore` is
unchanged: no Docker command moved. Not proven: a real container, and a slot
where an engine created a legitimate link. The Switch save import, the Rust
unlocked-save module and the Dolphin paths were not reviewed from this angle.

**Amended 2026-11-25 (final review of the retro theme): the Dolphin session
folder.** Dolphin's session folder is mounted read-write in its container
(D45). The worker wrote its own choices there with `std::fs::write` and read
them with `read_to_string`, both following links: `chosen-rom`, `chosen-pad`,
`chosen-save`, `chosen-person`, `chosen-setup`, `game-closed`,
`personal-save-mount` and the new-game request. A link left at one of these
names made the worker overwrite a host file with a game name or a person's
address; a named pipe at `chosen-setup` or `chosen-pad` blocked its start
after the lobby had already answered 201. `open_on_order` (D17) had added a
trigger at start and a new read. All of them now go through
`nel3ab_emulator::session_file`: a fresh provisional name created with
`O_CREAT | O_EXCL | O_NOFOLLOW` from the folder's descriptor, renamed over
the wanted name (`renameat` replaces a link or a pipe instead of following
it); reads with `O_NOFOLLOW | O_NONBLOCK` that accept only a regular file of
at most 4 KiB, anything else read as absent, and the new-game request
refused as damaged. Proof: three worker tests (links to seven names, a link
at `game-closed` when the order names a missing game, pipes at four names
under a 3-second deadline), each red on the code before, with the choices
still written as regular files; `personal`'s request test with a link and a
pipe. Not reviewed: the save folders Dolphin writes under `saves/`, and
`personal::mount`'s `create_dir_all` there.

**Amended 2026-12-07 (defect 1.8 a): a Switch title's lists, one writer each.**
`switch-dlc.py` wrote `dlc.json` into `neuve` and `debloquee` only, and the
update selection lived in those two slots, so a personal slot made from the
template had neither: the machine's three personal Smash slots started v1.0.0
with no add-on that evening, `debloquee` v13.0.5 with 99 (their engine logs).
A title now keeps `updates.json` and `dlc.json` beside its slots, in a folder
no container mounts. `switch-dlc.py` writes `dlc.json` there, whole under a
pending name then renamed from the folder's descriptor, never through a link;
the owner writes `updates.json`. At every start, slot locked and before any
container, the room copies each list the title has into the slot
(`contenus_du_titre`): read with `O_NOFOLLOW | O_NONBLOCK`, a regular file of
at most 1 MiB (Smash's 99 add-ons weigh 25,742 bytes), written through
`ouvrir_sans_lien`; every list is read before the first write, so a refusal
writes nothing (inexact for a link at a slot copy, amended below). A title
without lists leaves its slots as they were. Proof:
the room's `main` tests (a new personal slot, a stale slot copy replaced, the
twin without lists, a folder, a pipe and an oversized list refused), the link
tests (at the title, at the slot copy, at the slot's `games` folder, with the
ordinary twin), two golden scenarios, and a lab Ryubing room on a new personal
slot of Smash: 74ec223's room started v1.0.0 with 0 add-ons, this one v13.0.5
with 99 (carnet, 7-8 December 2026).

**Amended 2026-12-08 (review of the defects branch): the slot's lists.**
`update_mount`, which checks that each listed update exists before mounting
their folder, read the slot's two lists by path and followed a link a
container left there; for a title without add-ons the room never rewrites
that copy. This predates the branch. Both lists are now read by
`copie_de_liste`, which walks `data/games/<title>` level by level with
`O_NOFOLLOW`, creating nothing, and refuses a link. Under `O_DIRECTORY` a link
to a folder answers `ENOTDIR`, not `ELOOP` (Linux 7.0, measured that day): the
refusal still names it. The same reader checks each slot copy's path before
`contenus_du_titre` writes anything, so a refusal on either side posts no
list; before, a link at the slot's `dlc.json` came after `updates.json` was
posted (harmless, the room did not start, but the text was wrong). Each write
still refuses a link itself. A list removed from the title still leaves each
slot's copy, which keeps a title whose lists were not raised yet working;
the room now says so at every start (`listes_gardees_sans_titre` in the
worker's journal), and `docs/switch-room.md` says how to remove contents for
good: `[]` for the add-ons, `{"selected": "", "paths": []}` for the update.
The stability bench reads the lists at the title too. Proof: a link at each
list and at the `games` folder refuses `update_mount` with the ordinary twin
mounting its update, a slot-side refusal posts no list, a kept copy is said
and a replaced one is not, empty title lists empty each slot; five mutants
red. One golden line changes: `switch-mises-a-jour`'s stderr carries the kept
lists.

### D37: A retro theme, and its effects behind a three-level setting per device, 2026-11-23

The owner rejected the « régie » screens of D26 (graphite, chalk, violet) and
then the « Scotch et feutre » proposal's theme, while keeping its screen
reorganisations. He chose an 8- and 16-bit console and arcade theme built
around the lobby's EBU test card (« HORS ANTENNE »), the « relief en
escalier » pixel logo, Pixelify Sans for titles, and all 46 effects of the
effects page, behind a setting. This entry is the base the seven screen
tracks build on; it changes no screen layout.

Decision:

- **Tokens keep their names, values change.** `regie.css` keeps every role of
  D26 (`--fond`, `--plaque`, `--creux`, `--encre`, `--legende`, `--trait`,
  `--signal`, `--focus`, `--bouton-plein-*`, the players), so existing
  components re-skin without being rewritten. Values come from the effects
  page's `.borne.on-palette` rules: navy at night, frost by day, the test card
  as the only source of saturated colour (night signal = test-card yellow,
  alert = its red, success = its green). Three values moved for a measured
  reason: day `--creux` is white (frost 400 left player inks at 3.8:1), night
  `--survol` is the lightest navy where the alert holds 4.55:1, and `--trait` is
  the slate #6a76a8 in both themes (navy 700 held 1.8:1). The bold button is
  the signal filled. The test card gets seven tokens (`--mire-*`), the logo
  five per theme, the scoreboard five, the display digits one.
- **Sixteen colours per theme, counted.** `regie.test.ts` resolves every role,
  component token and player flat and requires at most 16 distinct colours,
  with a 17-colour twin. Outside the count, and said in the sheet: the test
  card and the logo (images, identical day and night) and the players' inks
  (the player colour lightened or darkened to read). Player flats are
  unchanged (`media/players.ts`).
- **One engine, one key.** `lib/effets.ts` holds the 46 effects (id, family,
  strength, verdict copied from the page) and three nested levels: « sobre »
  = strength `d` (18), « conseillé » (default) = verdict `oui` (23), « tout »
  = all but sounds (45). Menu sounds are a separate opt-in, off by default,
  never while the game zone has focus. The setting lives in one
  `localStorage` key, `nel3ab:effets` (`{niveau, sons}`), read by the room and
  the lobby, which share an origin. It surfaces as `fx-<id>` classes and
  `data-effets` on `<html>`, set before first paint by a classic head script
  generated from the catalogue (`scriptEnTete`), in the room's single head
  script and in each lobby page. A test runs that script in a bare context for
  every stored value and compares it with the engine.
- **Effects are opt-in classes, flat when off.** `src/effets.css` gives each
  effect an `rt-…` class (box, button, display, waiting screen, layers,
  fronton, START button…) whose off state is plain and readable. Reduced
  motion keeps the key pose and the text, and moves nothing. Every blink is
  1 s in `steps(1)`: at most one per second.
- **Nothing passes over the game picture.** Layers live inside a UI surface or
  a waiting screen, never in the game zone; every JS helper (`src/retro/`)
  refuses an element that is, contains or sits inside the game zone; a
  transition hides the game zone first and restores it after, even on error;
  the snow replaces a hidden zone rather than covering it. `etats-navigateur`
  (`calques-sous-image`) hit-tests a 5×5 grid on the painted picture at level
  « tout », with every `rt-` element made hittable, and its twin detects a
  page-wide layer.
- **One source for the room and the lobby.** The lobby has no React page, so
  it receives generated copies (`routes/retro/`: the effects sheet, the head
  script with the tab icon, the logo, the setting form), compared byte for
  byte by `salon-retro.test.ts` and placed by markers (`retro.py`), like
  `regie.css` before them. A missing marker fails at lobby start.
- **The mascot is abstract.** Screens ask for one of 19 scenes
  (`src/mascotte/`): full version the first time in this browser, short
  afterwards, key pose under reduced motion, refused on the game picture, its
  host clipping whatever leaves its box. A provisional coin draws them until
  the character is chosen; replacing it means changing `mascotte/rendu.ts`.

Weighed:

1. A palette switchable by the « palette » effect (old colours when off).
   Rejected: « palette » is in all three levels, so the old palette would only
   ever show without script, and two palettes double every contrast proof.
2. A strict 16 including the test card and the inks. Rejected: the hover tone,
   the slate and the white field are each required by a measured contrast,
   and the inks exist because a player flat cannot be text on both themes.
3. Global page-wide layers above the picture with a hole cut by script.
   Rejected: a frame of lag on resize would draw over the picture. Layers stay
   inside their surface by construction.
4. A bundle of the JS helpers for the lobby now. Deferred to the lobby track:
   nothing in the lobby uses them yet, and an unused bundle is a copy to keep
   in sync for nothing.

Proof: `regie.test.ts` (contrast of every pair in both themes, 16 colours,
test card, logo tokens), `logo.test.ts` (the logo painted cell by cell against
the effects page's function, night and day, with a wrong-order twin),
`effets.test.ts`, `retro/retro.test.ts`, `mascotte/mascotte.test.ts`,
`salon-retro.test.ts`, `control/tests/test_accueil.py`, and in a browser
`salle-telephone` (effects classes and the title font set before the body
starts, under the worker's policy), `etats-navigateur`
(`calques-sous-image`) and `contraste.mjs --simule` (31 rendered screens; it
found the légende at 4.31:1 on the picker's selected row, tinted with 18 % of
the yellow signal: the tint is now 12 % and `regie.test.ts` reads it). Room page weight, brotli 11: 219 695 bytes before,
235 158 after, margin 64 842 under the 300 000 budget; the font is 10 020
bytes. Not proven: any effect on a real phone (cost of the mosaic filter, moiré
of dithering), menu sounds on iOS, the effects inside real screens (the tracks
will place them), and the provisional coin as a character.

Amended the same day, before the screen tracks branch off, with what their
plans asked of the base (K14, K27 and K28 of the track partition):

- **The test-card cycle moves one bar per second** (7 steps in 7 s, was
  4.2 s). The room allows one change per second for anything that moves
  unasked, and the lobby's blink step would have refused the base's sheet.
  `retro.test.ts` reads the rule's duration and step count; it was red at
  0.6 s per step, and its twin feeds the old declaration to the same reader.
- **The arcade screen keeps its night by day.** `--encre-ecran`,
  `--ecran-trame` and `--fronton-encre` point at night primitives, not roles,
  so they do not change with the theme: text on the black screen holds
  18.38:1, the dithering partner 1.09:1 (bounded at 1.2:1, the night plaque
  would be 1.22:1), the marquee 15.65:1. They leave the day's count of 16,
  and the test requires them to be colours the night already counts, with
  pure white as the twin it must refuse. Weighed: a role with near-identical
  light values per theme would have kept the strict count, but the room plan
  asked for a token that does not change with the theme, and the screen is
  the same object in both.
- **Panel, START buttons, offer.** `--panneau` and `--panneau-filet` (every
  ink measured on the panel, players' inks at 5.39:1 by day, the raw player 3
  flat refused); `--start-encre` (black on each player flat, 5.3:1 at worst,
  where the test-card white would hold 3.47:1); the unlit START
  (`--start-eteint-fond`, `-encre`, `-trait`: a hollow with a dotted outline,
  no player colour); `--offre`, a dotted signal outline that must differ from
  the alert. All point at existing roles, so neither theme gains a colour.
- **The controllers' object colours** form a section of their own at the end
  of `regie.css`: 65 primitives copied from the `[data-padmap]` materials of
  `index.css` and `TINTS` of `padmap.ts`, without the translucent values.
  Nothing reads them yet; the controllers track owns that section, and the
  test refuses a role or component that points at one.
- **Four shared pixel icons** (chevron, sliders, clock, door), each asked by
  two tracks, so two additions of the same key cannot collide at merge. The
  test now checks every icon's grid (7 rows of 12 cells) with three twins.

Eight token mutants each fail the test that names them. Room page weight
after the amendment: 235 700 bytes in brotli 11, margin 64 300.

Amended by D57 (2026-11-28): the places effect draws GameCube controller ports, not round START buttons.

### D38: What the lobby publishes of each room, and what « open since » means, 2026-11-23

The retro screens read facts about a room that the lobby either did not
publish or published under a misleading name (plan « donnees », lot 1). The
lobby publishes only what it can fill; an absent value is `None` and the page
hides the line (the rule of `api/schemas/salle.py`).

Decision:

- **`Salle.ouverte_depuis` is the time since the LOBBY opened the room;
  `Salle.jeu_depuis` is the old value.** Measured on lgf on 2026-11-23: a game
  change makes the worker exit, and systemd 255 passes the unit through the
  inactive state for one step (« Deactivated successfully » at 07:09:06.65,
  `InactiveExitTimestamp` 07:09:06, `ActiveEnterTimestamp` 07:09:08). The old
  field read `ActiveEnterTimestampMonotonic`, so it restarted at every game
  change: it was the current game's age. It is now `jeu_depuis`. The opening
  time comes from a marker, `salles_dir/N/ouverte-le` (boot id and monotonic
  microseconds), written by `ouvrir` AFTER systemd accepts the start and
  removed by `fermer`, through a directory descriptor without following links
  (D36).
- **A stale marker is detected by the length of the last inactive pause, not
  by `InactiveEnterTimestamp` alone.** The plan proposed ignoring a marker older
  than `InactiveEnterTimestampMonotonic`; on systemd 255 that timestamp moves at
  every game change, so the rule would have hidden the opening time after the
  first game. The marker is ignored when it comes from another boot, or when it
  is older than `InactiveExitTimestampMonotonic` and the last inactive pause
  lasted more than one second (a room that closed on its own, then was started
  by hand outside the lobby). Not covered: such a hand start followed by a game
  change, since systemd keeps only the last pause.
- **systemd properties are read by name.** `systemctl show -p A -p B --value`
  prints values in systemd's own order (`Result`, `ExecMainStatus`,
  `InactiveExitTimestampMonotonic`, `ActiveEnterTimestampMonotonic`,
  `InactiveEnterTimestampMonotonic`), not the requested one. The lobby asks
  once per room for `Name=value` lines.
- **The fake systemd follows the real one** (`control/tests/faux_systeme.py`):
  restarts move the three timestamps, an inactivity close leaves `failed` with
  status 42, calls take time, and properties come back in systemd's order.
  The old fake had one fixed age per room, which is why nobody saw the field
  restart.
- **Closed, restarting, and on but silent are three facts.** `Salle.repond`
  is true when a running room answered `GET /roms`, false when systemd says
  it runs and it did not answer usably (an error, or JSON that is not an
  object, which used to raise `AttributeError` and fail the whole list), and
  `None` when nobody asked. `Salle.fermee_depuis` and `Salle.fermee_pour`
  (`inactivite` for exit status 42, `arret` for a clean stop, `panne` for any
  other result) come from the same `systemctl show`, only for the words
  `inactive` and `failed`: a `deactivating` unit still carries the inactive
  timestamp of its last game change. Who closed the room is not published.
- **The last game comes from the room's own folder.** `Salle.dernier_jeu` and
  `Room.dernier_jeu` (`{cle, titre, quand}`) read `salles_dir/N/chosen-rom`,
  which the worker writes before it exits for a new game and which survives a
  closed room. `quand` is when the game was chosen (the file's mtime), not when
  play ended. The title comes from the freshest catalogue for the list and from
  the worker's library for the room; a key that is no longer there gives
  nothing rather than a title made from a file name. `chosen-person`, an
  address, is never read. During a restart, `Salle.jeu` is that game when the
  `game-closed` marker is absent (the worker removes it before exiting); a link
  at that name means « unknown » and gives no game. `Salle.console` and
  `Salle.cle` describe the running game (K19); « ? » is not published as a
  console.
- **The catalogue is read through the room folder's descriptor too (D36).**
  `catalogue.read_one` opened `salles_dir/N/catalogue.json` by path, which
  follows a link and blocks on a named pipe, and the Dolphin container mounts
  that folder read-write. The defect predates this track (the catalogue route,
  imports and the profile read the file that way), but this track added three
  readers, among them the list that the lobby page re-reads every five seconds
  without an identity. An independent review on 2026-11-23 showed the list
  titling the last game from a file outside the room folder, and
  `SallesController.etat()` never returning, one thread held per call.
  `read_one` now takes `salles_dir` and the room number and reads through
  `session_salle.dossier` and `session_salle.lire` (`O_NOFOLLOW`,
  `O_NONBLOCK`, regular file only, 8 MiB), so every caller of `freshest` is
  covered, and a room folder that is itself a link is refused. A catalogue set
  aside is logged with its reason. Proof: a link at the file, a link at the
  room folder and a pipe, each with its ordinary twin, at `freshest`; a link
  and a pipe at the list. All five were red on the code before; the pipe tests
  run the call on a thread bounded at five seconds and then open the pipe's
  write end, so the red run fails instead of hanging. Three mutants of
  `session_salle` (no `O_NONBLOCK`, no `O_NOFOLLOW` on the file, none on the
  folder) each fail only their named tests.
- **Who is there, from what the lobby already holds.** `Salle.chef` is the
  pseudonym of `people.owner(numero)`; `Salle.sieges` (`{port, nom, tenu}`) and
  `Salle.regardent` come from the room's controller and the presence register,
  with no extra worker call: `tenu` is the worker's last read, kept fresh by
  `follow_seats` only while somebody is connected. An open room nobody is
  connected to therefore has `sieges = None`, not a stale list. A spectator is
  someone present with no pad who said so; someone waiting for a pad is not.
  Only pseudonyms leave, never an address. Field names are this track's (K18).
- **`Room.lancement` says who launched the running game and on which save.**
  It reads the table's last launch of that game (`Tablee.lancement_courant`),
  with the launcher's pseudonym and repère (computed from the address kept in
  memory only, never published nor written) and the save (`lanceur`,
  `commune`, `neuve`, `inconnue`). `None` when the lobby saw no launch (it
  restarted since), and when the game changed more than once since that
  launch: a game that came back through the worker's own menu was not
  launched by that person. `Room.vue_par` sets `moi` on the launcher too.
- **Two socket messages, closed by construction.** `menu {ouvert: bool}` marks
  `Person.au_menu` until the page closes its menu, leaves, or loses its pad;
  its rate limit is held per word, so opening then closing within half a
  second is not lost. `plainte_quoi {quoi}` writes the complaint's reason
  (`image`, `son`, `manette`, `autre`) to the session journal, on its own
  twenty-second limit. Every rate-limit refusal now carries `reste_s`, the
  seconds before the next accepted message.
- **`Emplacement.cle`** gives a personal save slot the key of its game when
  the catalogue links it (Dolphin folder key, or a registered title id), so a
  page can say whether « my save » exists for the game it shows. An unlinked
  slot has none.
- **`POST /api/salles` takes an optional body `{numero}`** (D17, first part).
  A named room is opened, or refused with 409 when it is not closed (open, or
  restarting), 404 when it is not a room; it is never replaced by another
  room, since « reopen room 1 » that opened room 2 would split a group. No
  body keeps the old behaviour. Opening directly on a game (`cle`,
  `sauvegarde`) was left out of that first part: the worker also reads
  `chosen-pad`, the per-game pad setup and a pending new-game request written
  by `remember_choice`, and a room started with only `chosen-rom` could boot a
  Wii game on the wrong controller or replay a stale new-game request.
- **Opening on a game is an order the worker follows (D17, second part).**
  `POST /api/salles {cle, sauvegarde}` (both or neither; `sauvegarde` 0 or 2,
  since only a running worker can check that « all unlocked » has its import)
  writes ONE file, `ouvrir-sur`, next to `game-closed`, both through the room
  folder's descriptor without following a link. The worker takes it at start
  (`nel3ab_emulator::take_open_order`): it removes the file first, so a crash
  cannot replay it over a later choice, then resolves the key against its own
  scan and hands it to `remember_choice` with the pads this room kept for that
  game. That one function still writes the whole set (amended 2026-12-07,
  defect 1.8 c: the save slot and the person are written before the game, and
  either failing cancels the launch like the game itself; a failed write keeps
  the previous value, so the next game would have started on the previous
  launch's slot or person. Amended 2026-12-08: the three change together or
  not at all. A game that failed after the other two left the previous game
  with the cancelled launch's slot and person, so Ami's game would have
  opened in Bo's save at the worker's next start. `session_file::Together`
  reads what the reader found at each name before writing it, and `undo`
  puts it back, last name first: the same bytes, or no file where the reader
  read nothing, under the reader's own 4 KiB limit; a failed restore is
  journalled by name, never by content. Three files rather than one: the
  lobby reads `chosen-rom` and its date, and the multiple-saves work keeps
  `chosen-save` alone with its field text. The game stays last, so it is
  never undone; the slot stays before the person. Proof: each of the three
  writes fails in turn and the three files read as before, the names after
  the failure keep their inode, and a game without a person gets none back;
  ten mutants red). A key the scan no longer
  has keeps the room on its menu, never on `settings.rom`; the lobby refuses
  it earlier too (422), reading the freshest catalogue just before the start.
  A Switch-group game is refused (409) while another room holds the Switch.
  The identity is the proxy's, bounded like the launch line (64 bytes, no
  blank). « Blank » is Rust's `char::is_whitespace`, the set the worker
  applies to both the order and the launch line (`personnes.BLANCS_RUST`), and
  both lobby checks count bytes. After systemd accepts, `RoomController.lance`
  journals the launch and starts the startup clock, as the two socket paths
  do. `game-closed` stays set with the order: a worker from before this
  change ignores the order and
  opens on its menu. An order left by a refused start, an older opening or a
  closing is removed by the lobby. The order's text is pinned on both sides,
  and its read bound (512) is measured against the longest legal order (339
  bytes). The worker follows the order BEFORE it reads the playback state and
  the chosen game, in one function (`starting_game`) that a test pins: in the
  other order the room would read the `game-closed` marker the lobby set, and
  open on its menu.


### D39: The room frame, and nothing on the picture, 2026-11-23

Status: partly delivered on `chantier/retro-salle` (passes 1 to 5).
Amends D28, D29 and D35 when the steps that change them land; until then
those entries stay in force, except where this entry says otherwise.

Until 2026-11-23, seven layers sat on the game picture or took height from
it: the top-of-picture notice stack (controller plugged, room closing, keyboard
paused), the reduced-picture notice, the 30 % corner buttons of a folded
column, the touch pad (D28 allowed it onto the picture when the black bands
were too narrow), the link state (D29 drew it on the picture's rectangle), and
the controller-learning strip. The « Scotch et feutre » proposal kept the
picture clear by giving every one of them a place around it; the owner kept
that reorganisation and dropped its theme (D37).

Decision:

- **The picture is the only occupant of its rectangle.** Nothing is drawn on
  it, nothing veils it (no opacity, filter or transform on `#screen` or an
  ancestor), nothing moves it during play. One exception may be admitted for
  the link-state work (D40): a still picture may be darkened, lifted on the
  first new frame; a cut connection may show snow instead of the picture.
  Never anything on a live picture, and no layer, cursor or mascot inside
  `[data-zone-jeu]`.
- **One pure function lays the room out.** `front/src/lib/cadre.ts`
  `miseEnPage` returns the whole geometry (screen, posed picture, control
  panel, column, bar, band, touch pad, top band, side bands, phone sheet) from
  what the room knows. It recomputes on a resize, a picture size (the 2 Hz
  snapshot), a setting or a state, never per frame. Four modes: desk (fine
  pointer, 900 px and wider, the threshold of D35 kept rather than the
  mock-up's 760), narrow (fine pointer below 900: picture on top, column
  below, no drawer), portrait and landscape (coarse pointer, or pad-only until D47).
- **The control panel goes under the picture only if the real pose is
  unchanged.** The panel (START places, credit, play time) is 64 to 88 px
  high. It sits under the picture when `lib/fit.place` gives the same size,
  smoothing and integer step with and without it; otherwise it goes to the
  foot of the column. The mock-up's rule, « 64 px free under a picture that
  fills », is wrong for the integer and original sizes, and a fixed 88 px
  panel loses an integer step (640×480 in 1596×1030). Both cases are tests.
- **Nine frame states**, derived from the link state, the page's own launch
  and the room's game by an exhaustive switch: live, still, cut, unreachable,
  restarting, idle, starting, connecting, closed. The root carries them as
  `data-etat`, with `data-mode`, `data-role`, `data-panneau`,
  `data-sans-image`, `data-agrandie`, and the geometry as
  `--cadre-<name>-{gauche,haut,largeur,hauteur}` CSS variables.
- **Notices leave the picture.** The notice stack (`#avisDuCadre`) goes to a
  black band where it fits whole, otherwise to the head of the column, stuck
  to the top of what is visible, otherwise into the flow above the screen
  (`lieuDesAvis`). The corner buttons of a folded column are gone; an
  enlarged picture shows « Image agrandie : Ctrl pour revenir à la salle »
  for three seconds in a black band, or nothing.
- **The desk column names its rows.** `components/Colonne.tsx` replaces
  `Sidebar`: a head (room name and « Quitter la salle », the logo kept small
  per K26), the state block (D40's track), the role block (`#seat`, with
  « Prendre une place » for a spectator), what the people track fills, the
  control panel when it has no room under the picture, then the rows of
  `rangsDeLaColonne` (report, sound, game menu, keys or controller, keep the
  last 45 seconds, enlarge, other settings). The « essentiel » and
  « mesures » tabs are gone: the measures open from the status line of the
  column corner (`Coin.tsx`, `#mesures`), which also hosts the mascot under
  the line. A row that does nothing in a state is absent rather than greyed.
  The column scrolls by itself with a 60 px bottom scroll padding, and a
  sticky « Plus bas » says that more is hidden.
- **An idle room opens nothing by itself.** Until 2026-11-23 a room without
  a game opened its menu for everyone and hid the screen under it. The idle
  screen (`EcranEteint.tsx`, still `#idle-room`) now says « Pas encore de
  jeu. »; whoever chooses the game gets the focus on « Choisir un jeu », the
  only filled button in view, and the others read who chooses. The menu
  stays one gesture away (Escape, or « Menu du jeu » in the column, K23).
  The stage under the text hosts the mascot's waiting scene three times at
  most, stopped by the first gesture or a hidden tab. A spectator's button
  names the place it will get (« Prendre la place 4 »), and stays polite: it
  asks for the first free place rather than taking that one by force.
- **One mascot place at a time, one arbiter.** `ouEstLaMascotte` names the
  place (stage when there is no picture, column corner on the desk, phone
  bar, panel edge for an arrival). `lib/scenes-salle.ts` ranks the tracks
  that play scenes (states, menus, people, controllers, room): a lower scene
  is refused during a higher one, only the states track plays during a fault,
  and only the room plays the first-picture scene.
- **The keys view reads the product's tables, and lights what was sent.**
  `components/VueTouches.tsx` replaces the fold-out keyboard card and takes
  the place of the column rows, like the measurements. « Tes touches au
  clavier » lists the active key profile (`lib/aide-clavier`, now with the
  frame commands of each line); « Ta manette » lists the fifteen controls of
  a standard pad and what each presses in this room. `lib/verification.ts`
  holds no table: it builds a simulated pad with one control pressed and has
  it read by the reader the input loop really calls (`readPad` for Dolphin,
  `readSwitch` with the room's profile for Switch and Xbox 360). A line
  lights when the sent frame carries its command, the controller socket's
  echo is under 2 s old (two echo periods, since the echo leaves every
  second), and, at the keyboard, the focus is in the game zone. The view
  polls the input loop every 50 ms while it is mounted, because the React
  snapshot (2 Hz) misses most 150 ms presses. A line whose commands the
  snapshot does not report has no box at all: today `pressed` carries only
  the Dolphin frame's buttons, so sticks and the whole Pro frame wait for the
  controllers track to add activity (K34). The box says sent, never
  received: the room sends no per-button acknowledgement yet. At first visit
  at the keyboard the column opens on the view; « Revenir » returns to the
  rows and the next visit starts on them. The game zone is named « [game],
  l'image de la partie » and, at the keyboard only, described by a hidden
  sentence (Ctrl, Escape, Tab), so nothing is drawn on the picture.
- **The arcade frame lives in the bands, never on the picture.** The marquee
  (`Fronton.tsx`) shows the game title in the black band above the picture
  when that band is 40 px or more, its bottom at least 2 px above the
  picture; it yields the band to the notice stack while a notice speaks, and
  the column header names the game only when there is no marquee. The side
  decoration (`CoteBorne.tsx`) fills side bands of 72 px or more that do not
  carry the touch pad. The credit (`Credit.tsx`, K02) says « places libres
  N » at the right end of the control panel, counted on the places the
  worker reports, hidden from screen readers since the places already say
  free. The dither (`tramage`) is the game zone's background; the canvas has
  its own opaque background, so the pattern cannot show through before the
  first picture. All are positioned absolutely: the picture's size is the
  same with and without them. The play time (`TempsDeJeu.tsx`) is written
  but renders nothing until the room reports its game's launch time (data
  track, D04); a time counted from the page's arrival would lie. The
  first-picture scene has one caller (K06): `Cadre` cuts the stage and plays
  it on a passage from a no-picture state to `vit`, never on a return from a
  frozen picture (`premiereImage` in `lib/cadre.ts`).

Delivered in pass 1: the pure layout and its sweeps, the arbiter, the column
rows, the idle attention loop, the pad-only latency sentence (removed by D47), the root
attributes and variables, the notice stack off the picture, the corner
buttons removed, and the browser guard (`cadre.mjs`, `just
cadre-navigateur`, red against 03b21c0). Delivered in pass 2 (step 3, desk):
the column, the corner, the control panel under the picture or at the foot
of the column, `Sidebar` removed, and one arbiter instance per room created
by `Cadre` (`useArbitre`). The screen and its stand-ins (idle screen,
loading, link state) now live in a wrapper above the panel, so an overlay on
`inset-0` cannot cover the places. Proofs: `cadre.mjs` steps `meuble-place`,
`une-fois` and `un-plein`, red against the end-of-pass-1 page (0fef99e);
`focus.mjs` step `colonne-deborde` with its in-page twin (scroll padding at
0 hides a stop under « Plus bas »). Delivered in pass 2 (step 5): the idle
screen without an automatic menu, its entry focus, the waiting loop on the
stage, and the numbered take-place button; proofs `cadre.mjs`
`repos-sans-menu` (red against the step-3 page, 3cada57) and
`repos-attention`, `parcours.mjs` `spectateur-prendre`. Delivered in pass 3
(step 6): the keys view for the keyboard and the controller,
`lib/verification.ts`, the game zone's name and description; proofs
`focus.mjs` `touches-cochees` (red on a page whose input loop sends keys out
of the game zone), `agrandir-ctrl` (Ctrl enlarges, Escape opens the menu
without shrinking, F in a Switch room sends R and enlarges nothing) and the
updated `premiere-visite` and `carte-wii`. Delivered in pass 3 (step 7):
the marquee, the side decoration, the credit, the dither and the
first-picture rule; proofs `cadre.mjs` `fronton-bande`, `credit-compte`,
`tramage-hors-image` and `borne-bandes`, each red against the step-6 page
(2cb36ba, fourth block of `just cadre-navigateur-rouge`). Delivered in
pass 4 (step 4, which amends D28 and D35): the room held in hand. In
portrait and landscape every piece is placed absolutely on the rectangle
`miseEnPage` returns: the bar (`BarreSalle`: room, game, the « La salle »
button), the screen, the control panel, the band (`Bande`, which carries the
notice stack on a phone) and the touch pad's own box, under the picture when
held upright and as two side clusters when held sideways. The pad's sizes
come from its real placement: `encombrement` in `lib/faces` searches
`placePad` for the smallest upright height and the smallest side band, and
`placePad` can treat a piece outside its band as a fault (it shrinks its
sticks first). The mock-up's 128 px clusters put B, Z and the gesture on the
picture at 844×390; a GameCube's four buttons need 156 px, so a GameCube at
844×390 now gets 380 of the 390 px of height. The Pro pad needs 348 px of
cluster height to stay in a 140 px band, so clusters run down to the bottom
of the safe area (the pad keeps its own 12 px margin). `FeuilleDuBas` and
`Tiroir` merge into one `FeuilleSalle`: at half height the game gestures
(no darkened backdrop, never on the picture; at least 276 px, measured), and
enlarged the whole column. A fine pointer below 900 px puts the column under
the picture. Until D47, a pad-only page showed `ManetteSeule` (its seat, and whether keys
arrive). Proofs: `faces.test.ts` and `cadre.test.ts` place the real pad in
the frame's box at every sampled size with and without iPhone safe areas,
with a twin replaying the mock-up's boxes; `salle-telephone.mjs` and
`manette-garde.mjs` rewritten for the single sheet, each with a twin key
placed on the picture; `cadre.mjs` `tenu-rien-sur-image`, red against the
step-7 page (cf3bba1, fifth block). A page that chose to watch, held in
hand, has no touch pad (the choice, not a missing seat: the seat arrives
after the first picture, and a pad appearing then moved the picture); the
band carries the take-a-seat button. Step 8, in part: the
alternating effects measurement (`just cadre-mesure`, outside the gate),
two series of four 60 s phases, showed no repeatable cost in headless
Chrome under a foreign load (a trend, not a comparison). Corrected on review
(pass 6): the two arms differed only by the body font (`texte-pixel`). At
1440×900 with the bench's 4:3 picture, neither the pediment nor the cabinet
sides were mounted (no 40 px band above, no 72 px side bands); the pediment
and the dither are on in « sobre » too; the « tout » layers of the socle, the
cursor and the counter were not mounted in the room. The measurement says
nothing about the cost of the pediment, the sides, the dither or the socle's
« tout » layers. Delivered in pass 5:
a real controller no longer gets a notice. The plug notice, which covered L
for five seconds on a phone (audit N1, red against 03b21c0 in
`manette-branchee`), is now a screen-reader line only (`#controller-status`,
`sr-only`). Held in hand, the band says « Ta manette Xbox joue à la place 1. »
with « Vérifier les boutons » and the touch-controls toggle; on automatic, a
plugged controller hides the touch pad (`showsTouchPad`), and an upright
phone without it advises turning (`manette-vraie`). The half-height sheet
carries the clip, except across, where its single column scrolled (458 px of
content for 390). The socle's announcement anchor (`ANCRE_ANNONCE`) sits on
the title line, one at a time. `mascotte-hors-image` and
`vit-figee-immobile` have in-step twins and no red page (no earlier page has
the frame they read). Step 8 is closed with the night and day captures
(`cadre.mjs --clair`). Not yet delivered: the play time wiring (waits for
D04), the stick and Pro activity (waits for K34), the label in the pad's
slot (en-jeu-tactile.5).

Pass 6, after an independent review, nine defects, each seen red first. The
picture guard (`gardeDeLImage`) found elements only by `elementFromPoint`,
which never returns an element without pointer events: a full-window veil at
`pointer-events: none` passed it. Every visible element that paints something
and crosses the picture now gets the pointer for one hit test at nine points
of the intersection; a box that paints nothing (the held pad's box spans the
picture, its keys sit in the bands) is not a fault. Without a bar, the mascot
had no host: `ouEstLaMascotte` said « barre » and only the bar carried
`data-hote="barre"`; « La salle » placed alone across (`#laSalleCote`) and
among the keys (`#laSalleManette`) now carry a 24 px head. A pad forced on at
a fine pointer gets its place outside the picture (see the D28 amendment):
the picture shrinks for whoever chose « toujours » (at 1440×900, 890×668
instead of 1136×852), and nothing touches it. Weighed: keeping the overlay
as a chosen setting, which the owner's rule does not allow without his word;
side bands only, which leave a 16:9 picture at 1440×900 808 px wide where the
pose underneath leaves 1136. « Quitter la salle » plays the
`sortir-salle` transition (K13; mosaic, a fade in « sobre », nothing under
reduced motion), the picture hidden before the first step. The column runs
the socle's ▶ (`activerCurseur`) with a 20 px left margin; the socle's first
placement measures the hidden ▶ as 0 px wide and lands on its target, and a
notice born from the same focus pushed the column, so the column places it
again on the next frame and after each render. The half-height sheet has no
▶: its two-column grid has 4 px gaps and no room left of an entry. The pads
and « La salle » take the label promised to the people site (`libelleSalle`,
`libelle`). `TempsDeJeu` keeps one default clock, so the room's two renders a
second no longer rebuild its display. `cadre-navigateur-rouge` reads the
branch-only reference pages from `spikes/m3-browser-drive/rouges/`, each
checked against the git blob id of its commit's page, so the recipe survives
the integration rewriting this branch. Cost: the page is 249 436 bytes in
brotli; the room uses 13 736 of its 12 000, of which 1 947 are the socle's
transitions and cursor modules, bundled here for the first time.

Weighed: keeping the notices on the picture with a smaller footprint (still
on the picture, which is what the owner ruled out); putting them at the foot
of the column (a sticky foot covered the bottom buttons, and the menu button
was clicked through it in `focus.mjs`); at the head without holding them
during a click (the keyboard notice is born from the click that leaves the
picture, pushed the pressed button down, and the release landed on its
neighbour: `clic-colonne` red without the hold).

**Amended 2026-11-24: the rest of wave A (« salle-suite », pass 1).** What
waited on other tracks is wired on `integration/retro`:

- **Play time.** `Room.partie.depuis_s` (D43) is an age, not a time. The
  page turns it into a start time when the message arrives (`useLancement`)
  and keeps the previous estimate when the new one is less than 2 s away:
  the lobby truncates the age to the second and the message takes a few
  hundred milliseconds, while a new game restarts the worker and its age
  starts again from zero. Nothing is shown when the lobby publishes no
  milestones, when `lance` is not true (the age also counts the time the
  worker serves its menu), or when the page sees no game. It follows the
  credit at the end of the control panel and is hidden in the 72 px held
  row. Weighed: displaying the age as received (it jumps a second back and
  forth from one message to the next, and restarts the counter each time);
  comparing the worker's wall clock with the phone's (two clocks that
  nothing keeps in step).
- **The label in the pad's slot** (en-jeu-tactile.5). Without a control
  panel (375×548 upright), the typed label, its seat number first, sits in
  the widest free passage of the pose, at least 6 px from every key and
  gesture, 64 to 180 px wide, nearest the middle (`fente`, `lib/faces`).
  A centred slot was tried first and found nothing on a GameCube pad whose
  « La salle » gesture holds the middle. Across, the pad's box also spans
  the picture, so the label sits under « La salle ». With the row of
  START buttons, the label is on the player's START and nowhere else.
  (Corrected after the review below: the slot under « La salle » existed
  only in one of the three landscape layouts.)
- **Stick and Pro activity** (K34). The view reads `InputState.activite`
  (wired by the controllers track); the dead readers of `pressed` left in
  `lib/verification` and the tests that still proved the old rule are gone.
- **The half-height sheet gets the ▶.** Its grid keeps 16 px between
  columns and 2 px on the left, and entries shrink to 150 px so two columns
  still fit at 360 px.
- **A panel opened by a button scrolls into view** above the sticky foot,
  like a `<details>` (`aria-expanded` with `aria-controls`), which repairs
  « Copier le lien » after the merge of wave B1.
- `cadre-navigateur` joins the local gate at the owner's request; its red
  control gains a port and a seventh block against 97a2318.

**Amended 2026-11-24, after the review of « salle-suite ».** The frame,
not the page, decides where the player's seat can be read when the panel
does not carry the row of four START buttons (`geo.etiquette`,
`lib/cadre.ts`): the pad's slot upright, under « La salle » across, or at
the head of the band when the panel only shows its lamps. The review had
found neither panel nor label at 568×320, 667×375 and 740×360 on a
GameCube pad and at 932×430 on a Pro pad: the « tete » layout, which often
wins, had no label slot, and a panel under 224 px turns the row into
lamps where no seat is marked. `PANNEAU_RANGEE` (224 px) copies the 200 px
container query of `places.css` plus the held panel's 12 px edges; a test
reads both style sheets. The « tete » layout now takes the 28 px between
« La salle » and the left cluster, at the slot's height (24 px), 6 px from
both on the real pose. No picture size changes. Weighed: preferring
« tete-etiquette » for a player (up to 9 % of picture height on a
GameCube, at 780×360 and 812×375); writing the seat into « La salle »'s
label (already cut to « La … » at 667×375); dropping « nu » when it had no
band (a mutant showed a Pro pad at 640×360 falling to an 8 px wide
picture). The exception left: a landscape window under 370 px high whose
lamp-only panel has neither a band nor 28 px below the row, 2,179 of
424,080 cases in a sweep from 480 to 1,400 px, none of the phone sizes
tested; the frame does not shrink the picture for a label there. In the
held row, the places' help sentence (`.n3-places-role`) is read only to
screen readers: the rule that hid it still named `Seats`' sentence, and
« 2P » covered the player's name at 360 and 390 px.

**Amended 2026-11-24, end of the room's track: the first picture moves
nothing.** The site lead settled what waves B1 and B2 left open.

- **The desk panel is decided on the console's expected format.** At
  1440×900, the black arrival screen put the panel under the screen, and
  the first 4:3 picture moved it to the column, pushing its children down
  by 204 px (`colonne-stable`). The console manifest now gives each
  console a `format` (GameCube and Wii 4:3, Switch, Switch 2 and Xbox 360
  16:9), read by the page only (`formatAttendu`). The frame keeps a base
  from one computation to the next (`baseDuPanneau`): the expected format,
  posed as « remplir » since its real size is unknown, until the first
  natural layout change that finds a picture (window size or safe areas,
  mode, pose setting, column width, a panel opened or closed, Ctrl); the
  real picture after that. The first picture, a state, a seat given after
  it and the pad that follows the seat change nothing; a new console
  starts again from its format. The narrow mode's screen height follows
  the same base. Weighed, from the states workstream: the last format seen
  in the room (wrong for the first game of a session), and a panel
  independent of the format (it would cost a 4:3 picture its height, or
  leave a 16:9 one a fixed empty band). A 16:9 Wii game keeps the 4:3
  place until the next natural change; phones do not follow the base yet.
- **An arrival into a running game shows the game's rows.** With the panel
  held, the column still grew by 196 px at the first picture: sound, keys,
  clip and enlarge appeared only with a picture (`rangsDeLaColonne`). They
  now appear from the arrival when a game runs; a launch still hides them
  (C8).
- **Held in hand, « Touches et manettes » has its place** (`reglageTenu`,
  `Geometrie.reglage`). Upright, everything under the picture, which does
  not move unless less than 280 px would remain; across, a right-hand
  column of 42 % of the width, 300 to 520 px, the picture posed in the rest,
  like the desk widening its column for the panel (K24). The panel, the
  band and the pad are not mounted meanwhile; « La salle » and the bar give
  way across. Until then the panel lived in the enlarged sheet over the
  picture (`place-tenu`, which joins `reglage-navigateur`).
- **The pastille's places** are written in D29's amendment: the bar's slot
  on a phone, the panel on a desk, before « Toutes les touches ».
- **The band label has a rectangle**, which the menu avoids (D30's
  amendment).


### D40: The room's state leaves the picture, and its cover lifts on the first painted image, 2026-11-24

Context. Until this change, the room's state was said on the picture: a
banner over the last image, a curtain on arrival, the light-image offer at
the bottom of the image, the closing notice and the automatic light-image
notice at its top or in the notice pile. D37 and D39 rule that nothing passes
over a live picture. The owner's K20 ruling (24 November 2026) is: snow
replaces the picture of a cut connection; a STOPPED picture may be dimmed,
lifted on the very first new image; nothing ever on a live picture.

Decision. One pure model per render (`lib/etat-modele.ts`) picks ONE state
by priority (full frame, then cut, unreachable, restarting, closing soon,
display stopped, frozen, light image, light-image offer) and says it in three
pieces, each off the picture: a pastille (`#pastilleEtat`, in the notice
pile placed by the room, or tenu en main at the top of the right pad cluster
or in the bar, never on the picture: `lib/etat-place.ts`), a sheet (`#liaison`,
`#rough`, at the head of the column, or in the expanded sheet on a phone),
and the full frame of the cabinet (`#arrivee`) when there is no picture at
all. The column's Signaler row hides while the sheet carries Signaler (K25).
The words live in `lib/liaison-mots.ts`, including the loading sentences the
menus workstream asked for; Aïn's scene per state comes from
`lib/etat-scene.ts` through the room's arbiter, never `premiere-image` (K06).

The cover is a set of tokens on `:root[data-couverture]`
(`media/couverture.ts`): `plein` (the full frame; the game canvas is hidden,
not covered), `neige` (cut connection only, at the levels that have the snow
effect; the canvas is hidden and a noise canvas shows in its rectangle) and
`passee` (a stopped picture at 50 % opacity, at the sheet only, instantly,
because the room's guard refuses any animation that touches the canvas). The
paint loop calls `lever()` right after `this.painted += 1` (`media/video.ts`):
one addition and one comparison when nothing is set, and when something is,
the attribute goes in the same task as the drawing, before the browser renders
the frame. `armer(token, seen)` refuses when an image newer than the one the
state was decided on has already been painted: the snapshot records
`couverture.vues()` with the state (`couvertureVue`). A cover is armed once
per entry into a state, so a frame that lifts it is not covered again at the
next snapshot.

Proof. `etats.mjs premiere-image-coupe` counts each drawing on `#screen` as
it happens and checks, in a microtask before rendering, whether the full
frame still shows (1440x900, 390x844, reduced motion): green on this page,
red on main 03b21c0 (45 to 49 samples of a painted image under the curtain)
and red on a mutant without the `lever()` call (43 to 53).
`pastille-hors-image` measures the frozen-state pastille at + 4 px of the
image at four sizes: red on 03b21c0 at all four. Both join
`etats-navigateur-rouge`. `manette-garde` measures the real closing pastille
placed by `placeDeLaPastille` instead of a copy of the old notice.

Cost: +2 559 bytes brotli (281 760 to 284 319), within the 7 000 envelope;
Bobine stays in the bundle until `Booting.tsx` (menus) and `Ouverture.tsx`
(salon) stop importing it. Not done in this pass: the arrival on short
phones, the closed room's past-tense panel and evening column, the
"what your page sees" fold, the sound cues, and the bar pastille's own slot in
`BarreSalle` (today it covers the room name, which stays in the DOM).

Weighed: lifting the cover from React (up to 500 ms late, the measured
defect); a fade-out on the first image (a live picture under a fading layer);
a 400 ms dimming transition (refused by `vit-figee-immobile`, an animation on
the canvas); the sheet in the phone's band (measured at 390x844: the band
holds the pastille only, and the sheet's buttons fell under the touch pad);
a pastille on the picture when no band, free cluster or bar can hold it
(nowhere is better: the spoken line and the sheet behind "La salle" still
say the state).

Amended 2026-11-24, second pass. The closed room says when and why: the
watch (`media/veille.ts`) reads `fermee_depuis` and `fermee_pour` from
`/api/salles` (K37) and keeps the values of the first "closed" answer of the
series, so the minute said cannot change between probes rounded to the
second; with no time known, the title stays "est fermée" and no time is
made up. Under a lobby the closed screen also links to the play journal
(`/profil#parties`, D12). The frozen-image sheet folds what the page sees
(picture, sound, room, pad echo) under "Ce que ta page voit". Entering a
cut or unreachable state shakes the sheet and plays the error sound, both
gated by the base layer (level "tout", sounds off by default, never while
the game has focus); a sheet mounted later in the opened phone sheet does
not shake. Below 260 px of height the full frame tightens its spacing (at
320x568 it overflowed by 8 px), and the cost line carries `data-texte` so
Aïn does not sit on it. A sheet opened by the pastille gives the focus back
to the pastille on close, not to "La salle".

Proof, second pass: `pastille-mene-au-geste`, `gel-image-passee`,
`coupee-reseau`, `neige-coupee`, `arrivee-sans-image`, `arrivee-courte` and
`colonne-stable` in `etats.mjs`. Each was seen red on a mutant page built
for it, and four of them join the 03b21c0 block of
`etats-navigateur-rouge`. `colonne-stable` is red on this branch: the
command panel sits under the screen without a picture and moves into the
column on the first 4:3 picture at 1440x900 (`panneauAuBureau`, a room
file), pushing the column down 204 px; it was also red on 03b21c0, where the
diagnosis block grew by 22 px. Weight: 284 891 bytes brotli (+528 on the
first pass).

Amended 2026-11-24, third pass. The "coupure" effect (level "tout") is a
fourth cover token: when the full frame first appears in the arrival state,
250 ms of snow under the token "coupure", removed by its timer or lifted with
the rest by the first painted image. The state at the full frame's first
mount decides alone, so a room answering again after a failure never shows
it; nothing at "conseillé" or under reduced motion. A closed room keeps its
seats in the past tense: the command panel shows the four START buttons
unlit with the tag of whoever held each seat, without "toi", crown or mic,
disabled, the group named "Ils ont joué"; the page keeps the seats it saw
before the closing, since what the lobby publishes afterwards may no longer
say who played. Weighed: leaving the live seats (a closed room offered "Place
1, libre : la prendre"). Proof: `coupure-entree` in `etats.mjs`, red on the
page before, with three twins (conseillé, reduced motion, a real cut at
"tout"); `fermee-vraie` reads the panel before and after, the bench then
publishes the room without its players, and a mutant page that forgets the
earlier seats fails on "la salle fermée a perdu qui jouait". Weight: 285 293
bytes brotli (+402 on the second pass). `colonne-stable` stays red, for the
room's track to decide.

Amended 2026-11-24, fourth pass. A closed room's column says "Ce soir dans
la salle N": the game, and the people who were watching at the closing as
typed tags (`CeSoir`, `#ceSoir`), in place of "Ils regardent" and the role
block, which spoke in the present tense ("tu regardes"). The page keeps the
game and the watchers it saw before the closing, like the seats; someone who
arrives afterwards did not watch. The players stay on the panel, and the
link to the logbook stays on the screen, once: the plan put it in the column
too, which would have shown it twice. A fiche gesture that held the keyboard
focus no longer drops it on `<body>` when the fiche leaves (the picture
comes back, the state changes): the fiche checks, before its removal,
whether it holds the focus, and if the focus falls on the document the page
returns it to the game zone (`FicheEtat`, `onFocusPerdu`). A row the person
chose elsewhere keeps its focus. Proof: `fermee-vraie` reads the column
before (a watcher) and after (another person arrives after the closing),
red on the page before and on a wiring mutant without the memory;
`fiche-focus-rendu` in `focus.mjs`, red on the page before (focus on BODY),
with its twin; two new parts of `salle-telephone` (`arrivee-telephone`,
`pastille`: five states, nine sizes, 4:3 and 16:9, no common area with the
picture or any touch key), each red on a mutant made for it. The handheld
pastille still has no place in short portrait (390x664, 375x548), where
"La salle" lives in the touch pad: the driver reports it as "non posée", for
the room's track to decide. Weight: 285 540 bytes brotli (+247 on the third
pass).

Amended 2026-11-24, fifth pass (independent review, seven findings, each
replayed first). Aïn over the first painted image was not reproduced as
painted: the review read the render with a `ResizeObserver` created before
the mascot's, and the browser serves observers in creation order before it
paints. Traced callback by callback, the mascot's observer (`observateurDe`
in `mascotte/rendu.ts`) sees the full frame's plateau collapse when the
"plein" token is lifted and removes the sprite in the same rendering update;
an observer created after it sees nothing at 1440x900, 390x844 and under
reduced motion. No code change; `premiere-image-coupe` now records Aïn's
sprites over the canvas at + 4 px from an observer created after the
mascot's, requires Aïn on the plateau at the last render without a picture,
and is red on a mutant whose mascot no longer observes the plateau (21 to 25
renders). The pastille now carries the night régie: its background is the
cabinet's black in both themes, and by day its counter fell to 1.16:1
(`pastille-contraste`, text 4.5:1, border 3:1, both themes). In the phone's
bar it starts after Aïn's head (`BARRE_TETE_PX`, 50 px), the head being his
home on a phone; `salle-telephone` and `pastille-hors-image` measure the head.
It still covers the room and game names, which stay readable by screen
readers. The extinction starts from black: two black curtains from top and
bottom close on a light line, the line narrows to a point, 650 ms; the old
one opened on an almost white full screen. The full frame's text sits on a
solid plaque above the tube layers, which drew over the title. `extinction`
reads three screenshots with the effect paused at 0, 60 and 90 %, one play,
an untouched canvas, none on restart or at "sobre"; `calques-attente`
hit-tests every text piece with the layers made targetable, reads the
title's contrast by day and by night, and the vignette and roll at "tout"
(the base layer rates them "à doser", so not at "conseillé", unlike the
plan). `je-reste` clicks `#jeReste` and requires one "reste" byte at the
bench and the pastille gone, with a spectator twin; red on a wiring mutant
where "Je reste" does nothing. The etats logic left `App.tsx` for etats
files (`components/useEtatDeLaSalle.ts`, `lib/etat-place.ts`,
`lib/etat-modele.ts`, `components/PlacesAuPasse.tsx`); `Places.tsx`, its
test, `places.css` and `PLACES` are back to the integration branch. The
`App.tsx` change is one wiring commit, the last code commit, followed by the
page; history was not rewritten, because the negative controls read this
branch's pages by commit. Three touches to the people blocks stay in the
wiring and are requested from that track: the role block and "Ils
regardent" fall silent in a closed room, the seats switch to
`PlacesAuPasse`, and the corner line falls silent when a sheet already says
the state. `colonne-stable` stays red (`panneauAuBureau`, a room file that
`chantier/retro-salle-2` does not touch): this branch does not merge until
the room's track decides where the panel goes. Weight: 285 884 bytes brotli
(+344 on the fourth pass: +64 for the three screen fixes, +280 for the
extraction and the past-tense seats).

**Amended 2026-11-24, at the wave B2 integration: one loading sentence.**
Both this workstream and the menus workstream had written the spoken
loading sentence, from the same base. The merge keeps this entry's form
(`phraseDemarrage` in `lib/liaison-mots.ts`, `relance` as `"moi"`,
`{ nom }` or `null`) and carries in what menus measures: `habitude` (the
lobby's measured start habit, D05) and `seuilS` (the threshold the loading
screen crossed, `seuilLong`: the game's 90th percentile when measured,
20 s otherwise). Without them the spoken line said « depuis 20 s » while the
screen waited for the measured threshold. « d'habitude » is said only when
the habit is measured. The room passes `relance: canClose ? "moi" : boss ?
{ nom } : null`. Two menus tests, rewritten to these words, were red on this
entry's body alone (20 s instead of 35, no habit) before the merge.

**Amended 2026-11-25 (final review): the cover lifts on a canvas that has
the picture's format.** Lifting in the paint loop showed the canvas before
React had sized it for the picture: with no picture in the snapshot, `place`
gave a SQUARE, and the first live images were painted stretched in it (13 at
1440x900, 18 at 390x844) until the next snapshot. On `main`, the curtain hid
them. Three changes. `Screen` sizes the empty canvas on the console's
expected format (« remplir », no prescale) and writes which picture its box
is laid out for (`data-boite`, and `data-proportions` when only the aspect
counts). The paint loop lifts the cover only when that box fits the painted
picture (`couverture.boiteJuste`: the exact pixels for « entier » and
« origine », the aspect within 2 % for « remplir »); otherwise the lift
waits, retried right after the snapshot is re-read and on every tick, so a
still picture is not left covered. The session re-reads the snapshot as
soon as a new format is decoded. The same rule covers a « démarrage » cover
lifted on a game of another format. Rejected: keeping only the expected
format, since a GameCube image of 640x528 is 9 % away from 4:3. Proof:
`premiere-image-coupe` reads the rendered box of the canvas against its
pixels at each visible image (45, 43 and 49 off-format readings on the page
of 6e2559f, none after), and still faults a cover kept over a right box; the
lift waits one image, 15 to 17 ms, on the bench whose console announces
16:9 for a 4:3 stream.

### D41: The room's entry screens and the lobby's return address, 2026-11-24

Chantier « salon », first pass. The parts of the salon plan that the room page
and the proxy carry; the lobby's own pages (home, upload, logbook) follow in
the next pass and will extend this entry.

Decision:

- **One drawing for the antechamber.** The three drawings of 2026-09-13
  (`classique`, `cables`, `plan`), their switch on the page and the stored
  choice (`nel3ab:lobby`) are removed. The antechamber is the room's cabinet
  as the lobby's home will show it: console, game, who chooses, who watches,
  then a control panel of four START places. A taken place carries its
  player's typed label at the seat colour; a free one is a button that takes
  it. The first free place is the only filled button, « Prendre la place N »;
  a full room gives the filled button to « Regarder la partie ». A place held
  without a name (`held` true) is not free.
- **A precise place in the address.** `?entrer=jouer&place=N`, N from 1 to 4
  (`lib/entree.ts`), enters to play and asks for THAT place. The worker first
  gives the first free place; once the page holds it, it takes N with
  `session.input.take` if the room still says N is free, then removes `place`
  from the address so a reload does not ask again. `take` displaces whoever
  holds a place, hence the check; the polite `prefer=N` the worker already
  reads would avoid the brief first place, but needs a change in
  `media/input.ts`, which belongs to the manettes chantier.
- **« Qui joue ? » mounts the name field of the personnes chantier**
  (`ChampNom`, `useNom`, K03): a visible label, an always-active button that
  refuses an empty name with its reason.
- **The proxy's redirect names the room (K39).** A closed room sends
  `/?salle=fermee&n=N` for rooms 1 to 3, one line per room like the
  `handle_path` blocks above it; the old redirect stays for a room path that
  names none. A real Caddy serves the installed blocks in
  `control/tests/test_caddyfile.py`, the room ports replaced by a closed one.
  The file on the machine changes only when the owner installs it, so
  `deploy-check` diverges until then.

Consequence: CSS class names of independently owned sheets can collide. The
antechamber's `.n3-borne` was also the room frame's cabinet (`cadre.css`,
`display: none` outside the « borne » effect) and hid the whole cabinet in
Chrome while every jsdom test passed. The antechamber's classes now live under
`n3-avant`, a test refuses any other sheet declaring one, and the browser step
hit-tests the centre of each place.

#### D41, second pass, 2026-11-24: the lobby's own pages

- **One built bundle for the lobby (K17).** The three lobby pages stay
  hand-written HTML served by Python. What they need from `front/` arrives
  as one IIFE, `retro/ain.js`, built by `just ain-salon` from
  `front/src/salon/paquet.ts`: Aïn (`mascotte/salon.ts`, D46) and the socle's
  arcade gestures (`surStart`, `surInactivite`, `initiales`), the test card's
  layers, the curved-screen filter and the pixel pointer, under
  `nel3abSalon`. `retro.py` inserts it through `<!--RETRO:AIN-->` in a
  classic script and refuses a bundle containing a script end tag (`<`
  followed by `/script`). Each page has
  one `data-hote="logo"` around the static logo, hidden once Aïn is painted.
  Weight: 16 222 brotli bytes before, 18 170 after; the lobby loads it apart
  from the room page, which stays at 279 903.
- **The home page is a row of cabinets.** One cabinet per room that is not
  closed: cover or drawn cartridge, game, who chooses and who watches as
  typed labels, four START places. A free place links to
  `?entrer=jouer&place=K`; the advised place is the only filled button and
  the headline names it. A restarting or silent room keeps its cabinet,
  dashed, with no button; only a closed slot offers « Ouvrir la salle N »
  (`POST {numero}`, D17). The gauge is removed. At zero rooms the socle's test
  card fills the row, « Ouvrir une salle » is the only filled button, and
  Enter or a pad's Start opens a room, at zero rooms only. After opening, the
  page stays: the room arrives in the row. Two missed polls freeze the list
  and say its time. `?salle=fermee&n=N` (K39) says what happened to room N.
- **The logbook is a high-score table** grouped by evening (start minus six
  hours), with the D44 companions, the duration as `HH:MM:SS` and the named
  save. The name changes in a modal dialog on the page (`PUT /api/me`).
- **Covers are deposited at the upload page** by the administrator, through
  the D45 routes (`PUT`/`DELETE /api/catalogue/art/{cle}`).
- **Bobine leaves the lobby**: `bobine.py`, its copies and their tests.

Consequence: a jsdom run of the real page proves what the page writes, not
what it draws. `salon-navigateur` serves the assembled pages to Chrome with
simulated APIs and found two defects jsdom passed (a 31 px logo link, a
credit line 37 px wider than a 320 px phone). Its negative control imports
older `control/` trees with `python -S`, because the editable install would
otherwise shadow the archive.

#### D41, third pass, 2026-11-24: the opening, the antechamber's Aïn, the upload shelf

- **The opening draws the room before it arrives.** While the identity and
  the pad settings are pending, `Ouverture` renders the room's rectangles
  from the same geometry (`useGeometrie`, state « connexion », the stored
  column width): the black screen, the panel with four dashed START places,
  the column with « Salle N » and « On ouvre la salle N… », and Aïn's house
  where the room's corner will be, its status line's height reserved. It
  follows the theme (the forced night régie and Bobine are gone); the screen
  stays black. At eight seconds: « nel3ab ne répond pas encore. », a count
  outside the announced region, « Réessayer » as the only filled button, and
  « Entrer en tant que [nom gardé] » or « Entrer quand même ». Aïn plays
  « attente » once at that limit, nothing before or after. In hand, the
  column takes the largest free band around the screen, without a house.
  `front/index.html` carries the same skeleton for the frames before the
  script, with a small classic script that writes the room number and the
  stored column width; the worker hashes every inline script (`script_policy`).
  The skeleton carries none of the room's identifiers (`#side`, `#panneau`):
  a driver waiting for them still waits for the real room.
- **Aïn in the antechamber.** The header logo is his house (`data-hote="logo"`).
  A seat that frees plays « depart » to its START, a seat taken by someone
  else « arrivee »; the first state received plays nothing (`lib/arrivees`).
  Each place carries `start-N`, the panel its floor at its bottom edge, and
  two passage marks to the left of the card route him around « Changer ton
  nom ». Entering, at a place or to watch, goes through the « entrer-salle »
  transition (K13), played on the antechamber only: on the whole page, its
  second half filtered the room mounted in the middle, screen included.
  Amendment to K13: the mosaic yields to the fade there. In headless Chrome
  it delayed the room's first picture by 800 ms (1 295 ms after the seat was
  taken instead of 460, four runs per side, 2026-11-24), while the tiles
  (485 ms) and the fade (483 ms) cost nothing. Without animation the gesture
  leaves at once.
- **The home page's attention loop** lives in the lobby bundle
  (`salon/attention.ts`, `nel3abSalon.surAttention`): « attente » at 2.5 s,
  then every 6 s, three rounds, then « dort ». A skipped round (hidden tab)
  counts, a gesture stops it (hovering is not one), reduced motion never arms
  it. Bundle: 18 304 brotli bytes.
- **The upload page shows the library as a shelf,** above the drop zone: one
  box or cartridge per catalogue game, a free slot first (`place-libre`), the
  board and the floor under it (`etagere-haut`, `etagere-bas`), and the pile
  of uploads not yet stored. Below the zone, the box of the « depot » scene
  crossed the zone's words on its way up and the scene fell back to its key
  pose; above it, the scene plays complete.

Weight of the room page: 279 903 brotli bytes before this pass, 281 661
after (opening skeleton +1 314, antechamber +444 with its transition fix).

Consequence: three checks found what the unit tests passed. `(pointer: fine)`
is not declared by headless Chrome, so the static skeleton's column fell under
the screen (`ouverture-statique`); the skeleton's house sat 44 px higher than
the room's corner until the status line's height was reserved
(`ouverture-sans-saut`); Aïn's complete departure touched « Changer ton nom »
until two passage marks were added (`avant-salle-ain`, whose mutant without
them fails on `#rename`).

#### D41, fourth pass, 2026-11-24: one header, the upload page in words, Aïn's single house

- **One header for the three lobby pages,** placed by `retro.py`: the mark
  `<!--RETRO:BANDEAU /chemin-->` puts `retro/bandeau.html` (logo, the three
  pages, « Tu es », and the script that fills them) and marks the page's own
  link `aria-current`, visible even without the right; `/*__SALON__*/` puts
  `retro/salon.css` (the header's rules and the typed label). Copied into each
  page until then, it had drifted: the upload page had neither « Tu es » nor
  « Changer ton nom », and its « Ton carnet » link stayed hidden from
  everyone, since nothing showed it. On the logbook page the header's link
  opens the rename dialog in place, and the header follows the new name
  (`nel3abBandeau.nom`). An unknown path in the mark raises at start-up.
- **The upload page drops the player colours and the stamps** (plan salon,
  salon-importer#4, #5, #7, #8). The zone says « Pose tes fichiers ici, ou »
  with « Choisir des fichiers » as the only filled button at rest, and
  « Lâche-les : ils se rangent dès qu'ils sont lus. » under a drag. A card
  has no ESTIMATION label: a sentence says where an upload stopped and how to
  resume, or, as an alert, what failed and how to repair (`phraseEnvoi`). The
  console the server recognised is a typed label whose edge carries the
  outcome. Who may upload: « Peuvent déposer » and « Ne peuvent pas », a
  typed label per person, a sentence instead of the TAILNET or DÉJÀ VENU chips
  (`phraseDe`), « Donner le droit » or « Retirer le droit » (`boutonDe`); the
  colour drawn from the address (`priseDe`) is gone. A game stored during the
  visit glides from the top of the pile to its slot in the shelf, 900 ms,
  `transform` only; with reduced motion, or without a pile, it appears in
  150 ms by `opacity`. A verification seen from the page counts as followed,
  even when it began before the page loaded.
- **« Qui joue ? » makes its logo Aïn's house,** at rest, as the antechamber
  does (entree-nom#3, translated for Aïn): no scene while a name is typed.
- **The home page's row enters once** (salon-accueil#15): nothing moves on
  the first render; when the row replaces the « Hors antenne » card after a
  room answers, it fades in over 250 ms, `opacity` only, and not at all with
  reduced motion.
- **Not done, by choice: Aïn lying beside the logbook table** (salon-profil#3).
  The plan wrote it for Quatrou. The logbook page already has Aïn's house in
  its header; a second host would paint a second Aïn on the same page, against
  the owner's ruling that he lives in the logo and leaves it for a scene. The
  « range » scene already takes him to the table. To be confirmed by the owner.
- **Not done: Aïn asleep on the upload pile.** The « dort » scene ends in his
  house; sleeping on the pile's anchor needs a scene variant in
  `front/src/mascotte/scenes-ain.ts`, which belongs to the mascot's work.

New browser checks: `salon-navigateur` gains `depot-zone`, `trousseau`,
`depot-glisse`, `demo`, `courbure` and `rangee-entre`, and its `entete` and
`changer-nom` cover the three pages; `parcours-navigateur` gains `salle-pleine-avant-salle`
(the bench now holds all four seats). `demo` advances Chrome's clock by 31 s
of virtual time (`Emulation.setVirtualTimePolicy`) and then pauses it: the
« advance » policy without a budget kept running between the driver's
gestures. Each is red on the page it replaces, in the `-rouge` recipes.

Weight of the room page: 281 661 brotli bytes before this pass, 281 607
after; the lobby bundle is unchanged.

#### D41, fifth pass, 2026-11-24: the lobby's words come from `mots.ts`

- **The words of the three lobby pages live in `front/src/lib/mots.ts`,**
  in flat tables (`SALON_ENTETE`, `SALON_COMMUN`, `SALON_ACCUEIL`,
  `SALON_DEPOT`, `SALON_CARNET`), so that the charter's guard reads them:
  it only reads strings placed directly in a capitalised constant. A
  sentence with holes is a template, `"Salle {n}, éteinte."`.
  `motsDuSalon()` flattens them into `groupe.cle` keys; it is a function so
  that the room bundle, which never calls it, drops the tables.
- **Delivery mirrors the other copies.** `salon-retro.test.ts` writes and
  compares `retro/mots.json`. `retro.py` requires `<!--RETRO:MOTS-->` in each
  page's head and puts there `retro/mots.js` with the table, which defines
  `nel3abMots(cle, trous)` (unknown key or missing hole throws) and
  `nel3abMots.de(nom)` (elision, checked against `test/elisions.json`). A
  fixed text is `<!--MOT:groupe.cle-->`, replaced HTML-escaped; a template in
  a mark is refused. Every quoted `groupe.cle` in a page's scripts must exist,
  or the lobby fails at start-up; the upload module, placed after assembly,
  is checked by `importer.py` at the same start-up. Its Node tests install
  the same table first (`control/tests/imports/mots_du_salon.mjs`).
- **The charter applied.** « salon » leaves the visible words
  (« l'administrateur de nel3ab », « a déjà un nom ici », « redémarre
  nel3ab »); the home page says `SANS_REPONSE`; the logbook says « ma
  sauvegarde » and elides « la sauvegarde d'Ami »; the upload card's
  buttons start with a capital (Pause, Annuler, Reprendre, Retirer).
  Lexicon gestures are written by reference (`ENTREES.regarder`,
  `SAUVEGARDES`), and the templates that repeat a room function
  (`prendreLaPlace`, `PLACES.aQuelquun`, `chefChoisit`, `pastille`) are
  compared with it.
- **Kept in the upload module, by rule:** the estimate's evidence strings
  (« « HEAD » à 0x100 »), which are byte offsets read in the file, and the
  error messages of a chunk upload that `envoyer` always catches.

Guards: `control/tests/test_mots_salon.py` (marks, keys, holes, dead words,
fixed texts and sentences written in a page, capitalised buttons); on the
sources before this pass it finds 55 fixed texts and 133 sentences.
`salon-navigateur` gains `start` (Enter and a pad's Start at zero rooms, one
request per press), `retour`, `annonce`, `credit` and `carnet-range`; four
are red on 2a98279, and `annonce`, older than every reference page, is red on
a mutant that silences the line.

Weight of the room page: 281 607 brotli bytes before this pass, 281 539
after (minifier only); the lobby bundle is unchanged.

#### D41, review fixes, 2026-11-24: the logo link's name, and a START keeps its focus

- **The header logo link names itself.** On the three lobby pages the logo
  is a link to `/`. Once Aïn is painted, the static logo (`role=img`,
  « nel3ab ») is `display:none` and Aïn's canvas is `aria-hidden`, so the
  link had no accessible name (WCAG 2.4.4 and 4.1.2). It now carries
  `aria-label="<!--MOT:entete.logo-->"`, « nel3ab, les salles », from
  `SALON_ENTETE.logo` in `mots.ts`. A name that must hold is set on the
  element, not drawn from content that can be hidden.
- **`remplirStarts` updates each START in place,** port by port (ring,
  word, name tag, `href`, `data-plein`, `data-ancre`, `aria-label`).
  Rebuilding all four whenever one place or the advised place changed
  dropped a keyboard user's focus to `body`. Only a place that turns from
  free to taken, or back, changes node, because a link becomes a tag.

Guards: `test_accueil.py` marks the focused node with a witness and requires
the same node after the poll (red before the fix and on a mutant that puts
`replaceChildren` back; twin: the focused place itself is taken).
`salon-navigateur` gains `start-focus` and reads the link's name in Chrome's
accessibility tree in `ain-logo`; both are red on 323aa52.

Weight of the room page: 281 539 brotli bytes, byte-identical; only its
stamp changes, since `mots.ts` is an input.


### D42: Touches et manettes: one lesson machine for both frames, flat drawings coloured by seat, 2026-11-23

**Status:** four passes of the `manettes` work site, on
`chantier/retro-manettes`. The panel that replaces the two modal dialogs is
mounted in the column at the fourth; this entry will grow with it.

**The on-demand module is not taken (K38).** The plan proposed a second
artefact, `/reglage.js`, served by the worker and loaded on first opening, to
keep the room page under its 300 000-byte budget. The owner declined it: the
page stays one file (D13 unchanged), and the panel will live in the page,
measured at every pass. After this pass the page weighs 250 627 bytes brotli
(+1 191 on `integration/retro`).

**A passed command keeps its previous binding.** `Lesson.skip()` recorded
nothing and the end of a lesson replaced the whole profile with the answers
alone; since `readPad` does not fall back to the standard layout once a
profile exists, skipping B to keep it erased it. The lesson now lists its
passed steps and `learned(previous)` gives each one the stored profile's
entry, or the standard layout for a standard pad without a profile. An
adapter never configured keeps them unset. A lesson where everything was
passed writes nothing. One exception, found while writing the Pro test: an
input taken by an answer leaves the passed command that held it (answering
A on b3 with Y passed and standard on b3 made b3 press A and Y). The lesson is
a new plan of the pad, and an input does one thing, as a keyboard key already
does (`bindKey`). Weighed: keeping both (the capture's behaviour) leaves a
silent double press; dropping all passed commands (the old behaviour) is
the defect.

**An unplugged pad suspends a lesson instead of cancelling it.** Nothing is
written; the lesson, its answers and its passed steps wait under the pad's
identifier, and only the same pad resumes, with a rest sample taken at the
click. A different pad would learn the rest of a different model.

**One step machine for both frames.** `Pas<K>` (`media/lesson.ts`) holds the
rest taken once, the wait for release, the refusal of a button for a stick
step, the passed list and the resume; `Lesson` writes a GameCube profile and
`LeconPro` a `SwitchDevice`. The Pro lesson has 20 steps, not 24: a
`SwitchDevice` keeps one signed axis per stick axis, so asking « left » after
« right » would overwrite the same entry. The sign comes from the push, as
for Dolphin.

**Lesson events leave the loop outside React.** The React snapshot is read
twice a second (rule 8), too slow for the step marks to come. `surReglage`
and `surLecon` deliver `etape`, `recu` (with the input named as the right-hand
drawing names it), `relache`, `fin`, `suspendu` and, once per page load,
`premiere-manette`. A subscriber that throws cannot stop the input loop.

**The snapshot says what the sent frame presses (K34).** `InputState.activite`
holds the commands the frame can carry and those it carries now, for the
Dolphin frame and the Pro frame, read from what was SENT: a menu or a lesson
sends a neutral frame, and nothing lights then.

**Flat drawings, pressed in the seat's colour.** The controller drawings lose
their volume (gradients, sheen, rim, inner shadow, drop shadow, filters, the
card around them): one flat colour per material from the manettes section of
`regie.css`, the shell at the exact middle of its former gradient, and a
crisp outline in the theme's ink (the one thing that follows the theme). A
pressed piece takes the page's seat colour, the player shade of the other
lightness than the keys, with an object white or black ring of the other
lightness than the shell. One of the two holds 3:1 against the key, its well
and the shell for ten plans and four seats (`lib/manettes-couleurs.test.ts`);
on the purple GameCube the fill alone falls to 1.36:1 and the ring carries
it. Without a seat (spectator, preview) the press is a neutral object colour,
never a player's. A trigger drawn behind the shell is seen against the page,
so its ring takes the theme's ink: `just banc-visuel`, now run for every seat
in both themes, found the GameCube triggers at 1.07:1 by day before that.

**Second pass: the panel, not yet mounted.** `front/src/manettes/` holds the
single panel that replaces `Bindings` and `SwitchBindings`: a region, not a
modal dialog, opened by one entry (`ouvrirReglage(onglet)`, K05) and hosted
by `HoteReglage`, which returns focus to the opener or to a fallback the room
gives when the opener left with the column rows. One "Fermer"; a real tab
list (arrows, Home, End; inert during a lesson); Escape cancels a capture
before it closes. Both frames share the lesson view, the end count and the
resume after an unplug; the Pro frame paints its two drawings in two roots
(`paintPro`), because both name their sticks `a0` and `a2`. Lesson marks are
set by the input loop's events, outside React (`marques.ts`: frame, wider at
4 s, arrow at 8 s, then nothing; corners on the pressed piece for 650 ms; the
next step cuts the running sequence, D5). Drawing inscriptions keep a 9 px
rendered floor or hide (`inscriptions.ts`, Anybody kept, D4). The `fier`
scene goes through the room's arbiter only when the room is live and the
lesson retained something; a pad arriving plays nothing (K09). Placement is
pure for now: `placeDuReglage` (column at a desk, below when narrow or held
upright, right when held sideways, tablets included) and `largeurPanneau`
(46 % of the window, 560 to 700 px, K24); the touch pad is not mounted while
the panel is open. The wiring in `App.tsx` stays the branch's last commit.
The page weighs 251 536 bytes brotli; a trial build that adds the panel
without removing anything weighs 256 998, so the panel costs about 5 460
bytes before the old dialogs and their `index.css` rules leave.

**Third pass: marks on pixel corners, held rows, still unmounted.** Every
drawn piece now carries its own pixel corners and stepped arrow, hidden by
the stylesheet and shown for the chosen piece, the awaited command and the
lesson marks; the felt rings are gone, and pieces left the tab order (the
list acts, the drawing shows; a mouse click still picks the row). A pressed
piece is joined to the awaited command by a dotted line in a layer over both
`svg`. A held command marks its table row (`data-tenu`, a square in the seat
colour) through a `MutationObserver` on the game drawing; to keep that cheap,
the paint loops write `data-lit` and stick transforms only when they change.
The panel also says the first pad seen while open (no scene, K09), draws an
absent pad as a dithered silhouette, offers "Annuler" after deleting a
profile (`InputStream.rendreKeys`, `SwitchInput.rendre`, neither overwriting
a name taken meanwhile), says a copy waiting for the service with "Réessayer
maintenant", shows the Pro numbers through the bench, and takes a state band
from the room (its action then holds the only filled button). Menu sounds
follow the loop's events: a coin for a retained answer, a low tone on unplug.
The page weighs 251 754 bytes brotli; the trial build with the panel weighs
258 610, so the panel costs about 6 860 bytes before the removals.

**Fourth pass: mounted in the column.** The one `App.tsx` wiring commit
replaces the `bindings` state with `useReglage`: the menu entry, "Changer" of
the key view and a new "Toutes les touches" button at the end of the command
panel all call `ouvrirReglage`, through a room helper that closes the modal
menu (it would make the column inert) and opens the enlarged sheet when the
room is held in hand. `HoteReglage` is the column's view; the frame gets
`largeurPanneau` and the column takes the frame's width while the panel is
open. The key view now reads `InputState.activite` for both frames (K34).
The old dialogs only host the multi-player preparation until the menus work
site moves it to the column, so nothing of their weight is removed yet: the
page weighs 258 978 bytes brotli (+7 224). `reglage-navigateur` proves the
placement at desk and narrow sizes, the entries and focus, the Pro activity
and a lesson on a simulated pad; its red twin runs on 9fb659e. Held in hand,
the panel still lives in the enlarged sheet, which covers the picture: the
place under the picture (portrait) and right of it (landscape) needs the
room frame geometry, which belongs to the `salle` work site. The
`place-tenu` step measures it and stays red, outside the gate.
After the wiring commit, without touching `App.tsx` again: the lesson
marks step only under `.fx-paliers` (full level); the step title shows
"03/16" in display digits that roll at the full level (the socle's
`chiffres` and `compteur`); a refused Pro file plays the socle's low tone;
the device row carries the pixel pad icon; and every clickable piece of
the game drawing gets an invisible hit zone aiming at 24 px rendered,
never reaching into a neighbour (`zones.ts`), while a coarse pointer gets
no clickable drawing at all. `padmap-visuel.mjs` serves its preview through
`vite.planche.config.ts`, which has no relay to the room's ports. The page
weighs 259 484 bytes brotli.

**Fifth pass: named colours and a pressed state that holds twice.** The
plans name their key colours (D3 of the plan): a part's `tint` and `ink`
are of type `Couleur`, `var(--manette-<name>)`, so a literal value does not
compile, and the 29 values live in `regie.css` (the unused `TINTS` and
`--manette-teinte-*` are gone). Reading every tinted key exposed pressed
states at 2.3 to 2.7:1, and a first fix that held against the key failed
`banc-visuel.mjs`, which measures the pressed key against its well, shell
or the page. Both thresholds are now one test
(`lib/manettes-couleurs.test.ts`): every part of every plan, with and
without a seat, in both themes, at 3:1 against the key and against its
surroundings, following how `padmap.css` draws it (a flush part has no
ring; a trigger behind the shell takes the theme ink unless it declares
its own). Three keys get `appui: "clair"`: the seat's light tint with a
dark ring, the only pair that holds against a mid tint inside dark
surroundings. Without a seat, the GameCube press becomes a dark object
green with the light ring, and the shared violet is lighter (#8b7cf0).
The callouts "viser" and "secouer" move off the Wiimote's edge and arcs.
The preview becomes the controller planche (two groups, three sizes,
inscription counts, contrast computed by Chrome in the shown theme, 44 px
toggles), checked by `padmap-qc.mjs` with a contrast twin that must fail
on the Xbox alone. At the full level the lesson's end sentence types
itself out through the socle's `annoncerLettres`, and a refused Pro gesture
shakes its notice. The page weighs 260 043 bytes brotli.

**Sixth pass: the part being changed stays on screen.** Changing a row near
the bottom of the table scrolled the drawings out of view (the framed part
measured at -442 px at 1280 × 720). While that part is not wholly visible,
an `IntersectionObserver` on it (`useHorsDeVue`, `manettes/reglage/
Vignette.tsx`) mounts a 64 px thumbnail in the row: the same plan with a
viewBox cropped around the part (`PadMapView recadrer`), clipped to its box
because the drawings let their outline overflow, laid beside the
instruction, and the row kept in view. Without the observer (jsdom, an old
browser) nothing is mounted and the drawing stays the reference. The
`changer-visible` step of `reglage.mjs` proves it at 1280 × 720 and
390 × 844, fails on the previous page (e62f583), and its twin at
1440 × 900 refuses a thumbnail while the drawing is visible. In the Pro
frame, a stick direction (`lx+`) now frames its stick (`pieceDe`), as the
lesson marks already did. `salle-telephone.mjs` measures the panel itself
through `bindings-preview.html?reglage` instead of the dialogs it replaced
outside a preparation, and found three 19 to 24 px controls, now 44 px. A
refused keyboard publication sounds and shakes like a refused Pro gesture.
The page weighs 260 609 bytes brotli.

**The bench paints itself.** "Les nombres de ta manette" read 0.00 for
every button since `main`: `paintWiring` filled the bench on the root of the
two drawings, and the bench lives beside that root in its own `<details>`.
`Bench` now takes `lire()` (the raw gamepad, or `SwitchInput.pad`) and runs
its own frame loop, painting only while its `<details>` is open; `paintWiring`
no longer calls `paintBench`. A button gauge starts from its learned rest
(`restsOf`, now exported from `lib/wiring.ts`), marked by a line and
"repos 0,62"; without a known rest it follows the value. The stamp is an
`afficheur` (`retro/chiffres.ts`) written without rolling, since it changes
every frame. A non-standard adapter opens its numbers (changement 21).
`nombres.test.tsx` failed first on "0.00"; the `nombres` step of
`reglage.mjs` reads 0.65 and the stamp in the built page, and fails on
842e4c9. The page weighs 261 069 bytes brotli.

**The review of 24 November: four findings.** An independent review found
that an answer never showed its marks: the input loop emits `recu` and the
next `etape` in the same call, and the step cut every mark before a frame
was painted. D5 of the plan is amended: the next step cuts the previous
step's marks (frame, wider frame, arrow), not the answer that closed it.
`marques.ts` now runs two sequences: a new answer cuts the previous one, the
end lets the last answer finish, an unplug cuts both. The line goes to the
command the answer names, so "Changer" draws it too, and a stick answer
(`a1-`) finds the stick drawn on the right (`a0`). The tests subscribe to
the real `InputStream` and `SwitchInput`. Second, "Régler pas à pas" and
"Commencer" disappear at their own click and left focus on the document,
where the panel's Escape never arrived: the invite now takes focus on
"Commencer" and cancels alone on Escape, a starting step focuses its title,
and a block that leaves holding focus hands it to "Reprendre", the first
skipped command or "Régler pas à pas", never taking it back from outside the
panel. The panel reads "busy" when the key arrives, since the Pro frame
changes without rendering it. Third, the keyboard profiles and the Pro
frame's notices were written outside `lib/mots.ts`; a rule in
`mots.test.ts` now refuses any sentence under `manettes/` and in
`media/switch.ts`. Fourth, held in hand the panel still covers the live
picture inside the enlarged sheet. Its place needs a slot from
`lib/cadre.ts`, owned by the `salle` work site: below the picture held
upright, right of a narrowed picture held sideways. Only the two comments
that claimed otherwise are corrected here, and `place-tenu` stays red outside
the gate. `reglage.mjs` gains `marques` (read on every frame) and
`focus-pas` (keyboard only), both red on 9b1c8e8. The page weighs 261 286
bytes brotli.

**The end of the work site (24 November, evening).** On
`chantier/retro-fin-manettes`, from `integration/retro` (928bd03). The old
dialogs `Bindings.tsx` and `SwitchBindings.tsx` are removed with their
tests, `usePreparationPro` (the Pro half of the preparation they hosted) and
38 dead classes of `index.css`, all named by `classes.test.ts`, which now
also reads `padmap.css` and `reglage.css`. The preparation is one block for
every console (`Preparation`, menus): its Pro launch sends the Pro pad
(device 4) in one gesture, tested on the block and in `parcours-navigateur`
(`preparation-x360`). Your typed label (D7 of the plan) sits in the legend
of "Ta manette": the seat number in its ink and the `Etiquette` ribbon,
beside the drawing, never on the shell, nothing for a spectator.
"Touches et manettes" has its own row at the head of the column, right
under "Signaler", which stays first (K25; since D61, Signaler is last and this
row first), for whoever holds a seat, and an
entry in the room sheet at mid height when its row fits (the sheet never
scrolls; at 375 × 667 during a game a fourth row would, and the entry stays
in the whole room). Held in hand, the panel no longer lives in the enlarged
sheet over the picture (review finding 4): the frame sets
`Geometrie.reglage`, below the picture held upright down to the safe-area
bottom, at the right held sideways (380 px at most, half at most), and the
room mounts it there; a pad-only page (removed by D47) has no picture to spare and no such
rectangle, so the enlarged sheet still carries it there (`manette-seule`,
red on 672dcb6). `placeDuReglage`, a rule nothing read, is gone.
`place-tenu` enters the gate with `rang`, `etiquette` and
`feuille-reglage`; all four fail on their defect on 928bd03. The page
weighs 278 234 bytes brotli (−1 413 on 928bd03).

#### D42 addendum, 2026-11-25: one held place for the panel, the room's

The end-of-track work of the room (dc7f232) and of the controls (29f1486)
each wrote the held place of the panel, from the same decision and the
same base. Two rules cannot both hold, and `lib/cadre.ts` belongs to the
room work site (the partition of the retro theme; D39, amended at the end
of the room's track, describes the kept rule): the final integration keeps
`reglageTenu` and `REGLAGE_TENU`, and drops `REGLAGE_TENU_MIN` and
`REGLAGE_TENU_LARGEUR`. The numbers in the paragraph above change
accordingly. Upright, the picture shrinks only to leave the panel 280 px,
not 240. Sideways, the panel takes 42 % of the width between 300 and
520 px, not 380 px at most and half at most. A pad-only page (removed by D47) receives the
same place under the bar, where its pad is not mounted during the panel,
instead of the enlarged sheet: the frame gives one rule to every held
page, and `manette-seule` only asks that the panel be visible, which both
rules satisfy. The controls keep what is theirs: the column row, the sheet
entry, the label, `reglage.mjs` and its red pages. `reglage-place.test.ts`
now reads `REGLAGE_TENU`; four mutants of `reglageTenu` (the picture keeping
the whole width sideways, the picture not shrinking, the panel 20 px
higher, a pad-only page without a place, until D47) each fail their test. One
`.n3-reglage-tenu` rule remains, in `telephone.css` with the room's other
held places: the copy in `reglage.css` loaded only with the panel's module.

### D43: The worker publishes the milestones of its start, 2026-11-23

The loading screen said « the game started in the room » by guessing: the page
only knows what it paints, and the lobby only knows that the worker accepted a
launch. The worker knows each milestone and did not publish them (plan
« donnees », lot 2).

Decision:

- **`/roms` gains three fields, added when the route is served**, not by the
  library (`nel3ab_transport::browser::jalons`): `depuis_ms`, the wall-clock
  time this worker started its game or menu; `moteur: "lance"` once Dolphin's
  session or an external room's adapter has started; `image_ms`, the wall-clock
  time of the first video packet OFFERED by `BrowserServer::send`, set once by
  a compare-and-swap. A milestone not reached is absent, never `false` or `0`.
  The library's reference strings are unchanged, `mark_idle` keeps the
  milestones since they are not stored in the catalogue, and the frame path
  pays one relaxed atomic load per packet. Adapter rooms (Switch, Xbox 360)
  send their frames through the same `send` (`ingress.rs`), so they are
  covered.
- **Wall clock, on purpose.** The lobby compares these times with its own
  wall-clock launch time on the same machine; the worker's monotonic clock
  means nothing outside its process.
- **`Room.partie {lance, image, depuis_s}`** reads them. A worker that predates
  these fields gives three `None`, never « not started »; a worker that does
  not answer (it is restarting) gives `partie = None` even though the previous
  library stays displayed, because the old game's milestones would claim an
  image for a game that no longer runs.
- **What `image` proves.** A packet left the worker, not that a page painted
  it (rule « A game's frame counter does not prove the picture players see »):
  the sentence is « the room is sending the picture », and the page keeps its
  own count of painted frames.
- **The usual startup time of each game is measured, not assumed (D05).**
  `nel3ab_control.demarrages` starts a clock when the worker accepts a launch
  (`RoomController.lance`, the single entry both socket paths now call) and
  stops it on the first `image_ms` of a NEW worker (`depuis_ms` after the
  launch) running that key. Both ends are wall-clock times on the same machine,
  so the result does not depend on the one-second polling. One JSON line per
  start, with no person in it, in `NEL3AB_DEMARRAGES_FILE` (overridden by the
  autouse test fixture). `Game.demarrage {mediane_s, p90_s, n}` covers the last
  twenty successful starts of that key, and only from five: below that the page
  keeps its constants and does not say « usually ». A launch that comes back
  on another game or on the menu, or without an image after ten minutes, is an
  « abandon » line, never counted; an impossible duration is not written. The
  lobby reads at most the last 4 MiB of that file, from its end: the most
  recent starts are the ones that count. Each line is written to its last byte
  (`write(2)` may write less than it is given), and a line that a full disk or
  a stopped lobby left without its newline gets one before the next, the same
  guard as the play journal: otherwise the next measurement would be glued to
  it and lost with it.
- **« I'm staying » is one byte on the pad socket (D16).** `Reste` (tag `0xE1`,
  next to the echo's `0xE0`, a length no other message of that channel has)
  stamps the seat's last gesture like a non-neutral frame, so the inactivity
  close and the absent-owner rule both see it, and puts nothing in the
  emulator's input. An unknown single byte is ignored and the socket stays
  open (before, any one-byte message reached the pad decoder and closed it). A
  spectator has no pad socket, hence no button. The page method `reste()` in
  `media/input.ts` waits for the controllers track to merge (K34).

**Amended 2026-11-24: the page sends it.** `InputStream.reste()` is in
`media/input.ts` since the controllers track merged into
`integration/retro`. It sends `Reste::TAG` alone on the seat's socket and
returns false without a seat or on a closed socket, so a screen never says
« kept » when nothing left. No screen calls it yet: the closing notice
belongs to the states track.


### D44: The shared logbook: who played, and who watched, 2026-11-24

The owner decided on 2026-11-24 (plan « donnees », D12): the lobby notes who
played and who watched each game, and each person sees in THEIR logbook the
people they played with. Nobody reads anyone else's logbook.

Decision:

- **A watcher writes a « regard »** to the play journal (`parties.py`): a
  session that announces « no pad » opens `regard_debut` (room, game, nickname)
  and closes it with `regard_fin` (seconds, reason) when the game changes, the
  page leaves or is swept as absent, the room closes, or a place is granted. A
  refused place leaves the watcher watching. A repeated announcement keeps the
  same regard. Without an identity, or from a test bench, nothing is written,
  as for a place.
- **Every start line carries the nickname of the moment**, for people who
  never chose one.
- **The list of games reads the other files** (`Parties.tous`) and gives each
  game `avec` (nickname and place of whoever held a place in the same room,
  at the same game, while one of my places ran) and `regardaient` (nicknames
  of the watchers). The current chosen nickname wins over the line's. An
  interval is never extended: a place without a seen end counts for an
  instant, and only touches if it starts during one of mine. No hash nor
  address leaves the lobby; the profile, games and saves readings do not open
  the other files.
- **Cost.** Measured on lgf on 2026-11-24 with twenty files of 5,000 lines
  (19.8 MB, years of evenings): 0.74 s to read them, 1.7 s for a page of fifty
  games compared naively, 0.87 s once presences are indexed by room and game
  and scanned backwards with a running latest end. On a thread, for the games
  list only. The journal started on 2026-11-21 and holds a few lines per person.

Rejected: a whole-house table of every evening (option C of the plan), not
proposed without explicit consent.

**Amended 2026-11-25 (final review): a regard opens only on an intention to
watch.** The room page opens the lobby socket as soon as the identity is
known, on the antechamber too, which shows no picture. `useLobby` announced
« no pad » on connecting and every second, and the lobby opened a regard:
someone left on the antechamber entered every player's « regardaient » and
the welcome page's `regardent`. The page now announces nothing until the
room has called `seat` (« Regarder », « Rendre ma place », or the pad the
worker gave); the lobby keeps such a person as arriving (`seat_pending`).
The lobby is unchanged, so an older page still announces. Proof:
`room.test.tsx` mounts the hook without `seat()` and requires no emission
(red before), and `test_carnet_commun.py` holds the lobby's side: a
connected page that announces nothing is neither in `regardaient` nor in
`regardent`, and « no pad » puts it in both.


### D45: Game pictures without an open room, 2026-11-23

A room serves each game's picture at `/r/N/art/{index}.png` while it runs, from
memory. The retro screens want the picture where no room runs: the lobby's
shelf, a closed room's card, the logbook. The lobby cannot decode a GameCube
banner itself (RGB5A3, the worker's job), and the banner cache holds raw
`.bnr` blobs, not PNG (plan « donnees », finding M3). The owner chose on
2026-11-23: pictures come from the owner's own game files or from an image the
owner drops, and nothing is downloaded.

Decision:

- **The worker writes the PNG it already serves**, at each scan, into
  `art/<sha256 of the key>.png` beside `catalogue.json`
  (`nel3ab_emulator::write_art_files`, called after the library file). A game
  without a picture gets no file; the file of a game that left the library,
  lost its picture or outgrew one MiB (`ART_MAX_BYTES`, the bound of the
  dropped-image reader) is removed. An identical picture is not rewritten.
  Only names of that shape are ever removed. A failure is logged and the room
  plays.
- **Named by the SHA-256 of the key**, recomputed by the lobby. A key is a
  file name with spaces, accents or a leading dot; the hash is 64 plain
  characters and the key is never joined to a path. Both sides pin the same
  `sha256sum` values in a test.
- **No link is followed (D36).** The Dolphin container mounts the session
  folder read-write. The worker opens `art` with `O_NOFOLLOW` from the session
  folder's descriptor, writes each picture under a fresh name (`O_EXCL`) and
  renames it over the old one, which replaces a link instead of following it,
  and lists the folder through its descriptor. The lobby opens the room
  folder, `art` and the picture each with `O_NOFOLLOW`, non-blocking, regular
  files only, one MiB at most.
- **`GET /api/catalogue/art/{cle}`** serves `image/png` with
  `X-Content-Type-Options: nosniff`, without an identity, like the catalogue.
  It reads the room that wrote the FRESHEST catalogue, and only for a game
  that catalogue says has a picture: a file left behind for a game now said
  without one stays silent. The file must start with the PNG signature; strict
  decoding stays in the worker. Every absence is the same 404.
- **The owner drops an image, the lobby writes it beside the game.**
  `PUT /api/catalogue/art/{cle}` (the PNG itself as the body) and `DELETE`,
  for the administrator only, write or remove `<game>.nel3ab.png` in the first
  game folder of `NEL3AB_ROM_DIR` that holds that file as a regular file (the
  worker's scan keeps nothing else, so a link of the same name in an earlier
  folder is not the game), for a game the
  freshest catalogue lists. The body is read in pieces and cut above one MiB
  (413); the lobby checks the signature and the PNG header (one to 1024 pixels
  a side, the worker's bound) and leaves full decoding to the worker. The file
  is written under a fresh name through the folder's descriptor, to the last
  byte even when `write(2)` writes less than it was given, then renamed
  over the old one. A game whose name leaves no room for the image name and
  its temporary name within 255 bytes is refused. The picture appears at the
  next start of a room, which scans the library.
- **For GameCube and Wii, a dropped image now wins over the banner**
  (`banner::dropped_picture`), with the same bounds as the Switch and Xbox 360
  sidecar reader (one MiB, 1024 a side, a complete decode). It keeps the
  banner's publisher and sentence, and gives a Wii game that was never played
  its first picture. Switch and Xbox 360 already read that same file name.


### D46: The mascot is Aïn, the 3 of the logo, played by a planner that reads the page, 2026-11-23

D37 left the mascot abstract: screens ask for a SCENE (`jouer(scene, {hote})`)
and one renderer, `mascotte/rendu.ts`, decides how to play it. The owner chose
Aïn on 2026-11-23 from a playable proposal (`da/ain/`): the 3 of the logo,
alive, one round eye (in arabizi the 3 writes the letter ʿayn, « eye »), two
red feet and the logo's stepped relief. He lives in the logo and leaves it for
his scenes.

Decision:

- **One renderer, the same API.** `rendu.ts` now plugs Aïn into `jouer()`;
  the socle's signature is unchanged and gains one optional field,
  `contexte` (the player, the variant), passed on by the room arbiter
  (`lib/scenes-salle.ts`, still the only arbiter, K10). Three ids join the
  common scenes (`spectateur`, `attente-chargement`, `hoquet`); the salon
  variants keep their scene's id and are chosen by the host (a logo outside
  any `[data-cadre]`). 17 room scenes and 10 salon scenes.
- **His home is the logo at the foot of the column** (K26), on the phone his
  head alone in the bar. The logo leaves the column header; the coin paints it
  at mount. While he is out, his place in the logo is dotted.
- **The planner reads the page, not coordinates.** Every scene asks for
  anchors (`[data-ancre]`), floors (`[data-sol]`) and reads forbidden zones at
  its start, in window pixels: the painted game picture plus 4 px, status
  lines and controls, the words of the event (`[data-texte]`). Each track is
  sampled every 12 ms; an arc that touches is lowered, a track that still
  touches refuses the plan, and the scene falls back to its short version,
  then an animated pose in the logo, then the key pose. A missing anchor is a
  fallback too, never an error: the full versions appear as the other
  workstreams place their anchors (`start-N`, `prise`, the floor marks).
- **Nothing runs between two scenes.** One `requestAnimationFrame` loop per
  scene, stopped with it; at rest Aïn is a canvas painted once. A scene
  yields (jumps to its end) after two frames more than 50 ms apart.
  Reduced motion and level Sobre show the key pose; level Tout adds the eye
  that follows the pointer outside the picture and a reaction to a click.
- **The black screen is his stage until the first picture.** On the plateau
  he plays large while no picture of the current game is painted; the first
  picture cuts him in the same task, and an observer of `data-sans-image`
  cuts him even when nobody asked.
- **Weight.** About 13 kB brotli in the room page (249 436 to 261 523
  bytes, the removed placeholder coin included), against the 8 kB envelope
  of the partition: the owner accepted taking the difference from the
  reserve.
- **The sprite layer has no box.** It is a fixed point at the top left of
  the window; a full-window layer painted nothing but covered the picture
  for the guards that hit-test every box.
- **One Aïn per room.** A scene that starts in one home first brings Aïn
  back from any other home of the same room. While he plays on the black
  screen, the logo of the corner shows his place dotted (`data-dehors`).
- **The board holds every anchor.** `planche.html` replaces Bobine's board:
  drawings, key poses, and a room, a black screen and a lounge that carry
  every anchor the scenes ask for. `just planche-garde` requires the full
  version of every room and lounge scene there, no sprite box on the
  picture, a control or a word, and no animation frame requested by Aïn
  for two seconds after a scene (measured: 0, against 26 in 400 ms during
  one). `cadre-navigateur` step `ain-immobile` measures the same in the real
  page, where the pad pump requests 62 frames a second of its own.
- **The lounge gets a bundle, not a copy of the page.** `just ain-salon`
  builds `src/mascotte/salon.ts` into one IIFE without React,
  `control/nel3ab_control/api/routes/retro/ain.js` (15 237 bytes brotli),
  with a stamp over every module the build read (`ain.SOURCES`);
  `salon.test.ts` refuses a stale or heavier bundle. The lounge workstream
  wires it into its pages (D41).

Rejected: keeping the arbiter of the proposal beside K10 (two arbiters would
disagree on ranks); positions written in the scenes (every layout of
`lib/cadre.ts` would need its own); WAAPI keyframes per scene (a planner
cannot check a path it does not compute).

#### D46 amendment, 2026-11-24: what the planner checked must stay true

An independent review found that the planner's check held only for the
layout it read at the start of a scene. Aïn's sprites live in window
coordinates, in a fixed layer; nothing moved them afterwards. After
`endort`, Ctrl enlarged the live picture under the « Z » bubble, which stayed
there with no time limit; after `decroche`, a narrower window left Aïn outside
the window and the logo empty. The guard step looked only during
`[data-scene]`, so it never saw either. Decision:

- **Every layout change re-reads the scene** (`rendu.ts`, `rajuster`): the
  window, any scroll (captured on the document), the room root's `style`,
  `data-agrandie` and `data-sans-image`, a `ResizeObserver` on each home and
  on the game zone, and a `MutationObserver` on what React adds or rewrites
  in the room. When Aïn shows nothing outside his logo, it returns at once.
  Otherwise, if the logo or the picture moved, or if Aïn, his bubble or an
  object now touches a zone, the scene is cut and Aïn returns home; one who
  waited outside comes back with the key pose of his scene while the state
  lasts. The bubble at home is placed again, or hides when the logo leaves
  what is visible. A home that React unmounts destroys its layer.
- **The key pose is shown in full.** It re-reads the page before placing its
  bubble (the mount-time layout put it where nothing could show it). On the
  black screen, which has no logo, Aïn stands still at his place with his
  bubble, and the corner logo shows his place dotted. What scenes measured
  from the logo is measured, on the black screen, from Aïn himself (a
  virtual logo whose 3 he is).
- **A pose ends with its outage.** When the room lives again (`data-etat`
  back to `vit`), the air, bubble and objects of the outage are cleared and a
  running scene is cut; K06 still plays nothing.
- **The home stays in view.** Beside the picture, the corner sticks to the
  foot of what is visible (`position: sticky`) and the column keeps its
  161 px as bottom scroll padding. K26 (the logo at the foot of the column)
  is unchanged. What scrolls under that foot is hidden, so the planner cuts
  every control and word by the home's sticky ancestor; without that cut,
  every corner scene was refused at 1280 × 720 and 1440 × 900. A `<details>`
  of the column that opens beside the picture scrolls into view, above the
  corner: « Rendre ma place » fell under it.
- **The words of the black screen are the event's.** Its title and phrase
  carry `data-texte`; a control placed inside the game zone (« Choisir un
  jeu ») counts as an obstacle.
- **The drivers' hook exists only in a driven browser** (`navigator.webdriver`):
  it plays without the room's arbiter.
- **Weight.** The room page goes from 261 613 to 262 790 bytes brotli
  (+1 177), the lounge bundle from 15 237 to 16 222 (+985, ceiling 16 800).
  Nothing is removed in this change.

The six floor marks the full versions ask for in the room (`toque`, `siege`,
`rattrape`, `public`, `fiche-sol`, `branche`) and the `panneau` floor are not
placed by this change. They belong on the floors of the salle's control panel;
until the salle places them, those full versions fall back and `data-refus`
says so.

#### D46 addendum, 2026-11-24 night: a START is its round, and a place's words are walls

The integration of the people and mascot workstreams (wave B1) put
`start-N` on each whole place button. The planner does not treat an anchor's
element as an obstacle, so nothing on the place was protected: the name is
written flush with the top of the button, and the short `depart` set the
player's tag astride that top edge, on « 2P libre », at 1280 × 720,
1440 × 900 and 390 × 844. The guard step had seen it, but a twin's
precondition thrown before the verdict hid the three faults for two waves.
Decision:

- **The `start-N` anchor is the START round** (`.rt-bouton-start`), where Aïn
  stands, beside the name and not on it. One anchor per VISIBLE place: on a
  phone, when the container query swaps the row for the four lamps, the
  hidden places carry none (`useRangeeVisible`, read at mount and on each
  resize); the lamps carry none either. The closed room's places
  (`PlacesAuPasse`) follow the same rule.
- **A control that carries an anchor as one of its parts is not a wall**,
  like the anchor's own element; the anchor of a home (the head inside « La
  salle ») does not count, so that button stays a wall. Its words are walls:
  the place number, the name or « libre », « toi », « 3P prêt ! », and the
  names under « Ils regardent » carry `data-texte` (`Etiquette` takes `mot`).
- **The tag of `depart` rests on top of the START**, in both versions,
  never astride it; with a word just above, the planner refuses it.
- **Scenes of people say whose they are.** `usePlaces` passes
  `contexte: { joueur }` to the arbiter for an arrival and a departure, and
  an empty context for someone who starts watching.
- **The step reports what it saw.** In `mascotte-hors-image`, a failing twin
  gives the verdict of the faults already seen and is a precondition only
  when the probe saw none; the twin on the words waits for scenes to end
  instead of requiring a quiet page 300 ms after entry; where and how many
  scenes played is counted from the step's own scenes, not from the entry.
  In `ain-immobile`, a window that starts during a scene is discarded.
  `just mascotte-navigateur-rouge` gains the page of 4ecbc23, which must fail
  `mascotte-hors-image` on its defect.
- **The corner's logo names the site** (`role="img"`, « nel3ab », from
  `mots.ts`), as the column header's logo did before it moved down.
- **The players' dark tints are tokens.** Letters 5 to 8 of Aïn's palette,
  the first step of a relief in a player's colour, read
  `--joueur-1-sombre` to `--joueur-4-sombre`, a « chantier mascotte »
  section of `regie.css` (and its lounge copy): object colours set once for
  both themes, each at least 3:1 against Aïn's yellow body (5.16, 4.71,
  3.65 and 3.93:1), against 1.46:1 for player 3's own yellow. The board
  (`planche.tsx`) writes no colour of its own either.
- **The 27 phrases of the proposal stay out of the scenes.** A scene has no
  words of its own: each screen says its event in its own words (`mots.ts`,
  `liaison-mots.ts`), and `jouer()` only passes them to the announcement
  region. This answers the review's remark that they were missing.

Cost, observed in `mascotte-hors-image` on 2026-11-24: on the black screen
(1440 × 900 at rest), the full `arrivee` and `fier` now touch the words of
the event (at 768 and 960 ms) and fall back to their short versions; they
played in full before, when no name was marked (whether they covered one is
not established: at that size the places sit below the window, where the
probe does not look). With a picture, at 1280 × 720
and 1440 × 900, both were already refused by the status line (`#mesures`),
and on the phone only short versions play. The full `depart` still waits
for the `panneau` floor. The room page weighs 279 823 bytes brotli after
this change (279 647 before, +176; a rebuild varies by a few hundred
bytes), the lounge bundle 18 327 (18 304 before).

## Consequences

- AV1 encoding is unavailable (needs RDNA3+). Target H.264/HEVC.
- Dolphin headless must be built from source: no distro package ships
  `dolphin-emu-nogui`, and the AppImage does not contain it.
- Netplay is explicitly NOT used: one emulator instance, four ports, one video
  stream. Split-screen is not a compromise — every 4-player GameCube game is
  split-screen by design.

## Rejected alternatives

Kept because the reasoning is expensive and the temptation recurs. Each entry
records what was tried, what was **observed**, and what would justify revisiting.

### Building on a browser-desktop stack (Selkies / webtop, X11 era)

Tried first. The emulator ran, the window frame was captured — **its contents were
black**. Cause: that stack renders into **Xvfb, a software framebuffer**, while the
emulator draws on the GPU, so the pixels never enter the buffer being captured.
Not a settings problem; an architecture mismatch.
*Revisit*: the 2026 Selkies (Wayland + `pixelflux`, zero-copy dma-buf→VAAPI) does
solve the capture problem — but it still streams **one desktop per client**, which
is not a shared room.

### Wolf as the room engine

Wolf works very well and is what the owner plays on today. It is **not** a base for
this product: each client gets a **fully isolated session** ("allow multiple users
to stream *different* content"). There is no shared-room mode, so four players
cannot share one screen. Architecturally excluded — not a missing feature.

### uinput / SDL virtual gamepads for input

The path everything else uses, and the source of most observed pain: SDL **renames**
devices (`Wolf X-Box One (virtual) pad` → `Xbox One S Controller`, which silently
broke a mapping), `js0..js3` indices depend on **connection order**, and four
identical pads are distinguishable only by that unstable integer. This is precisely
why D3 sends a canonical frame to a **named pipe** instead.

This rejection applies to replacing Dolphin's working pipe path. It does not
rule out the isolated virtual devices required by the Switch adapter accepted
on 2026-09-09. Their names, ownership and lifetime are controlled per session;
their cost is retained explicitly rather than presented as a pipe equivalent.

### Passing the browser Gamepad API through unmodified

A GameCube adapter reports `mapping: ""`, and at least one browser client drops it
on purpose (source comment: *"Non-standard controllers are ignored on purpose"*),
so the pad **never reaches the host at all**. Normalisation must therefore be ours
and must happen in the browser — which D3 already requires for other reasons.

### Forking CloudRetro

Has rooms and "crowd play", which is the closest existing shape. But it encodes in
**software** and targets light retro systems; adding GPU cores + VAAPI means
rewriting its worker entirely. **Read `pkg/worker/room/room.go` for its room model**
— that part is worth learning from.

### Adopting EmuStream

The nearest prior art to this exact idea (Go, `dlopen`s cores, no RetroArch, no
Xvfb, targets Dolphin). Rejected as a base: **NVENC/x264 only, no AMD/VAAPI path**,
`glReadPixels` readback, 33 commits and no community. Worth reading, not adopting.

### Building on Nestri

Reputation outruns reality: 1.7k stars but **two releases, both May 2024**, its
documentation domain no longer resolves, and the project pivoted to a hosted
service with a desktop client. Do not build on it.

### RomM's emulator streaming

Can launch Dolphin and maps all four GCPad ports — but it is marked *work in
progress*, allows **one session per platform**, runs on X11/Xwayland, and ships a
**square stick gate (`141.42`) against the browser's circular one**, which breaks
diagonals. For Melee that is disqualifying. RomM remains excellent as a *library*
layer above this project.

### Writing a GameCube emulator (Rust or Zig)

Dolphin is ~500 k lines, 23 years, ~65-70 person-years. The most advanced Rust
attempt is described by its own author as "still very much a toy" after a year.
Cost 3-8 person-years for a worse result, and it fixes **none** of the problems
actually observed — all of which were plumbing. Not a close call.

### GameCube in the browser (WebAssembly)

Does not exist, and two problems are open rather than merely hard: the **TEV** needs
Dolphin's *ubershaders* (their authors call it "a ridiculous solution to an
impossible problem"), and **EFB copies require synchronous GPU→CPU readback, which
WebGPU does not have** (`mapAsync` costs at least a frame). The decompilation route
works instead — but only per game, and Melee is not among the completed ones.

Amended by D57 (2026-11-28): every scene plays in full, and the eye follows the pointer from the « conseillé » level.

### Dolphin netplay / Slippi as the multiplayer mechanism

Orthogonal by design: every client runs its **own** instance on its **own** copy,
built from the **same git revision**, and emulation blocks waiting for remote
inputs. Excellent for what it does, and the right answer for competitive Melee —
but it is not this product. Our topology (one instance, four ports, one broadcast
video stream) is correct, and split-screen is not a compromise: every 4-player
GameCube game is split-screen by design.

### Zig for the core

No libva bindings, no usable WebRTC stack, still pre-1.0, and `@cImport` — its main
advantage here — was deprecated. Performance does not separate the two: ~95 % of CPU
time is inside Dolphin and the encoder.

### Writing the H.264 encoder against libva directly

Superseded by D7 after being most of the way built, and recorded because the
reasoning that led there was sound and will recur: direct libva gives exact
control over submission, which is the thing a latency-critical stream cares about.

What was observed: radeonsi segfaults inside `vaEndPicture` on a call sequence
whose every traced parameter matches ffmpeg's. More decisively, the working
version of it would still have needed reference management, a DPB and rate
control — the encoder as written is all-intra with none, which no game stream can
use.

*Revisit*: if measurement shows libavcodec's queueing costs frames that
`async_depth=1` cannot remove. The bitstream writer that survives (`encoder::h264`)
is the part that would be needed again first.

### Kubb for the generated client

Superseded by Hey API before any code was written (see D6). Recorded so the older
recommendation is not resurrected from a draft.


## Controller configurator revision, 2026-09-06

The controller editor uses one modal dialog with separate sections for physical
mappings, keyboard bindings and named keyboard profiles. Its emulated diagrams
are previews of the canonical frame, not an assertion about the device currently
attached inside Dolphin. The current device is now reported separately by the worker.

The physical diagram may use a recognised controller family only when the browser
also reports standard mapping. Other adapters retain raw indices. SVG materials
and colours return at the owner's request; the drawings keep their live DOM
updates outside React and the page's existing compressed-size budget.

Unconfirmed personal mappings are cached per identity and retried on arrival.
Writes within an individual page are ordered. Across devices, the last received
snapshot still wins, as before; deletions are not silently merged back in.

See the [controller hand-off](../ecran-manettes.md) and the
[review](../audit-2026-09-06.md) for the invariants and the reproduced failures.

## Media and personal game profiles, 2026-09-07

The VAAPI encoder accepts nonzero even visible sizes. FFmpeg writes H.264 crop
metadata for its internal macroblock padding. GPU conversion, encoding and
software decoding preserve the visible edges at 608×456 and 606×454. Halving
requires a source divisible by four to retain complete NV12 chroma; it never
rounds the game image. This amends D15's divisibility restriction without
changing its per-viewer policy or quality setting.

Audio synchronisation compares the scheduled audio sample with the complete
video presentation schedule, including output latency where the browser reports
it. Optional compensation follows subsequent samples, excludes its own prior
contribution and reserves enough decoded frames for that delay. It is an
estimate of scheduling, not a physical end-to-end measurement.

A preferred Dolphin controller setup belongs to a person and a game. It is stored inside
the existing personal setup snapshot and suggested without applying it or marking
the player ready. Until the catalogue exposes a stable title identifier, console
and exact title form the key. Identically named editions share that preference.
At that date the [Switch study](../etude-switch-2026-09-07.md) proposed a separate
backend experiment. The integration decision of 2026-09-09 below subsequently
approved that backend for the room; Dolphin remains in use for GameCube/Wii.
Switch's named personal profiles are loaded manually and do not yet implement
this per-game suggestion.

### Switch prototype, 2026-09-07: share the room, isolate the emulator experiment

The experiment lives in `spikes/switch-room`, outside the production worker.
Ryubing 1.3.3 executes our Switch homebrew fixture through Vulkan on the Radeon.
Four virtual controllers, stereo sound, browser seat release/reclaim, both video
sizes and the existing MP4 clip exporter have been exercised. Cage provides a
private Wayland display; Xvfb fell back to software rendering. Eden 0.2.1 exited
139 while loading the fixture, including a second attempt with fastmem disabled.

Keep the room transport and control plane as the proposed common parts. This
experiment does not add a fourth unsafe module, change Dolphin's patches, or
approve a Switch production backend. A complete input contract, source capture
timestamps, immediate key-frame requests, demand-driven encoding and reliable
session shutdown are still required. Reading an encoded frame is not equivalent
to Dolphin lending a completed GPU frame with its original timestamp.

The supplied keys and the firmware contained in the XCI subsequently allowed
Mario Tennis Aces to boot. On 2026-09-08, the supplied NSP update loaded as
3.1.0, four browser contexts controlled a doubles match, and the adventure save
loaded after restarting the emulator. One early minute of court presentations
had a median sampled rate of 38.07 FPS, with stutters, while the four browsers
and both capture encoders shared the host. This is not an endurance or remote
latency result. The first `HostMapped` abort was subsequently traced to our
512 MiB Docker shared-memory quota, which the game filled before aborting.
The same mode boots with an 8 GiB tmpfs ceiling, using 3.56 GiB at the title
screen; it is now the default. A later doubles run sampled 52.41 FPS with four
local browsers and both captures, then 60.08 after removing those together.
Characters and inputs differ from the earlier 38.07 FPS run.

The test endpoint uses a private Sway compositor and a supervisor that asks the
game to close its window before stopping the display. The Linux headless Vulkan
shutdown patch is version-pinned and kept in the prototype directory, alongside
its build procedure. It addresses event-loop and render-loop shutdown ordering;
forced exits remain failures. The normal lifecycle and the optional MangoHud
instrumentation are tested separately, as described in the study. This does not
approve Switch production integration. Start with four Pro Controllers;
separate Joy-Con and motion input need their own proof. See the
[measured prototype and feature comparison](../etude-switch-2026-09-07.md#resultats-des-prototypes-le-soir-du-7-septembre).


### Switch prototype amendment, 2026-09-08: bound audio and preserve capture time

The user's first test exposed seconds of audio delay. Instrumenting SDL found
1,725 ms queued upstream of PulseAudio, persisting at normal playback speed.
The version-pinned Ryubing patch discards old samples above 50 ms, retaining
15 ms or one device callback, and retires their buffer ownership too. This
trades a gap after a stall for recovery to current sound. Healthy samples are
unchanged. Four tests call the real backend with a dummy device; restoring the
upstream implementation fails the stale-sound test. A one-second pause of the
private audio server discards 1,065 ms and returns to a 5 ms queue.

A prototype-only wf-recorder 0.4.1 patch emits completed packets with the
compositor's monotonic timestamp. One encode is in flight. This removes the
reader's next-frame dependency and avoids mistaking clustered FIFO reads for
capture times. It still captures after composition, unlike Dolphin's direct
export. An artificial source-to-local-Chrome measurement changes from 114.51 ms
to 78.55 ms median, then 78.32 ms after rebuilding and restarting; each run has
11 retained transitions. These are not controller-to-photon or remote-network
measurements, and do not prove sustained game frame rate.

Capture services must signal the process inside Docker and await its children;
a per-session exclusive lock refuses duplicates. Stopping docker exec alone
left orphan producers and invalidated the intervening capture experiments.
The packet and lock tests have verified failing mutations. Neither this
measurement nor the audio fix approves production Switch integration.


### Switch prototype amendment, 2026-09-08: frame cadence, display catch-up and demand

The recorder declares nominal 60 Hz with `-B 60` without inserting the `fps`
filter. Source timestamps remain authoritative. Reintroducing the filter with
the other changes held constant gives 65.45 ms median source-to-local-Chrome
presentation; removing it gives 41.19 ms, over 60 colour changes per variant.
Neither this nor the earlier short 81.48 ms baseline measures game input latency.

On a display tick, the shared video module now renders the newest decoded frame
whose scheduled presentation time has arrived. Older due frames are closed and
counted as skipped; future frames and the jitter allowance remain intact. A
64 ms stall test goes red when the old one-frame-per-tick dequeue is restored.
The regular-arrival and future-frame twins keep their ordering and ownership.

The prototype capture queries the transport's half-viewer count through a
private zero-payload `D` ingress request. A 100 ms poll keeps demand off the
picture loop. One half recorder starts on the first request, stays while any
viewer remains, and is joined after the last departure. Full video remains
active for clips. Browser and real-process tests cover first/second joins,
last/non-last departures and decoder startup after a later rejoin. Those tests
must use a listener unreachable by real viewers when they assert zero demand.
The runtime cannot infer absence from the test driver's own windows alone.


### Switch prototype amendment, 2026-09-08: recover capture without restarting the game

Reuse the transport's separate full/half key requests and existing 500 ms rate
limit. The private demand query now returns the viewer count and two consumed
key-request flags. Nonblocking local pipes reach the recorder before its next
encode, using the same one-frame intra request as Dolphin's FFmpeg shim. Actual
IDR packets arrived 34.6 and 30.9 ms after requests in the first local test;
restoring the previous bridge and recorder fails the 350 ms regression limit.
The other stream retains its periodic GOP and the next frame is not forced.

Capture failure restarts capture only. Keep the bridge, input seats, emulator
and persistent data alive. The service allows three starts per minute, with a
one-second retry; an explicit stop never retries. Complete-packet progress,
including before the first packet, uses Dolphin's conservative three-second
warning and thirty-second failure deadlines. Reap even a suspended capture
child before releasing the exclusive session lock. Killing full and half
encoders recovered both streams and sound in 2.00 and 2.47 seconds, preserving
the input seat and emulator PID. Suspending a recorder recovered in 36.96
seconds, including the thirty-second deadline and forced capture-child stop.

A connected WebSocket is not proof of moving pictures. The prototype page
announces missing display progress and clears the message when pictures return.
This does not detect an emulated session whose compositor still produces its
last picture. It does not approve production integration or replace the remaining
Switch input, catalogue, preparation, identity and save-slot contracts.

The audio twin exposed a blocked pipe read that survived the watchdog's stop
request. Audio now assembles complete stereo chunks through a nonblocking read,
with a stoppable wait when empty. Suspending its live producer recovers in
36.87 seconds; the original read fails the 43-second browser test. Real-pipe
tests cover stopping before the writer exits, complete byte order and truncated
EOF. Restoring a blocking read makes the stop test fail.


### Switch prototype amendment, 2026-09-08: controller contract and local profiles

Keep Dolphin's thirteen-byte input frame unchanged. A Switch browser sends a
fifteen-byte frame with tag `0x53`, version 1, its seat, sixteen gameplay button
bits in a 32-bit field and four signed 16-bit stick axes. A server fixes its
input format at construction and rejects the other format. Its connection still
assigns the seat, tracks activity, releases controls and routes vibration.
Clients cannot choose another player's port by changing their payload.

Reuse InputStream's connection lifecycle and the existing capture/calibration
functions. Supply a console-specific normalization source, also used by the
live diagram and keyboard preview. Controller configuration sends neutral frames
to the game. Finishing while a control is held waits for release; finishing at
rest accepts the first new press. Do not clear held keys a second time in the
asynchronous native dialog close event: a browser test caught it deleting that
first press after the unit-tested normalization had accepted it.

The prototype opens setup before claiming a playing seat. Named Switch profiles
have their own validated, versioned storage and JSON transfer, independent of
GameCube/Wii profiles. They currently belong to this browser, not to an
identified control-plane account. This individual setup does not constitute
collective game preparation. Home, Capture and motion are not offered because
the guest input path does not connect them.

A four-browser test reaches four isolated Linux virtual controllers without an
emulator. It verifies all sixteen buttons, fractional axes, configuration
neutrality, stored profiles across reloads and neutral state after spectator
transition or closing the tab. It caught the old bridge multiplying already
16-bit stick values by 256: 8192 became 2097152 before the helper's clamp.
This proves the browser-to-kernel path, not a new measurement of guest input
latency. The production catalogue, identities and collective preparation remain
separate integration work.


## Switch room integration, 2026-09-09

At the owner's request, the measured Switch adapter is now a second backend of
the existing room. This supersedes the prototype-only restriction above. The
worker retains the catalogue, authoritative seats, ownership, input transport,
video delivery and audio clips. A private adapter owns its compositor, capture,
emulator and four virtual Pro Controllers. The existing pinned build and capture
sources under `spikes/switch-room` are runtime dependencies, not disposable tests.
No fourth Rust unsafe module is introduced.

Switch launches use collective preparation with device code 4. Each browser
confirms its current seat receipt, and the owner launches only when all current
players are ready. A greeting on the controller connection selects the Switch
frame format before a seat is granted. Reconnection resets that selection, so
Dolphin never receives a Switch frame after a console transition.

Profiles are personal and synchronised through the existing bindings outbox.
Game saves belong to the room. Each registered base application identifier has
independent progression and unlocked slots. A slot lock excludes concurrent
emulation, import and restoration. Backups copy the quiescent user filesystem,
including its metadata. Fresh slots retain system save indexes and empty only
the two user-data banks; deleting their containers broke Mario Tennis startup.

The adapter closes capture before the emulator and removes virtual controllers
last. Container names derive from a fresh private runtime, preventing a test
room from stopping production. A stopped game leaves the catalogue available.
Four Pro Controllers are supported; separate Joy-Con and motion input remain
outside this integration. Automated local browser tests do not prove four remote
players' latency or Nintendo network services.

### Catalogue artwork amendment, 2026-09-09

Switch registrations may provide publisher and description alongside a local
`<rom>.nel3ab.png`. Unlike Dolphin's banners, this artwork is imported during
catalogue setup; Mario Tennis uses Nintendo's product illustration with its
source recorded beside the ROM. No web request or emulator startup occurs while
loading the catalogue. PNG reads and decoding are bounded; missing or malformed
artwork leaves the game playable. The same local artwork route serves all three
menus, preserving image proportions. Console icons are selected explicitly;
an unknown console no longer borrows the GameCube silhouette.

### Vibration failure amendment, 2026-09-09

The production helper's first refused vibration send terminated the helper and
destroyed all four virtual controllers while Mario Tennis kept running. The
worker now creates its private rumble socket with mode 0660 for the shared
group. Delivery uses a nonblocking send; refusal reports feedback availability
without terminating input. This is not a reason to grant the helper permission
to bypass filesystem access controls.

The browser-to-device test now uses the production launch arguments and ingress,
generates force-feedback events for all four players, then refuses delivery
while exercising inputs. Its previous extra DAC_OVERRIDE capability hid the
production permission failure. Recreating devices did not make the running SDL
session reopen them; a game restart was required for that incident. Seamless
recovery from a destroyed helper is not claimed.

## Switch 2 experimental adapter, 2026-11-07

Keep the worker's catalogue, authoritative seats, Pro Controller frames and
media transport. The Eden-family adapter supplies a separate launch plan to
the existing Switch container lifecycle. Capture stops and the actual emulator
exits before its NAND is backed up. Switch 2 progression has its own state root;
shader caches are also separated by engine revision. No Rust FFI is added.

Register a verified base application explicitly as `switch2` beside its NUP.
The prototype exposes one kernel controller and one worker seat. Spectators
remain supported. This limit describes the integration validated here, not the
physical console's capabilities. Only the starter confirms preparation. The
lobby identifies its connection in the launch announcement, so a starter on
seat three can politely request seat one after the worker restarts. Other
connections switch to watching. No occupied seat is taken during this handover.

On this server, the first Eglantine 3D launch lost the Vulkan device and the
kernel reset the GPU at 14:00 UTC. `EDEN_NX2_NO_MESH=1` avoids that path while
omitting objects. The public console label and game guide must retain that
experimental limitation. The private container does not isolate GPU resets.

Two alternating rounds on the same Ocarina of Time save place Eglantine's
2026-11-07 build at about 22 actual game presentations per second on the
Ryzen 5 3600 and RX 6650 XT. Select it for the experimental Zelda entry.
Ten accepted introduction samples keep sound and picture within the estimated
0.5-second measurement uncertainty; the other three builds reach about
36 seconds of sound lead in their observed excerpt. Rejected late image
matches give no evidence about the end of the film.

The isolated room verifies browser movement, camera, native X jumping,
spectator input refusal, entry into and exit from Link's house, and manual
save recovery after complete shutdown. A starter on seat three becomes the
only player on restart. These observations do not approve a full playthrough,
motion controls, all zones or additional games. The dated study records the
protocol, limits and private-data locations.

Follow-up on the first user session: D21's observer must recognise the actual
`eden-cli` kernel process name, not only Ryujinx and Dolphin. Otherwise its
idle path permits GPU allocator reads during play and misses game metrics.
The real scanner is exercised through the service with fake system files,
including the idle negative twin. Freeze screenshots accept both Switch
families; periodic captures still omit screenshots. No GPU performance gain
is attributed to this observer correction without an alternating comparison.

Follow-up on 2026-11-08: the official PGO package of the same Eglantine revision
raises pooled Kokiri presentations from 22.68 to 23.96 per second over two
alternating rounds. One shutdown after save recovery exits 139; identical
standard and PGO recovery controls then exit normally. Its cause is unproven.
Keep the installed standard package while that uncertainty remains. Lichii 117
standard and PGO do not reach the menu with this server's `NO_MESH=1` setup;
these trials do not judge it on other configurations. The dated study retains
the evidence, including the invalidated request to disable built-in patches.

The later requested trials on 2026-11-08 evaluate Eglantine experimental
`eab2c2246d` PGO and Orchid 0.9.0. The former reaches 23.90 presentations/s
against 22.97 for the installed standard over alternating Kokiri rounds;
five observed exits are normal. This does not establish that the earlier
rare shutdown crash is fixed. Orchid finishes two seven-point CPU matches
with normal exits and restart, using its own recommended Tennis settings
and no mesh-skip override. Its native trial does not validate browser-room
integration, additional players or other courts. Keep the installed engine
and catalogue: the current adapter still imposes Eglantine settings on every
Switch 2 title, so a global replacement is not a verified per-game selection.

The later Zelda-specific Orchid trial on 2026-11-08 loads a copied Kokiri save
rather than judging the introductory movie. Three launches reach hearts and
the map, but fail to render the world and avatar correctly, including a launch
without any `EDEN_NX2_*` overrides. Native graphics shader translation rejects
operations and skips draws. No playable cadence is accepted for this missing
world. Orchid's Tennis results do not validate Zelda or justify a global
engine replacement. The dated study retains the configurations and exit results.
A functional control with the installed Eglantine renders the same file and
checkpoint, shows avatar and camera movement, and exits normally. This does
not add a cadence comparison or validate a new zone transition.

The later Zelda profiling and parallelism trial on 2026-11-08 waits for an
unrelated browser CI job to end before measuring. Seven unprofiled Kokiri
phases alternate modes 0, 1 and 2. Pooled rates are 20.64, 20.61 and 20.72
actual presentations/s; the observed differences are smaller than the
baseline's variation. All seven exits are normal. Keep `SPLIT=0`: this scene
does not demonstrate a material gain from the existing parallel modes.
The separate native profile puts the CPU-side graphics thread at 94% of one
logical CPU, with method processing, macros and stage buffer binding its main
timed costs. CPU temperatures near 96 C remain a measured constraint, not proof
of thermal throttling or a quantified hardware upgrade benefit. The dated
study retains the raw-window evidence and the missing full-world/zone coverage.

A separate split-mode2 profile records about 56% elapsed time in the front's
drain wait while that thread consumes about 93% of a logical CPU. The drain
path polls with pause/yield rather than a blocking notification. Treat its
coordination cost as a source-level investigation target, not a demonstrated
FPS fix. Any replacement must preserve ordered writes, deferred submission
completion and shutdown wakeups. No emulator source change is installed by
this profiling trial.


On 2026-11-08 the user authorizes a source-level experiment for Eglantine's
GPU split drain. Keep the pinned upstream checkout, builds, saves and input
devices isolated from the installed room. Compare unmodified and modified
binaries built with identical options and runtime dependencies, rather than
attributing a local-build versus official-package difference to the patch.
The progress wait must retain command completion, deferred submission and
front-before-back shutdown ownership. This extends D1 with a bounded local
emulator investigation; it does not authorize a new emulator or an untested
production replacement. The [60 FPS plan](../plan-60fps-switch2-2026-11-08.md)
separates measured bottlenecks from hypotheses and future acceptance checks.


The source experiment on 2026-11-08 compiles and verifies the actual changed
GPU object after detecting and excluding a stale-object candidate. Runtime
activation and targeted disassembly now supplement executable hashes.
Four matched-cache phases alternate original and notification-based waits:
21.28 versus 20.71 native presentations/s, with front-thread CPU falling
from 80.46% to 36.86% of one logical CPU. Keep the prototype isolated and the
installed standard engine in split mode 0. A separate resolution alternation
returns 21.68 versus 21.63 presentations/s, giving no pixel-count gain here.
The CPU sample points primarily to FrontDmaRead among drain callers; investigate
valid argument snapshots and precise dependencies before removing waits.
Save/write/restart and ground movement succeed in the private patched run.
Known mesh omissions, an unreproduced unmodified Vulkan allocation failure,
and unproven thermal causality remain explicit limits. The dated plan records
milestones and acceptance evidence for 30, 45 and 60 native frames/s; none is a
promised gain from this patch.

The next authorized source experiment on 2026-11-08 targets MME argument
reads. Its separate diagnostic records 845,091 reads over 50.02 seconds,
with no buffer download required and no read page marked GPU-written in
that scene. Preserve command ordering, including queued draw writes, but
investigate waiting for consumed entries without also claiming scheduler
idleness for CPU-owned arguments. Reuse existing versioned GPU copies only
when current; unknown data keeps the original drain/flush fallback.
Expose the extracted existing copy-validity state to negative tests.
Compare one identical local executable with the experiment disabled and
enabled; do not label that disabled control an untouched upstream package.
An unrelated CI starting before the comparison delays performance phases
without being interrupted. No production engine change is authorized by
the diagnostic alone.

The four retained phases complete normally: the disabled control pools at
22.13 native presentations/s and the enabled variant at 22.51, an observed
1.70% difference over two phases per condition. Retained window coverage is
unequal and front CPU remains about 80% of one logical CPU. Keep the patch
isolated and the installed standard in mode 0. The separate post-phase CPU
sample still attributes 51.5% of front user cycles to waiting for consumed
commands. Back-thread buffer binding and synchronization remain measured
targets, with overlapping call-stack shares rather than additive FPS gains.
Track precise dependencies before removing another barrier; measure physical
GPU work before treating this as a CPU-only limit. An option-disabled boot
also failed before gameplay with the prior Vulkan allocation-error pattern;
the four normal retained runs do not prove that failure fixed. Private ground
save/reload succeeds, but full-world rendering, new zones and precise AV timing
remain unvalidated. Production config and four progress files are unchanged.


On 2026-11-08 the third isolated source prototype measures buffer synchronization
requests separately from real upload traffic: roughly 139,000 requests/s and
74.43 MiB/s over four complete multi-row diagnostic windows. A conservative
CPU-dirty/untracked-page summary skips some clean manager scans while retaining
tracking rearm and cached-write semantics. Five targeted mutants fail and both
full test configurations pass 241 tests, with four network tests skipped.
Four matched-cache mode-0 phases alternate pristine local upstream and the
complete candidate, diagnostics disabled: 22.37 versus 21.34 presentations/s,
an observed 4.61% regression. Do not install the candidate. This comparison
includes summary maintenance and dormant diagnostic branches; it does not
causally isolate the regression to one of them. Six complete Vulkan timestamp
captures validate the diagnostic path, but overlapping intervals and thousands
of added timestamp commands prohibit treating these as an unperturbed per-frame
GPU budget. Prefer fewer pass-level timestamps with an overhead alternation
before declaring either CPU or hardware the sole limit. Keep the installed
standard in mode 0 and retain known mesh omissions as a separate acceptance
failure. The dated plan and report record the next concrete changes and their
required evidence. The user's own game was stopped through the normal worker
lifecycle only after their explicit confirmation, independently of lab saves.


On 2026-11-09 the coarse GPU study begun at 23:25 UTC on November 8 completes.
Keep it isolated and disabled in production. It reuses existing upload/execution
submissions and rotates one guest compute program, sampling one frame in 60.
Four same-binary alternating phases pool at 22.36 presents/s disabled and 21.75
enabled, a 2.74% observed regression whose sign differs between repetitions.
Seven long frames occur in the last enabled phase; do not certify transparency
or attribute every long frame to the probe. The disabled binary retains dormant
branches and native-key lookup, so this is activation overhead only. 64 complete
camera captures show median upload 0.80 ms, execution 24.87 ms and 155 submission
segments. TOP/BOTTOM intervals overlap, contain pipeline effects, and do not
establish an exclusive uninstrumented GPU budget. Count observed and timed
programs explicitly: 128 survey captures missed a frequent program despite 77
observed programs. A forced target is absent in the saved ground view and the
negative assertion rejects that run; seven actual balcony samples later measure
it at 0.039 ms median. One rare original-scene program remains unmeasured. Guest
program windows are not exclusive shader costs and do not identify internal
emulator compute passes. Investigate small submission/dependency and binding
costs without dropping GPU writes, CPU readback waits, presentation or shutdown
flushes. No 60 FPS claim or new speed patch follows from this diagnostic alone.
The final engine passes 241 tests in each flag configuration with four network
skips; four deliberate mutants fail. Private ground save/resume and stereo
signal pass; no zone or precise AV check is claimed. All eight production
progress files and installed config remain unchanged, own devices/containers
are removed and the system observer is restored. No commit, push or remote CI.

## Per-title Switch 2 engine selection, 2026-11-10

The qualified Zelda candidate keeps the existing room adapter and capture.
An optional `engines_by_title` table selects exactly `image`, `engine` and
`revision` for a validated base title. `main` resolves one copied configuration
before both `launch` and `serve`, so the helper image, engine image, executable
mount and revision cache agree. Other titles keep the global engine triple.
Every configured entry must be complete and valid; state, controllers and
display settings cannot be overridden through it.

Reason: the existing global Switch 2 configuration also serves Mario Tennis,
which has not qualified this Zelda profile. The real-entrypoint filesystem
test first receives the old image for Zelda, passes after selection, and fails
again when selection is deliberately disabled. It also proves the unconfigured
title retains its engine and cache while both use the original state root.

This is selection infrastructure, not approval of constant 30 FPS. The private
browser trial completes 90 seconds of requested movement but its complete WSI
windows contain one 113.149 ms interval. A separate visit reaches an unnamed
interior without proving new-map loading performance. Keep the candidate's
exact profile and diagnostics until a changed configuration is qualified.
Preserve a pre-activation NAND copy: restoring an old engine does not establish
save-format compatibility. No remote CI result is inferred from the local gate.

The following isolated real-room trial exercises the actual per-title routing
and installed package before activation. Both helper and engine use the pinned
image, the selected revision cache and the private save root; 141 settings pass
before and after 90 seconds of browser-origin inputs. Complete WSI windows
average 29.3054/s, maximum 65.824 ms, without proving constant 30. After cleanup,
22 NAND files from two slots are backed up and eight progression hashes remain
unchanged. Only Zelda's engine triple is activated atomically for future starts;
the legacy global triple remains and no live room is restarted. Evidence:
`spikes/switch2-room/title-profile-installation-2026-11-10.json`.

### 10 November 2026: imported saves and account ownership

Complete-save availability is filesystem evidence, queried through the worker's
read-only `/saves` route in catalogue order. A directory named `debloquee` is not
evidence: Zelda created ordinary progression there. `unlocked.json` records an
explicitly qualified import and its payload paths. The reader requires every
payload to remain a nonempty regular file inside the slot. It rejects malformed
receipts, unknown versions and symbolic links. It does not infer completion flags
for arbitrary game formats. The import tools write the receipt; ordinary play
never does. The lobby rechecks availability before preparation and launch, and
the worker rechecks before acting on an unlocked choice.

For an authenticated account, codes 0 and 2 use the same personal slot. Code 0
requests a new game once, moving previous progress into history; code 2 resumes
without resetting it. Code 1 remains the shared imported save. Anonymous launch
keeps the existing shared fresh slot. Only the lobby's authenticated login names
a personal slot. A readable prefix plus the full SHA-256 identity digest replaces
the lossy name alone: two distinct logins with matching cleaned punctuation were
shown to collide in a failing test on 10 November.

Personal Dolphin storage is common to the numbered rooms, with a lock for each
game and identity. The Docker helper mounts only the selected account's payload
onto its ordinary path below the room's existing `saves` directory. This retains
the invariant that card/NAND links remain visible inside the container, and keeps
direct persistent writes. There is no exit-time copy back to lose on a crash.
Switch adapters already use shared title storage. Their personal slots use the
same identity key and one-shot new-game action. Legacy migration retains source
directories and requires a unique match to a known authenticated identity.

**Amended 2026-12-08: a personal Wii save never wrote, and now keeps its own
NAND in its slot.** The invariant above held for GameCube only. Since 50597e6
(2026-11-21), `docker/dolphin-in-docker.sh` mounts the person's slot apart
(`-v <personal>:<session>/saves/...`), and the room NAND's
`Wii/title/<high>/<low>/data` was a link into that mount. A Wii game does not
write its save in place: it writes it into the NAND's `/tmp`, then renames it
into its data. `/tmp` stayed on the session's mount, the data on the
person's, and Linux refuses a rename between two mounts (EXDEV), even when
both come from the same disk. Mario Kart Wii showed « Could not write
to/read from Wii System Memory. » and Mario Party 9 left its save in `/tmp`:
no personal Wii save ever wrote, save 1 included, on `main` 74ec223 as on
D86's branch (Dolphin lab of 2026-12-08, `labo-dol/rapport.md` §3).
Production had no personal Wii folder, so nobody lost a game. The same
rename had stopped LittleBigPlanet 3 on 2026-12-05 (D73, second and third
amendments); nobody reread this mount from that angle. No test without a
real game could see it: the worker's tests and the golden files check the
link and the mount, not a rename the game makes inside them.

Read in Dolphin 216ffb45: at each IOS start, `/tmp` is erased and recreated
as a real folder (`Core/IOS/FS/FileSystemProxy.cpp:89-92`; `remove_all`
removes a link without following it), so `/tmp` cannot be a link; it also
carries the `SYSCONF` and the disc's TMD; and Dolphin copies instead of
renaming only between NAND redirections, which no room sets, and that copy is
not atomic. The whole NAND must therefore sit on the person's mount, which
shows only that person's save: a personal Wii save gets
`-C Dolphin.General.NANDRootPath=<slot>/Wii` (`nand::root_override`,
`core/crates/emulator/src/nand.rs`, called by `prepare_saves`), and its data
live at their natural place, `<slot>/Wii/title/<high>/<low>/data`, with no
link. The room's NAND no longer leads there. Unchanged: the common new game
(`neuve`, through the room NAND's link), GameCube (card links), and the
helper's single mount. When the save is released (`Drop for Personal`, its
lock still held, after Dolphin's container stops), `nand::tidy` removes what
Dolphin recreates at each start (`fst.bin`, `SYSCONF`, `setting.txt`, the
WiiConnect24 files, ticket, TMD, `uid.sys`) and keeps only
`title/<high>/<low>/data` of titles that are not system titles (`00000001`):
the lobby's card counts every file of a slot, and would otherwise call
« written » a save the game never wrote. The tidy follows no link (D36):
folder by folder with `O_NOFOLLOW | O_DIRECTORY | O_NONBLOCK`, then
`unlinkat`, at most 16 levels deep. No migration: the five game folders of
production's `personal-saves` held only `.gci` files that day.

Proof: five `nand` tests (only game data and `.gci` files stay; a slot
without a NAND untouched; a link at each of nine levels never followed; a
20-level tree stops the tidy, 12 pass; the setting is `<slot>/Wii`, a `=` in
the path refused), `personal`'s test with its twin (an adapter save, never
mounted, untouched), and the worker's
`a_personal_wii_save_gets_its_own_nand_in_its_slot` with its twins (a Wii new
game keeps its link without the setting; a personal GameCube save keeps its
cards). Seven mutants red on their test; the eighth, the line
`config.overrides.extend(nand)` removed, red only in the lab, since no Rust
test runs `run()`. Lab of 2026-12-08, 08:29 to 08:53 UTC, the real worker and
Dolphin on a frozen copy (`labo-dol2/`): Mario Kart Wii saves 1 and 2 each
created their licence with a different Mii and resumed it; Mario Party 9
said « Creating save data » then « Loading save data » for each; Mario Kart
Double Dash save 1 got no NAND setting and its `.gci` at the slot's root; the
common new game wrote `rksys.dat` into `neuve`; a worker of 305c24c showed
the error again; after the tidy, the lobby listed each Mario Kart Wii save at
2,996,896 bytes, exactly its four data files. Not proven: each game of a
personal Wii save now starts from a fresh NAND, so it sees neither another
game's data of the room (bonuses between games) nor the room's Miis (no
production room has any), and its `SYSCONF` comes from Dolphin's settings;
during a game, and after a worker killed by SIGKILL, the slot still holds
Dolphin's NAND and the card counts it until that save's next game tidies it
(seen after a normal stop and a SIGTERM, never a SIGKILL); a tidy while an
orphan container still writes; a game renaming into another title's data
(same mount now, not tried); an old personal Wii layout with files at the
slot's root would not be migrated, and production has none.

## Lobby doors, 2026-11-21

Four decisions close the control-plane findings of the 2026-11-20 audit. The
logbook entry « 21 novembre : fermer les portes du salon » tells the tests and
what each one showed on the previous code.

**Writes carry the page's origin.** One FastAPI dependency, `same_origin`, is
attached to the application rather than to each route, so a route added later
inherits it. It lets reads through. A write needs exactly one `Origin` listed
in `NEL3AB_ORIGINS`, the same list the lobby socket uses, and, when the browser
sends `Sec-Fetch-Site`, the value `same-origin` or `none`. Rejected: a guard per
route, because a later route can forget it. A test walks the effective routes
and fails on a write without the guard. Consequence: a non-browser client that
writes must send a listed origin, and local Vite development must add its own.

**Closing a room is the chief's decision.** Opening needs any identity. Closing
needs the chief of that room or `NEL3AB_ADMIN`: 401 without identity, 403
otherwise. An empty room has no chief; only the administrator closes it before
the automatic close. Rejected: letting anybody close an empty room, because a
chief reloading a page leaves it empty for a moment.

**A room controller carries its number.** `describe` reads presence under the
controller's own number, `Salons.poser` refuses a controller born for another
room, and the retained chief is kept per room. The room number became a
required parameter where it defaulted to room 1 or to every room.

**Public payloads carry an opaque mark, never a login.** `Person.login` is
replaced by `id`, the first 16 hex characters of HMAC-SHA256(login) under a
32-byte machine secret stored beside the nicknames, and `moi`, computed for each
receiving socket and each `GET /api/room` request. Rejected: a bare SHA-256 of
the login, which anyone can recompute from a guessed address. Cost: one copy of
the room state per page, measured at 71 µs per page on a synthetic 60-game room.

**Remaining, D14:** identity still trusts whatever reaches the loopback port,
header or forwarded address. A local process can claim any identity,
including the administrator's. The topology is unchanged on purpose; a Unix
socket reachable only by the proxies, or a proxy-held secret, are candidates
that have not been tried.

## Switch titles read by the game import, 2026-11-21

The import (`/importer`) registers a Switch base game by writing its
`<file>.nel3ab.json` sidecar. The logbook entry « 21 novembre : la Switch se
range aussi » tells the tests and the check against the real library.

**The lobby reads one line of the console's keys.** The title identifier sits
in each NCA header, encrypted with the console's header key. The lobby takes
the path of the private `prod.keys` from `NEL3AB_SWITCH_KEYS`, with no default,
and reads only its `header_key` line, each time an upload is finished. The key
stays in memory, inside an object whose representation omits it, and no
message quotes a value read from the file. Weighed: the lobby is reachable
through the proxy, but it already runs as the account that owns `prod.keys`.
Code running inside the lobby could read the file anyway, so holding the line
adds no access; what must not happen is the key leaving through a response or
a log. Rejected: a separate process holding the key, because it would add a
second service for no access the lobby lacks; Docker, for the reason the import
already gave (a Docker client is root in practice).

**Two checks prove the key and the bytes.** AES-128-XTS over 0x200-byte
sectors, sector number big-endian, decrypts only the first 0xC00 bytes of each
NCA. Every NCA must show « NCA3 » or « NCA2 » and announce the exact size of its
container entry, or the whole file is refused. The Meta NCA's identifier then
decides: base game (low 13 bits zero), update (plus 0x800), add-on (plus 0x1000
and an index). Anything else, several games in one file, or a base without its
Program NCA stays « à confirmer ». The CNMT body, which states the type itself,
needs another key and is not read.

**A base title is registered once.** A title already registered by a sidecar
lying beside its game, or listed with a game in the rooms' catalogue (D24), is
refused as a duplicate: saves are keyed by title. The
sidecar is written before the game, under a provisional name, then linked
without replacement; it is removed if the game link fails, compared by an
inode still held open. `consoles/fiche-switch.json` is the contract: the Python
test compares the lobby's output to it, and an `emulator::switch` test passes
it to `registered`.

**Not done:** updates and add-ons stay in quarantine with their own state; the
game's display name comes from the file name, since the NACP title needs
key-area or title-key decryption; the key generation is reported, not compared
with the keys the room holds.

## One address, and import rights given from the page, 2026-11-21

The owner asked that everything go through `nel3ab.app`, and that he choose
from the interface who may upload games. The logbook entries « 21 novembre :
donner la clé du quai depuis la page » and « 21 novembre : une seule adresse »
tell the tests and the measurements.

**The `.ts.net` doors only redirect.** tailscaled still terminates TLS on
`:8443` and `:8444`, but proxies them to two loopback-only Caddy sites that
answer 302 to `https://nel3ab.app{uri}` and `https://nel3ab.app/docs{uri}`.
The path follows, so a deep link lands in place. The `.ts.net` origin leaves
`NEL3AB_ORIGINS`: no page is served from it, so it has no reason to write.
Rejected: switching the doors off, because old links would then fail without
saying where the room went; a 301, because browsers keep it forever and
undoing it would need every visitor's cache cleared. Cost: the door that
needed no upkeep is no longer a fallback if the certificate renewal breaks;
the Caddyfile states the one command that reopens it.

**Three sources of the right to upload, one editable.** The administrator and
`NEL3AB_IMPORTEURS` keep theirs. The page adds and removes only the addresses
it named, stored in `NEL3AB_IMPORTEURS_FILE` (mode 600, written before the
answer, read once at start). The page shows the first two without a button,
and the API answers 409 rather than pretending to remove a right that comes
from elsewhere. An unreadable file grants nothing and is never overwritten:
writes answer 503 until it is repaired by hand. Rejected: making the file
replace the environment list, because a typo in the page would then lock out
a right the owner wrote on purpose; replacing an unreadable file as the
nickname store does, because a right lost in silence does not show.

**The list comes from tailscaled and from the lobby.** tailscaled's local
status names every account with a device that can reach this machine;
`ShareeNode` marks guests of a share, and tagged devices are left out. The
nickname store adds everyone who already came. The list shows addresses, so
only the administrator may read it (401 or 403 otherwise), and the global
origin guard covers its writes.

## Xbox 360 room, 2026-11-21

The owner asked to play the Xbox 360 and to test it himself, with every
capture and measurement needed to improve it. The logbook entry « 21 novembre :
la Xbox 360 devient jouable » tells the research and the tests;
`docs/xbox360.md` is the operating note.

**An adapter of the Switch room, not a new room.** `docker/xbox360-room.py`
hands an `EngineLaunch` to the shared `serve()`: same image (by digest), Sway,
capture, PulseAudio sink, four virtual Xbox 360 pads, stop order. Xenia Edge
`01ca7a5` is installed outside the repository, unpacked without execution and
its AppImage checked against the published hash. Rejected: a dedicated image,
because the Switch image already ran Sonic to its intro on the Radeon, and a
new image would have to repeat the pad-helper proof the rules require.

**Registered by sidecar, with the title of the disc's `default.xex`.** The
importer walks the XDVDFS directory tree to the executable and reads the
title from its execution header (8 hex digits). `Console::valid_title` gives
each family its own title shape; the 16-digit Switch rule had been written in
four places. Only whole discs (`iso`) are registered: a lone `default.xex`
lacks its game, and Games on Demand packages span several files the upload
does not keep together. A game left in quarantine before its console became
playable is re-examined in place (`imports/reexaminer.py`).

**Four profiles written before the first launch.** Without a signed-in
profile Xenia shows a modal « No Profiles Found » over the picture and delays
full screen; no option removes it. The adapter writes four offline `Account`
files encrypted exactly as Xenia's `EncryptAccountFile` (HMAC-SHA1, RC4) and
signs them into the four slots. The key is a console key published in
Xenia's code; it stays out of the repository in a 0600 file the configuration
names, like the Switch keys. Rejected: shipping the key in the repository,
which is public; asking players to click « Create profile », which the stream
cannot do.

**X stays left and Y stays top.** The pad helper gains a layout chosen by the
adapter. The Switch keeps its swap for Ryubing's profile; the Xbox 360 sends
the page's X as BTN_X, which Xenia's SDL mapping (pinned by
`--mappings_file`) reads as the left button.

**Measured by design.** Xenia prints no frame rate, but prefixes every log
line with the count of frames the game presented. `--guest_scheduler_stats`
adds one line per second; `spikes/xbox360/xenia.sh` timestamps every line,
and `just xbox360-releve` turns them into frames per second per window. A
screenshot every 30 s lands in the save slot. The black box knows Xenia by
its kernel name, `xenia_edge`. No lock yet: it waits for the measured cost.

**Amended the same evening: X11 through Xwayland, full screen by Xenia.** The
first game kept 59.5 game frames a second while the picture stopped after
40 seconds; one resize showed one new frame. Under Wayland, Xenia Edge routes
every frame through a UI-thread paint request (`presenter.cc`), and
`WxWindow::RequestPaintImpl` stores the GLib idle-source id in a plain field
both threads write: if the UI thread runs the request before the GPU thread
stores the id, the stale id blocks every later request. The code is unchanged
at Edge's head of 2026-11-21. Under X11 the GPU thread presents by itself
unless an ImGui drawer is on screen, so the Xbox 360 room starts Sway with
`xwayland force` (`NEL3AB_SWAY_X11=1`), runs Xenia with `GDK_BACKEND=x11`, and
turns achievement notifications off. Sway no longer forces that window full
screen: a compositor-forced state makes wxGTK's `ShowFullScreen(true)` return
before it hides the menu bar. Rejected for now: building Edge with the race
fixed, which would make this project the maintainer of an emulator build; a
watchdog that resizes the window, which the experiment showed yields one
frame. Measured the same evening: 12.5 minutes under X11 with no
`capture_quiet`, a median of 60 delivered frames a second, a 1280x720
immediate-mode swapchain with no menu bar, and Xwayland at 4 CPU seconds in
14 minutes. One game, one player.

**Amended 2026-11-22: no longer marked experimental.** At the owner's request,
after the 12.5-minute Sonic game under X11 of 2026-11-21. `consoles/consoles.json`
sets `experimental: false` for `x360`, and `Console::experimental()` now
matches the Switch 2 only. The flag had four readers: the page's folder label
(« (expérimental) »), the crate's const fn checked against the manifest (D22),
the lobby's `ConsoleVue.experimental` on `/api/me/sauvegardes` (not displayed)
and the importer's console view (read by nothing). Nothing greyed a menu or
refused a launch because of it; that is `playable`. The note repeated the
status in words, so it was rewritten, and a page test refuses the word in any
manifest label or note: the status lives in the flag alone. The note was then
cut to 41 characters (« gâchettes tout ou rien, à-coups possibles »): at
90 characters the rendered menu truncated it just before the unproven part.
Unchanged: no lock; two Xbox 360 rooms together, or one beside a Switch room,
have not been measured. Weighed: keeping the mark until a four-player evening.
The owner chose one game; `docs/xbox360.md` lists what that game does not prove.

### D47: The pad-only mode is removed, and a stopped session stays stopped, 2026-11-27

On 2026-11-26 the owner's room page switched to « manette seule », which the
owner had not meant to choose. One path, read in the code and not
reproduced: the menu row was a radio group, which changes on a left or right
arrow, from the keyboard or from the controller. The browser kept the choice
(`nel3ab:padonly`). On a desk nothing said why the picture was black:
the notice needed the held-in-hand panel. Coming back to the picture rebuilt
the media session, and the old one, already stopped, was restarted in the
same instant: an `App` effect still called `video.start()` and
`sound.setIdle(false)` on it, and its sound wake-up listener, still attached,
restarted its sound on the click. The volume set only the new session, so at
0 % the old one kept playing. Evidence: the worker's journal counted two
pages listening and two watching for one page, from 23:44:33 to 23:53:53 UTC,
while the lobby saw one visit and the page reported its own sound closed from
23:49:30. On the `etats-navigateur` bench, the round trip left two picture
sockets open. `media/session-fin.test.ts` reopens the picture through
`video.start()` and the sound through a click on a stopped session.

Decision (the owner, 2026-11-27): the mode is removed entirely. Weighed:
keeping it on touch devices only, changed by an explicit confirmation, with a
« Remettre l'image » button. What is given up: 13.6 Mbit/s per device beside
a television (a Dolphin p95 of 2026-08-19). The page stops reading the key and
erases it at boot (`oublierManetteSeule`). The lobby no longer records the
`manette` flag an older tab still sends. Gone with it: the menu row,
`ManetteSeule` and its latency sentence, the `seule` role and geometry of
`lib/cadre`, the loading and veil exceptions, the link state's `manetteSeule`
signal and `Session.padOnly`. `useSession` builds one session per page.

Whatever rebuilds a session later, a stopped one stays stopped.
`Session.stop()` calls `VideoStream.fermer()`, after which `start` does
nothing; `stop` stays a pause, used when the room is idle. `SoundStream.stop()`
is final for `start` and `connect`. Each guard has its own failing line in
`session-fin.test.ts`, and its twin pauses and resumes a live session. The
browser proof is the `sourdine-une-session` step: a device that kept « oui »
gets one picture socket and one sound socket, the menu has no such row, and
the column's mute closes the only sound socket while the picture stays. It is
red on the page of 6ad0415. `colonne.mjs` (`just browser-colonne`) needed the
mode to show a column without pictures; its checks moved to the
`colonne-tiree` step on the bench, which sends pictures. That step found the
volume figure 12 px outside a 256 px column on the page in service, fixed by
letting the slider shrink (`min-w-0`). The first overflow now comes at
192 px, so 256 px is a choice and no longer a measured floor.

### D48: The page's jitter margin grows on bursts, capped 30 ms above its start, 2026-11-27

The page drops a decoded picture for two opposite reasons. A queue overflow
says the schedule is too late for the queue: on 2026-08-17, growing the
margin made it worse. Catching up a picture that arrived after its time says
the schedule is too early. Since 2026-09-09 both drops went into one counter,
and a single drop in a window stopped the margin from growing. On 2026-11-26
a remote player's page (Firefox 160 on a Mac, through Tailscale) kept its
margin on its 3 ms floor for 4 min 21 s, with 515 empty-queue episodes and
460 pictures never shown, while the capture held a regular 60 pictures a
second. These are findings VID-1 and DON-1 of the read-only audit of the
Switch 1 chain (2026-11-27).

Weighed:

1. Keep the rule. The margin then depends on the luck of a window without
   any drop.
2. Separate the two drops, with no bound. The audit's simulation gives a
   margin of 54 to 64 ms and a median delay at the glass of 85 to 143 ms.
3. Separate the two drops and cap what a catch-up lets the margin add. The
   owner chose this on 2026-11-27: « lisse, retard plafonné » (smooth, with a
   capped delay).
4. A « reactive or smooth » setting for each player. Postponed until an
   evening shows that players feel the difference.

Decision: option 3. A catch-up no longer blocks the margin. On starvation the
margin grows up to 36 ms (its 6 ms start plus 30), and without starvation it
comes down. An overflow still blocks it, as on 2026-08-17. Above 36 ms the
margin follows the old rule, computed from the same windows. The automatic
switch to the half format is decided on the margin the old rule would have
set. The old rule stays behind `?marge=ancienne`, so one page can be compared
with itself blind, and the page's ten-second report names the rule in
service (`marge`). On a screen twice as fast as the source (120 Hz for 60
pictures a second), a picture one period late is now shown for one tick
instead of dropped.

Consequences. On a bursty link the schedule can take up to 30 ms more. In
simulation, with 130 ms held back once a second for 30 s, drops fall from
126 to 78 and the longest stop from 142 to 133 ms, while starvation episodes
stay at 56 and the schedule rises from 81 to 113 ms. The cap does not cover a
130 ms hole, so the audit's target of fewer than 0.5 starvations a second is
not reached. On the states bench (headless Chrome at 60 Hz, bursts of 100 to
150 ms) the margin reaches 36 ms, and stays at 3 or 4 ms on the page of
b5f21f8. A simulation and a bench are not an evening: the gain for the eye is
not proven. It is judged at the owner's, on the remote player's link, in
alternating phases between the default page and `?marge=ancienne`.

The cap is one constant, `CATCHUP_SLACK_MAX` in `front/src/media/clock.ts`.
The margin's step is a pure function in the same file, `pasDeMarge`, and a
test checks that the half format switches in the same window as under the
old rule. The branch report had called the opposite mutant equivalent. The
review found a sequence of windows where that mutant switched one window
later, at window 29 instead of 28.

### D49: The page can give back the sound delay of a burst, but only under `?son=rendre`, 2026-11-27

The page places each sound chunk right after the previous one. The real
queue came back to its target only through a gap. After a stop followed by
its burst, the delay stayed for the whole session: 320 ms in the sound bench
after a 300 ms stop, while the report's `son.avance`, which is the target of
the next re-anchoring, read 10. A sound card slightly slower than the room
did the same, up to the 500 ms bound of the scheduler (audit finding SON-1).

Weighed:

1. Keep the rule. The sound stays late on the picture, and the lip-sync
   option carries that delay over to the picture.
2. Re-anchor at once when the queue exceeds its target. Each re-anchoring is
   a sound gap.
3. Cut gradually, with a fade, what the smallest queue of the last two
   seconds holds above the lead.
4. Resample the sound slightly in an AudioWorklet. Gentler to the ear, much
   more code: postponed.

Decision: option 3 is written but off by default (review of 2026-11-27). The
cut runs only when the room's address carries `?son=rendre`, read by
`rendreDeLAdresse` in `front/src/media/sound.ts`. It starts 10 ms above the
lead and cuts one chunk in five at most. It keeps 2 ms of the cut chunk,
faded out, and fades the next chunk in over 2 ms. No cut leaves the queue
under the lead. The page reads the smallest queue rather than the mean, so it
never cuts what the jitter needs. The report writes the real queue
(`son.file`) and the sound given back (`son.rendu`), null while the cut is
off. The two address flags combine: `?marge=ancienne&son=rendre`.

Why off. On a link whose stalls come back with different sizes, the cut also
gives back the margin that the next, longer stall would have used, and that
stall becomes a gap. The first negative twin was a link with ±8 ms of jitter
and no stall. In the sound bench, in simulated time over ten minutes, stalls
of 100 to 160 ms every 0.7 to 1.3 s made 31 sound gaps with the cut and 2
without it. Every 3 to 10 s they made 37 against 2, and every 10 to 40 s,
33 against 1, while the median queue fell only by 15 to 20 ms. The remote
player's link stalled 117 to 166 ms in every ten-second window on
2026-11-26, and that player's sound had no gap for six minutes. Regular 130 ms stalls,
the only shape the first tests knew, cost no extra gap. Three other settings
were tried in the same bench: the smallest queue read over 10 s to 5 min, a
pause after a gap, and 30 s of calm before any cut. Each keeps extra gaps
somewhere, or lets the clock drift climb back to 171 ms. These shapes of
stall are invented. The real shape of that link is not known yet; `son.file`
will show it.

Consequences. By default the sound keeps the delay of a burst, as before
2026-11-27, and does not cut on stalls. Under `?son=rendre` it comes back
within seconds to its lead: in the bench, from 320 to 24 ms in two
two-second windows, and a sound card 500 ppm slower than the room stays
between 14 and 22 ms for six minutes instead of climbing to 190. Every stall
longer than the earlier ones then becomes a gap. What the ear hears of a cut
is not measured. The choice is the owner's, on a real evening, in alternating
phases with and without `?son=rendre`, reading `son.trous`, `son.file` and
`son.rendu`, then listening. A test (`son-hoquets.test.ts`) fails if the cut
comes back on by default: 8 gaps in two minutes, against 2.

### D50: A Switch pad is a level, but a button edge holds one picture, 2026-11-27

Since the 64-deep input queue became one slot per port (logbook, § 6.13),
each seat keeps only its newest state, and the Switch pads thread hands only
that one to `pads.py`. That is right for a stick. On 2026-11-26 the remote
player's frames reached the worker in bursts: 18 % of picture intervals
received no frame (audit finding ENT-1). A press and its release in one burst
left only the release in the slot, or reached the virtual pad microseconds
apart, and the game reads its pad once a picture (ENT-2). A test measured
27 to 31 µs of press on the pad.

Decision. The slot also keeps two masks: the buttons that went down and the
buttons that went up in the states nobody took (`browser::Unread`). The
Switch pads thread (`transport::edges`) tells a lost edge, and keeps every
button in its new state for at least `HOLD`, 20 ms, before it follows the
page. A rescued edge waits too, until the previous edge of the same button
has held for `HOLD`; each seat keeps a mask of owed edges for that. Rescued
at once, a release cut the press before it to 5 ms, which the game could miss
(review of 2026-11-27). One pending state per seat and a few masks, never a
queue: two lost edges of the same button merge into one if the first is not
told yet, and a triple edge in one read (press, release, press) is still
lost. The thread wakes at the due time instead of its 50 ms idle wait.
Sticks stay last-wins. Dolphin is unchanged.

Weighed. A queue of states would keep every edge, but a burst after a gap
would become a delay that piles up. Sending both states back to back does
not help: they reach uinput within microseconds. Lengthening presses only
would lose a release between two presses, and a double tap would read as
one.

Cost. A press shorter than 20 ms reaches the game as 20 ms. A new press less
than 20 ms after a release waits up to 20 ms. 20 ms is one picture at 60 Hz
plus a margin: chosen, not measured. The worker still sends `pads.py` one
state per received frame, identical or not: `pads.py` releases a seat left
one second without a state, and the repeats keep a held button down. The
worker's line « salle externe » counts the edges rescued (`pads_rescued`)
and deferred (`pads_deferred`). Not yet run: `just switch-controls-test` on
the kernel's virtual devices, and the probe program that draws every button,
with 20 taps of 3 ms in one TCP segment, old worker against new, A B B A.

### D51: The black box pauses briefly per freeze, gives each page its start-up, keeps a summary per game and reads only cheap files, 2026-11-27

On the night of 2026-11-26, at 00:33:15 Paris time, the black box took a
« gel » capture of 33,386 ms: Smash was loading, and the page was waiting for
its first picture. That capture opened a five-minute pause, and the game's
only real freeze, 543 ms at 00:36:14, was not captured. Without the false
capture, the real 1,488 ms gap of 00:33:23 would have silenced it until
00:38:23: the pause itself was the defect. The samples said nothing of
thread waits, memory, the graphics card's neighbours or the kernel. The
slowest game of six weeks, Mario Tennis for two on 2026-10-30, had lost its
samples and page measures after seven days.

Decision:

1. A gap measured before a game's first picture is a start-up
   (« démarrage »), page by page. Each page closes its own start-up with its
   first window of pictures, within thirty seconds of the room's; a page that
   arrives mid-game has none. The loading gap that stays among a page's last
   six hundred intervals stays a start-up, written once. A start-up is
   written in the samples, without capture and without pause.
2. A freeze silences its room for one minute (`boite_noire_pause_gel_s`). A
   cadence drop keeps its five minutes. The same freeze takes one capture
   only, even when it lasts or stays visible in several windows of the page.
   A window without a picture continues a freeze only if the wait was
   already running at the end of the previous window.
3. At the end of each game a summary is written in `parties/` and never
   swept. What was not measured is written « non mesuré ». Samples and
   captures stay seven days, configurable (`NEL3AB_BOITE_NOIRE_JOURS`).
4. The two-second sample reads only files whose cost is measured. Process
   descriptors are read at capture only (`gpu-detenteurs.json`), and the
   driver's fdinfo statistics never.
5. Two phases on different kernels are not compared
   (`lire.comparer_phases`, `just boite-noire <day> --phases a-b,c-d`), and
   neither is a phase whose samples do not name their kernel.
6. A process whose descriptor links are refused counts as unreadable, never
   as holding nothing.

Rejected:

- Keep five minutes and exclude only the start-up. Replayed on the evening,
  the real 1,488 ms gap still silenced the freeze of 00:36:14.
- Ignore the first sixty seconds of a game. The real 1.5 s gap of 00:33:23
  was lost.
- Close the start-up for the whole room at the first page. Replayed with
  three pages, the second and third made a 33 s « gel » capture, and the
  real 1,488 ms gap was silenced.
- Keep samples longer. Page measures leave after seven days anyway, and the
  summary is enough to compare two evenings.
- Read fdinfo at every sample. Its cost is not qualified (rule 4 of
  CLAUDE.md).

Consequences. A real freeze in the first window of pictures of each page is
no longer captured. A summary weighs about 2 KiB for seven minutes and grows
by about 12 KiB per hour of play, estimated on invented windows. An evening
that freezes without pause takes up to one capture per minute and per room,
2 to 5 MB each. A freeze seen by several pages still takes a page capture,
then a room capture 2 to 4 s later: that scope rule is older than this
decision and is not settled. A sample costs 18.4 to 18.9 ms in median,
measured with a 123-thread stand-in process at rest, under the 30 ms bound.
The refusal behind item 6 is read in the kernel's code
(`proc_pid_readlink` calls `ptrace_may_access`), not yet observed under the
service, which holds CAP_DAC_READ_SEARCH. The summary names no person,
address or visit. None of this runs before the owner restarts
`nel3ab-boite-noire` with no room open.

### D52: Ryubing is configured by its command line, not by Config.json, 2026-11-27

Without a window, Ryubing reads Config.json only when it is given
`--use-main-config` (HeadlessRyujinx.cs:148-151); otherwise its configuration
comes from its command line alone. On 2026-11-26 its log said
« BackendThreading set to: On », then « Backend Threading (Auto): True ». The
`backend_threading: On` written on 2026-09-16 into the template and the
thirteen Switch saves never took effect. On Vulkan, Auto already means a
render thread, so players lost nothing. But a measurement that changed
Config.json would have compared two identical arms.

Decision. The room writes `--vsync-mode`, `--backend-threading` and
`--memory-manager-mode`, read from `switch.json` (`vsync_mode`,
`backend_threading`, `memory_manager_mode`). The defaults are the values in
effect that night: Switch, Auto, HostMapped. An unknown value stops the room
before any container starts; the names are case sensitive, as the engine's
parser is. Custom is refused while the room does not set
`--custom-refresh-rate`. The room does not pass `--use-main-config`.

Reasons. The thirteen Config.json files have drifted (versions 70 and 73),
and with `--use-main-config` the room would depend on each of them. A
measurement through Config.json would compare two identical arms.

Consequence. A new engine setting enters through `switch.json` and
`ENGINE_SETTINGS` (`docker/switch-room.py`), with its test. The proof of its
effect is the engine's own log line at the next start, not the command line.
That line has not been read yet: it waits for the next real start.

### D53: A capture's start-up and its relaunches, 2026-11-27

wlroots gives each new recorder one copy of what the screen already shows,
then nothing until the screen changes. On 2026-11-26 that copy, Sway's empty
output 4.5 s after the click, was taken for Smash's first picture.
`demarrages.jsonl` wrote 4.5 s for a start of about 38 s, and the 30-second
guard, counted from that copy, killed a healthy capture 3 s before the first
picture, while Smash loaded its shaders. On 2026-11-21, 36 relaunches of the
Xbox 360 room's capture in 21 minutes stayed invisible to the rule « three
failures in one minute ».

Decision. A recorder's first packet is neither sent to the worker nor counted
by the 30-second guard. The capture asks for a key frame at once and resumes
sending at the first IDR picture. Until the second packet the bound is
`START_LIMIT`, 90 s from the recorder's start; then 30 s without a packet
fail, as before. The recorder's process state is read at every check, so a
stopped recorder (state T) is named within 0.35 s. The sound keeps its 30 s
from the start: parec has no such copy.

The capture exits with 3 (`NOTHING_SHOWN`) when it sent no game picture, and
with 4 (`SHOWN_THEN_FAILED`) after a failure that follows a game picture. The
room stops after three failures in one minute, or, once a game picture was
shown, after three failures in a row without a picture between them. Only 4
arms the second rule. Any other code breaks the series without arming it.
Code 1 is not used for this: python3 also exits with 1 on an uncaught
exception, before any picture, and docker exec exits with 125 to 127, or 128
plus a signal.

Weighed. Starting the recorder only when Sway shows the game's window: not
kept, it adds a dependency on Sway's tree and leaves the copy of a mid-game
restart. Counting the first picture at 30 packets in one second: not kept, a
still first screen never gives them. Keeping the announced frozen picture
instead of stopping the room: left to the owner.

Costs. A mid-game restart loses one picture. A recorder alive but blocked
before its second packet is seen only at 90 s. A game that never draws
restarts its capture every 90 s without end. With the 90 s bound, a real
freeze stops the room about 3.5 minutes after it: the capture exits with 4,
then twice with 3. Not yet seen in a real room: three normal starts of
Smash and one of Mario Tennis, with no « no complete packet » line and 30 to
45 s written for Smash.

### D54: A new shader is waited for, never skipped, 2026-11-27

The owner asked for a game that stays steady with or without shaders being
compiled, at the pace of a console, without speeding the game up. The bench
of 27 November (`spikes/switch-room/banc-stabilite/`) dated every captured
picture and what Ryubing was doing at that moment, on the attract demo of
Mario Kart 8 Deluxe, which plays races on random tracks without a controller.

Without a new shader, the demo is steady: about six 10-second windows in ten
lose no picture, and what is lost falls on a track load (about 200 to 280 ms). With new shaders, a cold start loses about 900 pictures in under
five minutes. Each new program costs about 5 ms of translation on the GPU
thread and about 11.5 ms of driver compilation, and the render thread waits
for it (`ryubing-shader-probe.patch`, 564 programs measured).

Decision. Ryubing keeps waiting for a program that is being compiled. The
room does not skip the draws of a program that is not ready.

Reasons. Skipping them (`ryubing-async-shaders.patch`, `NEL3AB_ASYNC_SHADERS`)
cut the stalls of more than 25 ms from 151 to 70 on a cold start, but the
first demo race of that run stayed black for about 30 s, logo drawn, loading
icon absent, while the next race drew normally: a draw made once was skipped,
and what it set up stayed wrong. A second pair, with a picture every 3 s,
drew both races of the skipping arm, so the fault is intermittent. The
skipping arm also logged 40 « Background pipeline compile missed on draw »
against 0, because a later first draw comes in another state, and that
pipeline is then compiled on the render thread anyway. A console never shows
a missing or black scene; a stall at a first encounter is the lesser harm.

Rejected by measurement on the same bench, cold, Mario Kart 8 Deluxe:
`DOTNET_TieredCompilation=0` (translation 5.9 ms per program against 5.2) and
`DOTNET_TieredPGO=0` (5.35 ms); pipelines compiled without optimisation
(`ryubing-pipeline-noopt.patch`, 9.9 ms against 11.5, no fewer lost pictures,
and the cache would keep the less efficient shaders). Pinning the emulator to
cores was not tried: the whole engine used 1.6 cores during the demo, and its
threads waited less than 1 % of the time for a core.

Consequence. What steadies a game is a cache that has already seen its
content: each game's shader and driver caches are shared by its slots and
kept between games (`cache_mounts`), so each first encounter is paid once on
this machine. Warming a cache before players meet the content is the lever
left, and it writes production caches: the owner's decision. On 2026-11-28 the
owner decided against it: caches fill as people play, and nothing warms them
ahead.

### D55: A room stops the containers its killed adapter left, 2026-11-28

The engine and controller containers of a room live under dockerd, not in the
worker's process group. When the worker dies alone, its adapter sees stdin
close and stops them. When the adapter dies too, nothing does: the unit sends
SIGTERM, then kills the worker's whole group 90 s later (`KillMode=mixed`,
`TimeoutStopSec=90`), and an adapter can also be killed for memory. On
2026-11-27 a bench room whose session was cut ran its emulator six hours. The
slot lock dies with the adapter, so the next game could have started on the
same slot beside an emulator still writing its saves.

Decision. Each adapter holds a room lock (`salles/N/salle-externe.lock`) for
its whole life, which the kernel frees even on SIGKILL. `serve` takes it after
every check of the plan, then stops and removes, engine first then
controllers, every container carrying the room's `nel3ab.room-root` label:
under that lock, such a container can only be an orphan. A live adapter
holding the lock makes the new start refuse instead.

Reasons. The label already names the room (the black box reads it), and
Docker filters on it, so another room is never listed. Taking the lock in
`serve` rather than in `main` keeps the rule that a refused start runs no
Docker command (the golden refusal scenarios run none).

Costs. The first copy of the slot is taken before, in `main`: if the orphan
played this very slot, that copy may miss its last seconds, which the
orphan's own stop then writes into the slot. Proved on a real Mario Tennis
room killed with SIGKILL: both containers survived, and the relaunch stopped
and removed them before starting its own.

### D56: Ryubing runs the server garbage collector, four heaps, 2026-11-28

On 2026-11-28 the owner's only hitch during a Smash game was 837 ms without a
picture. The capture inside the container saw the gap, so neither the network
nor the encoder. The black box's rolling profile, named with Microsoft's
public symbols for the same build (c36ad71424f1), showed every thread stopped
for 800 ms but GPU.MainThread, and its 167 samples all inside
`WKS::GCHeap::GarbageCollectGeneration`, called from an allocation: a blocking,
compacting .NET collection on one thread, LOH compaction included. The owner
had refused engine code changes the same morning (too large, rewritten at each
update, too risky).

What could not be used. Ryubing's `GCLowLatency` option is read only by the
windowed host (`AppHost.cs`), and the room runs `--no-gui`. The runtime reads
`DOTNET_GCLatencyMode` only in debug builds (`gc_mechanisms::first_init`).
Startup hooks are off in a trimmed publish, and Ryubing is trimmed.

What was measured. `spikes/switch-room/gcmon` traces every pause from inside
the container and forces a full blocking collection every 30 s. Two campaigns
A B B A of 7 minutes on Smash, real cache copied. Workstation: 896 to 958
collections a phase, 9.3 to 9.8 s of pauses, the first compacting full
collection 597 to 627 ms (0.81 to 0.84 ms per promoted MB), at most 68 ms
after the first minute. Server, four heaps: 47 to 59 collections, 0.69 s of
pauses, that compaction 386 and 401 ms (0.32 and 0.35 ms/MB, later ones 0.12
to 0.23), at most 28 ms after the first minute. Eight heaps compacted faster
(238 and 317 ms) but made gen0 collections last 134 and 135 ms. Processor
time did not change (126 to 141 % of a core in both).

Decision. `ryubing_launch` gives the engine `DOTNET_gcServer=1`,
`DOTNET_GCHeapCount=4` and `DOTNET_GCNoAffinitize=1`. A fixed heap count also
turns off .NET 10's adaptive mode, which starts with one heap and sets
`ConserveMemory=5`. `"garbage_collector": "workstation"` in `switch.json`
returns to the old collector without a code change. Eden and Xenia share
`engine_environment` and get nothing.

Costs and limits. The container takes 1.2 to 1.6 GB more (7.5 to 7.9 GB at
its peak against 6.4 to 6.9). The collection that stopped Smash would last,
at the measured rates, about a third to a half as long, not zero: a full
compacting collection remains a visible pause. The bench scene is the title
screen and its demos, where no natural full blocking collection happened in
either arm; the owner's games are the test of how often one comes.

### D57: Places are GameCube ports, Aïn plays in full, the open game is highlighted, 2026-11-28

The owner asked, after living with the retro theme (D37, D46) for five days:
the four places drawn as GameCube controller ports "like we had", instead of
the round START buttons 1P to 4P; the mascot's animations visible at the
default « conseillé » level; the game whose sheet is open highlighted; and no
« Ouvrir sa fiche » under the shelves.

Places. `.rt-bouton-start` in `effets.css` now draws a port in CSS alone: a
black plastic housing outlined with `--start-eteint-trait` (3:1 on the panel
in both themes), a flat-bottomed, domed opening with three pins when the
place is free, closed by a plug in the player's colour when it is held. The
number stays written underneath, as text, because Aïn's anchors and the
browser drivers read it. CSS alone, because the worker's policy refuses
`data:` images, and because the room, its waiting room and the lobby's home
page (which receives `effets.css` as a copy) then change together without
touching their markup. The housing, hole and pins are object colours
(`--boitier-prise`, `--trou-prise`, `--broche-prise`), the same in both
themes; `--start-encre` left with the round button. The names avoid `--prise`,
which `test_page.py` forbids in the import page (the keyring's old plug
colour).

Aïn. Until now a scene played in full once per browser, then in its short
version (0.3 to 0.8 s): after a few days the owner saw only short versions,
and at « conseillé » nothing moved between room events. `version("auto")`
now plays the full version every time (the phone head still plays the short
one), and the eye follows the pointer and a click on Aïn makes him react at
« conseillé » as well as « tout ». The pointer is read once per gesture, at
most once per frame, never over the game picture, and nothing runs while
the pointer rests. « sobre » keeps the key pose only.

The open game. The cartridge whose sheet is open had only moved up 4 px. It
now takes a 4 px frame and its title in `--signal`, on a tinted background,
with a halo under the « halo » effect. `parcours.mjs` (`fiche-a-cote`) reads
the computed colours against the page's own `--signal` and requires the
other cartridges to keep their border; it fails on the page of 45bc020.

Not decided here: the launch animation per console and the livelier game
screen are proposals waiting for the owner's choice. Amended by D58, which
records them.

### D58: Full nicknames on places, the game enters its console, the game screen lives, 2026-11-28

The owner chose, the same evening, among the proposals D57 left open: "the
game enters its console" with better drawn consoles; three ideas for the
game screen, « Un ciel de pixels », « Une rangée, une console » and « Aïn
fait les rayons »; the GameCube ports, with one condition: the nickname
written in full.

Full nicknames. A place's label cut the name with an ellipsis, and under the
picture of a 1024 px screen (55 px per place) it showed no name at all; at
« tout » the « initiales » effect replaced it with three letters. On a place
(the room's row, its waiting room, the places of a closed room, the lobby's
home page), `Etiquette entier` now writes the whole name and no initials. The
label is a size container; the name's font is the largest of the three sizes
that fit it on one, two or three lines (13, 12 and 11 px caps), never under
9 px, from `--lettres` (the name's code points) and 0.78 em per sign, the
widest Pixelify capital measured that day; below the floor it wraps
anywhere. Each wrapped line keeps its own ribbon (`box-decoration-break`).
Under the picture, a panel narrower than 960 px hides the credit and gives
the role sentence to screen readers only, as phones already did; a place
narrower than 112 px puts the name under a 26 px port, its number beside it.
The label also gets the font and ink `places.css` always meant: `index.css`
declares a section label with the same class name later in the bundle, and
its font won. `noms-entiers` in `cadre.mjs` (room and waiting room, 14 sizes
and levels, 24-sign names of W and M) and in `salon.mjs` (6 sizes) read every
line of every name against its place and every clipping box, and fail on
1dd7413.

The game enters its console. `ConsoleLancement` draws the launched game's
console above the loading screen's title, in pixels (`lib/dessin-consoles`,
a 128 by 80 box): GameCube, Wii, Switch, Switch 2 and Xbox 360, redrawn with
outlines, highlights and shadows. The mini disc drops into the raised lid,
the disc enters the Wii's slot, which lights blue, the card goes down into
the Switch, the 360's tray comes out and back; then the light, the screen or
the ring of light, one seated place after another. A new effect,
« lancement » (« conseillé » and « tout »), plays it once in 3.2 s by steps;
without it, and under reduced motion, the drawing is its final pose. The
loading screen covers the game zone only until the first picture: nothing
passes over the picture. Under 470 px of zone height (a phone held upright),
the console stays hidden; the text needs the room. `lancement-console` in
`cadre.mjs` fails on 87cad6f.

The game screen. « ciel » (a new effect, « conseillé » and « tout »)
scrolls a three-plane pixel sky behind the shelves on its own canvas, 2 px
per pixel, 12 frames a second, still under reduced motion, absent at
« sobre »; it reads the `fx-ciel` class the sheet reads, stops when the idle
screen leaves, and is refused in the game zone like every socle layer. Each
row takes its console's tint (`--console-gc` and its siblings, 3:1 on the
black screen, title ink 4.5:1 on the 18 % tinted background, computed by
`regie.test.ts`), a small console before its title, and a tinted plank. When
a sheet opens beside the rows, Aïn plays « rayons » on the plateau of the
black screen 1.2 s later, at most once every 20 s: he walks under the chosen
cartridge (the `rayon` anchor, placed beside its button, since a button that
carries an anchor stops being a wall for the planner), looks up, hops with a
star, and walks back. He never walks over a cartridge; where the plan would
touch one, the planner falls back to the short version. `ecran-choix` in
`cadre.mjs` fails on 1dc456f on each of the three ideas.

### D59: The page follows the room's sound rate, and only a link hole grows the picture's slack, 2026-11-28

The whole-chain audit of 2026-11-28 (phase 1, read only) found two page
defects that every console shares. The owner then said « pour l'audit je te
laisse modifier ce que tu penses être le mieux ».

Sound (SON-5). On the owner's Smash game of 2026-11-28 the page's sound queue
went from 268 to 499 ms in fifteen minutes, then jumped: a resync, so a gap.
The worker counted 100.025 chunks of 10 ms a second on its own clock, a
source 254 ppm fast for the page's sound card. Each chunk is scheduled after
the previous one, so a fast source grows the queue for ever (one resync at
500 ms, every 20 to 30 minutes) and a slow one empties it (in the simulated
bench, 30 gaps in 30 minutes at +300 ppm). The only thing that gave the
excess back was the SON-1 cut, off by default since it turned recurring link
stalls into gaps (27 November, see `son-hoquets.test.ts`).

Decision. The page holds the queue's level with a rate correction of at most
1000 ppm (1.7 cents), proportional (20 ppm per ms) and integral (0.1 ppm per
ms and second), so it answers in about a hundred seconds: a drift reads over
minutes, a stall over tenths. The level it holds is the LARGEST queue of each
two-second window, taken at the first full window after a start, a reopen or a
resync. After a stall the burst brings the queue back to its level whatever
the stall's size, so the top does not move with stalls, only with the drift;
the smallest, which SON-1 read, falls by the whole stall and gave back the
margin the next, longer stall needed. The correction is applied by placing
one sample more or less in a chunk now and then, resampled linearly over the
whole chunk so the wave stays continuous; a sample dropped as such leaves a
step twice a natural one (measured by a 440 Hz sine in the bench, 0.057
against 0.029). Under `?son=rendre` the SON-1 arm stays exactly as reviewed,
without the tracking: both would give the same drift back twice. `?derive=non`
turns the tracking off for an evening comparison.

What the simulated bench shows (`son-derive.test.ts`, the real
`SoundStream`). At ±300 ppm for thirty minutes with ±8 ms of jitter, the
median queue stays within 15 ms of its first minute, without a gap; before,
it rose to 476 ms and resynced, or made 30 gaps. With the stalls of 26
November (100 to 160 ms every 0.7 to 1.3 s) for thirty minutes at ±254 ppm,
three seeds: 1 or 2 gaps with the tracking, 3 or 4 (fast source) and 22 to 24
(slow source) without. Without drift, nothing changes (2, 2 and 1 gaps either
way). Three minutes of stalls, five calm, three of stalls: the tracking keeps
the margin through the calm (2 gaps either way); a mutant reading the
smallest queue makes 5. Limits: the bench's card clock is continuous, not in
blocks of 128 samples, and nobody listened to it; whether the owner hears
anything is for an evening.

Picture (VID-8). The page grows its slack by 8 ms per two-second window with
two holes or more, a hole being a display tick with nothing to show more than
1.5 source periods after the last arrival. Between two Smash fights on 28
November, 11:12 to 11:14, the black box saw the room's own capture stop for
more than 100 ms in almost every five-second window: the game was loading. The
page counted those holes, and its schedule went from 6 to 86 ms, coming back
down over a minute. The same rule fired at the start of every stream on a fast
screen: before 30 source gaps are measured the page takes the screen's period
for the source's, and a regular 60 fps stream counted 28 to 30 holes in its
first half second at 120, 144 and 240 Hz, raising the slack from 3 to 12 ms.

Decision. A hole still counts in `starved` (the readout), but it counts for
the slack only once the picture that closes it says who made it
(`trouDeLaLiaison`): captured at the source's pace and arrived late (the link),
or captured as late as it arrived (the source). The threshold is the one of
`isStarved`: the link held it more than half a period beyond the pace. Under
`?marge=ancienne` the old rule stays whole, holes counted at once. Under the
default rule, the old rule's shadow that decides the automatic half format
(`slackAvant`) reads the same filtered holes: a long loading screen, which
could climb it to the ceiling at 8 ms a window, no longer counts toward
halving the picture. A link too narrow still does, its pictures arriving late
on their capture.

What the bench shows (`marge-chargement.test.ts`, the real `VideoStream`).
Twenty seconds of loading holes of 100 to 800 ms: the slack went to 84 ms
before (the page measured 86), now it stays at its start. The pair: holes of
100 to 160 ms at the same arrival instants, the pictures captured during the
holes (a link) grow it above 14 ms, and not captured (a source) leave it at
its start. A regular stream on a 120, 144 or 240 Hz screen keeps 3 ms at
start. `retard-montre.test.ts` relied on the 12 ms that start used to leave:
its late picture is now 6 ms late instead of 15, the same one period, and the
pre-VID-6 rule still fails it.

The click on a place (`salle-telephone`, clic-court). On 28 November the step
« le clic sur une place libre reste sous 50 ms, processeur ralenti quatre
fois » failed three runs in five on the page in service (45bc020) as on the UI
branch: a 51 to 91 ms task with the click. A CPU profile of an
unminified build of the same page (CDP `Profiler`, 100 µs) gave each click 40
to 57 ms of work at CPU x4, three renders of the whole room among it. The
press gave the focus to the button, `useFocusJeu` set `auJeu` to false and
rendered the room; the click returned the focus to the game zone (a `[data-
rend-le-jeu]` button) and set it back to true, another render. The state came
back to where it was, and what the page shows of it was already held for the
press (`useApresLeClic`).

Decision. `useFocusJeu` does not follow the focus during a press
(`pointerdown` to `pointerup` or `pointercancel`, or a window `blur`), and
reads it once, behind the click, with a zero timer. A press on a button that
returns the keyboard to the game now renders nothing for it; one that keeps
the focus renders once instead of twice. With the same profile, the clicks'
own work went from 8 to 17 ms to 3 to 6 ms, and their busy periods from 40 to
57 ms to 18 to 27 ms. Alternated five times with the built pages: the new one
passed 5 of 5 (clicks 2 to 9 ms, no long task), the page of 45bc020 failed 5
of 5 (8 to 22 ms, one or two long tasks), while another bench ran on the
machine (the CPU pressure read 2 to 10 % some).

### D60: Dolphin keeps its own shader cache in the room, and Ryubing keeps its JIT settings, 2026-11-28

The audit of 28 November found no `Cache/` folder in any room. The headless
Dolphin the rooms run never creates it: `MainNoGUI.cpp` calls
`UICommon::Init` without `UICommon::CreateDirectories`, which the Qt build
calls, and `GetDiskShaderCacheFileName` creates `Cache/Shaders` with a
non-recursive `create_directory` (Dolphin 216ffb45). Dolphin's own log, opened
for a test, said it at every start: « CreateDir: failed on .../Cache/Shaders/:
No such file or directory », then « Loaded 0 cached shaders » and « Read 0
pipeline UIDs ». Every game translated every shader again, and the list of
pipelines a game had used, which Dolphin compiles again in the background at
the next start, was never kept. The error goes to a log the rooms keep off.

Decision. Before Dolphin starts, the room creates `Cache` in its session
folder (`config::CACHE_DIR`, `process::keep_cache`), with one `mkdir` on the
last name: a link or a file found there is neither followed nor replaced
(D36), and the game then plays without a cache, as before, with a warning.
Dolphin creates `Cache/Shaders` itself. The cache belongs to the room, like
its Mesa cache (`salles/N/.cache`, already kept), and only one Dolphin runs
per room. The NAS copy excludes it (`tools/abri.sh`). This keeps the cache an
installed Dolphin keeps; nothing compiles ahead of the players (D54).

Proof. `tests/dolphin_keeps_its_cache.rs` (feature `dolphin-integration`): two
40-second runs of Melee on one folder, with the room's graphics settings. The
first writes six cache files and a pipeline list; the second reads back 5
pixel, 7 vertex and 27 ubershaders and 7 pipelines. With the room's line
removed, the same test fails on Dolphin's own « CreateDir: failed ».

Measured cost. Four phases A B B A of 75 s on Melee, each on a fresh copy of
one seed, with the Mesa cache warm in both arms and only `Cache/` removed in
A: the container used 11.20 and 10.97 CPU-seconds without the cache, 10.96 and
10.55 with it (66 shaders read back). About 3 % less, a trend: the rest of the
machine used between 64 and 172 CPU-seconds during those phases, and the
black box profiled each run. With Mesa's cache already kept, translating a
shader costs Dolphin a few milliseconds of CPU, on a background thread when
ubershaders are on. What the cache changes in play is that the specialised
shaders a game used before are ready at once instead of drawn by ubershaders
first; that was not measured.

Xenia is left as it is. The audit also said the Xbox 360 room kept no shader
cache. It does: Xenia keeps its own under its storage root, which is the
mounted save slot (`xenia/cache_host/shaders/shareable/<title>.xsh`). Its own
log shows it: the first game of 21 November wrote « Loaded 0 shaders from
storage », and the next game of the same slot, on 22 November, « Loaded 114
shaders from storage » and « 158 of 158 stored pipelines queued ». What it
does not do is share the cache between two slots of one game, as D54 does for
the Switch. That is not done: there is one Xbox 360 slot today, and the Xbox
360 has no lock group, so two rooms may play the same game at once and would
write one shared cache together.

Ryubing keeps the JIT settings it ships. The audit attributed the 506 ms
freeze of Smash in play (09:54:25 UTC) to .NET compilation: the black box's
profile put GPU.MainThread 500 ms inside the JIT. Ryubing embeds
`QuickJit=false` and `QuickJitForLoops=false`, so every method is compiled
optimised at its first call. `DOTNET_TC_QuickJit=1` overrides the embedded
value in this runtime (.NET 10.0.12, dotnet/dotnet 95017c711e:
`eeconfig.cpp:640-643`, `configuration.cpp:108-124`), and the witness program
of `spikes/switch-room/jitmon` sees its methods move from `Optimized` to
`QuickJitted`. Measured A B B A, 7 minutes on Smash, counted from 120 s and
only in 10-second windows where the processor was at least half idle (a
browser gate loaded the machine at times): the compilations that make a
thread of the emulator wait took 904 and 821 ms without the variable, 365 and
706 ms with it, with no order between arms; those of the shader translator on
GPU.MainThread, 320 and 293 ms against 193 and 344 ms, and they stay
`Optimized` with the variable, because they contain loops. The variable made
3.4 times as many compilations (38,518 and 39,467 per phase against 11,255 and
11,742), and 2.6 to 4.6 s of tier-1 recompilation on the runtime's background
thread during play against 0.03 to 0.16 s; one phase with it had 235 picture
gaps of more than 50 ms against 68 to 145 elsewhere. No gain was shown, and the
cost was: the variable is not set. `QuickJitForLoops=1`, the one that would
reach the shader translator, was started in a second campaign and stopped
during its first phase, when the machine became loaded: it is not measured.


### D61: The room's column without the invite, Signaler last and cancellable, the volume per device, names never cut, 2026-11-29

The owner asked, the night of 28 to 29 November, for the column of the room:
remove « Inviter quelqu'un »; put « Signaler un problème » at the end; put
« Clip des 45 secondes » right under the volume; let a report be cancelled
« in case of a misclick ». He also asked again for the full nickname, and
said he still heard the sound at volume 0.

The invite leaves the room. `Inviter`, its QR encoder (`lib/qr`, proven
against another encoder on 23 November), `lib/invitation` and
`lienDInvitation` are deleted with their tests, words and styles; they live in
the history. The addresses they copied still work: `?entrer=jouer` and
`?entrer=regarder` are the lobby's own « Rejoindre » and « Regarder ».

The column's order is the owner's: Touches et manettes, the volume, the clip,
Menu du jeu, the device's keys, Agrandir, Autres réglages, Signaler. K25 is
amended: Signaler was first since 23 November, measured visible without
scrolling at 1280×720. At the end, it is still never twice on screen, a state
sheet still carries it when it speaks, and the column hides its own; but when
the column overflows it sits under the sticky foot until scrolled (at
1440×900 its centre fell on the foot, measured the same night). « Plus bas »
says so, and scrolled to the bottom its centre receives the point
(`colonne-ordre`).

A report is cancellable. A click asks for it; it leaves 4 s later
(`SIGNALER_ANNULABLE_MS`, the same delay as « Donner ma place », the room's
only other gesture that cancels). Meanwhile the same button reads « Annuler le
signalement · 3 s », and a second gesture cancels it without sending
anything: same place, same button, so the menu's pad navigation (the first
button of a line) and the phone sheet need nothing new. The pending request
lives in the page's guard (`GardeSignalement.demander`, `annuler`), as the
20-second guard does since 22 November: a column button unmounted by a state
sheet does not lose it, and the sheet's button shows it and cancels it. The
journal line is written 4 s after the click; the two minutes it carries end
at sending, so they contain the moment of the click. In the column the button
is one-shot (`data-rend-le-jeu`, as the clip): a first version let the click
take the keyboard from the game, the « Le jeu ne reçoit plus tes touches »
notice and the « Il part dans 4 s » line lengthened the column, and « Plus
bas » covered « Annuler » at the bottom (`signaler-annulable`, red on
3914e70). The pending block also scrolls back into view.

The volume is the device's. The journals answered the sound question before
any code. The lobby's showed two pages of the same Firefox in room 1: the
visible one, and one opened the evening before at 19:11, hidden since, playing
at 20 %. The room's showed the visible page's mute (five closes of its sound
socket in fourteen seconds), then one sound socket still open. The owner
confirmed he had two windows open. The menu said « le son de cet appareil »;
it was the sound of one tab. A gesture on a volume slider is now posted to
the device's other tabs (`BroadcastChannel`, `lib/volume-partage`), which
apply it, mute included, without repeating it. It is still not kept from one
visit to the next (`START_VOLUME`): a new tab starts at 20 % and changes no
other. `sourdine-deux-onglets` (etats.mjs) counts the sound sockets on the
bench's side: on 5f10250, one stayed open in the other tab, its slider at 20.

Names are never cut. D58 wrote the full name on places; elsewhere a long name
still ended in an ellipsis (« Ils regardent » in a 256 px column, the card of
a seat request, who chooses the game). `Etiquette aLaLigne` keeps the label's
font and ribbon and wraps the name anywhere instead, without initials. Only
your own label, in the touch legend and pad, stays on one line. The name
field's preview writes the name as a place does, and no longer says « Ton nom
sera coupé sur ta place. », false since D58. A full name must also be
readable: at a 256 px column, the two-row panel gave a place's name 22 to
43 px beside its port, and « AMI » was written one letter per line beside
« TOI ». In that form the name now goes under the port, across the place
(100 to 220 px). `noms-entiers` (cadre.mjs) requires six signs per line on
average, and one line for a name of six signs or fewer; it was red at the
256 px column before the change and green after, over 16 cases.

Not proven: a real evening; Firefox, the owner's browser, was not driven
(the steps run in Chrome; `BroadcastChannel` exists in Firefox since
version 38).

### D62: Aïn's host class weighs nothing, and the seats stay in the panel when someone arrives, 2026-11-29

The owner wrote the same night: « at the bottom it disappears, it plays the
animation, but where it shows the players it doesn't come back ». The bench
of the routes replayed an arrival as the lobby publishes it (the person
first without a seat, seated 30 ms later), then the departure, and read
every seat's box every few hundred milliseconds. With a 4:3 game on a wide
window, nothing: the panel lives in the column. With a 16:9 game, as Smash
that night (`format 1280x720` in the lobby's journal for the owner's page),
the panel lives under the picture, and the defect showed every time, in
Chrome and in Firefox 153, at every effects level and at five sizes up to the
owner's 2544×1394: 100 ms after the arrival, the row of seats dropped 75 px,
out of the 88 px panel that clips its content. Nothing came back after the
departure; only a reload did.

Cause. To play a scene, `poserMascotte` adds `rt-mascotte-hote` to Aïn's
host; at an arrival the scene arbiter picks the panel's edge
(`div.n3-panneau-bord[data-hote="bord-panneau"]`). `.rt-mascotte-hote
{ position: relative }` in `effets.css` had the specificity of
`.n3-panneau-bord { position: absolute }` in `cadre.css`, and came later in
the page: it won. The edge entered the flow as a 64 × 75 px block above the
seats (`[2160,1307,64,87]` absolute before, `[0,1313,64,75]` after), and the
class is never removed.

Decision. The rule becomes `:where(.rt-mascotte-hote) { position: relative }`,
a selector of zero weight: a host without a position of its own becomes the
reference of its floors as before, and a host its sheet places keeps its
position. A class one module adds to another's element supplies a default
and never overrides that element's layout.

Proofs. `mascotte/hote-position.test.ts` reads the built page's cascade: the
edge stays absolute with and without the class (red twice on the old page),
no host changes position, a host without a rule does become relative (the
twin), and every `data-hote` the components set is in its list.
`places-apres-arrivee` (cadre.mjs), five cases where the panel lives under the
picture at three levels: every seat inside the panel and receiving the point
at its centre during the arrival, after it and after the departure; red on
45bc020 in `cadre-navigateur-rouge`.

Consequence. Where the panel lives under the picture, the arrival now plays
its short version, in the logo: the full one would cross « Toutes les
touches », and the planner refuses it. It only played in full because the
panel had been emptied.

Not proven: the owner's Firefox 160 on macOS (only Firefox 153 on Linux saw
the defect; the fix was replayed in Chrome); a real room with a real second
player.

### D63: The room menu opens on Réglages, and its games are grouped by console, 2026-11-29

The owner, the same night: « often when you press Escape it is to reach the
settings, not to change games », « why not Réglages, Manettes, Jeux, Salle ».
The Jeux tab showed every game at once, two lines each: « too big », « each
section by console with colours », « why not the game's cover ».

The tabs are Réglages, Manettes, Jeux, Salle (`RUBRIQUES`, `lib/menu.ts`); the
menu orders the tabs it is given itself (`ordonnerRubriques`). The bare menu
opens on Réglages (`RUBRIQUE_DU_MENU`): Escape, the column's « Menu du jeu »
row, the phone sheet's « Menu du jeu » entry. A gesture that wants a game opens
Jeux: « Choisir un jeu » on the dark screen, « Choisir un autre jeu » on a
loading screen without a picture (`ouvrirLesJeux`, App.tsx). Every close comes
back to the bare menu. The rayonnage does not open the menu, and no pad button
opens it.

With several consoles, Jeux puts a header per console: its small console
(D58), its name, its number of games. A console's block takes its
`--console-*` tint: a 4 px rule mixed with 45 % of the theme's ink, and a 14 %
background. In the day theme the tint alone stayed under 3:1 on the light
plate for the Wii, the Switch 2 and the Xbox 360 (`lib/regie.test.ts` computes
both themes and pins that twin). One console is open at a time: the running
game's, then the last launched game's, then the first; after that, the page's
choice holds. Each game fits one line, its cover (`/art/N.png`) before its
name, 96 × 32, or 48 × 16 when the menu is narrower than 15 rem; a game
without a cover shows the cartridge's dotted outline. The common help is
written once under the tab's head (`Rubrique.aide`) and describes every game
that has no help of its own (`aria-describedby`). With a single console, the
games keep no header. Measured on a 20-game bench (8 GameCube, 5 Wii, 6
Switch, 1 Xbox 360), the Jeux panel went from 1,799 to 877 px at 1440 × 900,
and from 1,368 to 739 px at 390 × 844 (5f10250 against the new page).

Proofs: `menu-nu-reglages` and `jeux-par-console` (focus.mjs), red on 5f10250
in `focus-navigateur-rouge`; `autre-jeu-ouvre-jeux` (etats.mjs), green on both
pages and red on two mutants (« autre jeu » opening the bare menu; a menu that
reopens on Jeux after closing). Two traps on the way: on a phone held
sideways the menu lives in a 164 px band, and the cover and « en cours » left
the name zero pixels (one letter per line, 440 px tall): the name goes under
the cover below 4.5 rem. And the twin of « Plus bas » looked for a tab « that
fits » from its rows only; the sorted games fit their rows but not the menu's
foot: it now reads the whole content at 1920 × 1080.

Not proven: the owner's opinion of the fold (one more gesture for a game of
another console); the library's real covers (the bench serves striped
banners); a real screen reader; a console opened at the bottom of the list may
leave its games under the edge with a mouse, and nothing scrolls them into
view.

### D64: The game fiche grows with a large screen, and the places are the old GameCube port again, 2026-11-29

The owner, the afternoon after D57 to D63 went into service: « I have a big
screen, and it is a pity that when you click a game the recap shows in a
small column », and « the GameCube controller slots are badly made; we had
well-made ones before the overhaul, take inspiration from them ».

At 2544 × 1394 (the owner's window), the dark screen is 2,240 px wide. The
rayonnage kept its 60 rem in the middle of it, and the open game's fiche its
22 rem: the rows and the fiche together used 960 px. The dark screen is now a
size container (`ecran-eteint`, it is absolutely positioned over the game
zone, so its width never depends on its content). From 64 rem the rayonnage
may reach 76 rem and the side fiche 26 rem; from 90 rem, 120 rem and
`clamp(30rem, 40%, 46rem)`, with 11 rem cartridges. The fiche is its own
container (`fiche-jeu`): from 30 rem it reads like a page, a 24 px title,
the game's guide in two columns, each save choice a card with a yellow frame
when checked, 56 px buttons. Below 30 rem it stays the column. Every rule of
that block goes through `.n3-rayonnage`, because `menu.css`, loaded later,
sets the same classes for the menu. The fiche of the dark screen now starts
with a header (`Fiche.entete`, the menu has none): the cover at the fiche's
width up to 480 px, keeping its 3:1 (`Art`, `fluide`), then the console with
its small icon, tinted like its row. Measured on the bench with the real
banners of room 1 and the lobby's guide for Mario Kart Wii: at 2544 × 1394 the
fiche is 736 px wide and the rows 1,144; at 1920 × 1080, 634 and 910; at
1440 × 900, 416 and 664.

The places were drawn in CSS by D57 with an opening filled to its edges by
the player's colour, a groove across the middle, in a box flattened to 1.5:1:
it read as a hamburger. They are redrawn on the geometry of `Socket.tsx`
(removed on 2026-11-23, viewBox 72 × 84): a 68 × 60 grey box, a 48 × 38
opening with a half-circle top and its own edge (`--bord-trou-prise`,
`#4a4a58`), three pins when free, and when taken a plug smaller than the
hole, with a black border around it (the opening's padding, the plug being
its content box) and its groove at the bottom. The box and the opening keep
their proportions in any element box: a relative height and an
`aspect-ratio`, centred, so the same drawing holds in 44, 26 (box only under
the picture on a phone) and 60 px. Still CSS only, so the lobby's home page
changes with the room. Under the picture of a wide desk, when the row of
places is at least 600 px, the port takes the panel's height minus its
margins, 44 to 60 px, and 52 px of width; the row grows from 36 to 40 rem to
give the name its width back. Below 600 px it keeps 44 px: at 1024 px wide,
the 8 more pixels cut « AMI » into « AM / I » beside « toi ».

A name on a place now breaks at a hyphen or a space first, and anywhere
only when a word does not fit a line by itself (`word-break: normal`,
`overflow-wrap: anywhere`). With `break-all`, the wider row of places cut
« Yasmine-la-championne » into « YASMINE-LA-C / HAMPIONNE » at 2544 px. The
`noms-entiers` step now seats two hyphenated names and refuses a break
inside a word that does not start its line; it is red on 76e17a9 and on a
`break-all` mutant of the new page, and green on the new page.

Proofs: `fiche-grand-ecran` (parcours.mjs): the fiche beside the rows, at
least 30 rem, rows and fiche over 70 % of the dark screen, the cover at least
384 px, the console named, « Lancer » at least 52 px tall; its twin at
1280 × 720 keeps the column (at most 26 rem, narrower than the rows). Red on
76e17a9 on five faults (352 px, 960 of 2,240 px, no cover, no console,
44 px). `prises-gamecube` (cadre.mjs), read on the pseudo-elements at
2544 × 1394, 1440 × 900 and 390 × 844: the box at 1.13:1, the opening at
1.26:1 and 71 % of the box, a black border of at least 1.5 px around a plug,
three pins on a free port, the port at least 52 px tall on the wide desk.
Red on 76e17a9 (box 1.52:1, opening filled, 44 px). `lib/regie.test.ts`
measures the opening's edge against the box and the hole in both themes,
with the twin that the hole alone does not stand out from the box.

Not proven: the owner's eye on a real evening, in Firefox on macOS; the
covers of games whose banner is a 16:9 picture (Switch, Xbox 360), which
the 3:1 frame letterboxes; the « toi » of the wide row, which still sits
between two places (unchanged here).

### D65: Aïn plays every plan 1.75 times slower than it is written, 2026-11-29

The owner, the evening of D64: « Aïn's animations are generally much too
fast ». Measured on the plans that day (every scene, full and short, on the
unit tests' 1440 × 900 layout): full scenes last 1.1 to 2.7 s, but their
steps are short. A crouch or a landing takes 60 to 90 ms, a pose 100 ms
(10 frames a second), and a jump `borne(dist × 1.3 + 170, 220, 460)`: at most
460 ms whatever the distance, more than 1,000 px on the owner's 2,544 px
screen.

A plan is still written in plan milliseconds, and the player reads it
`TEMPO` = 1.75 times slower (`mascotte/lecteur.ts`, `Theatre.tick` and
`terminer`): every track, jump, pose frame and event, in the room and in the
lobby, which receives the same player in `retro/ain.js`. One constant rather
than every scene: the scenes keep their proportions and their tests, and
the value can be changed in one place. The planner checks positions, not
speeds, so its refusals are unchanged. Two things stay in page time: the
key pose of reduced motion and of the « sobre » level (`tient`), and the
50 ms gap that makes a late scene give up (`CEDE_MS`).

What it costs: a jump of 460 ms takes 805, a walking pose 175 ms instead of
100, and a full scene up to 4.8 s instead of 2.75; it holds its host that
much longer. A higher-ranked scene still interrupts it
(`lib/scenes-salle.ts`). The authored limit (2.75 s of plan,
`scenes-ain.test.ts`) is unchanged.

Proofs: `lecteur.test.ts` pins that a scene still plays at its plan's
duration and ends at `TEMPO` times it, that Aïn moves `TEMPO` times slower
than his plan (60 / 1.75 px in 200 ms of screen on a 0.3 px/ms walk), and
that a late page still gives up after 50 ms of screen. The first two are
red with `TEMPO = 1`, the current behaviour, on their measured assertions.

Not proven: the owner's eye. 1.75 was chosen from the measurements;
another value is one line.

### D66: A room never offers only « Regarder » when nobody is in it, and taking a seat counts as a gesture, 2026-11-29

The owner, the same afternoon: « I am a spectator as soon as I arrive in a
room where nobody is; I should be 1P straight away », and as a spectator
they could not pick « tout débloqué ». Also: on the home page, « 1P » to
« 4P » overlapped the GameCube ports.

The journals told the evening. At 16:31:47 UTC the owner entered room 1,
open since 16:02 without a game, and was seated at 1P in 30 ms. The idle rule
closed the room at 16:32:05: it counts only a non-neutral pad frame or
« je reste » as a gesture (`BrowserServer::last_action`), and the owner had
not touched anything yet. They reopened it from the home page at 16:34:14
and arrived at 16:34:17 without a seat; the page session journal has no
automatic seat, and they took 1P by hand at 16:34:20. Right after an
opening, the home page does not yet know the room's seats, so it drew the
four ports as plain text and offered one link: « Regarder ».

Three changes. Taking a seat is a gesture (`claim_a_port`, transport): a
fresh arrival or a click on a port stamps the seat's `acted`, as a pad frame
does; a reconnection to its former seat (`prefer`) does not, so a tab left
open that reconnects does not keep a room alive. The home page hides
« Regarder » on a room without a game where nobody is (no seat held, nobody
listed); a running game can still be watched when the lobby does not follow
its seats, which `test_sans_places_connues_aucun_bouton_prendre` pins. After
an opening, it rereads the list every second until the room tells its
seats, for at most 20 s, instead of every five; « Prendre la place 1 » then
becomes the filled button at once. Its ports are 52 × 60 with a 13 px number,
in the 15 px under the box; the page's 18 px text had climbed onto a 44 px
port.

Weighed and dropped: seating a spectator who arrives in an empty room, in
the room page. A reload after « Rendre ma place » arrives the same way
(`?entrer=regarder`), and `place-suit-adresse` pins that such a reload stays
a spectator; the page cannot tell the two arrivals apart.

Proofs: `test_une_salle_vide_sans_jeu_ne_propose_pas_de_la_regarder`
(jsdom, seats known or not, with the twin of a held seat), red on bb984ca;
`arriving_at_a_seat_counts_as_a_gesture` (plain arrival and
`take=2`), red on the old `pad.rs`; its twin
`a_reconnection_to_its_seat_is_not_a_gesture` (`prefer=3`), red on a mutant
that stamps every reconnection. In salon.mjs, `accueil-prises` reads each
port's number against the bottom of its box at 1440 × 900, 2544 × 1394 and a
phone, in both themes, with the twin that « Regarder » shows on a room where
Bo plays and not on an empty one; `places-apres-ouverture` requires no
« Regarder » while the seats are unknown, at least two rereads in the 3.2 s
after an opening, and the filled « Prendre la place 1 » within 2.5 s of the
seats. Both red on bb984ca, the rereads also red on a mutant without them.

Not proven: a real opening on the owner's machine; whether the owner also
reached the room once through the antechamber (`/r/1/` without `entrer`),
which the journals cannot tell.

### D67: A game at rest no longer vibrates, and each device can turn vibration off, 2026-11-30

The owner, 2026-11-30 around noon: a friend's controller vibrated a lot,
« surtout dans l'écran de choix de personnages alors que y'a rien qui se
passe », and they asked for a switch in the options.

The running room's pad journal (Smash, room 1, from 11:20:50 UTC) gave every
held pad about 120 force-feedback events a second for the whole game, each
one changing the sent level. The last effect of each second was (0, 98) in
166 of 186 seconds, (557, 0) in 19, and once (20971, 98), level 81.
Ryubing 475615f gives those two values exactly. `SendVibrationValue` carries
one side of a Pro Controller, and `NpadDevices.UpdateRumbleQueue` fills the
other side with `_neutralVibrationValue`, low amplitude 0.01. With the game
sending 0, `ApplyRumble` makes strong 0.01 × 0.85 × 65535 = 557 from a
neutral right side and weak 0.01 × 0.15 × 65535 = 98 from a neutral left
side, and each call differs from the queued pair before it. `pads.py` sent
557 // 256 = 2 and 98 // 256 = 0, one after the other. The page plays any
level above zero: on a gamepad at 0.8 % of its motors, on a phone
(`navigator.vibrate`, which has no strength) as a full-strength pulse of
round(120 × 2 / 255) = 1 ms.

Two changes. `pads.py` sends zero under level 3 (`pad_rumble.level`,
`FLOOR`). Level 3 starts at 768, 1.2 % of a motor; a profile with
`strong_rumble` above 1.37 would lift Ryubing's neutral to it. The floor
serves every room that runs `pads.py`: Switch, Xbox 360 and Switch 2. The
page has a « vibration » line in Manettes, under « Ta manette », kept per
device in `nel3ab:vibration`, allowed by default. Off, the input loop stops
the running effect and plays none; the room keeps sending, and the loop keeps
counting arrivals for the drivers (`shakesFelt`).

Weighed and dropped: changing Ryubing's neutral value, an engine patch, which
the owner declined for the stability work on 2026-11-27, and the floor needs
none. Ryubing's `enable_rumble` in the room's profile, which turns vibration
off for every player at once. A floor in the page alone, which would leave
the engine's value to be read again by every client instead of where it
enters.

Proofs: `test_pads_loop.Floor` drives the real loop with uploaded effects and
a real worker socket. Ryubing's two neutral effects arrive as level 0, red on
the old `pads.py` (it sent `(1, 2)`); the twin sends (20971, 98) as 81,
(768, 0) as 3 and (0, 65535) as 255. `media/vibration.test.ts` runs the real
input loop on a simulated socket: off stops the effect and plays none, for a
gamepad and for a phone; a mutant without the guard and one without the stop
are both red. `vibration-coupee` (focus.mjs) gives a simulated pad a motor
that records each effect, and the bench sends the worker's two bytes. The
line turns the vibration off, it stays off after a reload, and it is red on
40bc7f9 (no line) and on two `App.tsx` mutants, one that does not tell the
input loop (« vibre encore ») and one that does not keep the choice
(« après un rechargement »).

Not proven: what the friend felt, and on which device; the worker does not
know whether a page holds a pad or a phone. That level 3 and above can be
felt. The floor on Xbox 360 and Switch 2 games, where no game was run.

### D68: The crown of whoever chooses the game shows, in the room and on its pad at the home page, 2026-11-30

The owner, 2026-11-30 in the afternoon: « j'aimerais qu'on voit qui est chef
de la room directement là où y'a les icônes des plugs gamecube avec une
espèce de couronne pour savoir c'est qui ».

The room already drew one. Measured on the room bench the same day, at
1440 × 900 and 2544 × 1394, the crown on the chief's place was 0 × 0, and so
were the crown beside « choisit le jeu » and every microphone badge. `Crown`
and `MicBadge` put their pixel drawing in a `contents` span; the line drawing
has Tailwind sizes, the pixel one had none, and the « icones » effect, on at
the « tout » level, hides the line drawing. The row icons were fine: their
host `.n3-rang-icone` sizes its SVG. `signes.css` gives both pixel drawings
1rem, and the crown of a place 24 px (two screen pixels per cell of the
12-cell grid), its line drawing the same width.

The home page named the chief only in a sentence. The lobby now publishes
`chef_place` for each open room: the pad the chief holds, found through the
chief's sessions like `Room.owner.seat`, never through the nickname, since
two people can share one. The home page puts the room's crown above that
pad's GameCube port, centred in an 18 px band that every place reserves: in
the top corner it covered the port's box on a 62 px place (320 px screen),
and a reserved band keeps the ports aligned when the crown moves. The
drawing comes from the room (`couronneHTML`, copied to `retro/couronne.html`
by `salon-retro.test.ts`), and the place's accessible name says « qui choisit
le jeu ».

Proofs: `couronne-visible` (cadre.mjs) measures the drawing shown on the
chief's place at three desk sizes, « tout » and « sobre », for Bo and for me,
touched at its centre and clear of the name and the START round, with every
held place's microphone; red on 40bc7f9 (0 × 0). `accueil-couronne`
(salon.mjs) measures the crown's ink against the port's box, the name and
the room card, at four widths, both themes and both levels, with the twins of
the other places and of a room whose chief watches; red on 40bc7f9 (no
crown). `test_the_list_puts_the_crown_on_the_pad_the_chief_holds` gives two
« Nour » with different accounts, the chief on pad 3; a by-nickname mutant
answered 1. Its twin: a chief who watches has no crowned pad.

Not proven: the crown in the « Ils regardent » list, which no step measures.

### D69: With the picture enlarged at the desk, a state's pastille leads to its gesture, and the light-picture offer carries its own, 2026-11-30

The owner, 2026-11-30 in the afternoon: « retirer le "L'image saute" au
dessus, enfin il faudrait un bouton pour le retirer en mode ou appliquer une
solution ou les deux ».

At the desk, the offer of the light picture shows as a pastille above the
column and a fiche right under it, with « Passer en image légère » and « Non
merci ». With the picture enlarged by Ctrl, the column is folded and the
fiche has no place on screen (`lieuDeLaFiche` gives « feuille »). Measured on
the bench the same day at 1440 × 900: the pastille sat in the band above the
picture, a button, and a click on it called `setFeuille("agrandie")`, a sheet
the desk never shows. Nothing appeared, the focus stayed on the pastille,
and the page said « Le jeu ne reçoit plus tes touches ». Every state with a
fiche had the same dead end (a frozen picture's « Relancer l'image » too).

Two changes. The pastille opens where the fiche lives: the sheet held in
hand, the unfolded column at the desk (`ouvrirLaSalle`, the rule « La salle »
already used), then puts the focus on the fiche's first gesture, looking for
it over ten frames while the column mounts. And for the offer only, with
the column folded at the desk, its two gestures sit on the pastille's line
(`OffreEnLigne`): the fiche's words, the same « proposé » once at mount, and
a click that returns the keyboard to the game. « Non merci » removes the
pastille without leaving the enlarged picture. The line keeps the
pastille's height, so the notice stack does not grow toward the picture.
The phone band keeps the pastille alone: on 2026-11-24 it was measured to
hold nothing more at 390 × 844, and the pastille already opens the sheet
there.

Proofs: `pastille-mene-au-geste` gained the enlarged desk, where the focus
must land on « Relancer l'image » inside the unfolded column; red on 40bc7f9
(« le focus est sur pastilleEtat »). `offre-agrandie` triggers the offer on
a stalling link, first on a desk page with its column (the twin: the fiche,
no line), then with the picture enlarged: the three buttons receive their
centre, the line is off the picture and at most 48 px high, « proposé » is
logged once, and a real click on « Non merci » removes the pastille within
2 s, keeps the picture enlarged, gives the keyboard back to the game and
logs « refusé » once; red on 40bc7f9 (no gesture). Both steps start with the
column unfolded and leave it so: the fold is remembered by the browser the
steps share, and a folded page first left the next step without its fiche.

Not proven: « Passer en image légère » clicked from the line, which calls the
same `takeHalf` as the fiche but no step clicks it there.

### D70: The black box reads the disk, the NAS and the room's own container, and a chronology cross-checks a range, 2026-11-30

The owner, 2026-11-30, after a 56 s freeze of Smash: « C'est possible de
monitorer entièrement nel3ab en même temps que la machine ? » and « juste
histoire de voir le problème le stocker l'analyser et le régler ».

That freeze took an hour of manual cross-checking. The room's capture windows
showed the picture falling to 16-40 images per second from 16:05:56 to
16:06:51 (Paris). The black box showed the machine waiting on I/O, 100 to
280 ms per 2 s reading instead of 2 to 4, and the engine computing 56-137 %
of a core instead of 180-250. Nothing said which device or which process.
Linux counts a process waiting on the NFS mount of the NAS as waiting on the
disk, the engine's `/proc/<pid>/io` is refused to the black box and to a
shell of the same account, and the SSD's own activity was not read.

Every 2 s during a game, the reading now adds: each whole disk of
`/sys/block` from `/proc/diskstats` (operations, throughput, the mean time of
an operation completed in the reading, occupancy, mean queue; a latency is
absent, not zero, when nothing completed); each NFS mount from
`/proc/self/mountstats` (operations, bytes, mean round trip, queue and
execution time per operation, timeouts, retransmissions); TCP segments and
retransmissions; the page cache and used swap. For each engine, its
container's `io.stat` per device (named through `/proc/diskstats`, since LVM
counts a read twice), `io.pressure` and `memory.pressure` as milliseconds of
waiting in the reading, its `memory.stat` (own memory, file cache, mapped
files, refaults, major faults), and the names of its threads in state `D` at
the reading. When the machine waited on I/O 20 ms per second or more in a
reading, at most every 10 s, it lists every thread of the machine in state `D` by
process, with its container or systemd unit (`wchan` reads 0 here and is not
used). Every 5 minutes, the share of the game file in the page cache, by
`mincore` on an untouched mapping of the file the engine was given, mapped
to the host through the container's mounts.

Measured costs, on lgf with Smash running and the reader at the service's
`idle` priority: a reading takes 21.6 ms instead of 20.9 (medians of eight
alternated rounds of 25 readings); the blocked-thread scan 64 ms (median of
five, about 2 500 threads); the game residency 243 ms of kernel time for
Smash's 3.6 million pages, hence every 5 minutes. A Python loop counting
those pages first took 650 ms and was replaced by `bytes.translate`. A
reading line grows from 5.1 to 6.0 KB, about 1.7 MB more per hour of play;
the 7 days of retention set on 2026-09-14 stay, under 1 GB with captures.

`just chronologie <day> <range> [--salle N] [--page file.html]` reads the
readings, the pages' measurements, each room's worker journal (capture
windows and events: game launched, seat taken or given back, closing,
engine stopped, a Switch launch refused because another room holds it) and
the Mesa cache entries of each Switch game by their time. A difficult moment
is a run of 5 s capture windows under 95 % of the usual images, or with a
hole of 250 ms or more, joined when less than 6 s apart; one starting less
than 90 s after a launch is a start-up. For each moment it lists what the
readings that OVERLAP it measured beyond measured thresholds: the room's and
the machine's disk wait, the SSD, the NAS, who slept on the disk, a thread
waiting for a core, throttling, direct reclaim, the GPU shared or saturated,
loading, the .NET collector, shaders compiled, an engine computing under
70 % of its day's median. They are observations, written « pendant », never
« parce que »; a moment no reading overlaps says so. A hole a page received
while the room produced normally is put on that page's link, unless the
page was hidden for any part of its window; a page is named by its order of
appearance, never by its account or nickname. `--page` writes a
self-contained HTML page of aligned charts with the moments shaded and the
events marked.

Proofs: the reading's new fields against the fake machine of
`test_releve.py`, each with its twin (a partition and a loop device are not
disks; no completed read, no latency; under the threshold, no scan; one scan
per 10 s; a game file too small or outside the mounts is not the game); two
mutants caught (scan without threshold, zero latency). The readers against
real excerpts of lgf (`diskstats`, `mountstats` with the LAN names replaced,
the room's cgroup files, `net/snmp`). The chronology replays the freeze of
2026-11-30 from its real readings and journal, reduced to the fields read:
16:05:55 → 16:06:51, the machine's disk wait (3 880 ms) and the engine at
118 % against 177 %, while the two short drops before it read as loading;
the overlap rule and the hidden page each caught a mutant. Writing the
daily reader's new columns, a loop variable named `cle` shadowed the
function that bins readings; the chronology's test caught it.

Not proven: which device and which process made the machine wait on
2026-11-30; the next freeze will be read with these fields. The thresholds
come from one machine and a few evenings. In service the same evening, the
scan threshold was first a total per reading, 40 ms: an idle reading covers
60 s, and the machine's ordinary 70 ms then started a scan every minute. It
is a rate since, 20 ms per second, with the idle reading as its test. The NAS is mounted with `fsc`, so
what it serves may also be written to the SSD; that path is not measured
apart.

D71 corrects the chronology's wording: a wait the kernel counts as I/O is
not necessarily the disk.

### D71: A room's "disk" wait is read against what it read and wrote, and the black box counts the pages the kernel moves and who else takes a core, 2026-12-02

The owner, 2026-12-01: « 22h36 et 22h37, j'ai eu deux freeze ».

`just chronologie 2026-12-01 22:30-22:42` found them in room 1, Smash
running: 22:35:52 → 22:35:57 (worst hole 339 ms, 72 of 301 images lost) and
22:36:58 → 22:37:13 (159 of 903 lost, both pages short by the same amount,
so not one link). It wrote « la salle a attendu le disque 135 ms », then
« 502 ms ». The readings say otherwise. In the first freeze the room read
and wrote nothing; in the second, one read of 128 KiB and three writes
(372 KiB), its usual cadence of the minutes before, which caused no wait
then. No major fault, no direct reclaim or compaction, no swap-in, 48 GB
available; the SSD 1 to 1.5 % busy at about 1 ms an operation; the NAS idle.
`sar -B` shows kswapd reclaiming nothing between 22:30 and 22:40. A guest
thread, `<render dispatc`, was in state D at 22:35:55. During the second
freeze one core rose from 25 to 80 % for ten seconds while the engine fell
from 160 to 113-128 %, and no reading said who used it.

Linux counts as I/O every wait that goes through `io_schedule`: a page being
read, but also a page locked by someone else and a page being migrated. An
experiment showed the second signature on lgf, with no room running and
Jellyfin idle: a program touching 4 GiB with four threads, four alternated
20 s phases, `vm.compact_memory` forced 5 s into the second and fourth.
Compaction moved 614 000 and 342 000 pages; the program's cgroup counted 73
and 26 ms of I/O wait, with 0 bytes read or written and no memory pressure;
the two phases without compaction counted 0.0 ms. Since boot on 2026-11-17
the kernel had moved 225 million pages and woken `kcompactd` 109 560 times.
None of it was recorded per reading.

Decisions:

- The chronology no longer writes « a attendu le disque » for a room. It
  writes the wait « comptés comme disque » and what the room read and wrote
  during the moment, in operations and KiB (per reading, the larger device,
  since LVM counts a read on the volume and on the disk), plus its major
  faults; « sans rien lire ni écrire » when all are zero; « ses lectures
  n'étaient pas relevées » when absent. It names no cause. The machine's
  line reads « comptés comme disque (SSD, NAS ou pages de mémoire) », and
  the blocked-thread line « bloqués dans le noyau ».
- Each reading adds `pgmigrate_success`, `compact_daemon_wake`,
  `compact_migrate_scanned`, `pgscan_kswapd` and `pgsteal_kswapd` to its
  `vmstat` deltas. The chronology says « le noyau a déplacé N pages » and
  « le noyau a libéré N pages (kswapd) » from 1 000 pages in a moment.
- Each reading lists `autres`: the processes outside what it already follows
  (engines, their surroundings, Jellyfin's transcodes, the black box), by
  name, from 1 % of a core, the five largest, with the container or systemd
  unit of the largest of each name. A process is identified by pid and start
  time: a reused pid has no delta, nor a process born during the reading.
  The field is always written; an empty list means measured, nobody. The
  chronology names those averaging 30 % of a core or more over the readings
  that carry the field.

Cost, at idle on lgf, the reader at the service's `idle` priority: a reading
takes 18.0 ms instead of 11.5 (medians of four alternated rounds of 25); the
first version, through `pathlib` and `_lire`, took 21.6. In game a reading
took 21.6 ms on 2026-11-30, so it stays near 28, under the 30 ms the reader
keeps to.

Proofs: the reading against the fake machine, a kernel thread at 80 %, a
container's process, a sleeping service, a process at 0.5 % of a core, a
reused pid and a newborn one; the chronology replays both freezes of
2026-12-01 from their real readings and journal, reduced to the fields read
(« sans rien lire ni écrire » for the first, « 1 lecture (128 Kio), 3
écritures (372 Kio) » for the second, nothing about pages or other
processes, which those readings did not carry). Mutants caught: no start
time check, followed processes not excluded, no 1 % floor, the old counter
list, summing LVM and disk, averaging over readings without the field,
ignoring an empty list, no 1 000-page floor. Main's chronology fails twelve
of the new and changed tests.

Not proven: that compaction, or any other kernel activity, made Smash wait
on 2026-12-01. The mechanism exists and leaves exactly this signature, but
the counters were not recorded during those freezes, and which process took
a core during the second is unknown. Settings that would change compaction
(`vm.compaction_proactiveness`, `vm.watermark_boost_factor`) are a machine
decision for the owner, after a freeze read with these fields.

#### D71 observation, 2026-12-03: the Smash freezes of 2026-12-02, read with these fields

On 2026-12-02, from 22:36 to 22:48 Paris time, two players played Smash in
room 1. After the game's start-up, the room's two pages saw the same worst
gaps at the same moments, so not one link: 281, 345, 632, 431 and 418 ms
(the larger of the two pages each time). `just chronologie 2026-12-02
22:30-22:52` and the readings of that range, read on 2026-12-03:

- The page measures of 10 s from 22:38:08 to 22:44:59 number 76, for both
  pages. All 11 with a worst gap of 200 ms or more contain a reading where
  kswapd freed pages, the kernel moved at least 1,000 pages, or a process
  stalled in direct reclaim or compaction. The 40 measures with none of
  these have a worst gap of 184 ms at most (median 52 ms).
- At 22:41:01, inside the 632 ms moment, one 2 s reading counted 90,246
  pages freed by kswapd, 99,679 pages moved, 11 direct reclaim stalls and 27
  direct compaction stalls, with kcompactd at 48 % of a core. From 22:40:20
  to 22:40:57, `rustc` from the integration agents' session took about a
  full core in most readings, and `pytest` reached 99 % at 22:39:31.
- A Jellyfin transcode was present in all 293 readings, and the GPU swung
  between 4 and 99 % busy every few seconds. Nine measures had the GPU at
  97 % or more in every reading and no reclaim: eight had worst gaps of 46 to
  58 ms, the ninth 184 ms while the game was loading.
- The room's own cgroup counted no memory wait in those readings. It counted
  15.7 and 16.5 ms of I/O wait at 22:40:30 and 22:41:01 while reading
  nothing, the signature described above, and 45 ms waiting for a core at
  22:41:01 (125.7 ms at 22:40:30).

Not proven: this is a coincidence in time over one game and seven minutes,
not a cause. The waits the room's cgroup counted, tens of milliseconds, do
not add up to a 632 ms gap, and the game was also loading during that
moment (decompression thread at 37 %). It is a second data point for the
question left open above; the compaction settings stay the owner's
decision.

### D72: The PlayStation 2, 3 and 4 are rooms born on the socle, and a PS3 room never runs RPCS3's shader interpreter, 2026-12-02

The owner, 2026-12-02, asked for the PlayStation 2, 3 and 4 in the rooms,
with three of his own games: Dragon Ball Z Budokai Tenkaichi 3, Naruto
Shippuden Ultimate Ninja Storm 3 Full Burst and Cuphead. The logbook entry
« 2 décembre 2026 » tells the lab trials, the GPU series and the traps;
`docs/playstation.md` is the operating note.

**What the lab showed.** Each engine ran outside the repository, in the
Switch room's image (by digest), under its Sway, with its four virtual pads;
no worker and no room capture ran. RPCS3 0.0.44-20683 booted Naruto from a
decrypted ISO with firmware 4.93: two players, each pad proven by negative
twins, 30 frames a second presented (MangoHud at RPCS3's swapchain), about
4.4 cores and 2 GB. The first start of a title in a fresh slot compiles 179
modules (about 95 s), then the game installs 4.7 GB, once per slot.
shadPS4 v.0.21.0 played Cuphead 1.04 with its additional content (visible
with it, absent from the twin without): two players, 60 frames a second
presented, about 0.55 core. PCSX2 (v2.9.206 and v2.8.2) ran no game: there is
no PS2 BIOS on the machine, and every failed start opened a modal box that
nobody can close in a room without a screen.

**The GPU risk, measured before deciding.** The kernel reset the GPU's
graphics ring three times that day (12:18:20, 13:42:38 and 13:42:43 UTC),
each time naming RPCS3's `rsx::thread` in its default shader mode, « Async
Recompiler with Shader Interpreter ». amdgpu kills a GPU job that runs over
2 s, its default since Linux 6.19. Two series followed from cold shader
caches, guarded against the worker, Jellyfin, CI and unknown GPU clients,
with a VAAPI H.264 encode and a Vulkan compute job as stand-ins for the
neighbours:

- RADV's hang report (`RADV_DEBUG=hang`) named the hung draw's pipeline. Its
  stages declare `VertexInstructionBlock` and `FragmentInstructionBlock`, the
  buffers RPCS3's shader interpreter reads the PS3 program from, and the
  prefetch sizes match those stages. The twin in « Async Recompiler
  (multi-threaded) », same tool, 300 s, wrote no report. The interpreter's
  fragment loop, `while (!inst.end)`, has no other exit.
- At 16 times fewer pixels (resolution scale 25 %) the hang came at the same
  moment, with the same 2.1 s plateau and the same power: work that does not
  end rather than slow work. One treated run.
- Pooled: the interpreter modes hung in 6 runs of 6 (17.3 min); the
  multi-threaded recompiler in 0 of 12 (84.5 min), an exact 95 % upper bound
  of 26.5 % per run. Fisher p = 5.4e-5, with arms alternated only within
  blocks: a strong trend, not one controlled comparison. Heat, power and the
  stand-ins were refuted as causes within this sample.
- Each hang held every graphics client of the shared ring until the reset,
  up to 2 s: the compositor's screenshot finished 0.11 to 0.13 s after it, in
  6 episodes of 6. When the hung draw filled the GPU (92 to 96 W, 3 of 3), the
  stand-ins stalled 2.09 to 2.18 s and the kernel reset their compute rings
  too; the VAAPI one died in 2 of 3, the Vulkan one lost its device in 1. At
  37 to 62 W they lost nothing over 0.1 s. Every reset stayed per ring.
  RPCS3 itself never got its picture back.

**Decisions.** The integration numbered its points D1 to D16, and code
comments cite them as « D<n> de l'intégration PlayStation » or « D<n> du
2 décembre 2026 ». They are the parts of this decision, not ADR decisions
D1 to D16.

- **(D1) Codes.** `ps2`, `ps3`, `ps4`, labelled « PlayStation 2 » to
  « PlayStation 4 », appended after `x360` in the manifest, so index-based
  twins stay valid. Folders `~/roms/ps2`, `~/roms/ps3`, `~/roms/ps4`.
- **(D2) Engines and rooms.** PCSX2 (`pcsx2-qt`), RPCS3 (`rpcs3`), shadPS4
  (`shadps4`, which renames its main thread `shadPS4:Main`; both names reach
  the black box). `docker/ps{2,3,4}-room.py` only call
  `moteurs.socle.salle.principal`: the first rooms born on the socle, with no
  older script. Each reads `~/.config/nel3ab/ps{2,3,4}.json`, written by the
  owner; tests never read them.
- **(D3) Playable.** PS3 and PS4 yes. PS2 no until a real PCSX2 game with two
  players, but wired whole, so one manifest value and its proof flip it. All
  three are experimental, and the experimental pin of the worker, the lobby
  and the page follows the manifest instead of naming the Switch 2.
- **(D4) Four seats each.** RPCS3 reads seven pads, shadPS4 opens four users,
  PCSX2 would seat players 3 and 4 through a multitap on port 1. Two seats
  were tried.
- **(D5) No lock, format 16:9.** The format says what the stream carries:
  Sway's output is 1280x720, and a 4:3 PS2 game arrives between black bars.
  Two PlayStation rooms together, or one beside a Switch room, were not
  measured.
- **(D6) Titles.** PS2 `AAAA_999.99`, the BOOT2 form of SYSTEM.CNF that the
  import already wrote; PS3 and PS4 `AAAA99999`. ASCII only, full match,
  either case. PS3 and PS4 share one shape, so the lobby keys a registered
  title by (console, title) everywhere. Each adapter's own pattern is tied to
  `consoles/titres-vecteurs.json` by a test.
- **(D7) Registration by sidecar.** `.iso` is shared by the GameCube, Wii,
  Xbox 360, PS2 and PS3, and only `<file>.nel3ab.json` decides. A PS4 game
  is an extracted folder named by its title, its sidecar beside it. Only a
  console whose manifest lists `"folder"` may have one. A folder without a
  sidecar is never a game, and shadPS4's overlay folders (`-UPDATE`,
  `-patch`, `-mods`) are never listed.
- **(D8) PS4 update and content.** The update is the sibling folder
  `<TITLE>-UPDATE`, which shadPS4 finds by itself. Additional content comes
  from the `addcont` key; only the played title's folder is mounted, read
  only. A PS4 folder is registered by a lobby command that reads
  `sce_sys/param.sfo` (`nel3ab_control.imports.inscrire`): the import page
  refuses an archive of more than 64 files, and Cuphead has 543.
- **(D9) Import.** A PS3 disc is filed with the TITLE_ID and TITLE of
  `PS3_GAME/PARAM.SFO`, and `ICON0.PNG` as its picture. Its name lost its
  trademark signs and region on 2026-12-03 (amendment below). An encrypted PS3
  disc waits « à confirmer » with a message instead of being refused: the
  import keeps « refusé » for unreadable bytes, and a waiting upload can be
  re-examined. The upload page called every PlayStation disc « ps1 »; it now
  reads a PS2 disc as PS2.
- **(D10) Engine settings**, each found in the pinned version's source or in
  the lab's working files. RPCS3: Vulkan and « Async Recompiler
  (multi-threaded) », written at every start so that a slot cannot undo it;
  no `RADV_DEBUG`; pads bound by device name; firmware 4.93 copied into each
  slot at its first start, without following links (D36); the game's
  install data and caches left out of the NAS copy, the saves kept. shadPS4:
  the lab's `config.json` and four users, « Joueur 1 » to « Joueur 4 ».
  PCSX2: `PCSX2.ini` rewritten at every start from the template that v2.9.206
  wrote itself (`-testconfig`); the owner's BIOS mounted alone and read only;
  any BIOS problem a `ValueError` before any command. MangoHud only on
  request, through `/usr/bin/mangohud` inside the engine's launcher:
  `MANGOHUD=1` alone crashed RPCS3 in 2 runs of 2. Engine variables stay in
  each adapter's launch, never in the shared `engine_environment`, and each
  engine's own log is kept per start, eight at most.
- **(D11) Controls.** Pad layout « xbox »: Cross on A, Circle on B, Square
  on X, Triangle on Y. PLUS is Start (PS2, PS3) or Options (PS4); MINUS is
  Select, or the touch-pad click on the PS4 (shadPS4's default). No PS
  button: the frame has 16 buttons and no bit for it.
- **(D12) Page words and drawings.** « Croix », « Rond », « Carré »,
  « Triangle »; the D-pad becomes « flèches » in these rooms, because it was
  already « croix ». The symbols are drawn, since the page's pixel font has
  no such glyph. The `xbox` boolean, which treated every other Pro room as a
  Switch, became a face per console that carries its family (switch, xbox,
  playstation), with twins keeping the Switch and Xbox rooms unchanged. The
  DualSense drawing serves the three rooms for now.
- **(D13) Shelves.** Three tints after the Xbox 360, distinct from the
  others, meeting the contrast tests in both themes.
- **(D14) Launch drawings.** The original PS2 with its tray, the original
  PS3 with its slot and the original PS4 with its light bar, each swallowing
  its disc on the loading screen. The owner said « n'hésite pas », so no draft was shown.
- **(D15) Fake codes.** Twins that used `ps2` or `ps3` as an unknown code
  now use `zzz`.
- **(D16) Black box.** A cap per console, `{"ps3": 30.0}`, under the game
  table: a PS3 game at 30 frames a second no longer fires five-minute
  « chute » captures. Its cost: a PS3 game at 60 that falls to 30 is not
  captured unless the game table names it. The lobby's journal lines now
  carry the room's console.

**Decided in the layers, beyond the sixteen.** The worker hides a disc whose
sidecar exists but is refused, with a warning, instead of handing it to
Dolphin as a « ? » game; a sidecar without its game, or a link, registers
nothing. The owner is to confirm the hiding. Each in-container launcher has
a watchdog that stops an engine opening a start-up error box (PCSX2) or
writing a fatal error (RPCS3); it exits 154 (SIGVTALRM), a code distinct
from the engines', Docker's and Python's, and writes its reason to
`garde.json`.

**Weighed and rejected.** RPCS3's default mode, which hung 6 runs of 6. The
RPCS3 settings the research named (Write Color Buffers, Relaxed ZCULL Sync,
Multithreaded RSX, Asynchronous Texture Streaming): not tried, because the
hung pipeline is the interpreter's own; the plan is written in the lab.
Warming a PS3 title's first start in advance: refused by the owner on
2026-11-27 (D54), so the cost is written in the note. A PS2 BIOS from
anywhere but a PS2 the owner owns. A new image: the Switch room's image ran
all three engines.

**Not proven.** No real room has run a PlayStation game. The golden bench
proves the Docker commands and slot files of 66 PlayStation scenarios, and
the launchers ran against fake engines only; delivered pictures, pads in a
room and the watchdog on a real box are unproven, and these are the first
rooms in service through `moteurs/socle/salle.principal`. Seats 3 and 4 were
never tried. The PS2 is unproven as a whole: BIOS, PCSX2 version, multitap,
memory cards. The 30 frames cap comes from presented frames, not from
pictures a room delivered. The multi-threaded recompiler is bounded, not
cleared. shadPS4 and PCSX2 never ran under the GPU probes. The lobby home's
cartridge still writes the raw console code. The browser proofs had not run
on the merged tree when this entry was written.

**Deployment order.** Build the worker (`cargo build --release`) before
installing the units: an old worker reads a `ps3` sidecar as an unknown
console, hands the disc to Dolphin, and does not list PS4 folders. Then
restart the lobby first, since its journal lines and settings change; the
rooms take the new worker at their next start; the black box restarts after
the merge, because it reads the manifest's process names at import.
`deploy/mettre-en-service.sh` installs the units and restarts the lobby and
the black box together.

#### D72 amendment, 2026-12-02 night: what the review of the merged branch changed

Two independent reviews read the merged branch on 2026-12-02: one the
engines, the worker and the lobby, one the page. They returned seven and
three findings. Each fix was first seen red on the earlier code (8021ff7,
572666b, 5ccab11, f98665e and b3f8650; the page rebuilt in 67768be).

- **(D4) Seats, made concrete.** The adapter put seat 2 on the multitap
  (`Pad3`, slot 1B) and left port 2 empty. PCSX2 v2.9.206 numbers `Pad1` =
  1A, `Pad2` = 2A, `Pad3` to `Pad5` = 1B to 1D (`pcsx2/SIO/Sio.cpp`), and a
  game that sends no multitap command reads slot A of each port. Seats 1 to
  4 now go to `Pad1` to `Pad4`: 1A, 2A, 1B, 1C, with `MultitapPort1` on from
  the third seat; the manifest's four seats keep it on. The BIOS trial of the
  same evening, run on the earlier adapter, showed the defect in a game (next
  amendment). The twin for two controllers tested a plan that `serve`
  refuses, since it accepts 1 or 4; a one-player twin replaces it.
- **(D12) The D-pad word.** « flèches » was already the keyboard card's word
  for the arrow keys, which move the left stick: the card read « Flèches →
  stick gauche » and « T R G Y → flèches ». PlayStation rooms now say Sony's
  « touches directionnelles », and « touches dir. » where a column cuts long
  words (12 characters at most, the length of « stick gauche »). The held
  pad's D-pad takes the room's word. Switch, Xbox 360, GameCube and Wii rooms
  keep « croix ». A new twin refuses, for every Pro face, a word of the
  keyboard card that names two things.
- **(D11) Share on the PS4.** The drawing puts MINUS on the whole touch pad,
  but the default binding reads MINUS from standard button 8, Share or Create
  on a held PlayStation pad. The panel now says « Share (Create) de ta
  manette : clic du pavé tactile. » when that is what the frame reads. The
  binding stays: the browser index of the real touch pad click is not
  measured.
- **(D8) One overlay rule.** The worker refused `-update`, `-patch` and
  `-mods` folders as games; `inscrire` refused only `-UPDATE`, and the
  adapter nothing. All three now share the worker's rule, ASCII case ignored.
  A `-patch` neighbour alone is not mounted: the room writes it in the
  worker's journal, and `inscrire` names the `-UPDATE` folder it should
  become.
- **PCSX2's logs and BIOS path.** The verbose, EE, IOP, controller and
  input-recording logs are off unless `verbose_logs: true`. In the lab run
  x02 (335 s, four pads), controller lines made 99,894 of 100,707 lines, 9.3
  of the 9.4 MB of the timestamped log. A relative `bios` path is refused: it
  opened from the worker's folder, and `docker -v` would have read it as a
  named volume.
- **The watchdog's own log.** A failed write to its timestamped log killed
  the watchdog, and the engine's next line ended the room on 141 (SIGPIPE).
  The watchdog now drops the log, says so once and keeps relaying. The
  timestamped log is rotated like the engine's, eight kept.
- **A twin that could not fail.** The shadPS4 twin « a file named `-UPDATE`
  is not an update » wrote that file beside one game, then prepared another
  whose game had no neighbour. Turning the adapter's `is_dir()` into
  `exists()` kept every test green. The twin now writes beside the game it
  prepares, and that mutant fails.

Left to the owner by the review: a « partie neuve » renamed a whole PS3
slot, about 4.9 GB, into a history that nothing prunes. D73 answers it for
new slots.

#### D72 amendment, 2026-12-03: the PS2 is playable

**The BIOS trial, 2026-12-02 evening** (lab, `essais/ps2-pcsx2`, adapter at
1a6f47e). PCSX2 v2.9.206 booted Budokai Tenkaichi 3 with both of the
owner's BIOS, SCPH-70004 and SCPH-30004R. A player opened room 1 at
22:42:22 UTC; the trial's guard refused 1.4 s later and stopped it. Done:
x03 and b1 (70004), then b2 and b3 (30004R, b3 to its boot only), so the
planned alternation did not finish. Nothing a player sees differed beyond
noise: the first picture at 7.26 and 7.27 s against 7.40 and 7.55 s, and
the opening movie at 25.0 pictures a second for 1.11 to 1.13 cores in the
three runs that reached it.
SCPH-70004 is kept as the newer revision (v2.00 of 2004, against v1.60 of
2001); both are PAL, like the disc. Play! is not kept: it drew the fighters
as dark silhouettes. v2.8.2 was not run.

The trial found four defects of the adapter, none of the engine:

- **A hidden box and forced stops.** Only the BIOS file was mounted, in a
  read-only `/bios`. PCSX2 writes `bios.mec` and `bios.nvm` beside its BIOS
  (`pcsx2/CDVD/CDVD.cpp`); the write failed, and `ReportErrorAsync` opened an
  « Error » box under the full-screen game in 5 runs of 5. Every stop was
  then forced: killed after about 30.2 s, exit 137, 5 of 5. In b3 the dying
  engine overlapped the player's game start by about 2 s; the kernel logged
  no amdgpu line in that window.
- **No player 2.** BT3 polls only `[PAD 0:0]` and `[PAD 1:0]`, 16,649 times
  each in x02. With seat 2 on 1B, « 1P VS 2P » was dim and seat 2 reached
  nothing. The review's seat fix came after this trial had started.
- **The log flood**, fixed by the review, measured again: the controller log
  made 98.8 % of the lines, about 250 MB an hour across the three copies.
- **0444 refused.** The lab's read-only copies of the BIOS were refused;
  0400 passed.

**The fixes** (c91ed1d, golden files in 6e39c98):

- `/bios` is the slot's `bios/` folder, writable. The BIOS is mounted read
  only on `/bios/bios.bin`, and its ROM1 and ROM2 on `/bios/bios.rom1` and
  `/bios/bios.rom2` when the set has them. The NVM and MEC beside the BIOS,
  found by its name in any case, are copied once into the slot as `bios.nvm`
  and `bios.mec`, mode 0600, only when absent: PCSX2 rewrites `bios.nvm` at
  a stop when the game changed it. EROM is not mounted: no line of v2.9.206
  reads it. Each companion follows the BIOS permission rule and the size
  PCSX2 reads (NVM 1,024 bytes, MEC 4, a ROM up to 4 MiB), checked before any
  write. The host creates the mount points, without following links (D36).
- The permission refusal says « 0600 ou 0400 »; 0444 stays refused.
- `SkipDuplicateFrames` is false. True presents only new pictures: a still
  screen still sends 1 vsync in 4 (`GSRenderer.cpp`, at most 3 skipped in a
  row), 12.5 a second in PAL, and BT3's movie arrived at 25. The black box
  calls « chute » under 50 received pictures a second. False presents 50.00
  a second in PAL and 59.94 in NTSC.
- The watchdog records once in `garde.json`, under `avertissements`, any
  other `ReportErrorAsync:` line, without stopping the game (16 texts at
  most). The launcher's receipt hashes the NVM, MEC, ROM1 and ROM2.
- Memory cards: v2.9.206 cannot create a formatted one
  (`MemoryCardFile.cpp`). A game's first New Game therefore asks to create a
  save, then to format, both with « No » preselected. The adapter's
  docstring says to answer Yes twice.

**The proof, 2026-12-03** (lab, `essais/preuve-adaptateurs`, runs a1 to
a4, adapter at 38feac6, BIOS SCPH-70004, `players` 4). « 1P VS 2P » opens,
and each seat drives only its own fighter, at character select, in a fight
and at « 2P PAUSE »: twins read on the screen. A three-minute fight (a4)
held 50.00 pictures a second at Sway (9,297 in 185.9 s), worst gap 28 ms,
sound in 180 s of 180, 2.03 cores and 1.01 GB at most, while a Jellyfin
transcode ran the whole window. The memory card written in a1 was read
back by « Continue » in a2; a fresh slot asked again in a3. Four stops were
clean: `docker stop` returned 0 in 0.66 to 0.82 s, exit code 0, never
forced. No log had « Failed to write », « read-only » or « permission
denied », and `bios.nvm` stayed byte for byte the owner's. The language
screen preselected DEUTSCH: the language setting of his console travels with
his NVM, and the game follows it. Not a defect.

**(D3) changed.** The manifest marks the PS2 playable (f8c5a51), still
experimental. `~/roms/ps2` joins both units, in the manifest's order, and a
PS2 disc dropped on `/importer` is filed with its sidecar.

**(D16) extended.** The PS2 gets a console cap of 50 (432cd3b), so its
threshold is 45, 0.9 of the cap (`boite_noire_part_plafond`); the PS3's 30
gives 27. Without it, a PAL room would live on the strict rule of 50, and
the page, which rounds 1000 over the median gap, already reads 49 at
20.3 ms. The cost: an NTSC game at 59.94 that falls between 45 and 49 is not
captured, unless the game table names it. Not settled: BT3's movie arrived
at 25 a second on 2026-12-02, with `SkipDuplicateFrames` true. What a room
receives during a movie with false is not measured. If it is still 25, a
movie of more than thirty seconds fires a capture, cap or not.

**A correction.** The first version of this entry dated the refusal of
warming on 2026-11-27; D54 records it on 2026-11-28.

**Still not proven for the PS2.** Seats 3 and 4 on the multitap (BT3 is a
two-player game), another game, an NTSC game, and a real room with its
capture and the black box, neither of which runs in the lab.
Since the same day, `moteurs/pcsx2/moteur.json` pins the v2.9.206 package
(AppImage and executable digests, checked on the lab copy), so
`moteurs/installer.py` installs PCSX2 like RPCS3 and shadPS4.

#### D72 amendment, 2026-12-03 night: a PlayStation name loses its trademark signs and its region

**Before.** (D9) The import gave a PS3 disc's file the `TITLE` of its
`PARAM.SFO` through `nettoyer`, and its sidecar the `TITLE` as read. The PS4
command wrote the `TITLE` as read too. Five of the seven PS3 discs filed on
2026-12-03 carried a sign: the lobby and the room showed
« LittleBigPlanet™2 (EU) », « SSX™ » and « Call of Duty®: Black Ops II ».
The page's title font has no U+2122 (`PixelifySans-PROVENANCE.txt`), and a
sign could glue two words.

**Now.** One pure function, `rangement.titre_affiche`, gives the name for
both consoles. It drops ™, ® and ©, and turns a sign followed by a letter or
a digit into a space: « LittleBigPlanet™2 » becomes « LittleBigPlanet 2 »,
and « Call of Duty®: » becomes « Call of Duty: ». It drops a parenthesis at
the very end when every comma-separated part is a known region: « EU », the
only one seen, a few short codes in the same form, and the worker's sixteen
region names (`is_cataloguing`). The sidecar takes that name, and the file
takes it through `nettoyer`, which still drops the colon. Guitar Hero III,
Naruto and Cuphead keep their names. A title with nothing readable left
gives the announced file name (PS3) or the TITLE_ID (PS4): on the earlier
code, a TITLE of « ™ » was filed as `™.iso`.

**Weighed and rejected.** Dropping every final parenthesis: it can be the
name, as in « (Retro Track Grand Prix) ». A parenthesis in the middle stays
for the same reason. The ASCII forms « (TM) » and « (R) »: seen in no real
title, so a rule for them would only risk cutting a name. ® and © are in the
font; they are dropped anyway because they are a legal notice, not the name
a player says.

**The discs already filed.** `Call of Duty® Black Ops II.iso`,
`LittleBigPlanet™.iso`, `LittleBigPlanet™2 (EU).iso`,
`LittleBigPlanet™3 (EU).iso` and `SSX™.iso` were renamed with their sidecar
and picture, under the import's lock, with no room running. A script called
the import's own `_ps3_nomme` on what the identifier read again in each disc,
and checked that each disc's TITLE_ID and TITLE matched its sidecar. Only
`name` changed in each sidecar. Each file was linked under its new name,
never renamed over another. A rename changes the catalogue key, which is the
file name (D23). It does not move any save: a PS3 room keeps its slots,
personal ones included, under the title (`<state>/<title>/<slot>`), and no
PS3 slot existed yet. No room's `chosen-rom`, start journal or play journal
named these files. Each room's catalogue file picks up the new names at its
next opening.

**Proof.** Red first on the earlier code: the API import of a
« LittleBigPlanet™2 (EU) » disc gave `ps3/LittleBigPlanet™2 (EU).iso`, and
the PS4 command gave « Cuphead™ (US) ». Eight mutants of the function and
its two callers each turned a named test red.

**Not changed.** The upload page still shows the TITLE as read, since it
proves what the import read. The identifier drops non-printable characters
from a TITLE before this function sees it. A line break between two words
would glue them; no real title has shown one yet.

#### D72 amendment, 2026-12-04: (D3) changed again, the three PlayStation are no longer « à l'essai »

**The request.** The owner asked on 2026-12-04: « tu peux retirer "à
l'essai" pour ps2 ps3 et ps4 ? ». `consoles/consoles.json` sets
`experimental: false` for `ps2`, `ps3` and `ps4`, and
`Console::experimental()` matches the Switch 2 alone again, as it did after
the Xbox 360 amendment of 2026-11-22 (section « Xbox 360 room »). `playable`
does not change: all three stay playable.

**What was proven by then.** The lab proofs of 2026-12-03: Budokai
Tenkaichi 3 on PCSX2 (amendment « the PS2 is playable » above), Naruto on
RPCS3 with the title share of D73, Cuphead on shadPS4 with its update and
content. Then a real room the same day: the branch worker served room 9 to
two Chrome pages, one game per console (`docs/playstation.md`, « Vraie
salle »). The pages received 49.96, 29.99 and 60.0 pictures a second with no
stop; each seat drove its own player; sound played, with one gap on the PS2
and one on the PS4; each stop ended on code 0 within 1.5 s; each save was
kept. The three rooms are in service since
2026-12-03 20:57 UTC. On 2026-12-04, « tout débloqué » saves for Budokai
Tenkaichi 3, Naruto and Guitar Hero III were seen in the lab against an
empty slot; no room has shown them yet.

**What the flag changed.** Five readers, as for the Xbox 360:

- the page's label, « PlayStation 3 à l'essai », in the menu's console
  headers, the rest screen's row titles and a game's fiche;
- the line « Un jeu peut ralentir ou s'arrêter. » under such a row on the
  rest screen (`aLEssai`, `Rayonnage`);
- the crate's const fn, checked against the manifest (D22) and read by
  nothing else at run time;
- the lobby's `ConsoleVue.experimental` on `/api/me/sauvegardes`, which no
  page displays;
- the import's console view, which nothing reads.

The consoles' notes stay as written. No screen has displayed a manifest note
since the single room menu of 2026-11-24 (3febf8b); a page test still
refuses the status word in any label or note.

**Still not proven.** Seats 3 and 4 on all three consoles (the multitap on
the PS2). One game per console proven in a room: another PS2 game, an NTSC
one, another PS3 title than Naruto and another PS4 game than Cuphead have
not run in one. RPCS3's GPU risk is bounded, not excluded: no hang in 12
runs of the multi-threaded recompiler (an upper bound of 26.5 % per run),
and none during the proofs of 2026-12-03. Two PlayStation rooms together in
the worker, or one beside a Switch room. The black box naming a PlayStation
engine in a real capture. Weighed: keeping the mark until seats 3 and 4 or a
second game per console. The owner chose; each console's `why.experimental`
and `docs/playstation.md` (« Ce qui manque ») list what stays unproven.

**Proof.** Red first on the earlier manifest and code. The Rust test
`only_the_switch_2_is_still_marked` read `["switch2", "ps2", "ps3", "ps4"]`.
The lobby's `test_the_experimental_mark_follows_the_manifest` read the same
list, and `/api/me/sauvegardes` returned `experimental: true` for each
PlayStation save. The page's labels read « PlayStation 3 à l'essai », and its
marked rows were `switch2`, `ps2`, `ps3` and `ps4`. The Switch 2 stays the
negative twin in each layer, and a new lobby test reads it through the route.
Three mutants each turned a named test red: the mark given back to the PS3 in
the manifest alone (all three layers), in the Rust code alone (the Rust
tests), and a route that always says false (the new lobby twin).

**Deployment.** The page embeds the manifest, and the worker embeds the page
(`include_str!`): rebuild the worker (`cargo build --release -p
nel3ab-worker`), and each room takes it at its next start. The lobby reads
the manifest when it imports `nel3ab_control.consoles`: a restart updates
`/api/me/sauvegardes`, which nothing displays. The black box reads process
names and caps from the manifest, not this flag: it needs no restart.

### D73: A PS3 title's installation and compilation are kept once, beside its slots, and one room at a time writes them, 2026-12-02

The owner, 2026-12-02, after reading what a first PS3 start costs: what
every player would rebuild is kept once per title, if it works, does not
change play and removes waits. It is not the warming refused on 2026-11-28
(D54): nothing is compiled ahead, and the first real player builds it, as
a room's Dolphin `Cache/` (D60) and the Switch caches its slots share (D54).

**Before.** D72's first version gave each slot its own copy: the firmware
(195 MB), the game's installation (4.7 GB for Naruto, asked by the game at
its first start), RPCS3's compiled modules and Mesa's cache. Each person
paid about 95 s of compilation and an install prompt per title, and a
« partie neuve » archived all of it into a history that nothing prunes.

**Decision** (4805b0b, golden files in ba12a6e).

- The firmware is mounted read only where RPCS3 reads it, never copied.
  After runs j1 to j7, no entry of the lab slot's `dev_flash` was newer than
  the firmware's build date, 2026-01-08. `dev_flash2`, which holds RPCS3's
  registry, and `dev_flash3` stay in each slot.
- Each title has a share, `<state>/<title>/partage-rpcs3`, beside its slots:
  the game's `dev_hdd0/game`, RPCS3's compilation cache and Mesa's. The name
  is not a slot name, so the worker never mounts it as a person's slot,
  « partie neuve » never archives it, and the lobby never shows it. The NAS
  copy excludes `**/partage-rpcs3`.
- One room writes it: the one holding the title's lock, `ecrivain.lock`, a
  `flock` opened without following links. The room takes it while it
  prepares, and the socle releases it after `serve`, through an `ExitStack`
  in `Contexte`, even when `serve` raises. (Since D77's review, every other
  room of the title holds `lecteurs.lock` shared the same way, and the
  content tool takes it alone: see D77.) The writer mounts the three
  folders read-write at today's paths. All of `dev_hdd0/game` is mounted,
  not the title folder alone: Naruto installs into `_GDATA_<n>`, then
  renames it.
- A room that arrives while another writes **reads** the installation if it
  is complete. RPCS3 rewrites the title's `PARAM.SFO` at every start
  (`cellGameContentPermit`) and treats a failed rewrite as fatal
  (`ensure(temp.commit())`, 26c0f450). So the share's `game` folder is
  mounted read only at `/partage-rpcs3/game`, and the slot's title folder is
  made of links into it (64 entries at most). RPCS3 replaces the
  `PARAM.SFO` link with its own file. The reader's caches stay its own:
  RPCS3 opens its SPU cache read-write and runs without it when it cannot
  (« Failed to initialize SPU cache »), which would recompile during play at
  every start.
- « Complete » is a marker per title: `PARAM.SFO` and `USRDIR/installlog.log`
  for Naruto (`BLES01951`), both regular files, read without following
  links. `PARAM.SFO` alone proves nothing: the game creates it at 56.3 s,
  when its install starts. `installlog.log` is its last write (1:02.68), and
  the game reads it back at every start.
- Otherwise the room plays **privately**, as before: the install is not
  complete, the title has no known marker, or the slot has its own install.
  The worker's journal gets one line, `partage_rpcs3`, with the mode and its
  reason.
- A slot from before, in the lab's layout, is left as it is: its firmware
  copy, install and caches stay hidden under the mounts, never read and
  never deleted. Deleting a person's data is the owner's call, and moving one
  person's perhaps unfinished install into the share would make it
  everyone's. The first writer installs once more, into the share.

**Weighed and rejected.**

- Mounting all of `dev_hdd0/game` read only for a reader: the `PARAM.SFO`
  rewrite is fatal.
- Sharing the caches read only with a reader: the SPU cache is dropped.
- Seeding a reader's private cache by copying the shared one: a copy of the
  append-only `spu-*.dat` while the writer runs could be torn. Not done; a
  reader pays its own compilation once.
- Several writers at once: one lock, like the slot lock.

**A trap.** With `O_DIRECTORY | O_NOFOLLOW`, the kernel answers ENOTDIR
for a link, not ELOOP, so the socle's walk refused a link without saying
why. The adapter's own creation names the refusal. The socle is unchanged,
because `test_differentiel` compares it with `switch-room.py`.

**The proof, 2026-12-03** (lab, `essais/preuve-adaptateurs`, adapter at
38feac6, Naruto, two players per room).

- The first player (b1) got `ecriture`. The install prompt appeared once,
  at 176.9 s; `installlog.log` was written at 197.9 s, and the share holds
  4,952,177,219 bytes. All 12 PS3 starts mounted the firmware `:ro`, and its
  1,075 files kept their hash, mode and date. After the stops, no file of
  the six PS3 slots belonged to another account, and a player's slot weighed
  17 MB.
- A second person on a written share (b2) had no install prompt and
  compiled nothing: 0 « Compiling module » lines against 276 for b1. Its PPU
  initialisation was over at 11.6 s, and the title came at 49.3 s.
- Compilation, read at the end of PPU initialisation. An empty share costs
  276 modules, the firmware's 97 then the game's 179, over at 140.4 s (b1).
  A reader pays the same in its private cache, over at 183.8 s while another
  room played (c5b). A warm start ends at 8.7 to 9.0 s. The cache is per
  title, so the firmware's 97 modules are compiled again in each title's
  share. The « 179 modules in 95 s » of 2026-12-02 came from a cache where
  the firmware was already compiled. b1 and b2 ran under another agent's
  load.
- Cadence, four phases of 178 s alternated A B A B, A writing the share, B
  private with its own install: p99 of 37.34 and 37.05 ms against 37.22 and
  37.25 ms, 29.97 frames a second in all four, one frame over 50 ms (51 ms)
  in all four together. No difference beyond noise.
- Two rooms at once (c5): the second got `lecture`, mounted only `game`
  read only, showed no install prompt and wrote nothing into the share. Both
  rooms fought with two players each from 01:32:44 to 01:32:53 UTC. A room
  started during the first install (b1x) got `prive`. A writer moves only
  the dates of the title folder and its `PARAM.SFO`; a reader moves nothing.
- The kernel journal has no amdgpu or drm line from 23:50 to 08:00 UTC.

**Not proven.** `docker inspect` and a refused write on the firmware were
not recorded; what remains is the `:ro` of every `docker run` and the
unchanged bytes. That one room never reads the other's pads: both got the
same presses at the same instants, so the isolation shown is only
structural. A rare cadence difference, about one frame in 5,335, with two
phases per arm. A title other than Naruto: the marker table has one title,
and any other plays privately while another room writes (since 2026-12-05,
Black Ops II and SSX are read without a marker: amendment below). A killed room
script releases the lock while its container still writes, as with the
slot lock; `room_held` stops that orphan only at the same room's next start.
A real room.

**Why its own number.** By this file's habits, a decision the owner takes
on its own day, with alternatives weighed and its own proof, gets a number
(D55, D56, D60). It changes the storage of every PS3 slot, the NAS copy and
the socle's `Contexte`, which every room born on the socle carries. Only
the PS3 golden files changed: the others staying byte-identical is the twin.

#### D73 amendment, 2026-12-05: a title measured to write nothing into `dev_hdd0/game` is read without a marker

The owner, 2026-12-05: « si deux salles lancent Black Ops II en même temps,
la deuxième joue sans les DLC ». A room that arrived while another held the
share read it only for a title with a known install marker, Naruto alone.
Any other title played privately, with no share mounted, so it saw none of
the contents the owner's tool (D76) installs into the share's
`dev_hdd0/game`.

**Measured: two titles write nothing there.**

- Black Ops II (BLES01717). After the owner's evening of 2026-12-04 (01:15
  to 02:31 UTC), the production share's `game` holds only `TEST12345` and
  RPCS3's lock folder, which RPCS3 creates for any game. So do the shares
  `etat-A` and `etat-B` of the `bo2` lab after their 17 starts of the same
  day (9 and 8). None of those 17 RPCS3 logs, which trace `sys_fs`, has an
  operation under `/dev_hdd0/game/BLES01717` or a `cellGameCreateGameData`:
  the game checks for game data `BLES01717` and `BLES01717install`
  (`cellGameDataCheck`, type 3), finds none and creates none.
- SSX (BLES01437). The same in the shares `etat-A`, `etat-B` and `etat-test`
  of the `reglages-ps3` lab (2026-12-04 and 05), and in its seven logs that
  trace `sys_fs`, read on 2026-12-05.

**Decision** (044414d, golden files in 5f67235).

- `SANS_INSTALLATION` names these two titles. While another room writes the
  share, their room reads it without a marker: `game` mounted read only at
  `/partage-rpcs3/game` (D73's third amendment mounted each linked folder
  alone for a few hours; its review went back to the whole `game`), every
  folder the receipt names linked entry by
  entry, the title folder included (the tool installs Black Ops II's
  updates and contents there), and its own private caches, as a Naruto
  reader.
- Since the game writes nothing there, the share's title folder can only
  come from the tool, which names it in its receipt. A title folder that the
  receipt does not name was written by something else: the room plays
  privately and says so. A share whose `game` is absent (the other room has
  just taken the lock) or a link: private, nothing mounted. Docker would
  create the first as root and follow the second on the host.
- Once a content is installed, the folder's PARAM.SFO has category GD.
  `cellGameDataCheck` then sets `can_create`, and `cellGameContentPermit`
  rewrites that PARAM.SFO at every start (cellGame.cpp:954 and 1054-1059 of
  26c0f450). A reader replaces its link with its own file, as for Naruto.
- The journal line keeps its shape and gains a reason per case: « ce jeu
  n'écrit rien dans dev_hdd0/game, il se lit sans marque d'installation »,
  « ce titre n'a pas de marque d'installation connue », or the title folder
  the receipt does not name.

**LittleBigPlanet stays without a marker.** RPCS3's source and the lab's
logs agree that its install is atomic. `cellGameCreateGameData` creates
`_GDATA_<n>`, and `cellGameContentPermit` writes PARAM.SFO into it, then
renames the folder in one call (cellGame.cpp:1008-1048 and 1310-1331); a
failed rename leaves no title folder. The first starts of the
`reglages-ps3` lab (x1, x2, x4) created and closed every install file
inside `_GDATA_` before that rename: 8 files for LittleBigPlanet GOTY
(BCES00611), 14 for LittleBigPlanet 2 (BCES00850), 630 for LittleBigPlanet 3
(BCES01663). The final folders hold exactly those files, PARAM.SFO and
`USRDIR/output/dl`. Two facts still keep it out of `INSTALLE` (D77, the
night of 2026-12-05, gives LittleBigPlanet its own marker and its own
reader, the C layout, with a private `USRDIR/output`):

- the game opens `USRDIR/output/dl` (100 MiB) to create and write it at
  every start, in all 31 LittleBigPlanet starts of that lab read on
  2026-12-05. A reader's
  `USRDIR` is a link into the read-only mount, so that open would fail, and
  what the game does then is unknown;
- the tool installs 31 of the owner's 40 LittleBigPlanet 2 packages into
  `BCES00850` and all 15 LittleBigPlanet 3 packages into `BCES01663`, each
  with a PARAM.SFO of category GD. There, « title folder with PARAM.SFO »
  no longer proves the game's install; `cellGameCreateGameData` even refuses
  a folder that exists, and how the game then installs was never logged.

What would prove a reader for LittleBigPlanet: a lab reader room (another
room writing the share), with RPCS3's log showing how the open of
`USRDIR/output/dl` ends and the game reaching a level with a content's
costume. For LittleBigPlanet 2 and 3, also a first start after the tool has
installed into the title folder, to read whether the game still installs
through `_GDATA_`.

**Weighed and rejected.**

- *« Title folder with its PARAM.SFO » as LittleBigPlanet's marker*: the
  two facts above.
- *Reading every title without a marker*: Naruto creates its folder and
  PARAM.SFO first and writes its 4.7 GB afterwards; a second room would read
  a half-written install.
- *Keeping `USRDIR/output` private under a second level of links*: a reader
  layout for one family, unproven, and no lab run was allowed that day (a
  GPU lab was measuring on the machine).

**Proof.** On the adapter of eb51ead, 17 failures and 2 errors over 19 new
or changed sub-tests (both amendments together): Black Ops II and SSX
private, no `relies`, the no-marker reason missing. Twelve adapter mutants,
each red on its named test (the table emptied; an unnamed title folder read;
a named one refused; `game` absent or a link mounted; a per-player folder
linked; the title folder linked in private; nothing linked in private; `vus`
as before; the private mount dropped; a reader refusal on a content linking
the others; on the title, linking none; a private refusal ignored). Golden
`ps3-contenus-bo2-lecture` and a bench mutant (the table emptied).

**Not proven.** No room was booted. That Black Ops II reads its update and
contents through the reader's links, with the rewritten PARAM.SFO in the
slot: the next lab run. That Black Ops II never writes there in another mode
(zombies, other maps, after the 1.19): only local matches and the owner's
evening were read. SSX: only the lab's races. If a later version writes
into its folder, a reader's write through a link would be refused there.

#### D73 second amendment, 2026-12-05: a person's game folders live in their slot, never in the share

The owner's rule: each person's progress is theirs, through their slot, their
saves, « tout débloqué » and « partie neuve ». The `reglages-ps3` lab of
2026-12-04 and 05 (`~/nel3ab-labo/playstation/essais/reglages-ps3/rapport.md`)
broke it on the side. LittleBigPlanet keeps a person's profile and caches in
`dev_hdd0/game/<title>_USER1`, not in `dev_hdd0/home`, and the writer mounts
all of the share's `dev_hdd0/game`. So the folder was created in the share,
and the next person received it: with a brand-new slot, LittleBigPlanet 3's
second start skipped its introduction. No LittleBigPlanet share exists in
production yet (only `bles01717` and `bles01951`).

**Read, not run** (a GPU lab was measuring on the machine). In the 35
RPCS3 logs of the three LittleBigPlanet games in that lab:

- the first starts (x1, x2, x4) show `cellGameDataCheck` (type 3) finding no
  `BCES00141_USER1` (GOTY), `BCES00850_USER1` or `BCES01663_USER1`, then
  `cellGameCreateGameData`, which writes `_GDATA_<n>` in `dev_hdd0/game`, and
  `cellGameContentPermit`, which renames it to the final name
  (cellGame.cpp:1310 and 1042 of 26c0f450);
- every later start finds it, rewrites its PARAM.SFO through a temporary
  file of the same folder (cellGame.cpp:1054-1059), then creates, writes and
  deletes `bigfart1`, `littlefart*` and `createfart_*` in its `USRDIR`. No
  log has a `sys_fs_rename` under `dev_hdd0/game`; each names `USER1` only;
- LittleBigPlanet 2 also leaves `NPEA00243` there. That is not a person's:
  RPCS3 installs it at the first start from the disc's
  `PS3_EXTRA/D000/DATA000.PKG` (EP9000-NPEA00243_00-GLBPPACKAGE00001, log x2)
  and records `BCES00850_v<version>` in its lock folder so as not to do it
  again (System.cpp:2356-2460). It stays in the share.
- A reader or a private room already got its own folder: its
  `dev_hdd0/game` is the slot's, and no room links a `_USER` folder (D76's
  amendment). LittleBigPlanet has no reader mode; its private rooms write the
  folder into the slot. (Since D77, a second LittleBigPlanet room reads the
  share in the C layout; the person's folder stays in the slot.)

**Decision** (4226760, golden file in 74801be).

- A person's folders (`DOSSIER_D_UN_JOUEUR`, `[A-Z]{4}[0-9]{5}_USER…`) live
  in the slot at their own place, `home/.config/rpcs3/dev_hdd0/game/<name>`,
  in all three modes.
- The writer mounts each of the slot's folders over the share, at its place
  in the container, after the share's `game` mount. The host creates its
  empty mountpoint in the share, as for the other share mounts. The game
  finds the folder and writes into it without creating anything: the
  PARAM.SFO rewrite and LittleBigPlanet's own writes all stay inside it.
  (Replaced the same evening: LittleBigPlanet 3 at 1.26 renames between its
  title folder and this one, which two mounts refuse. The folder is now lent
  to the share for the game, third amendment below.)
- A person without the folder yet has the game create it in the share: the
  rename from `_GDATA_<n>` cannot cross a mount (EXDEV) or replace a taken
  name (`renameat2` with RENAME_NOREPLACE, File.cpp:1668), so no mount can
  wait for it. After the container's stop, the adapter's `backup` moves it
  into the slot in one `renameat`, then copies. The socle calls `backup`
  only before the container and after `docker stop`. The adapter knows it is
  the writer through `ECRIVAINS`, filled when the lock is taken and emptied
  by the room's `ExitStack` just before the lock is released.
- At its start, the writer takes out of the share's `dev_hdd0/game` every
  person's folder that is not an empty mountpoint (a lab copy, a folder a
  killed room did not give back), into `partage-rpcs3/mis-de-cote/<time>/`,
  at the share's root, which no container sees. It goes to nobody. An empty
  mountpoint of an earlier game is reused when the slot has that folder and
  removed otherwise, since RPCS3 would not create the folder over a taken
  name. A `_GDATA_<n>` left by a killed game is erased by RPCS3 itself at the
  next start (Emulator::Init, System.cpp:800-813).
- A link in place of one of the slot's folders refuses the room (D36):
  Docker follows a link given as a mount source on the host. More than 8
  folders refuse it too: the 35 logs show one per game, and a container must
  not make the host create unbounded mounts.
- `backup` copies `dev_hdd0/home` and the person's folders, under `home/`
  and `game/<name>/`, and nothing else of `dev_hdd0/game`. A « partie
  neuve » archives the whole slot, these folders included. The NAS copy
  excludes `dev_hdd0/game/*` and then re-includes
  `!…/game/[A-Z][A-Z][A-Z][A-Z][0-9][0-9][0-9][0-9][0-9]_USER*`. restic never
  re-includes below an excluded parent, which is why the pattern is
  `game/*` and not `game` (checked by a mutant). `**/partage-rpcs3` stays
  excluded, set-aside folders included.
- Two journal lines, only when there is something to say:
  `personnels_rpcs3` (folders mounted, set aside and where, empty mountpoints
  removed) and `personnels_rendus_rpcs3` (folders `backup` moved into the
  slot, or left in the share for the next writer to set aside). Naruto and
  Black Ops II write none, and none of their golden files changed.
- « Tout débloqué » needs nothing more: its slot is a slot. No LittleBigPlanet
  unlocked save exists; one would carry its `_USER1` folder inside the slot.

**Weighed and rejected.**

- *Mounting the slot's `dev_hdd0/game` and nesting the share's folders in
  it*: the title's own install goes through the same `_GDATA_` rename, which
  would then cross a mount.
- *A mount waiting at the folder's name before it exists*: an empty folder
  without PARAM.SFO is « not found » for `cellGameDataCheck`, and the rename
  onto it fails (RENAME_NOREPLACE). A link in its place fails the same way,
  and would sit in a folder every writer sees.
- *Moving the new folder back from a closing callback of the room*: it runs
  even when `docker stop` failed, while the engine may still write;
  `backup` runs only after a confirmed stop.
- *Removing the empty mountpoints after the game*: the socle calls
  `backup` before and after the game with the same argument, so it cannot
  tell the two apart, and removing a mountpoint before `docker run` would
  let Docker create it as root. The next writer removes or reuses them.
- *Giving a folder found in the share to the room's person*: nothing says
  whose it is.

**Proof.** On 491be93, the new adapter tests gave 12 failures, all
behavioural: no mount over the share (LittleBigPlanet 2, and GOTY's
`BCES00141_USER1`), another person's cache left in `dev_hdd0/game`, an
empty mountpoint kept, the first game's folder left in the share, nothing
copied without `dev_hdd0/home`, no refusal of a link or of nine folders, and
the whole room through `principal` with a fake `serve`. `abri-test` gave 3
failures (the slot's and the history's `_USER1` files not restored). The
twins stayed green on 491be93: a private room and a closed writer touch
nothing in the share; Naruto mounts and writes exactly as before. Nine
adapter mutants, each red on its named test: the registry never emptied,
`backup` without the move, the move ignoring the mountpoints, the move for
any room, an empty mountpoint never reused, nothing set aside, a link
accepted, the copy without the folders, no bound. One NAS mutant: `game`
excluded whole with the same re-include, red on the same 3 lines. Golden
`ps3-personnels` (LittleBigPlanet 2 writer: the slot's folder mounted,
another person's set aside, an empty mountpoint removed); every other golden
file unchanged.

**Not proven.** No room ran: that Docker mounts the slot's folder inside
the share's mount as the plan asks (moby's `sortMounts` orders mounts so a
shorter path never hides a deeper one; not run here), and that
LittleBigPlanet then reads and writes its profile there. That no other game
of the library keeps a person's data in `dev_hdd0/game` under another name.
That `USRDIR/output/dl` (100 MiB, rewritten at every start in the title
folder) and `output/dad_cache` hold nothing of a person: not opened.
LittleBigPlanet 3 also looks for `BCES00850_USER1` and `BCES00141_USER1` to
import the earlier games' profiles; each title has its own slots, so it
finds none, before as after. A room killed between the game and `backup`
leaves a first-time profile in the share, which the next writer sets aside:
that person starts again. The lobby still measures a PS3 save as
`dev_hdd0/home` alone (`control/nel3ab_control/sauvegardes.py`, `PARTIE`).

#### D73 third amendment, 2026-12-05 (evening): a person's folder is lent to the share for the game by one rename, and a reader mounts only the folders it links

**What broke.** The `maj-lbp` lab installed the official LittleBigPlanet
updates into lab shares (2026-12-05, 15:46 to 17:27 UTC, on a frozen copy of
a063006, report `~/nel3ab-labo/playstation/essais/maj-lbp/rapport.md`,
sections 4 and 5). With LittleBigPlanet 3 at 1.26, every return of a person
to the room that writes the share stopped at 2:02, twice out of twice (r11,
r12). The game renames a file from its title folder,
`/dev_hdd0/game/BCES01663/USRDIR/output/playfartbuild_*`, to the person's
folder, `/dev_hdd0/game/BCES01663_USER1/USRDIR/playfart_12_349_1`. Under the
second amendment those were two mounts: the share's `game`, and the slot's
folder mounted over it. Linux refuses a rename between mounts (EXDEV,
« Invalid cross-device link »); RPCS3 treats it as fatal (sys_fs.cpp:2300 of
26c0f450) and the guard stopped the engine (exit 154). The second
amendment's reading of the lab's 35 LittleBigPlanet logs found no rename
under `dev_hdd0/game`: those were disc versions. The update adds the path. The owner's answer, 2026-12-05:
« Réparer d'abord ».

**Decision** (code 11f1658 and d18c0aa, golden files 6b03a09, bench mutants
46b5946; revised by the review the same evening, b151eda to bf27b09, golden
files 07fd1a1, see « Review » below).

- **No mount over the share any more.** The writer's `preparer` always
  returns a deferred plan (`PretPuis`, readable without lending), which
  `serve` calls right before its containers, after the first copy of the
  slot. It moves each folder (`DOSSIER_D_UN_JOUEUR`) from the slot's
  `dev_hdd0/game` into the share's by one `renameat` (`preter`). The writer's
  container then sees the title folder and the person's folder inside one
  mount, and the game's renames between them stay inside it. After `docker
  stop`, `backup` gives each folder back by one `renameat`
  (`rendre_les_prets`), with any person folder the game created during the
  game, then copies.
- **One file system.** Slot and share are siblings under `<state>/<title>`.
  The `st_dev` of both `game` folders is compared before anything moves; if
  they differ, the room refuses. It never falls back to a copy or a mount.
- **A durable record first, for every writer game.** Before the first move,
  even with nothing to lend, the room writes a dated token at the slot's root
  (`pret-au-partage`), then `partage-rpcs3/prets.json` (format 1: the slot's
  name relative to `<state>/<title>`, the token, and the folders), each whole
  under a partial name, `fsync`ed, renamed, without following links. The
  record sits at the share's root, which no container mounts. It is removed
  only once every folder is back, then the token.
- **The next lock holder gives back first.** A writer of any person, or the
  contents tool, reads the record right after taking `ecrivain.lock`. A
  writer first stops any engine still writing the share (below). Then each
  folder goes back to the slot the record names if that slot still holds
  the record's token, never to its own and never to another. A « partie
  neuve » renames the slot into `history/<name>-<ns>` and creates an empty
  one of the same name before the adapter runs
  (`core/crates/emulator/src/personal.rs`, `begin`): the folders then go to
  the archive that holds the token, with the game they belong to, never into
  the fresh game. Any other person folder found in the share's `game` goes
  to the same place: the share held none when the record was written
  (`preparer_les_personnels`, under the same lock), so the game created it.
  It sets aside under `mis-de-cote/<time>/`, keeping both and saying why in
  the journal, a folder the target already holds (filled or empty: a rename
  onto an empty directory would replace it silently), a slot neither present
  nor archived, and an entry that is not a folder. A malformed record refuses the room, as does a link
  in place of the record, of the named slot or of the share's `game`, never
  followed. A folder already back in the slot (a room killed between two
  renames) is skipped. The give-back does not take the named slot's lock: a
  room of that slot cannot be writing (the lock is ours), and a private or
  reading room of it that races the give-back meets the rename's rule, its
  own folder kept and the share's set aside.
- **No give-back without a confirmed stop.** A room whose `serve` fails
  before `docker stop` gives nothing back: the engine may still write
  (the second amendment rejected a closing callback for that reason). The
  record waits for the next lock holder.
- **The old empty mountpoints** left in the share are removed at the
  writer's start, whether or not the slot has that folder: a lend would
  replace one silently.
- **Readers and private rooms keep the whole `game` read only.** They mount
  all of the share's `game` at `/partage-rpcs3/game`, read only, and link
  only the receipt's folders into their slot, at most 16 (`LUS_MAX`); a lent
  folder is in that mount, but no room links it (`DOSSIER_D_UN_JOUEUR`), so
  its game never sees it. A title with nothing to link mounts nothing. More
  than 16 folders: private, nothing linked, and the reason says so. The
  first version of this amendment mounted each linked folder alone; the
  review found that Docker follows a link at a mount source (below).
- **The contents tool gives lent folders back rather than refusing.** It runs
  only when no PS3 room and no container mounting the share is running (its
  check comes before the lock), so a lent folder can only be a killed room's,
  and its container mounts the share's `game` read-write. Refusing would make
  the owner open a room only to clean up. Folders named by no record are
  left for the next writer, which sets them aside as before.
- **Journal.** `personnels_rpcs3` now names the folders lent (it named the
  folders mounted). A new line, `prets_rendus_rpcs3`, says what a record gave
  back (`rendus` for lent folders, `crees` for folders the game created),
  what it set aside and why, whether the record named this room's slot, and
  whether the folders went to its archive (`a_son_archive`), without naming
  another slot. It replaces `personnels_rendus_rpcs3`. A game with no person
  folder writes neither line.

**Review, 2026-12-05 (late evening).** An independent review of the branch
found these defects; each fix is red first on the commit before it, and each
guard that is not obvious has a mutant red on its named test.

- *A « partie neuve » received the old profile.* The record named the slot
  by name only, and the worker recreates the slot before the adapter: the
  next lock holder moved a killed room's lent `BCES00850_USER1` into the
  fresh game, and the archive lost it. Fix 3bf6bc4: the token, and the
  archive search. Red: `test_une_partie_neuve_apres_une_salle_tuee_ne_recoit_pas_l_ancien_profil`.
- *A killed writer's engine could read and write the next person's lent
  folder.* With `KillMode=mixed` and `TimeoutStopSec=90`, a stop that
  overruns kills the room script (the D55 case), and its engine keeps
  running under dockerd with the share's `game` mounted read-write. The next
  writer gave its folder back from under it, then lent another person's
  folder into that very mount. Fix b13ce84: when a record is present (a game
  that did not finish), the writer lists the running containers that mount
  the share's `game` read-write; under that container's room lock
  (`salle-externe.lock`), free, it stops them as that room's next start
  would (`stop_orphans`); a held lock, a container of no room, or a `docker
  ps` that fails refuses the start. Without a record, no Docker command. Red:
  three tests of `EcrivainOrphelin`.
- *Per-folder read mounts let Docker follow a link.* A mount source
  `<share>/game/<folder>` is a name the writer's container can replace by a
  link between the reader's check and its `docker run`; Docker 29.3 follows
  it (seen in a throwaway container). A `/proc/<pid>/fd/<n>` source, which
  would pin the inode, is refused by runc (EINVAL, also seen). Fix afd8f2a:
  back to the whole `game`, a mountpoint no container can replace (D36).
  Red: `test_un_lien_pose_par_l_ecrivain_apres_l_examen_ne_mene_docker_nulle_part`.
- *A folder the game created was lost when the room was killed.* No record
  named it, and the next writer set it aside, to nobody. Fix 144240f: a
  record for every writer game, and the give-back takes every person folder
  of the share's `game`. Red:
  `test_le_dossier_qu_une_partie_cree_revient_a_la_personne_apres_une_salle_tuee`.

Rejected: an exception may name another person's slot in this room's error
output (the slot path in a refusal). The worker's journal is the owner's and
already holds every slot's path; a refusal that names the link it refused is
what D36 asks.

**Weighed and rejected.**

- *Naming the slot by its inode in the record* (the review's proposal): no
  container can forge it, but it changes with every run, and the golden
  bench pins the record a failed start leaves. A container can only rewrite
  the token of its own slot, which sends its own folders aside.
- *Mounting each linked folder alone*, the first version of this amendment:
  Docker follows a link at the source, see « Review ».
- *Copying the person's folder into the share and back*: two copies of a
  profile, and after a crash nothing says which is right.
- *Mounting the slot's `dev_hdd0/game` and nesting the share's folders in
  it*: rejected by the second amendment (the title's own install renames
  `_GDATA_<n>`).
- *Lending in `preparer`, before the first copy*: the socle calls `backup`
  with the same argument before the container and after `docker stop`, so
  it could not tell when to give back. The deferred plan lends after the
  first copy, and `backup` gives back only what a record names.
- *Giving back from the room's closing callback*: still rejected, for the
  second amendment's reason.
- *Keeping the whole-share mount for readers and hiding lent folders by
  name*: a writer that starts after a reader lends a folder the reader
  already sees. Kept instead without hiding: the reader's container can see
  a lent folder, its game cannot (nothing links it). Reading it would take
  code execution in the reader's container, the threat D36 weighs; under
  the same threat, a per-folder mount let a writer's container have Docker
  mount any host path into a reader.
- *Refusing to start while another room's orphan writes the share*: the
  title would stay closed in every room until that room starts again.

**The owner's acceptance, 2026-12-05 (night).** Two labs saw the lent
folder from a reading room's container. On 1f07b4c, the `maj-lbp-reparee`
lab (L3, `salles/l3t/ls-partage-dans-le-conteneur.txt`). On 8feec79 (D77),
the `c-final` lab (F7, `salles/f1a/voisin-*`, at 22:35:33 UTC, during the
writer's game): inside the container of a LittleBigPlanet room in the C
layout, `ls /partage-rpcs3/game` lists the `BCES00141_USER1` the writer
lent, and its four files read with the same SHA-256 as on the host. Docker
mounts it read only (`RW false`); the reading slot holds no link to any
`_USER` folder, and the reading game's log opens only its own profile.
Asked to choose between accepting this and closing it, the owner answered
« Accepter et l'écrire ». The exposure, as accepted:

- read only: nothing in the reading container can change the lent folder;
- only while two rooms of the same title run at once: the folder is in the
  share only between the writer's lend and its give-back. In the library
  today, only the three LittleBigPlanet titles create a `<title>_USER*`
  folder (`DOSSIER_D_UN_JOUEUR`);
- out of the game's reach: the game opens only the paths its slot links.
  Reading the folder takes code execution in the reading container, the
  threat D36 weighs.

Not checked: whether a game path can leave `/dev_hdd0` through a linked
folder (`USRDIR/gamedata` is one in the C layout). RPCS3 normalises guest
paths, but no test tried it.

**Proof.** Red first on a063006: the new and changed adapter and tool tests
gave 42 failures and 9 errors, then 44 and 21 once the mutant pass had added
its tests, 42 test methods in all, every failure behavioural (LittleBigPlanet
3's rename fails on the old plan because the person's content is not inside
the share's mount; mounts of all of `game`; no record; no refusal). The
twins stayed green there (a link in place of `game`, a writer with nothing to
lend). 32 adapter and tool mutants, each red on its named test, among them:
the record written after the moves; no deferred plan; no give-back by the
next holder; an existing folder of the slot replaced; the record never
removed; the record read through a link; the named slot not checked for a
link; `st_dev` not compared; all of `game` mounted for a reader; no bound;
`backup` not giving back; old empty folders kept; a taken name or a stale
record ignored at the lend; the give-back sent to the room's own slot. The
mutant pass found three guards no test could break and added their tests
(an empty folder of the same name in the slot; a taken name or a record
reappearing between preparation and lend; a malformed history entry, D76's
third amendment). Golden files: `ps3-personnels`
(no mount, lent then given back), `ps3-second-pendant`,
`ps3-contenus-lecture` and `ps3-contenus-bo2-lecture` (only the per-folder
mount changed; Black Ops II changes nothing else), the new
`ps3-prets-d-une-salle-tuee`; bench mutants (no lend, the record ignored,
all of `game` mounted). `abri-test` checks that `prets.json` is not copied
to the NAS. After the review: each fix red first on the commit before it
(names in « Review »), mutants red on their named tests (the token ignored,
the archive never searched, the token never written, created folders never
given back, a record only with a lend, no orphan check, read-only mounts
counted as writers, no room lock taken, a container of no room ignored);
golden files 07fd1a1 (the reader's mount back to the whole `game`, so
`ps3-contenus-bo2-lecture` is `main`'s again; the token and record a failed
start leaves; the orphan of room 2 stopped before the give-back in
`ps3-prets-d-une-salle-tuee`, with a `BCES00850_USER2` the game created);
bench mutants « a share folder mounted alone » (replacing « all of `game`
mounted ») and « the killed room's engine never stopped ».

**Not proven.** No room was booted: that LittleBigPlanet 3 at 1.26 passes
its 2:02 rename with the folder lent, the next lab's first question. Equal
`st_dev` does not prove one mount: a slot bind-mounted from elsewhere on the
same file system would pass the check, and the lend would then fail with
EXDEV before the engine, the record giving back what moved. Stopping another
room's orphan takes that room's lock for a moment: if its worker starts an
adapter in that instant, its `room_held` refuses once. The orphan stop runs
only when a record is present, so an orphan of a writer that never wrote
one (a script killed between the lock and its deferred plan, before any
engine) is not looked for; no engine runs in that window. A private room's
install container mounts paths inside the slot, which the slot's own engine
writes: an orphan of the same slot still running during that install (a
killed script, the room not yet restarted) could swap one for a link that
Docker follows. That needs code execution in that orphan; not closed, and
the same room's `room_held` stops it only after the install.

### D74: The black box reads the kernel's GPU hangs, names their room and captures them under their own pause; RPCS3's applied shader mode is watched; the worker names its room script, 2026-12-03

The owner, 2026-12-03, with the three PlayStation rooms in service: « Tu as
bien mis des logs, des metrics etc. comme pour les autres consoles, pour
savoir ce qu'il se passe ? ». Parity existed (the black box names the three
engines, a console ceiling for PS2 and PS3, a capture's screen, the guard's
`garde.json`, `plantages/`, a receipt per start). Three gaps did not.

**What was missing.**

- The kernel's GPU hangs. On 2026-12-02 the kernel reset the graphics ring
  under RPCS3 three times by day (D72) and seven more times that evening,
  four of them naming a Jellyfin `ffmpeg` on a compute ring. Since
  2026-10-13 the journal of lgf holds 23 GPU coredumps: 16 graphics-ring
  timeouts (`eden-cli` on 7 and 14 November, `rpcs3` on 2 December), 7
  compute-ring timeouts naming `ffmpeg`, 22 page faults of `eden-cli`, and
  on 2026-11-07 a ring reset that failed, then a whole-GPU MODE1 reset
  with « VRAM is lost » (1.27 s from the timeout to recovery). The black box
  recorded none of it: a hang showed at best as an unnamed « chute ».
- RPCS3's shader mode. The adapter writes « Async Recompiler
  (multi-threaded) » at every start (D72, D10), but nothing checked the mode
  RPCS3 applies; the interpreter modes hung the GPU in 6 runs of 6.
- The worker's journal never named the external room script it launched.

**How the kernel is read, measured on lgf on 2026-12-03 with a Switch room
playing.** A `journalctl -k -f -o json` child of the service: 12.4 ms of
processor at its start, then 11.8 ms in 120 s (0.0098 % of a core, 46
wake-ups) and 34 MiB resident; the follower's own code against the real
journal took 1.85 ms in 23 s; a line arrives 130 to 420 ms after journald
received it; parsing costs 9.0 µs of processor per line (median of seven
rounds over 232 real lines). `/dev/kmsg` was not chosen: with
`kernel.dmesg_restrict = 1` it needs CAP_SYSLOG, so its cost under the
service's rights could not be measured from the owner's shell, while the
journal is readable through the group `adm` the service's account has. The
journal also gives a cursor (`--after-cursor`) to resume after a dead
follower without losing a line, and a wall-clock receipt time
(`__REALTIME_TIMESTAMP`), the clock of the readings. The kernel's own
timestamp (`_SOURCE_MONOTONIC_TIMESTAMP`) drifted 2.13 s behind
`CLOCK_MONOTONIC` after 16.4 days of uptime, every line of the boot read: it
is never used to date. Three behaviours of `journalctl` were verified, not
assumed: `-f` without `-n` first replays the last ten lines (`-n 0` none);
`--after-cursor` wins over `-n` and an unknown cursor exits 1 with « Failed
to seek to cursor »; `--grep` exits 1 when nothing matches.

**Decisions.**

- **Episodes** (`boite_noire/noyau.py`). A hang starts at `ring … timeout,
  signaled seq=…, emitted seq=…` and ends at `device wedged, but recovered
  through reset`; the dump and coredump lines before it are its own. It
  carries its ring, sequences, the ring reset (started, succeeded, failed),
  the whole-GPU reset and lost VRAM, the coredump, and the kernel's delay
  (`lockup_timeout`, empty on lgf, so the module's documented 2,000 ms).
  A `Process <comm> pid <pid> thread <name> pid <tid>` line belongs to the
  most recent line still waiting for one, a hang or a page fault: on
  2026-11-14 at 14:42:08 two page faults of `eden-cli`, each with its own
  `Process` line, fell inside the dump of an `ffmpeg` compute-ring hang.
  Page faults close into one burst per process after 1.5 s of calm. 1.5 s
  separates the longest gap inside one episode (0.50 s, the whole-GPU reset
  of 7 November) from two hangs of one ring (2.04 to 2.18 s on 14
  November). An episode whose end never comes closes after that calm and
  says so.
- **Who and which room.** The kernel's pid is the global one. A reading's
  engines now carry `naissance_s` (start time in seconds since boot). The
  kernel is read at the start of each round, before the reading: an engine
  seen by that reading and born before the line's receipt is the process
  that held the pid then, since two processes never hold one pid at once.
  Otherwise an engine of the previous reading, born before the line and
  gone since, is named with that weaker proof written beside it. Anything
  else is « hors salle » under its kernel name, with « Jellyfin » or
  « ROCm » when the reading lists it among the GPU neighbours. The kernel
  names the job that did not finish, not necessarily the one that hung the
  GPU: the text says « bloquée … : ffmpeg », never « ffmpeg a bloqué ».
- **Written.** Each episode is a « carte graphique » line of the readings,
  with its kernel lines verbatim and a French sentence, for example « la
  carte graphique s'est bloquée 2 s (délai du noyau) puis réinitialisée :
  rpcs3, salle 1, anneau gfx_0.0.0 ». The follower's states are lines too
  (« noyau suivi », « noyau perdu » with its exit code and last error line,
  « noyau repris » saying whether the cursor kept every line); a start is
  announced only after the process has lived 1 s, because a refused cursor
  exits within milliseconds. Every reading carries `noyau_suivi` and the
  follower's processor time over its interval (`boite_noire.noyau_ms`).
- **The capture « reset-gpu ».** A hang asks for a capture of its room's
  engine (or the previous reading's, if it died with the hang), with the
  same contents as a « chute » (profile, allocations, worker and engine
  journals, pages, GPU holders, the screen of an adapter room), plus the
  rolling `perf` buffer when it follows that engine. It has its own pause
  per room (`boite_noire_pause_reset_s`, 60 s, the freeze pause's measured
  bound of one 2-5 MB capture a minute per room) and its own waiting slot,
  so a « chute » capture never silences a hang and a hang never silences a
  « chute ». The pause starts only from a submitted capture: an impossible
  one silences nothing. A hang outside the rooms is captured with the first
  measured engine without its room, so the capture keeps every room's
  worker journal; with no game, it is written « capture impossible ». A hang
  read more than 60 s late (after a resumed follower) is « capture sautée »:
  the machine of a minute ago is no longer there to profile. Every skipped
  hang is still written, its kernel lines included.
- **Every capture** (« chute » and periodic too) keeps `noyau.log`: the
  kernel's `amdgpu` and `[drm]` lines from three minutes before it to its
  end, filtered in Python so that the firewall's addresses stay out, and so
  that an empty window is not a failure as with `--grep`.
- **Shown.** `just boite-noire` lists the day's episodes and the follower's
  gaps, and names a « reset GPU » capture by its sentence. `just
  chronologie` lists them for the range, and a difficult moment of a room
  gets the sentence of each hang that overlaps it (the delay before the
  line counts), its own room's or outside the rooms, since the GPU is
  shared; a moment read while the kernel was not followed says so and is
  not « explained » by it.
- **RPCS3's applied mode** (`spikes/playstation/garde.py`, `--reglage`).
  The guard reads every `  Shader Mode: …` line of `RPCS3.log`, written
  0.088 to 0.137 s after each start in 40 lab logs and again when a game
  restarts itself, over the whole run. Another mode, or no such line within
  60 s of the start (`NEL3AB_RPCS3_MODE_S`) or before the engine ends, is
  written into `garde.json` (`reglage`, `lu`, `attendu`) and said on one
  line of the engine's output, so `docker logs`, the black box capture and
  `plantages/` keep it. The game is **not** stopped. Both costs: the
  interpreter hung the shared GPU in 6 runs of 6 in 17 minutes, each hang
  held the other GPU clients up to 2 s, and the lab's stand-in VAAPI
  encoder died in 2 of the 3 hangs that filled the GPU; a stop would refuse every PS3 game the day a
  RPCS3 update renames the value or the field, and the guard's established
  practice (D72) is to stop only on a box nobody can close. The black box
  now names each hang with its room, so the warning tells whether the mode
  was the cause. The owner can make it a stop.
- **The worker** writes « lancement de la salle externe » with `console`
  and the resolved `script` before `External::start`. The resolution is
  `Adapter::script_path` in the emulator crate (rule 5), so the path logged
  is the path launched, override included.
- **Container names stay.** Every external room names its containers
  `nel3ab-switch-<runtime>`, the runtime being the worker's `room-switch-…`
  folder: the socle was copied from `docker/switch-room.py` on 2026-11-22.
  The black box finds a container's room by the `nel3ab.room-root` label
  (the name only for Dolphin), and the orphan cleanup (D55) filters on that
  label and reads only the `-pads` suffix. Renaming would change every
  golden file and the Switch rooms in service; a comment in
  `moteurs/socle/salle.py` says this.

**Settings.** `boite_noire_noyau` (true) and `boite_noire_pause_reset_s`
(60). Neither is a path, and tests build the follower explicitly.

**Proof.** Real kernel lines of 7 and 14 November and 2 December, kept
verbatim with the machine's identity fields removed, replayed through the
parser, through the real loop with a strict fake `journalctl` (it refuses
an unknown option, replays ten lines without `-n 0`, refuses an unknown
cursor, serves kernel entries only), and through the real reading of a
fake `/proc` holding an `rpcs3` at the pid of 12:18:20 with the real
capture. Reintroduced defects, each turned red on its named test: a
`Process` line given to the open hang, or to the oldest waiting line;
anchors kept after their episode closed; no `-n 0`; identity by pid alone;
a silent dead follower; a resume announced before it held; a refused cursor
kept; a « chute » opening the hang pause, and the reverse; a pause opened by
an impossible capture; no pause; a capture without kernel lines, or with
all of them; a hang lost behind a running capture. For RPCS3: only the first
mode checked, no in-run delay, a stop instead of a warning, no output line,
a launcher without `--reglage`. For the worker: an ignored override, one
script for every console.

**Not proven.** The follower under the real unit (systemd's groups,
`ProtectSystem=strict`, idle scheduling): it shows at the first reading
after the owner restarts the black box (`noyau_suivi`, `noyau_ms`, a
« noyau suivi » line). A real hang through the running service: none
happened since. A hang while the black box restarts is not read, as the
pages follower starts at the end. A whole-GPU reset that fails was never
seen on lgf and is not parsed beyond « fin de l'épisode non lue ». The
interleaving test of a `Process` line inside an open hang is built from
real lines, not observed. A real RPCS3 in a room after the guard change.
Fence fallback warnings (« Fence fallback timer expired on ring … », nine
since 2026-10-13, one a minute before the 17:31 resets) stay in the
captures' kernel lines and are not episodes.

**Why its own number.** It adds a reader of the kernel to a service, a
capture reason with its own pause, a field to every reading, and a check in
a launcher; D70 and D71 changed what a reading holds, this changes what the
black box watches and when it captures.

### D75: A PS3 room applies RPCS3's own per-game settings, without Renderer or Shader Mode, 2026-12-04

The owner played Call of Duty: Black Ops II (European disc, BLES01717) in a
PS3 room on the night of 2026-12-04, and the picture froze twice. RPCS3's
log of that run (from 01:15:58 UTC, 15 min 43 s) was read against the
source of the installed version, 0.0.44-20683 (26c0f450). The logbook entry
« 4 décembre 2026 : Black Ops II gèle, et RPCS3 sans fenêtre ne lit pas ses
propres réglages » tells it for a reader outside the terminal.

**What the log showed, in three phases** (RPCS3's log time).

- Start, 0:00:02 to 0:02:08: 253 PPU modules compiled, a cold cache, the
  title's first start.
- Play, with both freezes (0:02:06 to 0:02:41, 0:05:46 to 0:06:52). Each
  falls on a burst of in-game SPU compilation: 2,713 then 8,161 « Building
  function » lines per 30 s around the first, 3,420, 8,371 and 1,090 around
  the second. Between them, at 0:03:54, the game switched to another
  program, `t6mp_ps3f.self` (multiplayer and zombies); RPCS3 calls this an
  exitspawn.
- Calm, after 0:07: under 200 such lines per 30 s, and RPCS3's own CPU
  readings at 79 % on average (68 to 91 % per logical CPU, 56 samples).

The coincidence is not a proven cause. From the code, not from a
measurement, a new SPU function first runs a quick version while the
optimised one compiles, so a burst slows the game rather than stops it.

**What the log also said.** « Cannot find database config for:
'BLES01717' ». RPCS3 publishes per-game settings that its testers keep, the
config database (`https://api.rpcs3.net/config/?api=v1`, 2,299 titles on
2026-11-30). Its interface downloads it with an update or from its menu,
into `GuiConfigs/config_database.dat`, and applies a title's entry at boot
after `config.yml`, unless a custom config exists (System.cpp:1771-1858).
With `--no-gui`, RPCS3 only reads that file if it is there
(main_application.cpp:505-531, config_database.cpp:61-85) and never
downloads it; no slot had one. A player of the interface gets three settings
for this game; the room got none, and its applied configuration read
« Accurate ZCULL stats: true ».

**Decision** (759938c, golden files in 2f424c2).

- **The database is vendored.** `moteurs/rpcs3/config-database-2026-11-30.json`
  is the original, byte for byte: sha256 63c824e9…b477b611, timestamp
  2026-11-30 15:53:44 UTC, downloaded 2026-12-04 02:02:22 UTC. The room
  reads `moteurs/rpcs3/reglages-par-jeu.json`, which
  `moteurs/rpcs3/reglages_par_jeu.py` rebuilds from the original; a test
  rebuilds it and compares it byte for byte, so a hand edit or a changed
  rule without a rebuild fails. `.pre-commit-config.yaml` exempts the
  original from `end-of-file-fixer`, which would add the final newline the
  server did not send and change its digest.
- **The filter.** The keys the room imposes in `config.yml`, `Renderer`
  and `Shader Mode` (`adaptateur.CLES_IMPOSEES`, tied to `CONFIG_YML` by a
  test), leave every entry, at any depth and in any section. A header left
  empty leaves too: RPCS3 logs an error for an empty section
  (Utilities/Config.cpp:488), and the interface's strict validation would
  refuse the whole entry. An entry left empty leaves the base. Then no kept
  entry may contain either name anywhere, or the tool refuses and someone
  reads the entry. The base of 2026-11-30 lost 42 lines, one per entry: 36
  `Shader Mode` (28 « Legacy Recompiler (single-threaded) », 8 « Async
  Recompiler with Shader Interpreter ») and 6 `Renderer: OpenGL`; 16
  entries had nothing else and left. The kept file lists them (`retires`,
  `vides`): 2,283 entries kept. Every key name of every entry exists in
  26c0f450's `system_config.h` (checked on 2026-12-04); values were read
  only for the library's seven PS3 discs.
- **Where the room writes it.** `custom_configs/config_<TITLE>.yml` in the
  slot's RPCS3 folder, TITLE being the disc's TITLE_ID in upper case, which
  the adapter has already read in `PARAM.SFO`. RPCS3 applies the global
  `config.yml`, then the first file that exists of `<boot path>.yml` and
  `custom_configs/config_<TITLE>.yml` (System.cpp:1813-1840), and says
  « Applying custom config: <path> ». For a disc image, the boot path is
  `EBOOT.BIN` inside the image (System.cpp:1682-1705), so the first file
  never exists for our discs. A custom config also turns the database
  config off. At an exitspawn, RPCS3 applies the same path again as
  « Applying continuous config: <path> » (sys_process.cpp:499-515,
  System.cpp:1790-1794), so the file also covers `t6mp_ps3f.self`.
- **At every start**, like `config.yml`: the file is rewritten from the
  base, or removed when the title has no entry; a
  `GuiConfigs/config_database.dat` left in the slot is removed too, since
  RPCS3 would apply it after `config.yml` to a title without a file. A link
  on any of these paths is refused and left in place (D36), named as a
  link. Another title's file stays: RPCS3 only reads the disc's.
- **A base that names an imposed key refuses the room** before any write
  (`ValueError` naming the title). Only a hand edit can produce it.
- **The launcher.** The adapter passes the file's container path in
  `NEL3AB_RPCS3_REGLAGES_DU_JEU`, set only when it writes one. `rpcs3.sh`
  then keeps the file's text in the start receipt and gives the guard a
  second `--reglage`: every `Applying custom config:` or `Applying
  continuous config:` line must name that file. Another path, or no such
  line within the guard's delay or before the engine ends, is written to
  `garde.json` and said on the engine's output; the game is not stopped,
  as for the shader mode (D74). `--reglage` now takes its two message
  endings (another value, no line) from the launcher, so the guard names
  no ADR itself; the shader mode's texts are unchanged.
- **Cost.** Reading the base and finding a title: 1.42 ms per start
  (median of 50 under `/usr/bin/python3`, 1.39 to 1.74 ms, idle machine).
  The repository holds 316 KB for the original and 221 KB for the base.

**What it changes for the library on 2026-12-04.**

| Disc | Entry | Effect against RPCS3's defaults |
|---|---|---|
| Black Ops II (BLES01717) | SPU Block Size Safe; Accurate ZCULL stats false; Relaxed ZCULL Sync false | Only « Accurate ZCULL stats » changes, true to false: ZCULL « Approximate » instead of « Precise ». The other two are the defaults (system_config.h:38, 162). Excluded the same evening (amendment below). |
| LittleBigPlanet (BCES00611) | MSAA Auto; Write Color Buffers true | Write Color Buffers on; MSAA Auto is the default. |
| LittleBigPlanet 2 (BCES00850) | Write Color Buffers true | Write Color Buffers on. |
| LittleBigPlanet 3 (BCES01663) | Read and Write Color Buffers true | Both on. |
| SSX (BLES01437) | Write Color Buffers true | Write Color Buffers on. |
| Naruto Storm 3 Full Burst (BLES01951), Guitar Hero III (BLES00134) | none | Nothing. |

Approximate ZCULL stops RSX's occlusion queries at the first hit instead of
reading every host query (VKGSRender.cpp:2895-2905, RSXZCULL.cpp); RPCS3's
tooltip recommends it for most games (tooltips.h:47). It lightens
`rsx::thread`, which ran near 99 % in the run; it is not expected to touch
the SPU compilation bursts. The color buffer settings are correctness
fixes: RPCS3's tooltip for Write Color Buffers says « Enable this option if
you get missing graphics or broken lighting ingame. Might degrade
performance and introduce stuttering in some cases. » (tooltips.h:205).
That cost is not measured here.

**Weighed and rejected.**

- Copying the database into `GuiConfigs/config_database.dat`, as the
  interface does: unfiltered, it gives 28 titles the single-threaded
  recompiler, 8 the interpreter and 6 OpenGL, after `config.yml`. A filtered
  copy there would also apply, but RPCS3 logs only « Applying database
  config » without a path, the receipt could not keep one title's text, and
  the whole base would sit in every slot.
- Merging a title's keys into `config.yml`: one file would carry the room's
  rule and the game's settings, and the log line naming the game's file
  would be lost.
- D72 weighed Write Color Buffers, Relaxed ZCULL Sync, Multithreaded RSX and
  Asynchronous Texture Streaming against the GPU hang and left them, because
  the hung pipeline was the interpreter's own. That reasoning stands: this
  decision applies what the database says for each title, which may set
  some of these keys for titles outside today's library.
- The research's next candidate for Black Ops II, `Max SPURS Threads: 5`:
  not in this change. RPCS3's tooltip warns of crashes, no database entry
  for this game uses it, and it waits for a warm-cache comparison.

**Proof.** Red first: six of the seven new adapter tests failed on the
adapter of 2e71ec4 with only `CLES_IMPOSEES` and `BASE` added (eleven
failures counting sub-cases: no file for Black
Ops II, Naruto's old file kept, no link refused, no refusal of an edited
base), and three new launcher tests (no text in the receipt, no warning
without the line or with another file). Then reintroduced defects, each red
on its named test: the filter disabled (the rebuild is refused by the
tool's last check) or empty headers kept; an old file kept, or the
interface's base kept; the variable set for every title; the base guard
removed; a `Shader Mode` line hand-written into BLES01717 (the property test
over the whole base, through the guard and with the guard removed); the
launcher's pattern also matching « Applying global config: », or missing
« continuous »; the check removed from `rpcs3.sh`. Two bench mutants (the
file never written, an old file kept) show on their golden scenarios, and
every earlier golden file is unchanged: Naruto's rooms send the same
commands and leave the same tree.

**Not proven.** No room has run with the file: « Applying custom config: »
is proven by RPCS3's source and a fake engine, not by a real log. That Black
Ops II freezes less: its next start has a warm SPU cache, which alone
removes bursts in places already visited, so a comparison needs alternated
warm phases with and without the entry. The color buffers' cost on
LittleBigPlanet and SSX, which have not run in a room. Values of entries
outside the library. The base ages: refreshing it is a manual step
(`docs/playstation.md`, « Les réglages par jeu de la PS3 »).

**Why its own number.** It adds a data source from outside with its own
refresh procedure, a file the room writes per title, and a check in the
launcher. D72 (D10) decided what the room imposes; this decides what RPCS3
recommends per game and how it reaches a room.

**Deployment.** Merge into `main` with `git merge --ff-only` while no room
container runs. The worker reads a room's script and its imports from the
main tree at every start, and the launcher is mounted from it: the next PS3
start applies the settings. No worker build, no service restart.

#### D75 amendment, 2026-12-04 evening: Black Ops II keeps RPCS3's defaults

The owner decided on 2026-12-04 that Call of Duty: Black Ops II applies no
per-game setting. The lab of the same day compared the room without the
entry (arm A, `main` 2e71ec4, 9 phases) and with it (arm B, `chantier/ps3-bo2`
e023acc, 8 phases), on warm caches, in alternated 3-minute phases of one
player in a local match (`~/nel3ab-labo/playstation/essais/bo2/rapport.md`):

- **Pacing**: no difference beyond noise. p99 about 33 ms in both arms;
  the worst gap per phase 51 to 147 ms in A, 76 to 132 ms in B.
- **GPU**: busy 36.5 % against 34.5 % (+2.1 points, permutation test
  p = 0.005), the engine's graphics time 33.8 % against 31.9 %. At this load
  the card limits nothing.
- **Hangs**: the trial's only two game hangs (« Hang detected », then the
  picture frozen 36.6 s and 32.7 s until the launcher's guard stopped the
  engine) were both in B: 2 of 8 phases against 0 of 9 (one-sided Fisher
  p = 0.21). The cause is not proven, and nothing showed B more stable.

**What changed** (a232325, golden files in ffc580d).

- `moteurs/rpcs3/reglages_par_jeu.py` gains `EXCLUS`: the seven serials that
  carry Black Ops II's exact text in the original of 2026-11-30, BLES01717 to
  BLES01720, BLUS31011, BLUS31140 and NPUB31054. A test reads them back from
  the original (every serial with BLES01717's text, and no other). The
  rebuilt base lists them under `exclus` with their dated reason
  (`POURQUOI_EXCLUS`) and keeps 2,276 entries (2,299 = 2,276 kept + 16
  emptied + 7 excluded). An exclusion that names no entry of the original is
  refused by the tool: a misspelt serial would otherwise exclude nothing in
  silence.
- The adapter does not change. Black Ops II has no entry, so no file, and
  the file that a room of the morning branch wrote under its name is removed
  at its next start (golden `ps3-reglages-exclus`). The golden
  `ps3-reglages-du-jeu` now shows SSX (BLES01437) and its Write Color
  Buffers; the bench mutant « the game's settings never written » follows it.
- LittleBigPlanet (BCES00611, and BCES00141 whose contents the GOTY disc
  carries), LittleBigPlanet 2 (BCES00850), LittleBigPlanet 3 (BCES01663) and
  SSX keep their entries: the owner asked for RPCS3's recommended settings on
  them. Twins in both test files.

**Proof.** On e023acc, six of the new tests failed (no `EXCLUS`, no `exclus`
in the base, Black Ops II's file still written). Reintroduced: the exclusion
dropped from the filter (the stored base no longer rebuilds byte for byte),
and the check of an absent exclusion removed, each red on its named test.

**Not proven.** That Black Ops II hangs less without the entry: 2 of 8
against 0 of 9 does not establish a cause. The color buffers' cost on
LittleBigPlanet and SSX: still not run in a room (measured in the lab on
2026-12-05: amendment below).

#### D75 amendment, 2026-12-05: the color buffers measured on LittleBigPlanet and SSX, and kept

The lab `reglages-ps3` (2026-12-04, 18:08 to 19:17 UTC, then 2026-12-05,
00:38 to 02:23 UTC; `~/nel3ab-labo/playstation/essais/reglages-ps3/rapport.md`)
compared arm A, `main` 2e71ec4 without the game's file, and arm B, the
adapter of `chantier/ps3-bo2` e023acc that writes it. RPCS3 said « Applying
custom config » with the right serial in every B run and in no A run; its
whole applied configuration differed only by Write Color Buffers (and Read
Color Buffers for LittleBigPlanet 3). Each phase: the game's route with its
photographs, then 120 s without input on the last scene, read frame by frame
by MangoHud and the compositor; phases alternated A, B, A, B after a warm-up
per arm, under a watchdog. Excluded phases are named in the report (another
agent's `just check` on the machine, a failed route).

- **Picture**: no visible difference in any scene reached, in any game
  (pairs of photographs compared side by side and by a pixel distance, A/B
  within the same-arm spread).
- **LittleBigPlanet (BCES00611)**: equal, 29.97 frames a second in both
  arms, one frame over 40 ms per 2 minutes; RPCS3 used 0.13 more cores in B.
- **LittleBigPlanet 2 (BCES00850)**: B smoother. At the introduction's
  circuit board, 29.90 against 27.98 frames a second, 98 against 265 frames
  over 40 ms; further on, 29.97 against 29.73, 37 against 131. B won every
  pair, including against a B phase measured five hours earlier.
- **LittleBigPlanet 3 (BCES01663)**: B smoother, 29.96 against 29.54 frames
  a second, 63 against 123 frames over 40 ms, worst frame 58 ms against 66
  and 88 ms.
- **SSX (BLES01437)**: equal, 29.97 frames a second, 0 or 1 frame over 40 ms
  in both arms.
- **Hangs**: no « Hang detected » in any of the 46 RPCS3 logs of the lab, no
  forced stop. B takes 0.1 to 2.5 s longer to stop, never forced.

**Decision.** Apply to all four, which the branch already does: their
entries stay in the base, and nothing changes in the code. Write Color
Buffers costs nothing visible here and LittleBigPlanet 2 and 3 run more
evenly with it.

**Not proven.** The scenes where RPCS3's notes place the defects these
settings fix (the volumetric light of LittleBigPlanet 2 and 3's levels,
issue #11317; SSX's slopes) were not reached. Why B is smoother in
LittleBigPlanet 2 and 3 is not established. Two phases per arm and per scene.
A side finding of the same lab, a person's folder written into the share,
is D73's second amendment.

### D76: A PS3 title's update and downloadable contents are installed once into its share by an operator tool, and each slot receives the owner's licences of that title, 2026-12-04

**Context.** The owner put PS3 packages (PKG files) beside his discs in
`~/roms/ps3/dlc`, with their licences in `~/roms/ps3/dlc/rap`, one
`<content ID>.rap` of 16 bytes per content, and asked for the update of
Black Ops II and the downloadable contents of the library's games, with these
licences. The clear headers of the 115 packages were read on 2026-12-04: Black
Ops II has four paid contents (DRM type 2, « local »: they open only with
their licence) and the official update 1.19 (DRM type 3, free), all with
release type 0x8000. LittleBigPlanet has 49 contents with the standard
edition's title (BCES00141, while the owner's disc is the GOTY, BCES00611),
LittleBigPlanet 2 has 40 and LittleBigPlanet 3 has 15, all paid. Each has its
licence. The same folder holds a « BO2-FIX » package of release type 0x0000
with a publisher prefix (EP9000) that is not Activision's (EP0002): not a
package Sony finalized, never installed. It also holds five contents of
Black Ops (BLES01031), a game outside the library, never used.

RPCS3 installs a package with `--installpkg`. Under `--no-gui`, the rooms'
mode, it refuses (« Cannot perform installation in no-gui mode! »,
rpcs3.cpp:1146-1189); under `--headless` it installs and returns. A paid
content's encrypted files (EDAT) are only read with the licence, which RPCS3
looks for as `<content ID>.rap`, lower-case extension, in the `exdata` folder
of every valid account of `dev_hdd0/home` (unself.cpp:1485-1500,
system_utils.cpp:423-447).

**Decision.**

- **One install per title, by the owner, never by a room.**
  `python3 -m moteurs.rpcs3.contenus installer --config <ps3.json> --titre
  <state>/<title> <package>...` installs into the title's share
  (`partage-rpcs3/game`, D73), which every room of the title already sees: a
  writer mounts it, a reader links it. `verifier` reads the headers and says
  where each package would go, writing nothing. Exit codes: 0, 10 refused
  before any install, 11 a package refused by RPCS3, 12 done but a PS3 room
  started meanwhile; python3's own 1 is not reused.
- **Refused before any command, for all packages at once**: not a whole PS3
  PKG (magic, platform, announced size equal to the file's); a release type
  other than 0x8000 (`PKG_RELEASE_TYPE_RELEASE`); a content whose content ID
  belongs neither to the title nor to a title its disc declares
  (`adaptateur.CONTENUS_D_UN_AUTRE_TITRE`, today BCES00611 carries
  BCES00141); a folder that RPCS3 would install into which is not a folder of
  that title (the folder comes from the header, or from metadata 0xA, as
  RPCS3 reads it, unpkg.cpp:249-253 and 423-432); a content type that does not
  go into `dev_hdd0/game` (theme, licence, avatar); a DRM type other than
  local (2) or free (3); a paid content whose licence is not in the
  configuration's `licences` folder. Then any running PS3 room (a container
  labelled `nel3ab.room-root` mounting the PS3 state or the RPCS3 engine of
  the configuration), any container mounting the share, or a share whose
  `ecrivain.lock` is held. (Since D77's review, also a share whose
  `lecteurs.lock` a room that does not write it holds, from its preparation
  until its containers stop: see D77.)
- **One package per container, built like a room's** without pads or GPU:
  the configuration's image and engine, `--network none`, `--cap-drop=ALL`,
  `no-new-privileges`, the host account, a low CPU weight
  (`--cpu-shares=128`), the share's `game` folder read-write at
  `dev_hdd0/game`, the package read-only, a fresh work folder for RPCS3's
  configuration and log.
- **The log line decides.** RPCS3 0.0.44-20683 returns 0 after an
  installation whatever happened (rpcs3.cpp:1187), then crashes while
  tearing down: the container exited 127 after a success and after a
  refusal alike. A package counts as installed only when a fresh `RPCS3.log`
  says « Successfully installed /paquet/paquet.pkg » and the exit status is 0
  or 127; any other status refuses, even with the line.
- **An update before the contents of its folder.** RPCS3 checks that an
  update targets the installed version (TARGET_APP_VER against the APP_VER
  of the folder's PARAM.SFO, unpkg.cpp:723-790). A content writes its own
  PARAM.SFO into the same folder without APP_VER, and RPCS3 then accepts any
  update without comparing (measured below). The tool refuses an update
  (PATCH flag of metadata 3) placed after a content of the same folder, or
  onto a folder whose PARAM.SFO has no APP_VER;
  `--sans-controle-de-version` overrides it on the owner's decision, and the
  receipt keeps `controle_de_version: false`.
- **The receipt.** `partage-rpcs3/contenus.json` (format 1): the title, then
  per content its content ID, folder, DRM, content type, package name,
  bytes, sha256, the title ID and version RPCS3 printed, RPCS3's version and
  exit status, the duration, the date, and the kept log
  (`journaux-contenus/<date>-<content ID>.log`). Rewritten after each
  package, whole under a partial name then renamed, without following links
  (D36). A content already in it with the same sha256 is skipped.
- **Licences per slot.** A new optional key, `licences`, names the owner's
  folder. It may hold only `<content ID>.rap` regular files of 16 bytes:
  anything else, a link included, refuses the room by name before any
  command. At every start the adapter copies into the slot's
  `dev_hdd0/home/00000001/exdata/` the licences of the disc's title and of
  the titles of the contents the receipt names, and no other (a licence of
  Black Ops stays in the folder). `00000001` is the account every lab log
  showed (« Logged in as user '00000001' »), the interface's default
  (gui_application.cpp:289-292), and RPCS3 would find a licence under any
  valid account anyway. Without the key nothing is copied and the room starts
  as before.
- **The rooms read the receipt** before any write, and refuse a malformed one
  (a folder with `..` or a slash, a content ID of another game, the receipt
  of another title, a link in its place): only the host writes it. A reader
  room links, entry by entry like the title's folder, every folder the
  receipt names (the 49 contents of LittleBigPlanet go into BCES00141DLC0,
  9 of LittleBigPlanet 2 into BCES00850DLC0); a folder of the share that the
  receipt does not name is never linked, a receipt folder that is a link in
  the share makes the room play privately, and a reading of yesterday that
  the receipt no longer names is removed.
- **One journal line**, `contenus_rpcs3`, after `partage_rpcs3`: the content
  IDs, their folders, whether this room sees them, how many licences came,
  and which paid content has none. Only when there is a receipt or a
  licence: every earlier golden file is unchanged.

**Measured in the lab** (2026-12-04, 18:13 to 18:33 UTC,
`~/nel3ab-labo/playstation/essais/contenus-ps3`, on the room image and the
installed engine mounted read-only, on copies of the Black Ops II share of
that night; Jellyfin was transcoding, two ffmpeg, the whole time).

- **The update 1.19 alone is refused by RPCS3**: « A target app version is
  required (01.09), but no PARAM.SFO was found for BLES01717 », then
  « Cannot install /paquet/paquet.pkg. »; exit 127, the tool exits 11, the
  share unchanged byte for byte. The owner's folder has no 1.09.
- **A paid content installs**: Uprising (1,420,954,416 bytes) became 47 files
  in `game/BLES01717` in 0.9 s of RPCS3's time, 2.1 s for the container, the
  package already in the page cache from its sha256. A LittleBigPlanet
  costume went into `game/BCES00141DLC0` in 0.7 s. Run again, the same
  package was skipped.
- **The bypass**: on the copy that held Uprising, the same 1.19 then
  installed (« version=01.19 »): the content's PARAM.SFO had no APP_VER. On a
  second fresh copy, the guard above refused it, and refused the pair
  content then update in one call, before any container.
- **The forged fix is refused** by `verifier` on its release type 0x0000.
  All 104 LittleBigPlanet packages and the 5 official Black Ops II packages
  pass `verifier`.
- **A real room's preparation** (`adaptateur.preparer` on the lab share, the
  real disc and licence folder, no container): Black Ops II receives 7
  licences, LittleBigPlanet GOTY 49 (all BCES00141), and no file for Black
  Ops II's settings; reading the 2,060-file licence folder takes 6.6 to
  7.1 ms (median of 30, warm cache, two ffmpeg transcoding).

**Weighed and rejected.**

- *Installing at a room's start*: `--no-gui` refuses, every start would redo
  it, and a room writes the share only through the game.
- *A shared exdata mounted into every slot*: a container could then write
  licences for every other slot. A copy per start is 16 bytes per licence,
  link-free.
- *Every licence of the folder in every slot*: licences of games outside the
  library would follow; only the title's and its declared contents' come.
- *Reading an update's PARAM.SFO in Python*: it is encrypted with Sony's
  package key, which the repository will not carry; RPCS3 already compares
  the versions when it can, and the tool keeps it able to.
- *Trusting RPCS3's exit status*: 0 always, then 127.
- *Reader rooms for titles without a known install mark*: unchanged (D73).
  A second room of Black Ops II, LittleBigPlanet or SSX still plays
  privately and sees no content. Replaced on 2026-12-05 (amendment below,
  and D73's).

**Proof.** Red first, on the code before each change: 29 sub-test failures
over 11 adapter tests (no licence copied, no refusal of a bad folder or
receipt, receipt folders not linked, no journal line, an exdata link
followed), the tool's module absent, then three red guard tests. Ten
adapter mutants, two of the base's tool and sixteen of the new tool, each red on its named test; two
tool tests first survived their mutant for another reason (a paid content
of Black Ops refused by its missing licence rather than its title; an
interrupted install refused by its missing folder rather than its stale
log) and were rewritten until red. Two golden scenarios
(`ps3-contenus`, `ps3-contenus-lecture`) and two bench mutants (licences
never copied, receipt folders never linked).

**Not proven.** That a game reads what is installed: no game was booted.
That Black Ops II runs with the 1.19 over 1.00 data (the lab copy that
holds it, `code/etat/ps3/bles01717`, is ready for that test). That
LittleBigPlanet GOTY reads the standard edition's contents from
BCES00141DLC0. That a paid content opens with its licence in a room. A
reader room of Black Ops II, LittleBigPlanet or SSX sees no content (no
longer so since 2026-12-05, amendment below). A room
that starts while the tool runs may read a folder half written; the tool
says so (exit 12) but cannot prevent it. The backups of a slot copy its
licences too.

**Why its own number.** It adds a data source owned by the owner (his
licences), an operator tool that writes into a share the rooms read, and a
file the rooms trust (the receipt). D73 decided who writes a share; this
decides what else may enter it, and how.

**Deployment.** Merge into `main` with `git merge --ff-only` while no room
container runs; no worker build, no service restart. Then add `licences` to
`~/.config/nel3ab/ps3.json` and run the tool from the main tree while no PS3
room runs (`docs/playstation.md`, « Les contenus d'un jeu PS3 »).

#### D76 amendment, 2026-12-05: a private room links the receipt's folders outside the title folder

The same request of the owner (D73's amendment of the same day): a second
room should not play without the contents. A private room mounted nothing,
so even the contents installed outside the title folder stayed out of
reach: LittleBigPlanet's 49 in `BCES00141DLC0`, 9 of LittleBigPlanet 2's
in `BCES00850DLC0`.

**Decision** (044414d, golden files in 5f67235).

- A private room (a title without a known marker, an unfinished install, or
  a slot with its own install) now links the receipt's folders that are not
  the title folder, with the reader's rules: entry by entry, `game` mounted
  read only (as a reader, see D73's third amendment and its review), 64
  entries at most, a slot's own folder never replaced. If one
  of them cannot be linked, none is, and the reason says which. The title
  folder stays the slot's: the game installs and writes there.
- No room links a per-player folder (`<title>_USER…`), even one a receipt
  would name. LittleBigPlanet creates `BCES00141_USER1` (GOTY),
  `BCES00850_USER1` and `BCES01663_USER1`, then writes and deletes its
  caches there at every start (`bigfart1`, `littlefart*`, `createfart_*`,
  lab logs of 2026-12-04 and 05).
- `contenus_rpcs3` gains `relies`, the receipt folders this room links (none
  for the writer, which mounts all of `game`), and `vus` now says whether
  the room sees every receipt folder: true for a private LittleBigPlanet
  GOTY, whose contents are all in `BCES00141DLC0`. `partage_rpcs3` keeps its
  shape; a private room that links adds « les dossiers du reçu hors de celui
  du titre sont lus en lecture seule » to its reason, or « aucun dossier du
  reçu n'est relié: … ».
- The owner's packages, read from their headers on 2026-12-05: 49 for
  BCES00141 into `BCES00141DLC0`; LittleBigPlanet 2's 31 into `BCES00850`
  and 9 into `BCES00850DLC0`; LittleBigPlanet 3's 15 into `BCES01663`; Black
  Ops II's 4 contents and 2 updates, 1.09 and 1.19, into `BLES01717` (the
  1.09 has joined the folder since D76). So a private room of
  LittleBigPlanet 2 sees 9 of its 40 contents, of LittleBigPlanet 3 none:
  the others are in the title folder, which only the writer sees.

**Proof.** Shared with D73's amendment above. Golden `ps3-contenus-prive`
(LittleBigPlanet 2: `BCES00850DLC0` linked, neither `BCES00850` nor
`BCES00850_USER1`) and a bench mutant (nothing linked in private). The
goldens `ps3-contenus` and `ps3-contenus-lecture` gain `relies`; no other
golden changed.

**Not proven.** That LittleBigPlanet reads a content through links into a
read-only mount, or never writes into `BCES00141DLC0` or `BCES00850DLC0`:
no game was booted with a content. That the GOTY reads the standard
edition's contents at all (D76).

#### D76 second amendment, 2026-12-05: a person's folder, never linked, is now mounted from the slot

(Mounted until the same evening; lent to the share since D73's third
amendment.)

The rule above, « no room links a per-player folder », covered the reader
and the private room, whose `dev_hdd0/game` is the slot's. The writer still
mounted the share's whole `dev_hdd0/game`, so the folder LittleBigPlanet
writes for a person landed in the share. Since D73's second amendment of
the same day, the writer mounts the slot's own folder over the share, the
first game's folder joins the slot after the stop, and a person's folder
found in the share is set aside for nobody. A receipt that names such a
folder still has it ignored. None of the folders the owner's packages name
(read from their headers, list above) is a `_USER` folder.

The backups of a slot now copy these folders with `dev_hdd0/home`, as they
already copied the licences of `exdata`.

#### D76 third amendment, 2026-12-05 (evening): a private room installs the title folder's packages into its own slot, in the share's order

**What broke.** In the `maj-lbp` lab (D73's third amendment), the second
room of a LittleBigPlanet title played privately, so it played the disc
without the updates installed in the share. Person A's LittleBigPlanet
profile, written by 1.30 and wearing « Hulk's Hair » (a Marvel content the
disc never looks for), was rewritten by the disc version, then RSX faulted
reading address 0 on entering the pod, twice out of twice (r4, r14). A
control profile written by 1.30 and never licensed (T) passed (r15). The
owner, 2026-12-05: « Sa propre copie à jour ».

**Decision** (same commits as D73's third amendment; golden
`ps3-copie-privee`; revised by the review the same evening, see « Review »
below).

- **The receipt keeps a history.** `contenus.json` gains `historique`: one
  entry per package installed into the title folder itself (`dossier` equal
  to the disc's title: updates, and contents that go there), in install
  order, with its rank, content ID, absolute package path, sha256, the
  version RPCS3 printed, DRM, content type, size, flags,
  `controle_de_version`, date and kept log. `contenus` still keeps one entry
  per content ID, the last: LittleBigPlanet 2's 32 updates share one. It is
  a key added to format 1, not a new format: a room of `main` from before
  ignores it and reads the rest, so the tool and the rooms need no deploy
  order.
- **A receipt from before.** Without the key, the tool starts an empty
  history if the receipt has nothing in the title folder (the LittleBigPlanet
  shares in production), and a null one otherwise (Black Ops II in
  production): it cannot know which packages went there or in which order.
  A null history stays null.
- **The room reads it** with the rest of the receipt, refuses a malformed
  entry before any command, and uses it only if it covers every title-folder
  entry of the receipt (content ID and sha256).
- **A private room makes its own updated copy.** With a covering history, it
  reads its own record (`home/.cache/contenus-prives/recu.json` in the slot),
  which must follow the history rank by rank (content ID and sha256; it
  refuses otherwise and names what to remove). It checks the size and sha256
  of each package still missing, before any command. It removes a container
  of the slot left by a killed room (a fixed name from the title and a
  digest of the slot's name; the slot lock makes it an orphan). Then it
  installs each missing package in order into the slot's `dev_hdd0/game`,
  through the tool's own container: the code moved into the adapter
  (`installer_un_paquet`) and the tool calls it, since a room never loads
  `contenus.py`. Same flags as the tool (no network, no capabilities,
  `no-new-privileges`, 512 processes, CPU weight 128, the host account),
  labels `nel3ab.contenus-ps3=<slot>` and `nel3ab.room-root=<room>` (so the
  tool's `conteneurs_genants` refuses while it runs, and the room's next
  `room_held` stops it as an orphan), no `--rm`, 300 s per package, `docker
  rm --force` in a `finally`. Before each container it writes the package's
  rank into its record (`en_cours`); the record that lists the package
  clears it. A mark left behind (a container stopped midway by its bound, a
  room killed) means the copy may hold part of a package, and nothing says
  which part: the next start removes the slot's title folder and installs
  every package again from the first, and the journal line says so
  (`reprise`).
- **The share must be at its history's version.** Before any container, a
  private room compares the APP_VER of the share's title folder with the
  version of the history's last update; if they differ, it refuses. The
  lab's updated shares kept their last update's APP_VER through their
  rooms' games (01.30, 01.33, 01.26, read on 2026-12-05).
- **Any failure refuses the room**, with a `copie_privee_rpcs3` line saying
  why. It never falls back to the disc: that is the crash above.
- **Without title-folder entries**, nothing happens and nothing is said.
  **With them but no covering history**, a title of `SANS_INSTALLATION`
  plays as before and the line says so: Black Ops II's private room (rare:
  it reads the share otherwise) keeps its behaviour. Any other title's
  private room refuses: it would play the version before those packages, the
  lab's crash. No LittleBigPlanet receipt in production has a title-folder
  entry (read on 2026-12-05): the tool's first run starts its history
  empty.
- **Licences** were already chosen by title: the title-folder contents' come
  too (a test pins it). `contenus_rpcs3` counts the title folder as seen when
  the copy is complete.
- **Two fixes of the tool.** A kept log is never overwritten: two packages
  of one content ID installed in the same second wrote the same name (the lab
  kept 53 of its 62 update logs); the second now gets `-2`. A chain run again no
  longer reinstalls the first update over the last: a package whose content
  ID and sha256 are in the history is skipped. The tool records RPCS3's
  announced version only in the form a room accepts (« 01.33 »), and an
  empty one otherwise, so an unexpected line cannot make every room of the
  title refuse its receipt (found in review, red first).

**Start deadlines, read in the code.** The worker sets none for an external
room: `core/crates/emulator/src/external.rs` spawns the adapter and the
worker polls its status; Dolphin's two-minute `startup_timeout` does not
apply. The lobby's `ABANDON_S` (600 s, `control/nel3ab_control/demarrages.py`)
only files a launch without a picture as « abandon » in its start statistics;
it stops nothing. The page says « plus long que d'habitude » after 20 s, or
after a game's measured 90th percentile, and after `PLAFOND_CHARGEMENT_MS`
(60 s, `front/src/lib/booting.ts`) without a picture it stops waiting and
offers an exit; it stops nothing either. Measured whole-title install times
in the lab: 3.5 s (LittleBigPlanet), 53 s (LittleBigPlanet 2), 40 s
(LittleBigPlanet 3), plus hashing the packages still missing and RPCS3's
first compilation. So a first private start of LittleBigPlanet 2 may reach
the page's 60 s offer before its picture. Nothing in code handles it; the
guide says it. One limit matters on a stop: the adapter reads stdin only in
`serve`, so a stop requested during the install waits for it, then the
engine starts and stops. The worker unit allows 90 s (`TimeoutStopSec`): a
package that hangs to its 300 s bound would pass it, systemd would kill the
adapter, and the install container would remain until the room's next start
(`room_held`) or the slot's next private start (by name) removes it; the
mark it leaves makes that start redo the whole copy. Until the review the
container had `--rm`, and `room_held` failed on it once (« Review »).

**Disk.** The copy stays in the slot (`dev_hdd0/game/<title>`), per person
who plays a title privately at least once: about 85 MB for LittleBigPlanet
(beside the 451 MB the game already installs there), 3.7 GB for
LittleBigPlanet 2, 4.8 GB for LittleBigPlanet 3 (the lab's sizes of the
updated title folders). A « partie neuve » archives the whole slot (D73),
copy included, into a history nothing prunes. The NAS copy excludes it
(`dev_hdd0/game/*`, and `**/.cache` for its record and logs).

**Weighed and rejected.**

- *A reader mode for LittleBigPlanet, linking the share's updated title
  folder*: the game rewrites `USRDIR/output/dl` at every start (D73's first
  amendment). Replaced the same night by D77: the `lbp-lecteur` lab kept
  `USRDIR/output` private and copied `EBOOT.BIN`, and the private copy
  stays for slots with their own install and when the share lacks the
  marker.
- *Falling back to the disc when the copy fails*: the crash.
- *Copying the share's title folder*: it also holds the game's own install
  and the writer's live files (`USRDIR/output`); a copy during play could be
  torn. Installing the same packages repeats exactly the tool's steps.
- *A new receipt format*: a room of `main` before the merge would refuse
  every receipt the new tool writes.
- *A second copy of the install code in the adapter*: one copy, moved.
- *A higher CPU weight for the room's install*: a live game in another room
  comes first; the waiting person pays a few seconds.
- *Reading stdin between packages to abort on a stop*: the golden bench's
  selector counts calls; not done, and said above.

**Review, 2026-12-05 (late evening).** The independent review of D73's
third amendment found these defects here; each fix is red first on the
commit before it.

- *An orphaned install container made the room's next start fail.* With
  `--rm`, `docker stop` removes it, and `stop_orphans`' `docker rm` then
  exits 1 (Docker 29.3). Fix b151eda: no `--rm`. Red:
  `test_un_conteneur_d_installation_laisse_par_une_salle_tuee_s_arrete_au_depart_suivant`,
  against a fake dockerd that follows Docker's rules (`essai.Dockerd`).
- *A stale private record claimed a complete copy.* A removed title folder
  reset the record in memory only; a first reinstall that failed after
  RPCS3 had recreated the folder left the old record, and the next start
  installed nothing. Fix 582884a: the empty record is written at once. Red:
  `test_un_dossier_du_titre_retire_remet_le_recu_prive_a_zero_avant_d_installer`.
- *APP_VER was taken as proof that an update was installed.* An empty
  recorded version (the tool writes one for an announced version a room
  would refuse) equalled a content's PARAM.SFO without APP_VER, so the
  update was never installed; and a container cut after RPCS3 wrote the
  PARAM.SFO, before the rest, passed for done. Fix f5161b4: the mark and
  the full redo above. Red:
  `test_une_mise_a_jour_de_version_vide_s_installe_quand_meme` and
  `test_une_installation_coupee_ne_passe_pas_pour_faite`.
- *A share ahead of its history went unnoticed.* A tool stopped between an
  install and its receipt left the share at 1.34 and the history at 1.33.
  Fix 0843ef0: the version check above. Red:
  `test_un_partage_en_avance_sur_son_historique_refuse_la_copie_privee`.
- *The fallback without history was not limited to Black Ops II.* Fix
  bf27b09. Red:
  `test_un_recu_sans_historique_complet_refuse_la_salle_privee_de_littlebigplanet`;
  its Black Ops II twin is green before and after.

**Proof.** Shared with D73's third amendment (the red counts include these
tests). After the review, mutants red on their named tests: the mark never
written, a cut copy kept, the mark ignored, the version compared with the
history's last entry rather than its last update. Mutants red on their named tests: the copy never made, the copy
written into the share, no hash check, everything reinstalled at each start,
a failure falling back to the disc, no room label, no time bound, no
`docker rm`, APP_VER ignored (that rule left with the review), a
non-covering history used, a log overwritten,
a pre-history receipt starting an empty history, the tool not giving lent
folders back, the history ignored on a rerun, a history entry of another
folder, rank or hash accepted. Golden `ps3-copie-privee` (two install
containers in order, each removed, then the engine; `BCES00850DLC0` linked;
two licences) and `ps3-contenus-prive` (a receipt without history: the line
says the room plays as before); a bench mutant (the copy never made).

**Not proven.** No room was booted. That RPCS3 installs the updates over a
slot where the disc version already installed its data (in the share the
updates came first); that the second room then plays 1.30 and a licensed
profile survives the pod; how long a real first private start takes. The
full redo after a cut install also removes what the game installed itself
in the slot's title folder (451 MB for LittleBigPlanet at its first boot),
which the next game installs again; how long that takes is not measured.
The fake RPCS3 of the tests does not check an update's target version, so
no test shows RPCS3 refusing a retried update. Nothing is installed in
production: the LittleBigPlanet updates wait for the lab that follows this
change.

### D77: A second LittleBigPlanet room reads the updated share in the C layout, links with a private `USRDIR/output` and a copied `EBOOT.BIN`, 2026-12-05 (night)

**Context.** D73's and D76's third amendments (branch
`chantier/ps3-maj-lbp`, 1f07b4c) give the second room of a LittleBigPlanet
title, while another room writes the share, its own updated copy (« B »):
every package the tool installed into the title folder, installed again
into the slot. That costs the size of the title folder per person: 0.56 GB
for LittleBigPlanet, 4.16 GB plus 1.12 GB of `NPEA00243` for
LittleBigPlanet 2, 7.98 GB for LittleBigPlanet 3, and an install before the
first picture. LittleBigPlanet could not be read like Naruto: a person's
profile lives in `dev_hdd0/game` (`<title>_USER1`), and the game opens
`USRDIR/output/dl` for writing at every start (D73's first amendment), so a
title folder made of links into a read-only share dies. The `lbp-lecteur`
lab tried a third way, « C », on a prototype adapter (2026-12-05, 18:06 to
19:11 UTC, 19 rooms, report
`~/nel3ab-labo/playstation/essais/lbp-lecteur/rapport.md`). The owner, the
same night: « Fait le C directement tant qu'on y est ».

**What the lab found.** C works for the three updated LittleBigPlanet
titles with three things beyond « links, except `USRDIR/output` »:

- `USRDIR/EBOOT.BIN` must be a copy. RPCS3 resolves links on the
  executable's path (`resolve_path`, System.cpp:1681 and 2667-2692 of
  26c0f450). Linked into `/partage-rpcs3`, the game is no longer « in
  `dev_hdd0/game` »: RPCS3 logs `Elf path: /dev_bdvd/PS3_GAME/...` instead of
  `Boot path: /dev_hdd0/game/<title>/`, `cellGamePatchCheck` reads the disc's
  PARAM.SFO, LittleBigPlanet 3 believes it is 01.00 and redoes its update
  merge into the read-only `USRDIR/patches`: fatal (rooms c4 and c5).
- A marker of the game's own install, which the tool alone never writes:
  `USRDIR/hash.dat` (20 bytes, written after `data.sdat`, last file of the
  install: logs r1, r8, r9 of the `maj-lbp` lab), and, where
  `USRDIR/patches` exists (LittleBigPlanet 2 and 3), `cumulative.txt` equal
  to the PARAM.SFO's APP_VER without its dot and no `patch_*.farc` left: the
  game merges the tool's updates into `cumulative_<version>.farc`, writes
  `cumulative.txt`, then deletes the `patch_*.farc`.
- In the private `output`: links to the `brg_patch.*` files the updates put
  there, and a sparse copy of `output/dl` (100 MiB, 0 bytes on disk). That
  the copy is needed is not proven: c5 showed it did not save c4, and every
  passing room had it.

With these, no fatal line in the 10 rooms of the last prototype: person
A's LittleBigPlanet 1 profile at 1.30, the one the disc version crashed
(D76's third amendment), reached the pod with « Hulk's Hair »;
LittleBigPlanet 3 at 1.26 passed its 2:02 rename, inside the slot's own
mount; a new person in LittleBigPlanet 2 was offered title-folder contents
(« Beaker Costume »). Beside a writer and alone. The negative twin, `output`
linked read only, died on opening `output/dl` (c12). Cost per new slot: 151 MB,
1.30 GB (1.12 GB of it `NPEA00243`, which RPCS3 installs from the disc into
every slot) and 159 MB. The lab named two gaps of its prototype:
`defaire_les_lectures` did not recognise a C folder (a later private room
would find dangling links), and a slot with its own install of the title
blocked C.

**Decision** (code 46a2d6c, f516a86 and 73c8098; golden files 504bfaa; the
review of the same night: code 895a966, 55904ce, 0ec9dcb, 4f93132 and
7f6b85e, tests c91bcdf, golden files 910f70a).

- **The owner's order**, for a room of the three LittleBigPlanet titles
  (`LECTEUR_C`: BCES00611, BCES00850, BCES01663) that does not hold the
  share's lock:
  1. the slot already holds its own install of the title (B's copy, or the
     disc's from an earlier private game: a title folder with no link of the
     C layout): it keeps it and plays its private copy, which updates it.
     Nothing removes or moves a person's install;
  2. otherwise, the share holds the marker (`marque_c`) and the receipt's
     other folders link: C;
  3. otherwise (the game has not installed its data into the share yet, or
     a new update waits for a writer's merge): B, after undoing any C layout
     the slot holds.
  The writer keeps D73's mode. No title outside the table changes.
- **The layout** (`disposer_c`), rebuilt at every start, through directory
  descriptors, `O_NOFOLLOW`, never following a link on the host (D36): the
  slot's title folder is a real folder holding one link per entry of the
  share's title folder, to `/partage-rpcs3/game/<title>/<name>`, except
  `USRDIR`; `USRDIR` is a real folder holding one link per entry, except
  `output`, a real private folder, and `EBOOT.BIN`, a copy written under a
  partial name, synced, renamed over, and rewritten only when its bytes
  differ from the share's. `output` links the share's `brg_patch.*` and
  receives `dl`, copied sparse (only non-zero blocks written), when it lacks
  one. Yesterday's links go, today's arrive: a content removed from the share
  leaves no stale link. The PARAM.SFO that RPCS3 rewrote over its link
  becomes a link again, so RPCS3 reads the share's updated one at start;
  RPCS3's own temporary file, left if it dies while rewriting it
  (`＄PARAM.SFO.<base57>.tmp`, File.cpp:3062, cellGame.cpp:1057), goes too.
  `output` and what the game wrote there stay.
- **The share is mounted as for any reader**: all of `game`, read only, at
  `/partage-rpcs3/game` (D73's third amendment). Caches stay the slot's;
  licences are chosen as before (D76).
- **Recognised and undone** (`forme_dans`, `defaire_c`). A C folder holds
  only links of the exact C form, the real `USRDIR` and `output`, the copy of
  `EBOOT.BIN` (and its partial name), RPCS3's PARAM.SFO and its temporary
  file; what `output` holds is not checked, only how many entries its first
  level has (the bounds below). `defaire_les_lectures` removes such a
  folder: its links, the `EBOOT.BIN` copy, RPCS3's PARAM.SFO (a copy of the
  share's), and all of `output`, which holds only what the game remakes at
  every start (`dl`, `dad_cache`, the `playfartbuild_*` LittleBigPlanet 3
  renames into `<title>_USER1`) and the layout's links. `output` is first
  measured without removing anything (`mesurer`): beyond 8 levels of folders
  or 16,384 entries in all (`VIDER_MAX`), the room refuses and the title
  folder stays whole, so the next start still recognises it. Then an
  explicit descriptor walk empties it, unlinking a link as a file. The
  journal line names what left, each file once it is removed; a refusal or a
  system error during the undo writes the refusal line.
- **A mixed folder refuses the room**: C links together with something C
  never makes (a real folder in `USRDIR`, a regular file, a link elsewhere).
  Neither layout replaces it, and nothing says whose each file is. The
  refusal names up to three entries and says to move the folder aside by
  hand; a person's progress is not in it.
- **Bounds**, measured on the lab's shares (`etats/c`): the share's title
  folder at most 64 entries (5 to 7 measured), `USRDIR` 128 (9, 38, 22: 38 is
  LittleBigPlanet 2 with the owner's 31 title-folder contents), `output` 64
  (2, 3, 6), `patches` 128 (3, 30). Beyond, no C, and the reason says so.
  In the slot, twice these per level, beyond which the folder is mixed;
  `output`'s first level counts too, at 128, counted by `os.scandir` up to
  the first entry too many. `EBOOT.BIN` at most 64 MiB (4.2 to 7.0 MB
  measured), not empty, starting with `SCE\0` (the header of a signed PS3
  executable, which the `EBOOT.BIN` of the three lab shares carry), and read
  with the same size and date before and after, by two `fstat` calls on one
  descriptor; otherwise B, and the reason says why. `dl` seeded only from
  a regular file of at most 256 MiB.
- **Journal.** `partage_rpcs3` says `lecture-c` with its reason, or `prive`
  with « la disposition C n'est pas prise: » and why. A new line,
  `disposition_c_rpcs3`, says `faite` (links, `eboot` « copie » or
  « identique », the `output` links, what was seeded), `defaite` (the title,
  the links, the files removed, the `output` entries removed), or a refusal
  (a mixed folder, or an undo refused or failed).
- **Readers and the content tool** (the review's first finding). The tool
  (`contenus.py`) holds the same `ecrivain.lock` as a writer room, and looks
  at running containers once, before it. A room that arrived during its run
  failed to take that lock and read the share: in C it copied an
  `EBOOT.BIN` RPCS3 was rewriting in place and linked what it was
  extracting; B and D73's readers had the same gap. And the tool did not
  see a room prepared whose container had not started yet. Every room that
  does not hold `ecrivain.lock` now takes `lecteurs.lock`, beside it at the
  share's root, shared (`LOCK_SH`, non-blocking) before it reads anything
  of the share, and keeps it in `contexte.tenus` until its containers stop.
  The tool takes it alone (`LOCK_EX`), after `ecrivain.lock`, for its whole
  run. A room that arrives during the tool refuses before it links or
  copies anything (« contenus.py is installing »); the tool refuses while a
  room reads. Two readers share it. The writer does not take it:
  `ecrivain.lock` already keeps the tool out.

**What other code does with a C slot.** `backup` copies `dev_hdd0/home` and
the person's `<title>_USER*` folders only: no link, no `EBOOT.BIN`, no `dl`
(pinned by a test). A « partie neuve » (`personal.rs`, `begin`) renames the
whole slot into `history/<name>-<ns>`: the archive keeps the layout as it
was, links as links, the `EBOOT.BIN` copy (4 to 7 MB) and the sparse `dl`
(a rename keeps its holes); nothing prunes the history, as for B's copies.
The next room builds C again in the fresh slot. The NAS copy
(`tools/abri.sh`) excludes `**/home/.config/rpcs3/dev_hdd0/game/*` except
`*_USER*`, in slots and archives alike: the C folder is not copied, and its
patterns do not change.

**Weighed and rejected.**

- *B for every second room* (1f07b4c): kept as the fallback and for slots
  with their own install; C writes about 150 MB per new slot instead of 0.56
  to 8 GB, with no install wait.
- *C always*, even for the room that holds the lock (the lab's `toujours`
  mode, rooms c13 to c19): every person would compile into their own slot
  (72 to 236 s the first time, lab), while the writer shares the compile
  cache; and the first game of a title, and the first after each new update,
  still need a writer to install and merge.
- *Linking `NPEA00243` from the share and placing RPCS3's lock in the slot*:
  would save 1.12 GB per LittleBigPlanet 2 slot. Not tried in the lab.
- *Replacing or moving a slot's own install to take C*: the owner's rule.
- *Treating a mixed folder as an own install*: B would install through
  dangling links (on 1f07b4c the fake RPCS3 failed with ENOENT on one), and
  undoing would guess whose each file is.
- *Keeping unknown files in `USRDIR` and going on* (the prototype kept them):
  a write the lab never saw would pass silently; a refusal shows it.
- *`shutil.rmtree(dir_fd=)` for `output`*: it refuses to work when `os.stat`
  was replaced before shutil's import, which the golden bench does; the C to
  B golden scenario stopped on « dir_fd unavailable on this platform » at
  46a2d6c.
- *Linking `EBOOT.BIN`* (c4, c5) and *linking `output` read only* (c12): the
  lab's fatal lines.
- *No `dl` seed*: not proven needed, but every passing room had it.

**Proof.** Red first on 1f07b4c: 39 sub-test failures and no error, from
11 of the 13 first test methods of `DispositionC` (the two others are twins
green there: a title outside the table, and the writer leaving a slot's C
folder untouched) and the three private LittleBigPlanet 2 tests whose
expected reason changed; 41 with the final test file (the walk test of
f516a86 adds two). On 46a2d6c, the depth sub-test of
`test_defaire_le_output_prive_ne_suit_aucun_lien_et_borne_sa_profondeur`
was red, and the golden scenario `ps3-c-vers-prive` stopped on the shutil
error. Twins act on the object they check: each marker refusal alters the
share that the room then reads (no `hash.dat`, `hash.dat` a link to a real
file, a `patch_0127.farc` left, `cumulative.txt` at « 0100 », no
`cumulative.txt` beside `patches/`, the tool-only state), with the
unaltered share as control; a slot with its own install, including one made
only of files C also has, never gets C; C then a lost marker gives B after
the undo; `EBOOT.BIN` and `output` linked by the first prototype are
rebuilt as a copy and a real folder; the share's `EBOOT.BIN` missing or
linked, or its `output` linked, gives B. 32 adapter mutants, each red on its
named test by an assertion: `EBOOT.BIN` linked; `output` linked; `hash.dat`
ignored; `hash.dat` read through a link; `patch_*.farc` ignored;
`cumulative.txt` not compared; `patches/` without `cumulative.txt`
accepted; an own install taken for C; C never undone; the title folder
undone by `relier` in C; stale `USRDIR` links kept; `EBOOT.BIN` not
recopied when it differs; RPCS3's PARAM.SFO kept; `output` emptied at every
start; C for every title; each of the four bounds removed; a mixed folder
taken for C; a mixed folder not refused; any link taken for a C link;
RPCS3's temporary file taken for a mix; `dl` never seeded; `dl` seeded over
the game's; zero blocks written; `dl` seeded through a link; the share not
mounted; `output` kept when undoing; the share's `EBOOT.BIN` read through a
link; the share's linked `output` accepted; the walk following a link; the
walk without a depth bound. Golden files: new `ps3-lecture-c` and
`ps3-c-vers-prive`; `ps3-contenus-prive` and `ps3-copie-privee` change only
their `partage_rpcs3` reason (their share has no `hash.dat`); every other
golden file is identical. Bench mutants: C never taken, `EBOOT.BIN` linked,
yesterday's C never undone. `abri-test` gains a slot in the C layout
(ebb5b12): nothing of it reaches the NAS, not even a link (checked with
`-L`, since `-e` follows a link), and the person's folder beside it does;
with the `game/*` exclusion removed from a copy of `abri.sh`, its six
checks are red.

**The review, the same night.** An independent review of 68b5f32 found seven
points; all seven held, each reproduced by a test red on the code before
its fix, by an assertion. (1) The readers' lock above: during a real run of
`contenus.installer`, whose fake RPCS3 cut the share's `EBOOT.BIN` in half
and then started a second room, that room took `lecture-c` and copied 386
of the 772 bytes; after a C room's preparation, the tool installed. (2) A
share `EBOOT.BIN` that is empty, has no `SCE\0` header, or changes during
its read gave C. (3) 129 entries at `output`'s first level gave C, and
16,385 entries below it were all removed. (4) Seven mutants passed every
test: `SEME_MAX` removed, `EBOOT_MAX` raised, the slot's first-level and
`USRDIR` bounds dead, the `output_gardes` branch replaced by a link, the
partial `EBOOT.BIN` name taken for a mix, then never removed; each now has
a test with its control at the bound. (5) The `defaite` line named
`PARAM.SFO` and `USRDIR/EBOOT.BIN` even when neither was removed. (6) Nine
levels in `output` left no journal line and an `EBOOT.BIN` copy already
removed; a folder closed for writing (`PermissionError`) left no line
either. (7) A short `os.pwrite` left zeros where `dl`'s data was; a write
that no longer advances now refuses (ENOSPC) instead of looping. 23 new
mutants, 21 in the adapter and 2 in the tool, each red on its named test
(all by an assertion, except the write that no longer advances, which
loops until the run's 20 s limit); `test_contenus` gains the twin of a held `lecteurs.lock`; the
golden bench gains `ps3-pendant-l-outil` (the bench holds both locks, as
the tool does: the room refuses, no Docker command, no title folder in the
slot) and the mutant « la salle lit sans le verrou des lecteurs ». Eight
PS3 golden files of a non-writer room gain one line, the empty
`lecteurs.lock`; their commands do not change.

**Final lab, 2026-12-05 (night).** The `c-final` lab ran 8feec79 from a
frozen `git archive` (1,611 files, checked at every start) in lab shares:
13 engine rooms, 61.6 min, 22:34 to 23:16 UTC, plus 67 install containers
and two starts refused on purpose (report
`~/nel3ab-labo/playstation/essais/c-final/rapport.md`). Every engine room
stopped with exit code 0 (`docker stop` in 1.3 to 2.7 s); no RPCS3 log
holds a fatal line or a « Read only » error.

- F1, LittleBigPlanet beside a writer: `"partage_rpcs3": "lecture-c"`,
  `{"disposition_c_rpcs3": "faite", "liens": 12, "eboot": "copie"}`,
  `APP_VER=01.30`, `Boot path: /dev_hdd0/game/BCES00611/`; person A's own
  profile at the pod with « Hulk's Hair » at 92.9 s.
- F2, LittleBigPlanet 3, A in C: the game's rename into
  `BCES01663_USER1/USRDIR/playfart_12_349_1` at 4:22, the pod at 274 s.
  A's first C start compiled 234 modules into the slot's own cache, which
  moved the whole route by about 140 s; F3, A as the writer right after,
  renamed at 2:02.
- F4, LittleBigPlanet 2, a new person in C: `"liens": 43`, `APP_VER=01.33`,
  no `LICENSE_NOT_FOUND`; the Beaker and Aerith costumes shown. The slot
  holds 1.2 GB, 1.12 GB of it `NPEA00243`.
- F5, the marker gone (the tool's install, no `hash.dat`): the room undid
  the C folder (`"defaite"`, 10 links), installed 4 packages in 3.5 s and
  played 1.30 to the pod. F6, the same slot once the writer had installed
  the game's data: the slot kept its own install, `"deja_la": 4`, no
  install container (the owner's first rule).
- F7: D73's third amendment, « The owner's acceptance ».
- F8, Black Ops II reading beside a writer: `"lecture"`, `APP_VER=01.19`.
  `dlc4.edat` does not decrypt, in the writer and the reader alike, as in
  the earlier lab.
- F9: a file added to a C folder refused the room before any container,
  with its `disposition_c_rpcs3` refusal line. F10: a room started while
  the real tool installed refused 0.45 s after the tool's first container
  (`RuntimeError: … contenus.py is installing …`); the tool finished, 63
  packages, rc 0. F11: a LittleBigPlanet 2 C slot without the marker fell
  to its private copy, 63 packages in 58.1 s, and the game merged its
  updates in the slot (`cumulative.txt` 0133).

**Not proven.** (Before the final lab, no room had booted on this code;
see « Final lab ».) Create mode, online play and level saving were
never played in C: a mode that writes elsewhere in the title folder would
die on a read-only link, or, in `USRDIR` itself, make the folder mixed and
refuse that person's next non-writer room until the owner moves it. That
the `dl` seed is needed. That another RPCS3 version resolves no other path
(an SPRX module in `USRDIR`, for example). A consequence of the owner's
order: a slot that falls to B once (for example while an update waits for a
writer) then holds its own install, and keeps B until a « partie neuve » or
a manual removal. The reader reads the share's PARAM.SFO by a link at
start; the writer rewrites it by a rename, so at once. The readers' lock
was proven with the real tool function and a fake RPCS3, then in lab
shares with the frozen tool and a room (F10), never in production. The
LittleBigPlanet 3 private copy (41 packages, about 8 GB) has run in no
lab. The first C start of a person compiles the game's modules into the
slot alone: about 140 s more before the pod (F2), once. For LittleBigPlanet
the marker is `hash.dat` only, so it would not see a later update added
over an existing install. `VIDER_MAX` (16,384) and
the 128 entries of `output`'s first level are bounds far above what the lab
saw (fewer than ten), not measurements of a long game: a `dad_cache` that
grew beyond them would make the undo, or the room, refuse until the owner
moves the folder.

**Why its own number.** By this file's habits, a decision the owner takes on
its own day, with alternatives weighed and its own proof, gets a number
(D55, D56, D60, D73). It adds a third way for a room to see its title's
share, beside D73's reader and private modes, and a marker for titles that
D73 said had none.

**Deployment.** After `chantier/ps3-maj-lbp`, on which this branch is built
(1f07b4c), and after the final lab. Merge into `main` with `git merge
--ff-only` while no room container runs; no worker build, no service
restart. The next start of a LittleBigPlanet room that does not write the
share uses it.

### D78: CI runs `check` in parallel jobs, Bunpō splits the page's tests by their last times, and a last job refuses a recipe no job ran, 2026-12-06

The owner, 2026-12-06: « Sur mon projet LaTabdhir j'ai mis ça en place :
https://github.com/nuggocto/bunpo. Ça m'a permis de diminuer le temps de
traitement de la CI, tu peux le mettre pour ce projet également ? »

**Before.** One job, `quality`, ran `just check` from end to end. Run
47534237402 (a063006, 2026-12-05) took 4 min 28 s from its first job's start
to its last job's end: 55 s of setup (the apt headers 16 s, once 1,045 s on
a slow mirror in run 47249880936), then 205 s of `check`, one recipe after
the other: Vitest 96 s (198 files, 2,671 tests, 3 workers on the 4-vCPU
runner), pytest 41 s, Rust 37 s with a warm cache, `salles-dore` 13 s,
`moteurs-test` 4.4 s, the page's static checks 7.7 s. Supply chain (39 s) and
docs (19 s) already ran beside it.

**Decision.** `check` runs in parallel jobs, and a last job judges them:

- `secrets` (gitleaks, the whole history), `rust` (`fmt-check lint test`),
  `python` (`control salles-dore moteurs-test outils-test`), `page`
  (`front-static readouts-check contract-check front-check`), and `vitest`, a
  matrix of three shards that each run `front-test` on their part;
- `vitest-bilan`, after the shards: every shard ran exactly the files it was
  given and none failed, `bunpo verify`, `bunpo merge`, and on a green push to `main` only,
  the merged timings saved to the cache;
- `porte`, after every job including `supply-chain` and `docs`, with
  `if: always()`: the one verdict to read.

`front` became `front: front-static front-test`, the same four commands in
the same order, so `just check` and `just` run what they ran before. The CI
runs the two halves in different jobs.

**The guarantee that one job gave, kept in the machine.** `ci.yml` called
`check` itself so that a recipe added to the gate could not be forgotten in
CI; it was written after a hand-copied list had left the Python service and
the whole page untested for a while. Now each job runs `just $RECETTES` and
publishes `RECETTES` as its output only after `just` succeeded. Each Vitest
shard runs `just $RECETTES_EN_TRANCHES` (`front-test`) on its part and
publishes `recettes_en_tranches` the same way (weighed below). `porte` reads
`toJSON(needs)`. It refuses if one job ended anything but `success` (skipped
and cancelled included), if a recipe of `check`, every dependency followed,
appears in no job's output, if a declared recipe takes parameters, and if a
recipe run in shards has a dependency. The tree comes from
`just --dump --dump-format json`, never from a copied list
(`tools/porte-ci.py recettes`). `outils-test`, inside `check`, reads the
`RECETTES:` and `RECETTES_EN_TRANCHES:` lines of `ci.yml` against the same
tree. It refuses a step that carries such a line without running `just` on
it, and a job that `porte` does not wait for. The same omission therefore
turns the local gate red before a push.

Until the review of the same night, the shards ran `npx vitest run` and the
`vitest-bilan` job published `front-test` with an `echo`. The name counted
without the recipe running: a line or a dependency added to `front-test`
ran under a local `just check` and never in CI, under a green `porte`. Run
47594583378 showed it (below, under the review).

**Weighed.**

- *One job against parallel jobs.* One job was the simplest proof of
  coverage, and nothing else in it was worth keeping: its parts share only
  the checkout. Parallel jobs cost a setup each (13 to 20 s: checkout, Node
  or uv, `npm ci`) and need the coverage proof above.
- *Vitest's own `--shard` against Bunpō.* `--shard=i/n` sorts the files by
  a SHA-1 of each path and gives each shard an equal count (its
  `BaseSequencer.shard`, read in Vitest 4.1.10), with no record of time and
  no check that the shards together ran every file. Bunpō without timings also deals by count:
  that split gave the three shards 97.6, 101.1 and 61.3 s of summed per-file
  cost, which ran in 35.4, 38.0 and 23.1 s. With the timings merged from that
  same run, Bunpō gives 86.6 to 86.7 s to each, 31 to 33 s of wall time at
  the measured ratios of 2.65 to 2.76. Bunpō also brings `verify` and the merged
  timings, at the cost of a binary and a final job.
- *Bunpō's live queue: rejected.* It needs a queue server and its tokens,
  which fork pull requests do not get, and it starts Vitest once per batch.
  Its own guide advises static mode for identical runners that start
  together, which GitHub's hosted runners are.
- *Bunpō's action against its binary.* The action checks the binary against
  the release's own `SHA256SUMS`, which its author can replace with the
  binary, and `@v0` would follow the announced v0.2.0, which changes the
  timings and manifest formats. `ci.yml` downloads `bunpo-linux-amd64` of
  v0.1.4 and compares it with a SHA-256 written in the file (it matched
  `SHA256SUMS` and GitHub's asset digest on 2026-12-06). No third-party line
  runs before that comparison. The version is in the timings cache key, so a
  later version starts from a new cache.
- *Bunpō for pytest: rejected on the numbers.* Over the first five runs on the
  branch, the `python` job took 74, 70, 68, 101 and 95 s and the `rust` job
  68, 87, 71, 69 and 75 s: they trade first place from one run to the next.
  Splitting pytest (33 to 47 s) would leave `rust` as long as before.
- *A separate job for `salles-dore moteurs-test`: not now.* It would take 25
  to 28 s off `python`. A run ends when the last of `rust`, `python` and the
  bilan (after the shards) has ended, plus `porte`. Over the eight branch
  runs whose workflow was not altered on purpose, `python` ended 4 to 20 s
  after both others in four, and before one of them in the other four, so
  the run would have been 0, 0, 0, 4, 6, 7, 20 and 0 s shorter. Once `main` has saved timings and the shards
  shorten, it is the next lever.
- *How a shard declares `front-test` (after the review).* A matrix job's
  output keeps the last value a shard wrote, and an empty value does not
  replace another (GitHub's documentation of `jobs.<job_id>.outputs`). Every
  shard writes the same `recettes_en_tranches` after its own `just`
  succeeded. The output then says that at least one shard ran the recipe,
  the matrix's `success` that every shard succeeded, and `porte-ci.py
  tranches` that every shard ran exactly its part. The steps of a matrix
  are one text for all its shards. Weighed against it: each shard writing
  its recipes into its artifact, for the bilan to compare. Stronger shard by
  shard, but one more file format to check; not taken. A shard whose part
  is empty now fails instead of passing without running anything.
- *Bunpō's `plan` job, weighed again after the review: not taken.* Each
  shard restores the timings cache on its own. If `main` saves timings
  between two shards' restores, they split from different timings and
  `verify` refuses a sound run (reproduced locally with the real binary:
  « machine 0 split a different input or used different timings », 39 files
  twice and 37 in no shard). The shards' restores started 1 to 13 s apart
  in the ten branch runs; only a branch or pull-request run can meet it, since `main`'s runs
  queue one after the other. `plan` would close it with a serial job before
  the shards. The cost of the race is one spurious red and « Re-run all
  jobs »; the cost of `plan` is in every run.
- *Three shards.* The smallest count that keeps the shards and the bilan
  near the `rust` and `python` jobs. Two shards would give about 48 s of
  Vitest each with timings, and with their setup and the bilan they would
  end after both; four would cut Vitest to about 24 s and shorten nothing.

**What the work found.**

- `bunpo verify` does not see a file that a shard was given and never ran.
  On the real 198 files in three shards, a report missing one file passed
  `record` (a warning), `verify` (« this checks what each machine was asked
  to run, not what ran ») and `merge` (197 of 198 timed), all exit 0.
  `porte-ci.py tranches` compares each `report-<i>.json` with its
  `manifest-<i>.json` and refuses that case; `verify` does refuse a file in
  no shard's list and shards that split different lists.
- `control/tests/test_accueil.py` runs the lobby page in jsdom and skips
  itself without `front/node_modules/jsdom`. The `python` job installs the
  page's dependencies for that reason; it reports 1,821 passed and 6 skipped,
  like the single job before.
- Naming reporters in `vitest.config.ts` removes the `github-actions`
  reporter Vitest adds by itself; the shard configuration adds it back. In
  the red run, the failure landed on `front/src/components/Aide.test.tsx:21`.
- rust-cache builds its key from the job's name. `shared-key: quality` keeps
  the key `main`'s caches carry; run 47589923864 restored
  `v0-rust-quality-Linux-x64-f195493a-4fea61e1` with a full match.
- A `workflow_dispatch` makes gitleaks read the whole history, where a push
  reads only its commits. The first one in this repository found three false
  positives already on `main`: two Ryubing cache keys
  (`{DisplayVersion}-{CacheSelector}`) and the SHA-256 of `capture_keys.py`.
  They are in `.gitleaksignore` by fingerprint, with their reason.

**What the review found, the same night.** An independent review of the
branch found six holes in the gate above. Each was reproduced before its
fix, and the fix was red-first:

- *`front-test` counted by its name* (above). On a throwaway branch, b32e264
  with one failing line added to `front-test` and Node removed from the
  `python` job, run 47594583378 went green: `porte` printed « `check` entier
  est lancé », the added line ran in no shard, and pytest reported 1,799
  passed and 28 skipped instead of 1,821 and 6. Each shard now runs the
  recipe. `porte-ci.py` refuses a step that declares recipes without
  running `just` on them, and a dependency of a recipe run in shards (every
  shard would run it again).
- *The page's Python tests skipped silently.* Three modules of
  `control/tests` read a page under Node, two of them under jsdom. Without
  `front/node_modules`, 22 tests skipped and pytest exited 0 (a copy of the
  repository, and the `python` job of 47594583378). `ci.yml` now sets
  `N3_EXIGER_PAGE=1`, and `control/tests/page_requise.py` turns their
  absence into a collection error there. Outside CI, they still skip and
  say why.
- *A failed file counted as run.* Bunpō writes a file marked « - » as
  `timed: false`, and `tranches` compared names only. The bilan of the red
  run 47590154484 was green; only the shard's status said red. `tranches`
  now refuses and names a failed file.
- *A declared recipe with parameters* would take the recipes after it as
  its arguments (`just control salles-dore` gives `salles-dore` to
  `control`). Refused.
- *A job line with a comment* (`  lent:   # ...`) escaped the local check of
  `porte`'s `needs`. A job line may now carry a comment, and any other line
  at that level is unreadable, not ignored.
- *A re-run of the bilan folded one run in twice.* The download pattern
  `bunpo-vitest-*` also matched `bunpo-vitest-durees`, the bilan's own
  upload. Re-running the bilan of 47591281403 alone (attempt 2) downloaded
  it, and Bunpō merged « run 2 » from one run's reports. It is now
  `durees-bunpo`, and a test refuses any other upload whose name the
  pattern matches. The same re-run on 47594990357 downloaded the three
  shards only and merged « run 1 ».

The review also found an alias in `RECETTES` that would not have covered its
target; the closure now follows the recipe's real name.

**Where the gain comes from.** From running the jobs side by side, not yet
from Bunpō's timings: every branch run split by count. A run ends with the
last of `rust`, `python` and the bilan, which starts after the last shard.
Over the eight branch runs whose workflow was not altered on purpose, the
bilan ended last in two (by 2 s in 47589456191 and 11 s in 47595180413) and
with the slower of the other two in one. The longest shard's Vitest took
33.9 to 54.5 s in those runs, against 31 to 33 s predicted with timings, so the timed split could shorten the
runs where the shards come last. That is computed, not measured. Vitest's
own `--shard` would split by count as well, so it would give about the same
times as these runs. Today Bunpō's measured value is the coverage checks
(`verify`, with `porte-ci.py tranches` beside it), not speed.

**After.** From the first job's start to the last job's end:

| Run | Commit | Result | Wall time | Longest job |
|---|---|---|---|---|
| 47534237402 (before) | a063006 | green | 268 s | `quality`, 268 s |
| 47589456191 | 240f23d | red on the three gitleaks false positives | 86 s | `python`, 74 s |
| 47589923864 | b032221 | green | 95 s | `rust`, 87 s |
| 47590154484 (one test broken on purpose) | 064bfba | red, as wanted | 82 s | `rust`, 71 s |
| 47590648497 | faf5511 | green | 108 s | `python`, 101 s |
| 47590990149 | 28c2bf1 | green | 105 s | `python`, 95 s |
| 47591281403 | b32e264 | green | 96 s | `python`, 85 s |
| 47594583378 (the review's holes on b32e264) | 1e6e742 | green, wrongly | 107 s | `rust`, 98 s |
| 47594793156 (the same holes on the fixes, one test broken) | d552aeb | red, as wanted | 99 s | `rust`, 71 s |
| 47594990357 (after the review) | 729444e | green | 106 s | `python`, 99 s |
| 47595180413 (after the review) | 729444e | green | 89 s | `rust`, 72 s |

The baseline is one run. The merge base cae6156 took 309 s in run
47587403406, and `main`'s last twelve green runs (2026-11-30 to 2026-12-06)
took a median of 306 s, from 232 to 1,294 s (the slow apt mirror). Over the
ten branch runs, the shards took 32 to 76 s per job, the bilan 11 to 31 s,
and `porte` 4 to 8 s. Installing `just` in each shard, added after the
review, took 0 to 1 s (GitHub reports whole seconds). In 47590648497 every job ran slower at once
(pytest 47.5 s instead of 33.1 to 33.8 s in the three runs before, and
`salles-dore` 19 s instead of 13 s), and shard 0's Vitest took 52.1 s
instead of 33.9 to 36.3 s. The same happened in 47590990149 (pytest 44.3
s, shard 0's Vitest 54.5 s) and 47594990357 (pytest 44.5 s), while the
Rust worker's tests stayed at 23 s (23.2 s in both runs after the review): the runners differ, and the same code
took 68 to 101 s in the `python` job. The same three shards ran 35.4, 38.0
and 23.1 s of Vitest in one run and 33.9, 24.3 and 29.3 s in the next: on
these runners, the variance between two runs is as large as the gain from
timings.

**Proofs.** `tools/test_porte_ci.py` (31 tests, in `outils-test`) runs the
gate as CI does, with the real `just`. In `BESOINS` mode: a recipe added
to `check` and one added under `front` that no job runs, a dependency of
`front-test`, a declared recipe with parameters, an alias, a job that
publishes both outputs, a job that ended `failure`, `cancelled` or
`skipped`, an empty `needs`, an unknown recipe.
In `--ci-yml` mode: a line cut short, a step that declares recipes without
running `just` on them (sharded or not), a job missing from `porte`'s
`needs` (with and without a dash in its name, with a comment after it), an
unreadable job line, and an upload that the bilan's download pattern would
take. For the shards: Bunpō v0.1.4's real files with a failed file, a file
dropped, a file added, a report or a manifest missing, and an unknown
format in a report or a manifest. Where a refusal has a passing twin, it
acts on the same object: the dependency moved under `front-static`
passes, and Bunpō's real files with the failed file made green pass. 25
mutants of the gate each turned a named test red (none survived).
`control/tests/test_page_requise.py` (10 tests) pins `N3_EXIGER_PAGE`: skip
outside CI, failure in it, only the value 1.

In CI:

- 47589456191 showed `porte` refusing a real failure (« la tâche `secrets` a
  fini `failure`, pas `success` »);
- 47590154484, with one assertion of `Aide.test.tsx` broken on a throwaway
  branch, ended `failure`: shard 1 red (1 failed, 1,046 passed), shards 0
  and 2 green with their own counts, `porte` red. Its bilan was green, which
  the review then counted as a hole;
- 47594583378 (the review's holes on b32e264) was green, as described above;
- 47594793156 carried the same holes on the fixes (729444e), plus the
  broken assertion, and ended `failure` at each place: `python` red on
  `PageAbsenteError` (« front/node_modules/jsdom manque »), shards 0 and 2
  red on the added line after 730 and 894 passing tests, shard 1 red on
  `Aide.test.tsx:21`, the bilan red (« la tranche 1 a 1 fichier(s) en
  échec : src/components/Aide.test.tsx ») with `verify` still run beside it,
  and `porte` red with 8 reasons. Both throwaway branches were deleted;
- 47594990357 and 47595180413, after the review, were green with the
  baseline's counts plus the 10 new Python tests: 1,831 passed and 6
  skipped, and 730, 1,047 and 894 Vitest tests in 66 files per shard.

**Not proven.**

- The timed split in CI. Only a green push to `main` saves timings, so every
  run on the branch dealt files by count; the 86.7 s per shard is computed
  from run 47589456191's merged timings with the real binary, not measured.
  The first push to `main` after the merge also splits by count.
- A re-run of one failed shard after `main` saved newer timings would split
  from other timings than its siblings, and `verify` would refuse the run.
  The same holds for a `main` save that lands between two shards' restores
  of a branch or pull-request run (weighed above). The fix is « Re-run all
  jobs ». Neither case has happened yet.
- The matrix output's rule (last value written, empty values ignored) is
  read from GitHub's documentation. It was seen in the two green runs after
  the review, and in 47594793156, where no shard wrote it and `porte` said
  `front-test` ran in no job. A run where one shard writes it and another
  does not has not happened.
- No `push` or `pull_request` event has run this workflow; every run was a
  `workflow_dispatch`. The cache save on a push to `main` has never run.
- The concurrent-job limit of GitHub's free plan is shared with every other
  branch's CI: a run now holds up to 9 jobs at once instead of 3, 11 in all.
  No run here waited for a runner; a busy evening of branches might.
- The total depends on the slowest runner of the run: over the ten branch
  runs, one Node setup took 1 to 8 s and one `npm ci` 3 to 7 s.

**Deployment.** Merge into `main` with `git merge --ff-only` while no room
container runs. Nothing to restart and no worker to rebuild: the change is
in `ci.yml`, the justfile, `front/vitest.config.ts` (not a stamp input),
`control/tests/` and `tools/`. The first push to `main` after the merge deals the files by count,
saves the merged timings, and every later run reads them.

### D79: The black box captures a dip that every page received at once, reads each player's connection from the kernel, and reads its rolling profile itself, 2026-12-06

The owner, 2026-12-06, during a Smash game with two friends: « ils ont
ressenti des lags [...] tu peux regarder c'est quoi le problème ? Et qu'est
ce qui a déclenché ça ? », then, about the player whose link stalled: « ça
serait bien de déterminer d'où viennent le problème, peut être faudrait
améliorer la boîte noire ou le monitoring du serveur ? », and « fusionne et
deploy ».

**What the evening showed.** Two sources, told apart by comparing the two
pages' reports second by second:

- the room: at 20:40:57, both pages received 55 to 57 images a second for
  33 s, with a gap of 384 and 389 ms ending at the same second. Gaps of 613
  to 728 ms came at 20:19:41, 20:23:51, 20:50:48 and 20:54:19; at 20:19,
  20:23 and 20:54 two pages dated the same gap within 6 ms. Machine 12 to
  32 % busy, GPU at most 42 %, no disk wait, no memory pressure, no .NET
  collection;
- one page's link: from 20:13:48 to 20:18:00 the second player's page went
  without a new image for up to 1.5 s, once 4 s, dropped over a thousand late
  images in a minute, and its pad round trips' tail reached 166 to 414 ms,
  once 3.9 s, while the first player's page received everything and the
  machine retransmitted 218 TCP segments a second. Both players reach the
  room through Tailscale, directly, over the internet, through the same
  uplink.

The four freezes of 600 ms and more each had a capture, and each capture
held the rolling profile of the seconds before (`avant.perf.data`, the
rolling `perf` of `roulant.py`, 2026-09-17). Read by hand, the four said the same thing: for 0.6 to
0.7 s, Smash's `<MainThread>` ran at 96 to 99 % of a core inside the game's
translated code (anonymous executable memory, `/tmp/perf-<pid>.map`), its
samples spread over 103 to 155 addresses in 35 to 64 pages of 4 KiB (work,
not a waiting loop), `GUI.RenderLoop` and `GPU.MainThread` had no sample at all,
and in three of the four the game's `<ResInflateThread>` ran at 81 to 88 %.
No shader went into the Mesa cache during any dip of the evening, and the
two bursts of new shaders (27 at 20:22:45, 84 from 20:41:31 to 20:42:48)
made no dip. The 300 to 400 ms dips, like 20:41, had no capture: the
freeze rule starts at 500 ms (`boite_noire_seuil_gel_ms`). The link had
nothing at all: the black box kept one machine-wide retransmission counter.

**Decision.** Four changes, all in the black box:

1. **A dip every page received at once is captured from 300 ms.** A page
   writes its worst arrival gap and when it ended (`vu.écarts.pire`, `à`).
   Two pages at least whose gaps of 300 ms or more overlap on half the
   shorter one make a `creux` (`boite_noire_seuil_creux_ms`), a room-scope
   capture with the rolling profile, silenced one minute like a freeze. A
   room with one page keeps the 500 ms freeze rule only: nothing there tells
   the room from the link. The rules speak in this order: cadence, a room
   freeze, a dip, then one page's freeze; the first one not silenced speaks.
   A dip comes before a page freeze: one stop received at 600 ms by one page
   and 350 ms by the other is the room's, and a page whose freeze waits out
   its pause must not hold back the whole room's dip. A gap whose freeze
   already has a capture makes no dip, and a dip does not silence the freeze
   of one page's link that follows it.
2. **Each player's connection, read from the kernel.** Caddy holds the
   players' connections on the machine's Tailscale address, port 443. Every
   reading writes, per player address, the smoothed round trip and its
   variation, the bytes sent and retransmitted, the lost and unacknowledged
   packets, the delivery rate, the bytes queued and not sent, and the time the
   sender waited on the receiver's window (`rwnd_limited`) or on its own
   buffer (`sndbuf_limited`), taken from the player's most held connection
   and capped at the interval (picture and sound held together for one
   second are one second): `tcp_info`, asked through netlink `sock_diag`
   like `ss -ti`. An address is tied to a room and a seat through tailscaled
   (`whois`, the question the lobby already asks) and the pages' reports in
   the lobby's journal. The reading writes the room and the seat, never the
   address or the account (`liaisons.py`). The chronology adds, to a moment
   of one page's link, what the server saw of that seat's connection.
3. **The chronology reads the rolling profile.** For a room moment whose
   capture holds `avant.perf.data`, it looks for the longest run of 100 ms
   slices where the engine's display threads have no sample while the
   process has some (300 ms at least, with the display threads seen in the
   two seconds before), and names the three busiest threads of that run with
   the share of game code, .NET, runtime, driver and kernel (`profil.py`).
   A profile that does not reach back to the moment, or starts inside the
   stop, says so instead of « no stop », and the next capture of the moment
   is read; the first one that concludes speaks. A link moment is described
   only from entries tied to that one seat, its unmeasured counters are
   written as absent rather than zero, and its usual round trip comes from
   the whole day. Run on the evening's four profiles, the reader found what
   the hand reading found.
4. **The rolling profile is dated in `CLOCK_MONOTONIC`** (`-k`), and a
   capture writes the difference between wall time and that clock
   (`murale_moins_monotone_s`). Without `-k`, perf dates samples by the
   kernel's internal clock: aligned through `CLOCK_MONOTONIC`, the four
   freezes ended 0.22 to 0.30 s later in the profiles than in the pages, in
   the same direction every time. A profile without the clock is not
   interpreted; the chronology says it must be read by hand.

**What was weighed.**

- *Lowering the freeze threshold for everybody.* A one-page gap of 300 ms
  is the second player's link half the evening: it would have taken a
  capture a minute, each with a profile of a room that was fine (the
  reason the freeze rule got a scope on 2026-09-22).
- *Running `ss -ti` every reading.* One more process every two seconds, and
  a text format to parse. Asking netlink directly costs the same kernel
  work without the process.
- *Asking for every connection at every reading.* Measured on lgf during the
  game: 21.1 ms of processor for 85 connections (median of 30), 1.1 ms of it
  decoding: the dump walks the kernel's whole connection table, whatever the
  filter. Asking each known connection by its exact identity (addresses,
  ports, cookie) costs 0.28 ms for 14. The inventory runs every 30 s and
  when a known connection disappears; over 60 readings, 1.98 ms a reading on
  average (0.52 ms without an inventory, 21.6 ms with). A new connection
  waits for the next inventory.
- *Logging the players' addresses to match connections later.* Rejected:
  the seat is all the reading needs, and an address is personal data.
- *Shader warming.* Not reopened: no dip of the evening coincided with a
  compilation.

**Evidence.**

- `test_rejeu_creux.py` replays the real 20:27 to 20:43:30 page reports,
  identities replaced, through the service loop: `creux` at 20:28:20
  (385 ms) and 20:41:10 (389 ms), and the page freeze of 819 ms at 20:28:32
  that `main` already took (a page whose tab went to the background); none
  for the second page's 20:42:48 stall. `main`'s trigger takes only the
  20:28:32 capture, and so does the branch with the dip threshold out of
  reach.
- The `tcp_info` offsets are checked against two real loopback connections
  that sent 1,048,576 and 300,000 bytes (each reads its own count, plus one
  acknowledged byte for the SYN), and against `ss -ti` on a third; an exact
  request finds a connection, refuses another port or another cookie (both
  `ENOENT` on the 7.0 kernel, measured), and drops one that is closing.
- `test_profil.py` reads the real profile of 20:19:41, cut to 4.5 s: the
  stop is 0.7 s, `<MainThread>` first at 95 % or more of game code.
- Mutants, each run and restored: the offset of `bytes_sent`, the Tailscale
  filter, the journal lines not given to the link reader, the seat's age,
  the inventory after a disappearance, the inventory period, the
  established-state filter, the cookie in an exact request, the overlap
  rule (any overlap instead of half the shorter gap), the two-page rule, the
  taken-dip filter (killed only after a test with a pause shorter than the
  window), the dip's pause, `use_clockid`, `all` turned into `any` over the
  profile's events, the coverage checks (window start, and the two seconds
  before a stop), the 300 ms floor, the clock pair in `capture.json`, the
  second added before a moment, the capture folders' time zone, the first
  inconclusive capture taken as the answer. All killed.
- An independent review by three readers, the same evening, found eleven
  defects in the first version, each reproduced, fixed and tested, and
  seven gaps in its tests and documents (no test of the half-overlap rule,
  of a profile with two events, or of the chronology's wiring; stale
  docstrings; a red-first comment that misstated `main`; a state entry that
  did not say the branch was unmerged; a deployment that would leave
  `deploy-check` red). The defects: a pad
  field of another shape stopped the black box's tour; held time was summed
  over a player's connections; one room stop seen at 600 and 350 ms gave a
  page freeze then a dip; a page freeze waiting out its pause held back a
  room dip; a dip silenced the next page freeze (the replay lost `main`'s
  20:28:32 capture); a room freeze already taken came back as a dip after a
  short pause; an uncovered profile read « no stop »; unmeasured link
  counters read as zero; a seat swap mixed two players; a short range made
  its own habit; and the documents said `ESTALE` where the kernel says
  `ENOENT`.

**Not proven.**

- The link reading inside the service: the unit runs with
  `ProtectSystem=strict` and three capabilities; that it reaches netlink and
  tailscaled's socket is read after the restart, in the first readings.
- `-k CLOCK_MONOTONIC` under the service's `CAP_PERFMON`: perf refuses this
  account outside the service (`perf_event_paranoid` 4), so the first dump
  after the restart is what proves it (`perf evlist -v`).
- What Smash's main thread computes for 0.7 s, and why the emulator does
  not absorb it as the console does. The profile names the thread and the
  kind of code, not the game's function.
- The capture rate of the dip rule on a whole evening: the replay predicts
  two captures in 16 minutes.
- A page whose tab goes to the background still gets a page freeze capture
  (819 ms at 20:28:32 that evening); `main` already did that, and it is left
  as it is.

**Deployment.** Merge into `main` with `git merge --ff-only` while no room
container runs, then restart `nel3ab-boite-noire`, and `nel3ab-control`
alone after `deploy/salon-importable.sh`: the lobby runs nothing new, but
`deploy-check`'s freshness guard reads `control/nel3ab_control/`, where
`settings.py` changed. Not with `deploy/mettre-en-service.sh`, which also
restarts Caddy, and restarting Caddy cuts the players' connections. Then read
the first readings for `liaisons` (or `liaisons_erreur`) and
`boite_noire.liaisons_ms`, and the first rolling dump's attributes for
`use_clockid: 1, clockid: 1`.

**In service, 2026-12-06 21:45:22 UTC.** `main` at 75db2f8 (CI
47705676755 green, every job), `nel3ab-boite-noire` and `nel3ab-control`
restarted by the owner after `deploy/salon-importable.sh`;
`deploy/services-a-jour.sh` green afterwards. The first reading carried
`liaisons` with no error: tailscaled and netlink answer the confined unit.
It cost 123.7 ms (the first `whois` and the first inventory), the next one
25.0 ms: at rest a reading comes every 60 s, longer than `DECOUVERTE_S`, so
each one takes an inventory. That first `whois` also showed a leak: `httpx`
writes each request at INFO, and the peer's Tailscale address went into the
system journal once. The service now sets `httpx` and `httpcore` to WARNING
(`service.journaliser`, with its test, red without it); the one line already
written stays in the journal. Still to read at the next game: the first
rolling dump's attributes for `-k`.

### D80: Each save slot keeps its twenty most recent `backups/` copies, pruned by the copy that comes after them, 2026-12-06 (night)

The owner, answering question 14 of the LittleBigPlanet workshop proposal
(`proposition-atelier/decisions-v3.md`, written in the night of 6 to 7
December): prune the `backups/` copies, yes, in a change of its own, before
the LittleBigPlanet services go live. The proposal had recommended keeping
the recent copies, « avec un nombre à fixer sur une mesure ».

**What the slots held.** Before and after every game, each room copies the
player's saves into `<slot>/backups/<UTC date>[-<nanoseconds>]`: the Switch
(`docker/switch-room.py`, and `docker/switch-saves.py` before a restore or
an import), the Switch 2 (`docker/switch2-room.py`), the Xbox 360
(`docker/xbox360-room.py` and its socle canary `moteurs/xenia`), and the
three PlayStation adapters of the socle (`moteurs/pcsx2`, `moteurs/rpcs3`,
`moteurs/shadps4`). Nothing removed them. A read-only survey of
`~/.local/state/nel3ab` on 2026-12-06 at 23:40 UTC, with no personal folder
named:

| console | slots | copies | size |
|---|---|---|---|
| Switch | 13 | 156 | 1,779.6 MB |
| Switch 2 | 3 | 8 | 4.2 MB |
| Xbox 360 | 1 | 4 | 1.6 MB |
| PS2 | 1 | 4 | 60.6 MB |
| PS3 | 2 | 3 | 10.3 MB |
| PS4 | 1 | 2 | 17.0 MB |
| total | 21 | 177 | 1,873.2 MB |

Smash's unlocked slot alone held 73 copies and 1,669 MB, its copies growing
from 0.32 to 23.8 MB as its save grew. Four more copies (1.5 MB) lie outside
the slots the rooms play: two in an Xbox 360 `history/` folder (a progression
put aside by a new game) and two under `save-recovery/`. The proposal's 179
was taken earlier that day; it counted those four and not that evening's two
Smash copies. No entry under any `backups/` had another name, a link or a
read-only folder. A LittleBigPlanet 3 profile with its 61-level moon weighs
43.6 MB, so about 87 MB per game.

**Decision.**

1. **Twenty copies per slot, the new one included** (`COPIES_GARDEES`). The
   busiest 24 hours measured in one slot made 17 copies (a Switch `neuve`
   slot, in September), 14 for Smash's unlocked slot, and the busiest
   evening 9 (copies less than 4 hours apart). Twenty still hold, at the end
   of the busiest day measured, the state from before that day. Anything
   older stays in the NAS copy's snapshots (`tools/abri.sh`, hourly since
   2026-11-21: 48 hours, 31 days, 13 weeks, 24 months), which copy whole
   slots, `backups/` included. The cost: at most 0.48 GB for Smash's unlocked
   slot, 0.87 GB for a LittleBigPlanet 3 player.
2. **The copy prunes, after it is made.** `moteurs/socle/elagage.py`
   (`elaguer`) is called at the end of each of the seven `backup` functions,
   once the new copy exists: a copy that fails raises first, and nothing is
   removed. The rule is copied verbatim into `docker/switch-room.py`, which
   the Switch 2 and Xbox 360 scripts already load; `test_elagage.py`
   compares the two syntax trees, as `test_differentiel.py` does for the
   other copied functions.
3. **Only a copy of this mechanism is removed.** A real folder directly under
   `backups/`, whose name is the date `backup` gives (`%Y%m%dT%H%M%S`, ASCII
   digits only, a date `strptime` accepts), with or without
   `-<nanoseconds>`. The order comes from the name, the date then the
   nanoseconds as a number: `copytree` copies the source's modification time
   onto the copy. Any other name, a file, a link: left in place, never
   counted.
4. **Never the copy just made, nor the one about to be read.** `elaguer`
   takes the names to keep. `backup` passes its own copy, even when a planted
   name claims a later date. The Switch restore (`docker/switch-saves.py`)
   copied the present state before reading the chosen copy, and that copy
   would have pruned an old copy being restored; `backup` now takes
   `garder`, and the restore passes the chosen name.
5. **No link followed (D36).** `backups` opens through `descendre`, which
   refuses a link; each copy is removed from that descriptor
   (`shutil.rmtree(name, dir_fd=fd)`), which refuses a copy that became a
   link and removes a link inside a copy without following it. A Python
   whose `shutil` cannot remove by descriptor raises `NotImplementedError`;
   it is caught and nothing is removed, rather than falling back to paths.
6. **Pruning never stops a game.** A copy that resists is reported on
   stderr, which the worker keeps in its journal
   (`{"copies_retirees": [...], "copies_non_retirees": [{"copie", "erreur"}]}`,
   copy names only, no slot path), and the next one is tried. At the stop,
   `stop_engine` writes the engine's log after the copy: an exception there
   would have lost it. A pruning that removes nothing writes nothing, so the
   golden files do not change.

**What was weighed.**

- *An age limit (copies older than N days).* It would empty a slot nobody
  played for a while: Mario Tennis's unlocked slot had not been played for
  37 days, and its last copies are its only local history. A count keeps
  them.
- *Ten copies, one busy evening.* It keeps 0.24 GB on Smash instead of
  0.48 GB, but a day like the busiest measured (17 copies in one slot) would
  lose, by its evening, the state from before that day.
- *Pruning in the socle's `principal` and in `stop_engine` rather than in
  `backup`.* `stop_engine` and `serve` are copied verbatim between the socle
  and `switch-room.py` and compared statement by statement; the copy
  functions belong to each engine. Pruning in `backup` also covers the
  Switch save tool's own copies.
- *Pruning before the copy, to free space first.* It would delete before
  the new copy exists. With 606 GB free on the disk, safety first.
- *A shared function in `moteurs/socle/emplacement.py`.* It avoids a new
  module, but that file belongs to the LittleBigPlanet adapter's work site
  that night; a new module cannot conflict.

**Evidence.**

- `moteurs/socle/test_elagage.py`, 17 tests: the bound with its neighbours
  (20 copies: nothing, 21: the oldest), the order read in the name against
  folder dates that say the opposite and nanoseconds whose digits sort
  differently as text, the copy just made kept among twenty planted copies
  dated 2099 (and its twin without `garder`, which removes it), an old copy
  named by `garder`, eleven foreign entries never counted (a twenty-first
  real copy, older than all of them, leaves alone), `backups` as a link
  refused, a link inside a copy removed without touching its target,
  `backups` replaced by a link to a host folder holding the same names after
  it was opened (the real folder is pruned, the host folder intact), a copy
  that resists reported while the next one goes, a `shutil` without
  descriptor removal.
- Each of the seven `backup` functions prunes after its copy, and a failing
  copy removes nothing. The Switch restore of the oldest of 21 copies
  restores it: red before `garder` (`FileNotFoundError` on the chosen copy).
- The real scripts run as the worker runs them, in a fresh
  `/usr/bin/python3` on the golden bench, one scenario per console (seven
  scripts, the Xbox 360 canary included), with a slot already holding 25
  copies and a foreign folder: each keeps its 18 most recent old copies and
  its two new ones, writes two pruning lines (six, then one), and issues
  exactly its golden file's Docker commands. The golden files did not
  change (`just salles-dore`).
- That bench test first failed for the wrong reason: the bench's boot script
  replaced `os.stat` before the room imported `shutil`, and `shutil` decides
  at import whether it can remove by descriptor
  (`os.stat in os.supports_dir_fd`). It refused there what the real room
  does. `docker/dore/amorce.py` now imports `shutil` first, as a fresh
  `python3` does; removing that import turns all seven runs red.
- Mutants, each run and restored: keeping 21, sorting by name as text,
  sorting by folder date, `garder` ignored, `match` for `fullmatch`, no date
  check, `\d` for `[0-9]`, no folder check, removal by path, an error that
  stops, `NotImplementedError` not caught, no journal line, a journal line
  with nothing removed, pruning before the PS2 copy, the call removed from
  each of the seven `backup` functions, the restore without `garder`, the
  Switch `backup` dropping `garder`, the Switch copy of the bound changed
  alone, the bench without its early `shutil`. All 25 killed.
- `just moteurs-test`, `playstation-test`, `xbox360-test`,
  `switch-saves-test`, `salles-dore` and `deploy-check` green in the work
  tree. The four tests that list the modules a room loads before `serve`
  name `moteurs.socle.elagage`, and Xenia's copied `backup` stays identical
  to the old script's.

**Not proven.**

- That the NAS snapshots hold every copy this pruning removes: the restic
  repository was not read. Its policy and its hourly runs since
  2026-11-21 say they should.
- The pruning has not run on the real slots: the code prunes at each slot's
  next game after the merge. At today's count, that first game removes 66
  copies and 1,198 MB, all Switch: 53 copies and 1,193 MB in Smash's
  unlocked slot, 11 in Mario Tennis's unlocked slot, 2 in a Switch `neuve`
  slot. The other consoles hold fewer than twenty copies per slot.
- The lobby's profile page counts a person's copies (`sauvegardes._copies`):
  after this change it shows twenty at most. Its words were not changed.

**Deployment.** Merge into `main` with `git merge --ff-only` while no room
container runs. Nothing to restart: each room reads its script and its
modules at every start (`moteurs/socle`), so the next game uses the new code.

**Merged, 2026-12-07.** `main` moved to 6027a0d by `git merge --ff-only`
(fc0b94d, 84d284a, then 6027a0d for `CLAUDE.md`). The CI of 6027a0d
(47729193454) went red in its `python` job, on
`test_un_shutil_qui_ne_retire_pas_par_descripteur_ne_retire_rien`. The test
switched off `shutil._use_fd_functions`, which works only before Python 3.13:
Python 3.14 decides at import how `shutil` removes, so the test's copies were
removed. The CI's `/usr/bin/python3` is 3.14; production runs 3.12.3.
Reproduced locally: 3.14.7 red, 3.12.3 and 3.13 green. 626c8e3 makes `rmtree`
itself refuse instead of a private detail of `shutil`: green on the three
versions, and the « `except OSError` only » mutant stays red. CI 47729626602
green, `porte` included. Nothing was restarted; each slot prunes at its next
game.

### D81: A LittleBigPlanet room plays online against a local, read-only level server through a porter container, with one account per tailnet person, 2026-12-07 (night)

**Status.** In service since 2026-12-07, 09:45 UTC. The owner gave the go
after the full `just` passed on the branch (50 min 17 s, green at e819b4e),
and `main` took it by `git merge --ff-only` at 09:22:49 UTC, with no room
container running. Its code is at e2a0ca5. After 8f1cd59, the code the third
lab ran, it changes one gesture and two texts: `import-arreter` keeps the
unit's network while the unit runs, Docker's refusal fits on one line, and a
comment of condition 5 is corrected. « Going live » below records each
step. Three final labs tried the branch on real containers,
each on a frozen copy (« Final lab » below):

- the first, on 24851a2, on 2026-12-07 from 02:20 to 04:17 UTC, in two
  parts, the server and the rooms;
- the second, on ea625b6, from 05:07 to 06:02 UTC;
- the third, on 8f1cd59, from 06:50 to 07:26 UTC.

Sixteen commits after the documentation commit c40772c (2a02b22 to
8f1cd59) fix what the first two found. The third lab ran the code that
neither of them ran, and found no break of a contract; e2a0ca5 fixes the
two texts it found wrong.

**Third lab.** On a frozen copy of 8f1cd59 (`final/depot-8f1cd59/`), under
`final/cahier-ter.md`, 36 minutes with no forced stop; report
`final/ter/rapport.md`, counter-reading `final/ter/contre-lecture.md`, which
confirms items 1 to 5 on their evidence:

1. A fresh preparation in an empty home: exit 0 in 46.86 s, its 21 folders
   in 700, parents included, the secrets in 600, `outils.json` with
   `import.verifier` and `import.verrou` (an absolute path). A changed key
   refuses (10) by its name and the remedy, never its value; the file put
   back, everything is « déjà là » in 17.15 s.
2. The templates rebuilt in 1.05 s: the 16 files equal byte for byte to the
   first lab's, the folders now in 700 (775 before 2a02b22).
3. The import with the unit's services up: exit 10 in 0.34 s, no Refresh
   command line and no `docker run` of the import, the unit's worker not
   replaced, the roles unchanged.
4. The full import, the unit stopped: exit 0 in 845.1 s, 2,534 publications
   all 200, 181 Refresh restarts (168 per batch, 13 after a 429), the 7
   same-root duplicates. `services nettoyer`, run after 225 publications,
   waited 30.16 s and refused (11), and the import went on. `/proc/locks`
   showed one write `flock`, the importer's, from 06:57:47.9 to 07:12:01.8,
   and the `import-*` commands holding the inherited descriptor 4. Then
   `demarrer` and `verifier.py`: `bon: true`, 2,534 levels, every role 0.
5. A second import with nothing to publish: exit 0 in 25.0 s, no Trusted
   and no Curator given (47 reads of the roles over its life, all 0). Its
   two `--set-default` lines for a role left by an earlier pass ran and
   exited 139 (no database yet): they take a role away, never give one.
6. B4 with real rooms, twice (u1 to u4, then v1 to v3). Ana online in
   LBP3, her porter labelled; her room script killed by SIGKILL; the lock
   free 2 s later while the engine, porter and pads lived and the engine's
   TCP connection to RPCN stayed established. Her LBP1 room in another room
   then went offline by condition 5 (`none`, no porter, no `rpcn:` line, no
   lock kept), and « Yes » to « go online? » gave « Failed to sign in » with
   no crash (captures read). Bruno's room beside the orphan went online.
   The killed room's next start wrote `orphelins_arretes`, RPCN received
   Terminate, and the room logged in 16 s later. The label set on the porter
   and the label searched were the same key and value, with no rewrite by
   the lab's filters; the value matches the account's NPID digest and does
   not contain it.
7. A third person added while the unit ran: the restart's journal line
   carries its output (two items, no password). `import-arreter` with the
   unit up named Refresh and RPCN as attached; it also tried to remove the
   unit's network and said a room « passes condition 4 », the normal state,
   as if it needed repair, and Docker's text cut the line in two. e2a0ca5
   keeps the network while the unit runs and puts Docker's text on one line.

The lab also found the comment of condition 5 wrong: it said `room_held`
stops the room's own orphan before the decision. The decision runs first;
the account's `docker ps` left 0.2 s before `stop_orphans`, twice, and the
filter on the room's root is what skips that porter (fixed in e2a0ca5).
Not tried: a Docker that does not answer, another death than a SIGKILL of
the script, `demarrer` during the import, the cut of the kept output at its
bounds. Each duration ran once, with no alternation, on a machine whose
idle time fell to 0.1 % at worst.

**The owner's words.** On 2026-12-06 the owner asked for the community's
best levels downloaded ahead of time, not one save per level, and for a
local server with no internet rather than a public one (session notes, not a
receipt). The level list came next: « Je valide la liste que tu as fait,
tant que c'est ce qu'on a dit sur les 5000 coeurs ou plus » (14:26 UTC, 2,547
levels, `selection-5000/liste-validee.json`), then « Je suis d'accord avec tes
recommendations. Je ferai un essai plus tard a 4 manettes » (16:31 UTC: six
incomplete levels removed, 2,541 kept, `liste-retenue.json`, SHA-256
`fd020b65…`). Then: « Vas-y, prépare la proposition pour l'atelier LBP ». The
proposal (`~/nel3ab-labo/playstation/essais/lbp-niveaux/proposition-atelier/proposition.md`,
version 2 after an independent counter-reading) ended on fourteen questions.
The owner answered them in the night of 6 to 7 December;
`decisions-v3.md`, beside it, records the answers and the contracts between
the work sites, and wins where the two differ:

| Q | The owner's answer |
|---|---|
| 1 | The game patch, applied by RPCS3's patch system: yes. |
| 2 | The services are always on: a systemd unit started with the machine. |
| 3 | No publishing. Refresh is read-only, and a player's publication simply fails. Hearts, ratings and comments go with it (accepted). |
| 4 | One account per tailnet person, created automatically on the operator's side (at the services' start, and by a tool), never by a room. |
| 5 | The online name is the lobby nickname, cleaned. |
| 6 | An « unlocked community » template starts each person's LittleBigPlanet save: copied once, never over an existing profile. |
| 7 | The LittleBigPlanet 3 moon holds 61 levels: the most hearted, no adventure, no level with a missing file, shown to the owner before the go. |
| 8 | LittleBigPlanet 2 gets `0x1fff`. |
| 9 | NAS copy: yes, the level store and a `pg_dump`, never PostgreSQL's live files. |
| 10 | Dive In is off (`EnableDiveIn` false). « on jouera qu'en local ». |
| 11 | The three games go live together, once all three work. |
| 12 | A room connects with the account of the person who launched the game. |
| 13 | No moon for LittleBigPlanet 1 and 2. |
| 14 | Prune the `backups/` copies, in a change of its own, before LittleBigPlanet goes live (D80). |

Answer 12 meets a limit, measured in the code. A room script receives only
`rom titre emplacement manettes` (`moteurs/socle/salle.py`, `principal`): for
`debloquee`, and for `neuve` without a person, it cannot know who launched.
Those games stay offline. A known person always plays in `joueur-<key>`, a new
game included (`saves::folder_for`). Passing the launcher's identity to the
script would change the worker and every room; it is left out of this work,
and the owner is told so.

**What the labs showed.** Five labs ran on 2026-12-06 under
`~/nel3ab-labo/playstation/essais/lbp-niveaux/` (`base`, `serveur`, `profil`,
`menus`, `ps4`), with RPCS3 0.0.44-20683 and a frozen copy of `main` 6ca377d.

- **No way out.** A Docker network created `--internal`, with
  `com.docker.network.bridge.gateway_mode_ipv4=isolated`, has no address on
  the host side. With a default route added inside, 1.1.1.1 answers « No
  route to host », ARP fails, and DNS to 8.8.8.8 gets no answer. Docker's
  iptables rules were not read: that needs root.
- **The patch is required, and the published one crashes LittleBigPlanet 3.**
  Without a patch the game asks for Sony's host, and no request reaches
  Refresh (twin n3). Patchwork 2.0-rc1's LittleBigPlanet 3 entry writes the
  URL at 0x00d8429c and 0x00d842ec, inside our executable's code, and the game
  stopped at 4:03. Without those two lines it starts, connects and plays.
- **A route, or nothing.** At start RPCS3 makes a UDP `connect()` to 8.8.8.8
  to learn its own address; no packet leaves. Without a route it declares
  itself offline for the whole game, with no message (twin n4).
- **One login at a time.** The same account in a second room got
  `LoginAlreadyLoggedIn` at 18.3 s, and that room stayed offline. Two
  LittleBigPlanet rooms with two accounts played side by side.
- **The three games.** LittleBigPlanet 3 went end to end: RPCN, then
  Refresh, our titles in its Team Picks, nine downloads answered 200, a level
  played. LittleBigPlanet 2 opens Community, Recent Activity, Store and Me
  with `lbp2GameProgressionFlags` `0x1fff`; LittleBigPlanet 1 opens Community
  with `lbp1GameProgressionStatus` 4. With an ordinary profile, both stay on
  « Story ».
- **The moon.** A LittleBigPlanet 3 moon written by our code with 61 levels
  loads and plays, and the game rewrites it without loss. A moon of 82 full
  craters loaded in the room that froze; the cause of that freeze is not
  established.
- **Publishing.** Refresh takes 15 publications per 900 s and per user, in a
  limiter that lives in memory; the lab restarted Refresh between batches.

**Decision.**

1. **Three services on two internal networks.** Refresh v3.7.2, RPCN 1.12.1
   (its release binary, run in the `python` image) and PostgreSQL 17, each
   image pinned by digest (`moteurs/rpcs3/lbp/services.py`, `IMAGES`). Both
   networks are created `--internal` with the isolated gateway:
   `nel3ab-lbp-jeu`, 10.213.62.0/24 (Refresh .11, RPCN .12, Docker's own
   addresses in .128/25), and `nel3ab-lbp-base`, 10.213.63.0/24 (PostgreSQL
   .10, Refresh .11, Docker's own addresses in .128/25). An engine never
   joins the base network. The labs keep 10.213.61.0/24. Every container runs
   with `--cap-drop=ALL`, `no-new-privileges`, the machine's account, a
   process and memory limit (PostgreSQL 1 GB and 256, Refresh 3 GB and 512,
   RPCN 512 MB and 256, the lab's ceilings), no published port, `--init`,
   `--restart=no`, `--pull=never` and three rotated logs of 10 MB. No secret
   goes on a command line: PostgreSQL reads its password from a mounted file.
2. **Refresh's settings carry the decisions, and every start checks them:**
   `ReadOnlyMode` true (Q3), `ReadonlyModeForTrustedUsers` false (the import's
   `archive` must publish), `EnableDiveIn` false (Q10), `RegistrationEnabled`
   false, `UseTicketVerification` false, `PermitPsnLogin` true,
   `EnforcePatchwork` true with major version 2,
   `AllowUsersToUseIpAuthentication` false, `PrintAuthenticationData` false,
   and `PermitShowingOnlineUsers` true (the verifier lists every user). A
   setting changed by hand refuses the start rather than opening the server.
3. **The unit, `deploy/nel3ab-lbp.service`**, always on (Q2), under the
   machine's account, `Requires` and `After` `docker.service`. It is
   `Type=oneshot` with `RemainAfterExit=yes`: `services.py demarrer` starts
   the containers, waits for them, and returns; Docker keeps them alive.
   - `demarrer` checks what the preparation wrote and RPCN's binary by its
     digest, refuses a service already running, checks or creates the two
     networks (and refuses one with other options, or a subnet the host
     already routes), starts PostgreSQL and waits for `pg_isready`, then
     Refresh on both networks, then RPCN, then waits from a probe on the game
     network until Refresh answers `{"success": true}` and RPCN accepts a
     connection. Last, outside the lock, it runs the account sync (point 8),
     which restarts Refresh when it created an account.
   - `redemarrer-refresh` restarts the unit's Refresh alone (`docker
     restart`, the same container and options), under the common lock, then
     waits for the probe; it refuses when Refresh is not running. The reason
     was proven by the first final lab. Refresh v3.7.2 registers a background
     worker whenever it builds its server, its command line included
     (`WorkerManager.cs:32`), and erases the others
     (`GameDatabaseContext.Workers.cs:12`). After each `--new-user` of the
     account sync, the unit's Refresh wrote « Worker is shutting down as
     we've been replaced » (`WorkerManager.cs:97`) and stopped its background
     work until a restart: the cleanup of expired objects, the statistics,
     the Cool Levels and the end of punishments. So a sync that ran Refresh's
     command line at least once ends with this restart (43b62d8). The second
     lab measured Refresh absent 2.5 to 3.6 s, from `docker restart` to
     « Listening », and the whole command 3.5 to 4.6 s, probe included.
   - `arreter` stops Refresh, then RPCN, writes a `pg_dump` in custom format
     into `sauvegarde/` (kept only whole, with its `PGDMP` signature; the new
     copy and the four newest others stay), stops PostgreSQL, then removes
     the game network: a room that starts while the services are stopped
     fails condition 4 and goes offline by itself, instead of asking a silent
     address. Docker refuses the removal while a room's porter is attached.
     That refusal is tolerated, and reported on one line with the containers
     that `docker network inspect` says are attached (8f1cd59, e2a0ca5).
     `import-arreter` removes the game network too, except while the unit's
     services run: the network is then the unit's, and it says so
     (`reseau_garde`, e2a0ca5; the third lab saw the old attempt refused).
   - Each container's log goes to `~/.local/state/nel3ab/lbp/journaux/`
     before the container is removed.
   - `ExecStopPost=… nettoyer` stops whatever the unit left after a start
     that failed, timed out or was interrupted: systemd runs no `ExecStop`
     then. The first SIGTERM, SIGHUP or SIGINT becomes an exception
     (`signaux.interruptible`): during the launches, the start undoes what it
     launched; during the account sync, it runs the whole stop, dump
     included.
   - One `flock`, `~/.local/state/nel3ab/lbp/services.verrou`, is held by
     every command that starts, stops or removes a container or a network,
     the import's included; a second waits 30 s, then refuses.
   - Exit codes: 10 refused before any container, 11 a service failed (what
     was started is stopped), 12 services up but the account sync failed,
     which the unit counts as success (`SuccessExitStatus=12`). A failed
     Refresh restart makes the sync fail, so the unit ends on 12.
   - `TimeoutStartSec=1260`, `TimeoutStopSec=600`. The account sync gets
     600 s, its Refresh restart included (`SYNCHRONISATION_S`, 300 s until
     929ded9). The first lab estimated a first pass over the tailnet's 23
     members at about 250 s: 46 `users/name` lookups, so about 181 s of
     waiting for Refresh's limit, plus about 3 s per account created. 300 s
     would have come close, and a sync cut by its delay ends the unit on 12.
     The start's steps that really wait add up to 1,200 s: the common lock
     30 s, PostgreSQL 60 s, the probe 150 s, three `docker run` of 120 s at
     most and the sync 600 s. A normal start took 5.6 s in the first lab.
   - A crashed service stays down until `systemctl restart nel3ab-lbp`:
     Docker gets no restart policy, so that Docker and the unit never both
     restart the same container. No room ever starts the services.
4. **The porter, in the socle.** `Porteur(reseau, image, route="8.8.8.8/32")`
   and `EngineLaunch.porteur`, `None` by default: an engine keeps
   `--network none` and every golden file outside LittleBigPlanet is
   unchanged. With a porter, `serve`:
   - checks, before `room_held` and before any `docker run`, that the network
     is `Internal` and its gateway `isolated` (one read-only
     `docker network inspect`; a refused start runs nothing else);
   - after `room_held` and the pads, just before the engine, runs
     `docker run -d --init --pull=never --name <engine>-porteur` with the
     room's label and the account's label (point 5), `--network <network>`,
     `--cap-drop=ALL --cap-add=NET_ADMIN --security-opt=no-new-privileges
     --pids-limit=16 --memory=32m`, busybox by digest, `sleep 2147483647`, then
     `docker exec <porter> ip route add 8.8.8.8/32 dev eth0`: the engine
     starts only once the route exists, and a failed route stops the start;
   - starts the engine with `--network container:<porter>`, replacing its one
     `--network none`. The engine gains the network and no privilege;
     `NET_ADMIN` stays with the porter;
   - removes the porter after the engine, in the same exit path
     (`docker stop --timeout 5`, then `rm`), without ever raising. A porter
     left by a killed adapter carries the room's label: `stop_orphans` stops
     it at that room's next start, never another room's.

   `docker/switch-room.py` carries the same field in its copy of
   `EngineLaunch`; `test_differentiel.py` masks the statements that name the
   porter, at any depth, before comparing `serve`, and its twins prove that
   the neighbouring statements stay compared.
5. **The five conditions of an online room**, read in this order by
   `moteurs/rpcs3/adaptateur.py` (`decider_l_atelier`). The last two are
   the decision's only Docker commands, so a start refused earlier runs
   none:
   1. the title is BCES00611, BCES00850 or BCES01663;
   2. `ps3.json` carries the key `lbp`, a bare file name read in the `lbp/`
      folder beside `ps3.json` (`Contexte.configuration`, the configuration
      path that `principal` now passes), and that `lbp.json` reads;
   3. the slot belongs to a person and `<comptes>/<person>.json` exists. The
      person of `joueur-<key>-s<n>` (n from 2 to 99, no leading zero) is
      `joueur-<key>` (`emplacement.personne`), ready for the numbered saves
      the owner asked for separately; `neuve` and `debloquee` belong to nobody;
   4. the network exists, `Internal`, with an isolated gateway: one
      `docker network inspect`;
   5. no other room holds the person's account (`tenir_le_compte`, 38a9698
      then 02d81bd). The room takes an exclusive `flock`, without waiting,
      on the person's account file, opened read-only, without following a
      link and closed at exec. It rereads the account through that
      descriptor: the file must name the account already read. It holds the
      lock for its whole life; `principal` releases it after the containers
      stop and `rpcn.yml` is removed. With the lock taken, it asks Docker for
      the running porters that carry the account's label, `docker ps
      --filter label=nel3ab.lbp.compte=<value> --format '{{.Label
      "nel3ab.room-root"}}'`, which prints the room of each. A lock already
      held, or a porter of another room, sends the room
      offline (« compte déjà en partie dans une autre salle »), the lock
      released. The room's own porter does not count. The decision runs
      before `room_held` (`principal` calls `preparer` before `serve`), so an
      orphan porter that this room's killed script left is still running when
      the room reads Docker: the filter on the room's root skips it, and
      `room_held` (`stop_orphans`) stops it afterwards, before the first
      container (h1 in the second lab; u4 and v3 in the third, where the
      account's `docker ps` ran 0.2 s before `stop_orphans`). A Docker that
      does not answer also sends the room offline, with its own reason
      (« docker ne dit pas si le compte est en partie dans une autre
      salle »). As for condition 4, offline can neither log the account in
      twice nor make RPCS3 die, and the game still plays; if Docker is really
      down, the room refuses at its first `docker run` anyway.

   The label is `nel3ab.lbp.compte`, set by `serve` on the porter of an
   online engine only (`Porteur.compte`, checked as 16 lower-case hex
   digits). Its value is opaque: the first 16 hex digits of the SHA-256 of
   the prefixed NPID, never the NPID, the nickname or the person's key. The
   porter lives as long as the engine, whose only network is the porter's:
   while a porter carries an account's label, an engine may be logged in to
   RPCN under that account, even if its room's script is dead.

   Why condition 5, measured. In the first final lab, the same person in two
   rooms: RPCN refused the second login (`LoginAlreadyLoggedIn`), the game
   asked « Do you want to go online? », and « Yes » made RPCS3 die about
   0.7 s after `cellNetCtlNetStartDialogUnloadAsync` (`Segfault reading
   location 0000000000000000`, exit 154), 2 times out of 2 (rooms a2 and
   a3). The lock alone (38a9698) closed that case: in the second lab, the
   second room (d1, then e1 on `-s2`) went offline by condition 5, with
   `--network none`, no porter and no `rpcn:` line, and « Yes » gave
   « Failed to sign in », without a crash. But the lock goes with the room
   script's descriptor, and the kernel releases it when that script dies,
   while the engine, its porter and its pads live on under dockerd. In the
   second lab (B4, 1 time out of 1), f1's script was killed by SIGKILL; the
   lock was free at the next reading, 2 s later; its engine stayed logged in
   to RPCN (`RequestTicket` and `SyncTrophies` after the kill); g1, another
   room of the same person, found the lock free, went online, got
   `LoginAlreadyLoggedIn`, and RPCS3 died on « Yes » (exit 154). The label
   (02d81bd) covers that case, because Docker, not the script, knows the
   porter. The consequence is intended: while an orphan of one room lives,
   the same person plays offline in her other rooms, until that room's next
   start stops it.

   Online, the adapter writes `config.yml` with the lab's `Net` section
   (`Internet enabled: Connected`, `PSN status: RPCN` and four more keys, all
   six in `CLES_IMPOSEES`, so a per-game setting cannot undo them);
   `rpcn.yml` in mode 600 (`Version: 2`, the host, NPID and derived password
   in quotes, `Token: ""`, `Hosts: "nel3ab|<rpcn>"`, IPv6 off), removed when
   the room closes; the two patch files, copied byte for byte after their
   SHA-256 matched `lbp.json`; `NEL3AB_RPCS3_EN_LIGNE=1`; and the porter in
   the plan. A condition missing: none of this, and the `rpcn.yml` and patch
   of an earlier start are removed. Another title: nothing at all. The
   worker's journal gets one line,
   `{"lbp_rpcs3": "en_ligne" | "hors_ligne", "condition", "raison", "profil"}`,
   with no account name and no password. Refused, so the room does not start:
   a malformed `lbp.json` (a path that is not absolute and normalised, a path
   starting with `//` included), an account file of another shape or readable
   by group or others, a patch file with another digest, a template that does
   not match its manifest. Every write and removal goes through the D36
   helpers. Each start of a person also removes the `rpcn.yml` that a killed
   room left in that slot's archives under `history/` (a « new game » moves
   the whole slot there before the adapter runs).
6. **The « unlocked community » template** (Q6, Q7, Q8, Q13). One per
   profile title: BCES00141 for LittleBigPlanet 1 (disc BCES00611), BCES00850,
   BCES01663. `modeles.py construire` builds each once, from a profile made
   offline and never connected, with one change: LittleBigPlanet 1's status
   set to 4, LittleBigPlanet 2's flags OR `0x1fff`, LittleBigPlanet 3's empty
   moon given the 61 levels of `moteurs/rpcs3/lbp/lune-lbp3.json` (26
   LittleBigPlanet 1, 32 LittleBigPlanet 2, 3 LittleBigPlanet 3; the list for
   the owner is `lune-lbp3.md`). Every folder it creates is in 700, whatever
   the process mask (`commun.creer_en_700`, 2a02b22; the first lab found them
   in 775). It writes `manifeste.json`, renames the template into place only
   once it is verified, never rewrites one, and on a rerun keeps the templates that match their manifest and builds only those
   missing. The adapter copies the template into a person's slot that has no
   `<profile>_USER1`, after reading the share's loan registry and before
   `partager`, through a provisional folder renamed at once: never over an
   existing folder, not while the registry lends this slot, never for
   `neuve` or `debloquee`. It copies as soon as the `lbp` key exists and the
   slot is a person's, even without an account or a network, because Q6 does
   not depend on them; so a missing or wrong template refuses a person who
   has no profile yet, rather than letting the game create one that would
   never receive the template.
7. **The launcher's guard.** When `NEL3AB_RPCS3_EN_LIGNE=1`, `rpcs3.sh` adds
   two `--reglage` lines: « Correctif » (an applied patch entry other than
   « Patchwork Combined Patch », the one that carries our server's address)
   and « RPCN » (« You are now logged in RPCN »). Three lines are read as a
   failure and written at once: « RPCN login attempt failed » (the account
   already logged in elsewhere), « Failed to discover ethernet or ip
   address » (no route) and, since eb99e08, « Connection to RPCN Failed! ».
   RPCS3 writes that last one when the services are stopped but the game
   network stays; in the first lab (y1) the guard only said « no login
   read ». Both settings go to `garde.json` and never stop the game.

   - RPCN has its own delay, 300 s (`--reglage-delai-de RPCN 300`, from
     `NEL3AB_RPCS3_RPCN_S`); `garde.py` runs one timer per delay. The other
     settings, the shader mode and the patch, keep the common 60 s: the
     patch line came 0.28 to 3.3 s after the start in 47 rooms.
   - Why 300 s: a slot's first start compiles, and its login comes late. The
     first lab saw logins at 1:08 and 3:08 (two slots compiling together),
     the second at 101.2 s (C2, 173 modules compiled), and the labs of
     2026-12-06 up to 4:21. With 60 s, each wrote a « no login » line that
     stayed when the login came.
   - In the second lab, RPCN stopped (C1): « Connection to RPCN Failed! »
     came 3.06 s after the attempt, and the guard wrote the failure in the
     same second. An RPCN that is reachable but silent writes none of these
     lines (« Not proven »); `rpcs3.sh`'s comment says so (a1e740f).
8. **Accounts** (Q4, Q5). `python3 -m moteurs.rpcs3.lbp.comptes synchroniser`
   runs at every unit start and by hand. It reads the tailnet members from
   tailscaled's LocalAPI, the nicknames from the lobby's `people.json` (read
   only), and computes `joueur-<key>` as the lobby does (held by the shared
   key vectors). A person who has an account file is not touched: the NPID is
   fixed at creation. Otherwise the NPID is the cleaned nickname, 3 to 16 of
   `A-Z a-z 0-9 _ -`, else the lobby's suggested name, else « joueur », with a
   numeric suffix on a collision that ignores case like RPCN. It creates the
   RPCN account and logs in to prove it, creates the Refresh user of the same
   name by its command line (`--new-user`) and reads it back by the API, and
   writes the account file last, mode 600: `{"npid", "mot_de_passe"}`, the
   password in the derived form `rpcn.yml` expects (PBKDF2-SHA3-256, 200,000
   rounds, RPCS3's salt, 64 upper-case hex digits). A pending file in mode
   600 resumes an interrupted pass with the same name and password, and a
   lock refuses two passes. Refresh's `users/name` lookups are kept under
   its limit of 30 per 180 s per address: at most 29 in any sliding window of
   181 s, two lookups for a new person (three when a pass resumes one), and a
   429 waits 301 s before resuming. The sync counts each Refresh command line
   it launches, successful or not, since the server is built before it reads
   its options. If there was at least one, it ends with the unit's Refresh
   restart, `outils.json`'s `redemarrer_refresh` (point 3). A pass that
   created nothing restarts nothing, and a failed restart makes the sync
   exit with code 11. Its journal line `{"etape": "refresh",
   "lignes_de_commande", "redemarre"}` keeps the restart's last lines under
   `sortie`, five at most and 500 characters each (4789bd2).
   No password on a command line: it reaches the relay by its standard input.
   Only the NPID, which is public, goes on `--new-user`'s command line, with
   the address `lbp-<npid>@nel3ab.invalid`.
9. **The relay.** The host has no address on the internal network, so the
   tools stay on the host (they read tailscaled and write account files) and
   send only their network exchanges through
   `python3 -m moteurs.rpcs3.lbp.commun relais`, run in a throwaway container
   on `nel3ab-lbp-jeu` (`--pull=never`, its own label). It speaks only to the
   Refresh URL and RPCN host given at its launch; a request chooses only a
   path.
10. **The import** (proposal 3.9), once, before the unit's first start.
    `importer.py planifier` builds the plan from the decided list (its
    SHA-256 is in the code), `dry.db` and the store: 2,541 levels, 7 noted
    « same root as … » on 6 shared roots and never tried, so 2,534
    publications. `importer.py importer` runs its own containers through
    `services.py import-demarrer`, `import-redemarrer-refresh` and
    `import-arreter` (same images, folders, networks and addresses as the
    unit, named `nel3ab-lbp-import-*`).

    - **The unit first** (291682d). The import takes the services' common
      lock, without waiting, then runs `outils.json`'s `import.verifier`
      (`services.py import-verifier`). While the unit's services run, it
      refuses with 10 (« import refusé avant tout travail », and the reason)
      before any Refresh command line and before any container. Otherwise it
      holds the lock until its end and passes it to its `import-*` commands
      by an inherited descriptor, named by `NEL3AB_LBP_VERROU_FD`. Each
      command takes the lock again without waiting, and only when that
      descriptor is the same file as the lock (device and inode); otherwise it
      waits like any other. So the unit cannot start during the import, and
      `demarrer` still refuses while an import container runs. The reason:
      the import's first gesture returns, through Refresh's command line, the
      roles a killed pass left, and until 291682d it ran before
      `import-demarrer` checked the unit. Run while the unit's Refresh runs,
      that command line would replace its background worker (point 3).
      `outils.json`'s `import` gains `verifier` and `verrou` (the lock's
      absolute path), written by `preparer` and required by
      `commun.lire_config`.
    - **Roles only for what remains** (b397519). The import reads the roots
      already on the server and the levels still to complete, with no role.
      It gives `archive` the Trusted role only if something remains to
      publish, and `nel3ab-import` the Curator role only if a PATCH or a
      team pick remains. A role is noted before its command, so a command
      that set it and then failed has it returned too. Roles go back to the
      ordinary one at the end only if this pass gave one, on every exit, a
      signal included; the next import also returns any left by a killed
      pass. In the first lab, a third pass with nothing to do had given
      Trusted for 7 s and Curator for 28 s. The journal line of the roles
      returned before anything says what each exit code means
      (`SENS_DU_CODE`): before the very first start, the base network does
      not exist and the command line exits 125, seen twice in the first lab.
    - There is no administrator: one would pass the read-only mode. The
      import reads the server's list first (sub-levels by their root) and
      skips any root already there, publishes through the game API as
      `archive` with an unsigned NP ticket, restarts its Refresh every 15
      publications, then sets re-upload, original publisher and team pick
      through the admin API as `nel3ab-import`, and writes a receipt. Exit
      10 means refused before any work, 11 stopped after work began.
    - **The check.** `verifier.py`, with the unit up, checks the count,
      titles, roots, games,
      team picks, re-uploads, creators, that every user of Refresh is back
      to role 0, and what a token of each game sees. That last check
      corrects the proposal: a token sees its own game and the older ones
      (LittleBigPlanet 2 sees 1 and 2, LittleBigPlanet 3 sees all three), as
      `FilterByGameVersion` and the lab's report say.
11. **The preparation**, `preparer.py`, once, by the owner. It checks its
    inputs and the four images without writing, then makes each product only
    if it is missing and refuses one that differs: folders in 700, parents
    included, whatever the process mask (2a02b22), secrets in
    600, RPCN's files at their digests and its TLS key generated in a
    container with no network, the production patch (the lab's file with only
    Refresh's address changed, 10.213.61.11 to 10.213.62.11, same length;
    SHA-256 `9ccbee3f…`, 6,589 bytes; the version that crashed LittleBigPlanet
    3 is refused), Refresh's files, `lbp.json`, `outils.json` (its only
    writer), and the store, each file checked against its SHA-1. It never adds
    the `lbp` key to `ps3.json`: that gesture puts the rooms online, and it
    stays the owner's.
    - A `lbp.json` or `outils.json` that differs from what this version
      writes is refused, never rewritten. Since 9bb52ca the refusal names the
      top-level keys that differ (changed, missing or extra) by name only,
      never a value: `outils.json` holds paths, and `lbp.json` may hold what
      is not shown. A key name of an unexpected shape read in the file is
      not copied. The refusal also says the remedy: remove the file, then
      rerun `preparer`, which stays its only writer.
    - So an update of `outils.json` goes through its removal. The second lab
      found that an `outils.json` written at 24851a2 blocked both `preparer`
      (10, « existe avec un autre contenu », with nothing said about what)
      and the tools (`manquantes ['redemarrer_refresh']`), and 291682d adds
      two more keys. At the end of the second lab, at 06:00 UTC,
      `~/.config/nel3ab/lbp` did not exist on the machine: the first run in
      production writes the current file.
12. **The NAS copy** (Q9). `tools/abri.sh` excludes `lbp/postgres` and every
    `rpcn.yml`, copies the rest of `~/.local/state/nel3ab/lbp` (the 1.7 GB
    store, the dumps, the logs) and adds `~/.local/share/nel3ab/lbp` (RPCN's
    binary, the production patch, the templates). While the unit is active,
    each pass first asks `services.py sauvegarder` for a fresh dump without
    stopping anything. If that fails, the pass still copies the players'
    saves, then exits 23, a code restic does not use, and `etat.json` says
    `base_lbp: "ratée"`.
13. **`deploy-check` and optional units.** `deploy/unites-optionnelles` names
    `nel3ab-lbp.service`: absent from the machine, it is named without
    turning the gate red; installed, it must match the repository. An
    ordinary unit absent stays red, and a listed name with no file in
    `deploy/` is red (`deploy/unites-installees.sh`). Once installed,
    `deploy/services-a-jour.sh` compares the unit's start with the date of its
    `services.py`; installed and stopped, it says the LittleBigPlanet rooms go
    offline.

**What was weighed.**

- *A public community server over the internet (Beacon, Bonsai).* The owner
  prefers a local server. LBP Union's alert of 2024-12-07 describes remote
  code execution through peer-to-peer play that « cannot be completely
  mitigated by any custom server ». Beacon refuses to host the archive. And
  the engines would need the internet.
- *One save per level*, or *the moon alone*. The owner did not want the
  first; a moon holds 82 craters, not 2,541 levels. The moon stays the
  offline fallback, inside the LittleBigPlanet 3 template.
- *Writing levels straight into PostgreSQL.* A publication writes the level,
  its statistics, a revision and the publisher's counter; a direct write
  would depend on Refresh's internal schema.
- *Changing Refresh* to verify tickets with our RPCN's key or to loosen its
  limiter. Refresh hardcodes the official RPCN's key, and changing it engages
  the AGPL and a version of our own to maintain.
- *Patchwork's LittleBigPlanet 3 entry as published*: it crashed the game.
  *A URL-only patch with `EnforcePatchwork` off*: never tried.
- *`NET_ADMIN` for the engine*, *a route added from the host with
  `nsenter`*, *a non-internal network closed by firewall rules*, *one network
  per room*. The engine runs unreviewed archive content with no privilege;
  the adapters have no root; the lab could not read Docker's iptables rules;
  a network per room needs Refresh and RPCN on each and a patch per room.
- *The porter started by the adapter in `preparer`.* It started before the
  room's lock (counter-reading of 2026-12-06).
- *The route in the porter's own command*, as in the lab (`sh -c "ip route
  add … && exec sleep 86400"`). It raced the engine's start and ended after a
  day; a `docker exec` returns once the route exists.
- *The services started by the first LittleBigPlanet room.* Shared containers
  would outlive that room, and `stop_orphans` would stop them at its next
  start.
- *Accounts created by a room* (« automatique » inside the adapter): it would
  give a room RPCN's and Refresh's creation rights. The owner's « automatic »
  is the unit and a tool.
- *An administrator account for the import.* An administrator passes the
  read-only mode, and with unverified tickets any engine on the network can
  present itself under any name. The import uses Trusted and Curator for its
  duration only, and the verifier requires every role back to 0.
- *Running the tools whole inside a container*, as the lab did. The account
  sync reads tailscaled's socket and writes account files on the host; only
  the network exchanges move, through the relay.
- *A missing template: let the person play.* The game would create a profile
  that never receives the template. The room refuses instead, and says why.
- *Copying PostgreSQL's files to the NAS.* A database copied while running
  may not start again, and nothing showed it either way. A dump is
  consistent while Refresh writes.
- *A dump only at each stop.* With services always on, it would be as old as
  the last restart, and none would exist before the first stop after the
  import. Hence the hourly `sauvegarder`.
- *`deploy-check` red until the unit is installed.* It would stay red on the
  branch, then on `main`, until the owner's go, and a gate that is red for a
  known reason teaches people to skip it.
- *The account lock alone* (38a9698, before 02d81bd). The kernel releases a
  `flock` with the last descriptor, so with the room script, while the
  engine lives under dockerd (B4). Only Docker knows the porter, hence the
  label, read from Docker.
- *The NPID as the label's value.* `docker ps` and `docker inspect` show it
  to whoever reads Docker, and the check only needs « the same account ».
- *Refusing the room when Docker does not answer condition 5.* It would stop
  a game that plays; offline can neither log the account in twice nor make
  RPCS3 die.
- *A Refresh restart after each `--new-user`.* One at the end of the pass is
  enough, and each restart leaves Refresh absent for about 3 s.
- *The common guard delay raised to 300 s.* The patch line comes within
  3.3 s; a longer delay would only make a real patch warning late.

**Evidence.**

- The recipes that read the changed files, green at 8f1cd59 in the work
  tree, at the last pass:
    - `moteurs-test`: 666 tests (635 at 24851a2, 345 at 6a32a8b before the
      work sites);
    - `playstation-test`: 31 launcher tests and 304 module tests (30 and 298
      at 24851a2, 25 and 267 before);
    - `salles-dore`: 24 scenarios, two of them new at that pass,
      `ps3-lbp-compte-orphelin` (another room's porter carries the account)
      and its twin `ps3-lbp-orphelin-de-la-salle` (the porter left is this
      room's, stopped by `stop_orphans` before the first container).
      `ps3-lbp-compte-en-partie` (the lock already held) came with 38a9698.
      Only the online LittleBigPlanet golden file changed: one more command,
      `docker ps --filter label=nel3ab.lbp.compte=…`, and two more `--label`
      arguments on the porter;
    - `deploy-check`: green;
    - under Python 3.14.7 the 666 tests pass too (the CI runs 3.14,
      production 3.12.3).
- At 24851a2, under `nice -n 19`: `salles-dore` gained five new
  LittleBigPlanet scenarios (online, no account, `neuve`, an open network, a
  refused patch); six LittleBigPlanet 2 golden files changed by exactly one
  line, the offline line of condition 2; no other golden file changed.
  `abri-test` (86 checks) and `control` (1,874 passed, 22 skipped) were green
  then; no commit after 24851a2 touches `tools/` or `control/`.
- Each fix after 24851a2 was seen red on named mutants, listed in its commit
  message: folders created at the process mask, and created without
  `chmod` (2a02b22); the sync left at 300 s, the unit at 960 s (929ded9);
  Trusted or Curator always given, the meaning without 125, a role noted
  after its command (b397519); an unknown « unreachable » failure, RPCN at
  the common delay, its own delay ignored, a default of 60 s (eb99e08); no
  restart, only successes counted, a restart when no command line ran, a
  restart without the lock (43b62d8); no lock, a lock released at once, inherited or
  never released (38a9698); roles returned before the unit check, the check
  removed, `verifier` skipped, the lock released before the work, the
  descriptor not passed, or ignored, or taken without comparing the inode
  (291682d); the label check removed, the room filter removed, the lock kept
  after a refusal, a silent Docker read as online, the label missing from
  the porter (02d81bd); equal keys named, the remedy missing, a malformed
  name copied (9bb52ca); the output dropped, missing from the journal,
  unbounded (4789bd2); the old message blaming a porter, the names not read
  (8f1cd59).
- `test_contrats.py`, 14 tests at 24851a2, has the real writer write and
  the real reader read: `lbp.json` from the preparation read by the
  adapter, with its patch at its digest; an account written by the sync (fake RPCN and Refresh, real
  relay) read for the worker's vector slot and for its `-s2` save; the three
  templates built by `modeles.py` verified and copied by the adapter;
  `outils.json` passing the tools' strict reader; the `import-*` commands run
  as the import runs them, and refused while the unit runs; and the whole
  chain, a room online, then offline by condition 4 after `arreter`, then
  online after the next `demarrer`. Each comes with twins (a path relative or
  not normalised, a digest in upper case, an account in 640 or 604, another
  person's slot, `-s1` without an account, a template file changed or added
  after building). It has 17 tests at 8f1cd59. The three new ones: another
  room's porter under the account sends a room offline; `outils.json`'s
  restart command restarts the unit's Refresh; a unit start in progress
  makes the import refuse without waiting.
- Named mutants up to 24851a2, each run and seen red on its test, then
  restored: 29 in the
  adapter and the socle (the porter given to every room, the porter started
  before `room_held`, `stop_orphans` without its room filter, only the
  network's existence read, condition 3 forgotten, `rpcn.yml` written by
  `write_bytes`, the account and password in the journal line, each of the
  template's four guards, the guard's three patterns…), 35 in the services,
  the preparation, `deploy-check` and the NAS copy, 65 in the tools, 37 at
  the integration and 31 for the review's fixes. One survives, explained:
  creating the relay's error log in 0o666 instead of 0o600 passes, because the
  `fchmod` that follows always closes it; only the gap between the two would
  show it.
- The real lab inputs, read without writing anything: RPCN's archive and its
  five files at their pinned digests; the production patch `9ccbee3f…`, nine
  addresses replaced and no `10.213.61.` left; the store, 145,742 files and
  1,701,510,733 bytes (2,051,661,824 on disk in 4 KiB blocks), matching its
  index with no difference; a full SHA-1 re-read in 6.0 s with a warm cache
  (a lower bound). The plan: 2,541 levels (732, 1,439, 370), 2,534 to publish
  (729, 1,435, 370), 168 Refresh restarts, 232 descriptions cut to 512 UTF-16
  units, 14 sub-levels, 18 adventures, one icon missing (5851). The moon: 61
  levels, the 61st at 58,638 hearts, levels 5851 and 30059 left out for a
  missing file, the same list as one drawn from the lab's closure files. A dry
  run of `construire` on lab profiles built the three templates in 1 s, the
  LittleBigPlanet 3 one at 39,394,860 bytes with 3,688 resources. The ported
  profile codecs rewrite the lab's 7 local profiles and 4 moons byte for
  byte.
- The lab's own journals, reread on 2026-12-07: 46 RPCN logins in 57 rooms,
  42 between 9.4 and 21.7 s, then 54.5 s, 108.6 s, 241.9 s and 261.1 s (first
  starts that were compiling); 47 rooms applied both patch entries, the
  server's entry 0.28 to 3.3 s after the start. No route of the machine's 91,
  read the same day, falls in 10.x.
- **The integration** (merges 3a855b3, bdf5772, 41ecab5) found gaps between
  the work sites, each fixed with its test: nobody wrote `outils.json`, which
  the tools require (every unit start would have ended on 12); the three
  import commands existed nowhere; the relay had no `--pull=never`, so it
  could fetch its image from the internet, and a fixed name, so two tools
  started together would refuse each other; an administrator credentials
  file that nothing read; `nel3ab-import`
  left Curator on some errors, and the verifier read only two roles; Refresh's
  command line joined a network with no automatic range, where it could take
  a stopped PostgreSQL's address; the adapter would have read the account
  under a numbered slot's name; `arreter` left the game network in place.
- **An independent review** by three readers found 14 defects, one
  important, each reproduced, fixed and tested (9c316ba to 24851a2). The
  important one: the account sync ignored Refresh's limit on `users/name` (30
  per 180 s, then 120 s blocked), and a new person cost three lookups, so the
  11th new person of a pass and all after were refused; the fake Refresh,
  called « as strict as the real one », did not model that limit (with it: 25
  people gave 10 accounts and 15 refusals). The others: a test red about once
  in 200 runs with no defect (the NPID « ab » looked for in a random
  temporary folder name); a killed room's `rpcn.yml` kept forever in a « new
  game » archive; a path starting with `//` accepted; the dump retention able
  to delete the copy it had just written; a `docker run` past its delay
  leaving a container that dockerd finished starting; an interrupted start
  leaving the three containers running behind an inactive unit; no common
  lock between the unit and the import (two PostgreSQL on one data folder);
  two docstrings that named one privileged identity instead of two; three
  `outils.json` keys validated and read by nothing; the import's roles left
  raised after a SIGHUP or SIGTERM; its exit code saying « refused » after
  work had been done; `construire` unable to resume after a partial build;
  and a privacy test that could not fail on its command-line half.

**Not proven.** The final labs ran the porter, the services, the relay,
the import, the templates and the rooms on real containers (« Final lab »
below). What they did not run or prove:

- systemd's real behaviour: the unit was never installed, and the labs
  imitated `systemctl stop` by a signal to the process group. Not seen: the
  unit stopped before Docker at shutdown, a Docker restart propagated by
  `Requires`, `SuccessExitStatus=12` with a oneshot, `ExecStopPost` after an
  interrupted start, the 1,260 s start delay.
- The real worker and the page. The rooms ran the copy's real room script
  and adapter under a fake worker and a fake ingress.
- The positive twin of the exit probe, « an exit that exists is seen ». It
  cannot be built under the owner's rules: no lab network may reach the
  internet, and on an internal network without `isolated`, Docker 29.3.0
  blocked the host too. « No way out » rests on negative tests only. Docker's
  iptables rules for these bridges were never read: that needs root.
- The first account pass at 23 people: estimated at about 250 s, under the
  600 s it now gets. The labs created four people at most. Refresh's
  `users/name` limit was reached by a direct test (429 at the 31st request),
  never by the sync's own pacing.
- The connection of a numbered save `-s2` to Refresh: its RPCN login was
  seen, but the room stopped before the pod. And in the second lab, the
  offline `-s2` room went through the EULA question, not « go online? »,
  the question whose « Yes » crashed.
- Restoring a `pg_dump` copy: `pg_restore --list` reads one (337 lines), and
  none was restored. The NAS copy still takes RPCN's SQLite database and
  Refresh's own data store while they run, with no precaution.
- The start times without an account and without the `lbp` key against an
  online control, alternating: each ran once, without a control.
- That Ana's LittleBigPlanet 1 slot received an exact copy of the template.
  The copy made before her first game there was pruned by D80 about ten
  starts later, and the oldest copy left differs from the template; why is
  not established.
- B4's label against a Docker that does not answer, or another death of
  the room script than a SIGKILL. Only two SIGKILLs ran (third lab).
- One rare path of the roles, read in the code by the third lab's
  counter-reading and not tried: a pass killed between the end of
  `completer` and `rendre_les_roles`, whose containers no longer run at the
  next pass (machine shut down, or `import-arreter` run first), would leave
  `nel3ab-import` Curator. `verifier.py` sees it (`roles_non_nuls`).
- How long a person plays offline after a room script dies: only the next
  start of that same room stops its orphan, and the porter sleeps without
  end. In the third lab it lasted 3 min 57 s, then 3 min, because the room
  was started again by hand.

What the labs found and left without a fix:

- **A silent RPCN freezes RPCS3 (second lab, C3, 3 times out of 3).** RPCN
  reachable but not answering, made by `docker pause`: the TCP connection
  succeeds, the handshake never comes, and the whole emulator freezes, with
  no picture from the attempt on and the screen stuck on « Building SPU
  Cache ». The socle then stops the room on « Capture failed three times in a
  row without a game picture between them » about 210 s after the freeze,
  plus 30 s of stop (i1 ended at 280 s, the engine killed with 137 after
  30.26 s), and nothing names RPCN: the guard only wrote « aucune ligne
  « RPCN » avant la fin du moteur ». The 300 s line can come before the end
  only if the freeze comes after about 60 s of play, a first start that
  compiles for instance, which was not tried. Twin: RPCN unpaused, the
  handshake and the login followed and the pictures came back. No engine
  fix, as the owner's rules want; `rpcs3.sh`'s comment states the case
  (a1e740f). Never seen outside the lab, which made it. A stopped RPCN, by
  contrast, fails in 3 s and the guard names it (C1, y1), and a game already
  logged in kept sending pictures when the services stopped (k1). Not tried:
  RPCN blocking while a game is already logged in.
- **Two HTTP 500 from Refresh** on `/lbp/stream` in LittleBigPlanet 3
  (03:33:17 and 03:33:24 UTC in the first lab, `NullReferenceException` in
  `GameDatabaseContext.Activity.cs:42`). Their cause is not established.
- **Pins are refused with a 400.** `update_my_pins` got 400 seven times,
  because of the read-only mode (Q3): a pin unlocked in a game is not
  recorded on the server.
- **2,164 against 2,156.** LittleBigPlanet 2 shows « 2,164 NEW levels in team
  picks », and `verifier.py` counts 2,156 for a LittleBigPlanet 2 token. The
  gap is not explained.
- **Read-only lets `enterLevel` and `play` through** (200): a level's play
  counter rises. A rating and a heart get 401, and the game says nothing.
- **A wait in the menus after a Refresh restart.** In the second lab, a
  LittleBigPlanet 3 room in Community saw the categories after « Adventures »
  stay unnamed, with empty cards, for 13 s or more after the restart; their
  request reached Refresh only then. The cause is not established: there is
  no twin, the same gesture without a restart. The restart happens only when
  a new person gets an account. No restart during a long download was tried.
- **A start that changes mode compiles.** The first offline start of a slot
  that only knew online starts took about 27 s more (h1, 51 modules of the
  executable without the patch); the reverse is not measured. Once
  compiled, an online start is about 3 s slower than an offline one: one
  step of 3 s on two pairs, so the true gap lies between 0 and 6 s. A room
  that reads a share written by another (the C layout) recompiled 173
  modules (172 on `-s2`); the cause is not established.
- **The `rpcn.yml` of a killed script** stays in its slot until the next
  start of the same room or of the same person. It is in 600, and it copies
  a secret already in 600 in the account file.
- **A container born after `defaire` in the import.** A failed
  `import-demarrer` becomes a refusal (10) with no `import-arreter`, and the
  import has no `ExecStopPost`: a container that dockerd starts after
  `defaire`'s `docker ps` would have no net. Read in the code, not
  reproduced; in the lab, `defaire` found the container.
- **B4's intended consequence.** While one room's orphan lives, the same
  person plays offline in her other rooms, until that room starts again and
  stops it. B4 and the offline second room each rest on one try, and no
  other way for a room script to die was tried.

Still true from before the final labs:

- Everything on the game network can reach everything else: nothing blocks
  one room from another, and with `UseTicketVerification` false any
  container there can present itself to Refresh as any player. Read-only
  mode limits what that gains.
- The NPID is on `--new-user`'s command line for the few seconds that
  container lives (`ps`, `docker inspect`); it is the public name.
- An orphan engine of the same slot (a killed reading or private room) can
  still write `dev_hdd0/game` while the template is copied: `room_held`
  stops it only later, in `serve`. The single rename prevents overwriting a
  full profile, not losing that orphan's game.
- What the proposal's « Not proven » already listed: Treasure Hunter
  (40545131) crashed three times out of three with four pads in the ps4 lab,
  and was not replayed; the list keeps 18 adventures, of which one level was
  played (« Swingbop Jive », Return to Carnivalia, four pads, no crash); 107
  kept levels miss files in the archive; Refresh's 340 downloads per 300 s
  were not reached (Carnivalia asked for 137 distinct resources); the
  freezes s3b and f1; LittleBigPlanet 2's bits 0x10, 0x20 and 0x40 never
  separated; Patchwork's licence, and its version is a release candidate.
- The second lab's durations were taken under load (machine idle median
  56 %, minimum 0 %), once each.
- The full `just` (it includes `switch-saves-test` and `xbox360-test`, which
  read the changed `docker/switch-room.py`) and the remote CI have not run on
  the branch.

**Questions left to the owner.** Settled: the RPCN guard has its own delay,
300 s (eb99e08). Still open: should `nel3ab-import` stay, at role 0, after
the import (the verifier reads the player view with it), or go? Is a crashed
service that waits for `systemctl restart nel3ab-lbp` acceptable? And the
limit of answer 12: `neuve` and `debloquee` games stay offline.

**Final lab.** Two labs ran in the night of 2026-12-07, and a third runs
(« Status »). Each works on a frozen copy of the branch (`git archive`, with
a digest manifest checked at the start and the end), under the rules of
`final/cahier.md`: containers named `ps-essai-lbpf-*`, a guard before each
container, a detached watch and deadline, no write under the production
folders, Jellyfin's activity noted at each measure, and nothing of the lab
left at the end, which each counter-reading checked again. The paths below
are under `~/nel3ab-labo/playstation/essais/lbp-niveaux/final/`, where
`rapport.md` brings the parts together.

| Part | Code | Hours (UTC) | Report | Counter-reading |
|---|---|---|---|---|
| Server | 24851a2 | 02:20 to 03:08 | `serveur/rapport.md` | `contre-lecture/verdict.md` |
| Rooms | 24851a2 | 03:10 to 04:17 | `salles/rapport.md` | `contre-lecture/verdict.md` |
| Second lab (A, B, C) | ea625b6 | 05:07 to 06:02 | `bis/rapport.md` | `bis/contre-lecture.md` |
| Third lab | 8f1cd59 | 06:50 to 07:26 | `ter/rapport.md` | `ter/contre-lecture.md` |

The production black box recorded the lab's rooms by their label from 02:47
to 06:00 UTC: keep that in mind when reading `just boite-noire` for that
night. A CI job stopped the second lab for 19 min 41 s.

Proven on real containers:

- **Preparation.** 36.9 s with a warm disk cache (176 block reads, a
  favourable case). Secrets in 600, folders in 700 except the parents, which
  got the process mask, 775 (fixed by 2a02b22). RPCN at its digest. The
  production patch `9ccbee3f…`, which differs from the lab's file only by
  the address, nine lines. The store, 145,742 files, checked. A second pass
  with `--relire-magasin` said everything « déjà là » and reread the SHA-1s
  in 22.0 s.
- **Templates.** No source profile had to be made. Three profiles played
  offline by earlier labs and never connected were copied to
  `final/salles/sources/`; their provenance and digests are in
  `final/salles/preuves/sources-provenance.md`. `modeles.py construire`
  built the three templates from them in 1.27 s: LittleBigPlanet 1's status
  2 to 4, LittleBigPlanet 2's flags 0x883 to 0x1fff, LittleBigPlanet 3's moon
  given 61 slots and 3,688 resources (`bigfart1`, 39,394,860 bytes). The
  slot copy made just before a game equalled the template for three slots
  (LittleBigPlanet 1 and 2 for Bruno, 3 for Ana). The games rewrote the
  profiles and kept status 4, 0x1fff and the 61 moon slots.
- **Import.** The plan: 2,541 levels, 7 duplicates on 6 shared roots. A
  first pass cut by SIGTERM after 75 publications exited 11 in 9.3 s, roles
  returned and containers stopped, and the next pass resumed. That full
  pass: exit 0 in 825.5 s; 75 roots already there skipped; 2,459
  publications, all answered 200; 176 Refresh restarts (163 after a batch of
  15, 13 after a 429; the plan counted 168); 2,534 PATCH and 2,534 team
  picks, all 200. A third pass: 0 publications, 47.0 s, 1 restart. The
  import's Refresh used at most 221.7 MiB, read every 30 s, so a floor.
  `verifier.py`: `bon: true`, 2,534 levels, every user at role 0. What a
  token sees: 729 for LittleBigPlanet 1, 2,156 for 2, 2,521 for 3. During the
  import, `demarrer` and `import-demarrer` refused (10) and `sauvegarder`
  failed (11).
- **The unit's services.**
    - `demarrer` 5.6 s, its probe 2.9 s. The very first start's probe took
      26 s, waiting for RPCN on a fresh base; the cause is not established.
      `arreter` 1.72 s (Refresh 0.29 s, RPCN 0.16 s, PostgreSQL 0.27 s), the
      game network removed, and the next `demarrer` recreated it. A game
      network with other options: refused (10), no `docker run`.
    - `sauvegarder` 0.51 s, of which `pg_dump` 0.33 s, 1,894,293 bytes with
      the `PGDMP` signature; `pg_restore --list` reads 337 lines.
    - Accounts: about 3 s each, files in 600, NPIDs `Anais-Labo` (a cleaned
      nickname) and `Bruno`, no derived password in any log of the lab or of
      the containers. A replayed sync says `deja` in 0.19 s, with no Docker
      command. Refresh's `users/name` answered 429 at the 31st request.
    - The common lock with real processes: `import-demarrer` and `demarrer`
      started together, one started and the other refused (10) after 3.25 s;
      a lock held 40 s made `nettoyer` refuse (11) after 30.1 s; held 5 s, it
      passed.
    - Interrupted starts: SIGTERM to the group gave 11 and everything removed;
      SIGKILL after PostgreSQL answered left PostgreSQL running, and
      `nettoyer` stopped and removed it. A `docker run` killed at its delay
      (0.12 s, injected by the lab) left a container that `defaire` found and
      removed.
    - The background worker (second lab, A1 to A3). `demarrer` with a third
      person took 13.5 s: « replaced », then `docker restart` (0.51 s),
      « Listening » 2.5 s after it began, the probe passed, Cool Levels were
      computed, and the new worker reported every 5 s. A manual sync that
      created a fourth person took 10.9 s, with the same restart, and Cool
      Levels came back ten minutes later. The twins: a sync with nobody to
      create ran no Docker command (`deja` ×4, 0.24 s) and the worker stayed;
      a `demarrer` with nobody to create (5.7 s) restarted nothing.
    - During a restart (A4), Refresh is absent 2.5 to 3.6 s. A LittleBigPlanet
      3 room in a level that chose « Return to Pod » then got 146
      `ECONNREFUSED` lines in 0.8 s, retried, and passed once Refresh
      listened, with no message on screen.
- **No way out.** From a porter of the real shape on the game network,
  Refresh and RPCN answer and PostgreSQL does not; the same porter on the
  base network reaches PostgreSQL. With a default route added by hand,
  1.1.1.1 gives « No route to host », DNS to 8.8.8.8 gets no answer, and the
  machine's own LAN address is not reached. A porter of this shape stops in
  0.13 to 0.157 s, thanks to `--init`.
- **Rooms** (first lab, 20 starts through the copy's real room script and
  adapter):
    - The three games online, two people, the template copied at the first
      game: RPCN logged in `Anais-Labo` and `Bruno`, Refresh saw
      LittleBigPlanet 1, 2 and 3, and no room went through the introduction.
    - The listed levels in the menus, captures read: « 729 levels published in
      total! » in LittleBigPlanet 1; « 2,164 NEW levels in team picks! » and
      the four menus open in LittleBigPlanet 2; Team Picks, Newest Levels,
      Adventures and My Moon (the moon list's level 56) in LittleBigPlanet 3,
      with Dive In greyed out.
    - One level played per game: « Running Tutorial: Downtown Run (v2.2) »
      (`enterLevel` and `play` answered 200), « Survival Challenge - Plasma
      Dome » under four pads, and « Swingbop Jive » of Return to Carnivalia
      (48544656, the largest closure) with four pads linked, without a crash:
      137 distinct resources asked, all 200, all in its closure of 2,935.
    - `rpcn.yml` as the adapter writes it (600, NPID and derived password in
      quotes, `Hosts: "nel3ab|10.213.62.12"`) is accepted, and was removed
      after each game, crashes included. Each online room applied both patch
      entries.
    - Both guard lines: « Correctif » on a lab twin whose patch digest was
      changed; the « RPCN » failure on a refused login (a2, a3) and without a
      route (n1, n2).
    - Two rooms online at once with two accounts, from 03:31 to 03:46 UTC. A
      numbered save `-s2` online with its person's account (RPCN login).
    - Offline by each condition, with its reason in the journal and no account
      name or password: no account (3, the template copied anyway), no `lbp`
      key (2), services stopped and so no network (4, the `rpcn.yml` and patch
      of an earlier start removed), no route (n4: the guard writes the
      failure, and the room plays offline). An offline game shows « Failed to
      sign in », without a crash.
    - Services stopped while a room plays: `arreter` exits 0 with its dump,
      the game network stays because Docker refuses, and the room loses RPCN.
      A room started then (y1) failed to reach RPCN in 3.07 s, with no
      two-minute block.
    - Read-only: a player's publication from LittleBigPlanet 3's moon got 401
      on `/lbp/startPublish`, and the game said « There was a problem
      publishing your level. Please try again later. ». After all the rooms,
      `archive` and a person get 401 on `startPublish`, `publish`, a heart and
      a comment; the count stays 2,521 and every role 0. The twin: the same
      token reads (200), and a request without a token gets 403. Levels still
      play.
    - Orphans: a room's adapter killed by SIGKILL left its three containers.
      The room's next start wrote `orphelins_arretes` (engine 1.95 s, porter
      0.157 s, pads 0.24 s), and the profile took the `pret_en_attente` path.
    - D80 kept 20 copies in a slot that had 11 starts.
    - Start times to the pod, one LittleBigPlanet 1 slot, a press every 3 s,
      alternating: online 23.4 s (t1, t2, x1); services stopped 47.4 s (h1,
      which compiled 51 modules) then 20.4 s (h2). The counter-reading
      corrected the report's « 20.4 s for all »: an image-similarity threshold
      of 0.8 had accepted an empty pod as the online starts' arrival.
- **The account lock** (second lab, B1 to B4), as point 5 says: the second
  room of the same person offline by condition 5 (d1, e1); a new room online
  once the first stopped normally (B2); in `/proc/locks`, the lock held by
  the room script's process only, its `docker wait` and `docker exec`
  children holding no account descriptor (B3); then B4, and the same room's
  next start (h1) stopping the orphans, RPCN receiving `Terminate`, and h1
  logging in.
- **The guard** (second lab, C1, C2 and C4), as point 7 says. C4: in a real
  room, the « Correctif » line came at 60.0 s; the « Shader Mode » line and
  the 300 s « RPCN » line were seen on the host only.
- **Measurements**, 60 s windows read in the cgroups. Jellyfin transcoded in
  none of the 2,350 checks of the rooms part.

  | Window | Machine idle (median) | Refresh | PostgreSQL | RPCN |
  |---|---|---|---|---|
  | Rest, no room | 97.5 % | 0.18 % of a core, 173.7 MiB | 0.12 %, 37.6 MiB | 0.00 %, 18.9 MiB |
  | One LittleBigPlanet 1 game | 65.4 % | 0.28 %, 185.5 MiB | 0.23 %, 42.6 MiB | 0.00 %, 6.7 MiB |
  | Two games, a LittleBigPlanet 3 adventure and a LittleBigPlanet 2 level | 16.7 % | 0.63 %, 225.4 MiB (peak 239.3) | 0.49 %, 42.0 MiB | 0.01 %, 16.0 MiB |

Defects found, and what became of them:

| Defect | Seen in | Fix | Fix seen working |
|---|---|---|---|
| A Refresh command line (an account creation) stops the background worker of the unit's Refresh: cleanup, statistics, Cool Levels, end of punishments | first lab, server | 43b62d8: a sync that ran the command line restarts Refresh | second lab, A1 to A3 |
| The same person in two rooms: RPCN refuses the second login, then RPCS3 dies on « Yes », 2 times out of 2 | first lab, rooms (a2, a3) | 38a9698: condition 5, the account's `flock` | second lab, d1 and e1 |
| The same case after a SIGKILL of the room script: the lock is released, the orphan engine stays logged in, and the crash comes back, 1 time out of 1 | second lab, B4 | 02d81bd and 88e6cd2: the account's label on the porter, read by condition 5 | third lab, twice (u2, v2) |
| The guard missed « Connection to RPCN Failed! », and its 60 s were too short for a first start, whose login came up to 3:08 after the start | first lab, rooms (y1, a1, b1) | eb99e08: the pattern, and 300 s for RPCN | second lab, C1 and C2 |
| A silent RPCN freezes RPCS3, and the room dies without naming RPCN | second lab, C3 | none in the engine; `rpcs3.sh`'s comment (a1e740f) | « Not proven » above |
| Trusted and Curator given when nothing remained to do | first lab, server | b397519 | third lab, item 5 |
| The roles' journal line knew exit 1 or 139, and the command line exited 125 | first lab, server | b397519: `SENS_DU_CODE` | tests |
| Folders created at the process mask, 775 | first lab, both parts | 2a02b22 | third lab, items 1 and 2 |
| The first account pass at 23 people estimated near the 300 s | first lab, server (an estimate) | 929ded9: 600 s, and 1,260 s for the unit's start | not measured |
| The import's first Refresh command line ran before the unit check, and nothing kept the unit from starting during the import | the review after the first lab | 291682d | third lab, items 3 and 4 |
| An `outils.json` of an earlier version blocks `preparer` and the tools without saying why | second lab | 9bb52ca: the refusal names the keys and the remedy | third lab, item 1 |
| A successful restart's output was lost from the journal | second lab | 4789bd2 | third lab, item 7 |
| `import-arreter`'s message blamed a porter while Refresh and RPCN were attached | second lab | 8f1cd59 | third lab, item 7 |
| `import-arreter` with the unit up tried to remove the unit's network, its message called the normal state a fault, and Docker's text cut it in two lines | third lab, item 7 | e2a0ca5: the network kept while the unit runs, Docker's text on one line | tests (two mutants red) |
| The comment of condition 5 said `room_held` stops the room's own orphan before the decision | third lab | e2a0ca5: the filter on the room's root, named | comment |

The other findings stay under « Not proven » above.

**Deployment.** The owner's steps, after the third lab's report and their go.
They follow the code at e2a0ca5; the final labs ran the same commands in
their own home. Never `deploy/mettre-en-service.sh`: it installs other units
and the Caddyfile and restarts the lobby, the black box and Caddy, and
restarting Caddy cuts the players' connections.

1. Read the final labs' reports: `final/rapport.md` first, which brings the
   parts together, then the third lab's `final/ter/rapport.md`. Read
   `moteurs/rpcs3/lbp/lune-lbp3.md` too, the 61 moon levels (it holds horror
   titles; rank 9 is « Five Nights At Freddy's »). Give the go.
2. Run the full `just` on the branch. Then, while no room container runs, in
   `~/nel3ab-retro`: `git merge --ff-only chantier/atelier-lbp`, and read
   `main`'s CI down to `porte`. Nothing to build or restart: each room reads
   its script and modules at every start, and the lobby and worker do not
   change. Until step 8, every LittleBigPlanet room stays offline (condition
   2) and writes one more line in the worker's journal.
3. From the main tree (the commands written into `outils.json` name the tree
   the preparation runs from):

   ```
   cd ~/nel3ab-retro
   LABO=~/nel3ab-labo/playstation/essais/lbp-niveaux
   /usr/bin/python3 -B -m moteurs.rpcs3.lbp.preparer \
       --rpcn "$LABO/serveur/sources/rpcn-1.12.1/rpcn-linux.tar.gz" \
       --correctif-labo "$LABO/serveur/patch/imported_patch.yml" \
       --config-correctif "$LABO/serveur/patch/patch_config-actif.yml" \
       --magasin "$LABO/selection-5000/ressources" \
       --index "$LABO/selection-5000/index/ressources.jsonl"
   ```

   A missing image is named with the `docker pull` to run. An `outils.json`
   or `lbp.json` written by an earlier version is refused (10), with the
   keys that differ: remove that file, then rerun. The first lab took 36.9 s,
   with a warm cache.
4. The import, with the unit not installed, or stopped. While the unit's
   services run, it refuses (10) before any Refresh command line and any
   container, and says so.

   ```
   mkdir -m 700 ~/.local/share/nel3ab/lbp/import
   /usr/bin/python3 -B -m moteurs.rpcs3.lbp.importer planifier \
       --selection "$LABO/selection-5000/selection-retenue.json" \
       --recu "$LABO/selection-5000/liste-retenue.json" \
       --archive "$LABO/base/archive/dry.db" \
       --magasin ~/.local/state/nel3ab/lbp/niveaux \
       --sortie ~/.local/share/nel3ab/lbp/import/plan.json
   /usr/bin/python3 -B -m moteurs.rpcs3.lbp.importer importer \
       --plan ~/.local/share/nel3ab/lbp/import/plan.json \
       --recu-import ~/.local/share/nel3ab/lbp/import/recu.json
   ```

   Exit 0 writes the receipt; 10 refused before any work; 11 stopped after
   work began (rerun the same command: it skips what is published). The
   first lab's full pass took 825.5 s, with 176 restarts of the import's own
   Refresh (2,459 publications, after a first pass cut at 75).
5. The templates, from the three source profiles the first lab copied and
   used. Their provenance is in `final/salles/preuves/sources-provenance.md`;
   the first lab built the three templates from them in 1.27 s.

   ```
   /usr/bin/python3 -B -m moteurs.rpcs3.lbp.modeles construire \
       --lune moteurs/rpcs3/lbp/lune-lbp3.json \
       --archive "$LABO/base/archive/dry.db" \
       --magasin ~/.local/state/nel3ab/lbp/niveaux \
       --sortie ~/.local/share/nel3ab/lbp/modeles \
       --source-lbp1 "$LABO/final/salles/sources/lbp1/BCES00141_USER1" \
       --source-lbp2 "$LABO/final/salles/sources/lbp2/BCES00850_USER1" \
       --source-lbp3 "$LABO/final/salles/sources/lbp3/BCES01663_USER1"
   ```

   Keep `final/salles/sources/`: the templates are rebuilt from it. On
   2026-12-07, after the templates were built, the owner had the three copies
   of the rooms' state deleted (49.7 GiB): their `journaux/` and
   `plantages/` folders and their `garde.json`, `exit.json` and
   `emulator.log` stay at their paths (175 files, 265 MiB), because the
   reports cite them. `final/` then held 4.3 GB, 3.6 GB of it the two
   prepared lab homes.
6. The unit, which needs sudo. Starting it creates the accounts, then
   restarts Refresh once if it created any:

   ```
   sudo install -m 644 deploy/nel3ab-lbp.service /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now nel3ab-lbp
   ```

   The first start creates an account for each person of the tailnet,
   estimated at about 250 s for 23 people (not measured). Then
   `systemctl status nel3ab-lbp` (exit 0, or 12 if the accounts or the
   Refresh restart failed: rerun `/usr/bin/python3 -B -m
   moteurs.rpcs3.lbp.comptes synchroniser` from `~/nel3ab-retro`) and
   `journalctl -u nel3ab-lbp`.
7. The check, with the unit up:

   ```
   /usr/bin/python3 -B -m moteurs.rpcs3.lbp.verifier \
       --plan ~/.local/share/nel3ab/lbp/import/plan.json \
       --sortie ~/.local/share/nel3ab/lbp/import/verification.json
   ```

8. Rooms online: add `"lbp": "lbp.json"` to `~/.config/nel3ab/ps3.json`. The
   three templates must exist first: with the key, a person without a profile
   is refused if a template is missing.
9. `just deploy-check`: the installed unit must match the repository. Then,
   in a later commit, remove `nel3ab-lbp.service` from
   `deploy/unites-optionnelles`, as the list asks once a name is installed.
10. A first evening, with the owner's own four-pad try of the adventures.

To go back: remove the `lbp` key, and every LittleBigPlanet room is offline
as before; `sudo systemctl disable --now nel3ab-lbp` stops the services and
writes a last dump. Not tried.

**Going live, 2026-12-07.** Each step above, run from `~/nel3ab-retro` on
`main`, in this order:

- Step 2: merged at 09:22:49 UTC and pushed. `main`'s CI went red on that
  push, in `supply-chain` only: two RustSec advisories published that night
  against `serde_json` 1.0.151 (RUSTSEC-2026-0649, RUSTSEC-2026-0650). The
  merge changed no file under `core/`, and the same `Cargo.lock` had been
  green at 01:31 UTC. `just audit` was red on `main` with those two
  identifiers and green with 1.0.157; Rust's format, lints, 608 tests and
  `gpu-test` passed with it (051dfae, merged at 09:39:41 UTC, CI green). The
  owner then had the worker rebuilt, with no room running and no service
  restarted (`cargo build --release -p nel3ab-worker`, 09:51 UTC): the
  binary changed from `79459b5d…` to `8f6961ec…`, carries `serde_json`
  1.0.157, and the next room start runs it.
- Step 3: `preparer`, exit 0 in 39.0 s; its 39 folders (with their parents)
  in 700, the secrets in 600, the store's 145,742 files copied.
- Step 4: the plan, 2,541 levels, SHA-256 `44ee045b…`, the same as the third
  lab's; the import, exit 0 in 807 s, 09:24:07 to 09:37:34 UTC, with no
  container left after it.
- Step 5: the three templates, exit 0; every file equal byte for byte to the
  third lab's templates, folders in 700.
- Step 6: the owner ran the three `sudo` lines. The unit started at
  09:40:29 and finished at 09:44:28 UTC (3 min 59 s, under the estimate of
  about 250 s), exit 0: 23 tailnet members, 23 accounts created, one wait
  of 137.5 s and three short ones for Refresh's `users/name` limit, then one
  Refresh restart after the 23 command lines. The account files are in 600.
- Step 7: `verifier.py`, `bon: true`: 2,534 levels present of 2,534, 25
  users (the 23 people, `archive` and `nel3ab-import`) all at role 0, and a
  token of each game sees 729, 2,156 and 2,521 levels.
- Step 8: `"lbp": "lbp.json"` added to `~/.config/nel3ab/ps3.json` at
  09:45:12 UTC, in mode 600; the previous file is kept beside it as
  `ps3.json.avant-lbp-2026-12-07`. The adapter's own readers then passed on
  the live files: `lbp.json`, the patch at its two digests, and the three
  templates against their manifests.
- Step 9: `deploy-check` green; `nel3ab-lbp.service` left
  `deploy/unites-optionnelles` in the next commit.

Not seen yet: a real room online. The first real evening is step 10.

#### Templates from untouched profiles, 2026-12-07 evening

At their first LittleBigPlanet 1 room, 14:23 UTC, the owner found Sackboy
already wearing hair. The template's source was a profile the 5 December
labs had played, which wore « Hulk's Hair » to prove the Marvel costumes
(`c-final/rapport.md:20`). The owner asked for a profile that nobody had
played, with the workshop still open, and chose, after the lab below, the
untouched LittleBigPlanet 1 profile with its introduction left to play.

**The lab** (`lbp-niveaux/vierges/rapport.md`, 14:49 to 16:15 UTC, and its
counter-reading `contre-lecture.md`). Each game ran offline from an empty
slot, without the `lbp` key, until it wrote its profile, touching nothing
else: LittleBigPlanet 1 wrote it at 130 s with no key pressed (the source is
the profile rewritten at the stop, 174 s, still at status 0);
LittleBigPlanet 2 at 491 s after one Cross; LittleBigPlanet 3 at 500 s
after two. `modeles.py construire` changed only the one field of Q6 in
each. What a first room then shows, offline, captures read:

- LittleBigPlanet 1 plays its introduction, about 9 minutes, which the
  pause menu cannot skip; then the pod opens every menu (Story, Bonus, Quick
  Play, Community, LittleBigStore, My Moon), Sackboy bare, and the game
  keeps status 4 when it rewrites the profile. Its twin without the change
  shows only Story.
- LittleBigPlanet 2 skips its introduction: the pod at 130 s, every menu
  open, Sackboy bare offline, 0x1fff kept. Online, against a lab server,
  Community listed its levels, but the Sackboys wore a dark head with a
  fringe. The lab account had served earlier labs and its avatar pointed at
  an old lab address; the cause is not established. Read the first real
  online LittleBigPlanet 2 room before saying Sackboy is bare online.
- LittleBigPlanet 3 has no tutorial, a presentation of about 60 s, then the
  moon with its 61 levels. Its menus are the same without the change: only
  the moon differs.
- A slot that already has a profile keeps it (`"profil": "deja_la"`): the
  owner's LittleBigPlanet 1 save keeps its hair. « Nouvelle partie » sends
  the slot to `history/` and the new template is copied; the lab replayed
  the worker's gesture by hand, not the worker itself.

**Installed** at 18:21 UTC, no room open, without sudo. The three templates
of 09:24 were moved, not deleted, to
`~/.local/share/nel3ab/lbp/modeles-avant-vierges-2026-12-07/`; then step 5
above ran with `--source-lbpN` pointing at `lbp-niveaux/vierges/sources/`
(digests in `vierges/preuves/sources-vierges.sha256`, checked first). The
log shows three `"etat": "construit"` lines; a template left in place would
have read `deja-la-verifie` and exit 0, so the lines are the proof. Each
template is equal byte for byte to the lab's verified one (manifests
`f284185e…`, `f2e3bad8…`, `85d630ff…`), files in 444, folders in 700,
`verifier_modele` passes, `deploy-check` green. Keep `vierges/sources/`:
the templates are rebuilt from it now, not from `final/salles/sources/`.

### D82: The local gate skips its Chrome proofs on a branch that touches nothing they read, and runs only their desk steps, 2026-12-07

The owner, 2026-12-07 around 08:15 UTC, after the LittleBigPlanet workshop's
gate: the whole `just` had taken 50 min 17 s (07:57:40 to 08:47:57 UTC),
about 5 min 30 s for everything but Chrome and about 44 min 45 s for the
nine Chrome proofs. The workshop, the engines and the black box touch none of
what those proofs read, and nobody plays on a phone or a tablet. Their
decision, for the local gate (`local`) only. CI runs the same jobs; its
`outils-test`, in `check`, gains this change's tests:

1. When a branch touches nothing the Chrome proofs read, the gate skips them,
   and says so, never silently.
2. No phone or tablet step in the gate, and no `planche-garde`: the mascot's
   animations no longer count. Keep what protects play on a PC: the desk
   steps; step 19 of `salle-telephone`, the built page served under the
   worker's real CSP, with its twin, the only proof of it (a broken policy
   breaks the page for everyone); and « Aïn never passes over the game
   picture » (`mascotte-hors-image` in `cadre-navigateur`).
3. Keep `switch-saves-test`, `switch-capture-test` and `abri-test`: a few
   seconds for the Switch saves, the Switch picture and sound transport, and
   the NAS copy.

**What the Chrome proofs read.** Read from each recipe, its driver and what
the driver imports, serves or spawns:

| proof | reads | evidence |
|---|---|---|
| `focus-navigateur`, `etats-navigateur` | the built page `core/crates/worker/src/page/index.html`; the drivers `focus.mjs`, `etats.mjs`, `etats-banc.mjs`, `port.mjs` | `justfile` (`--page ../../core/...`); `etats-banc.mjs:164` reads the page and the stream |
| `parcours-navigateur`, `reglage-navigateur`, `cadre-navigateur` | the built page; `consoles/consoles.json`; `parcours.mjs`, `reglage.mjs`, `cadre.mjs`, `parcours-banc.mjs`, `etats-banc.mjs` | `parcours-banc.mjs:47` reads the manifest; `reglage.mjs:23` imports `cadre.mjs` |
| `salle-telephone` | `front/` through Vite (`configFile: false`, root `front/`), which imports `consoles/consoles.json` and the lobby's fonts `control/nel3ab_control/api/routes/polices/`; the built page; `salle-telephone.session.ts` | `salle-telephone.mjs:121-129,316`, `front/src/lib/consoles.ts`, `front/src/index.css:53-85`; its CSP is a copy of `script_policy` (`core/crates/transport/src/browser/page.rs`), not a read |
| `manette-garde` | `front/` through Vite, `front/src/App.tsx` and `EtatSalle.tsx` as text, `manette-garde.entry.tsx` | `manette-garde.mjs:105-106,148-170` |
| `salon-navigateur` | the lobby's pages assembled by `uv run` in `control/` (`accueil`, `importer`, `profil`): 171 files traced, all in `control/` but `consoles/consoles.json`, among them `settings.py`, `worker.py`, `imports/`; `control/pyproject.toml` and `uv.lock` through `uv`; `front/public/favicon.png` | `salon-banc.mjs:25`; an `open` audit hook on the assembly, 2026-12-07; `salon.mjs:647` |
| `planche-garde` | `front/` through `front/vite.planche.config.ts`, and the fonts | `planche-ain.mjs:52-54` |
| all | their recipes in the `justfile`, `spikes/m3-browser-drive/` (`port.mjs`, `node_modules`), ffmpeg | the recipes; line numbers are those of this change |

None reads `docs/`, `moteurs/`, `docker/`, `deploy/`, `tools/`, `bench/`,
`.github/`, the other `spikes/` folders, `control/tests/` or the black box
(`control/nel3ab_control/boite_noire/`, `control/boite_noire.py`).

**Decision.**

1. **`tools/epreuves-navigateur.py` decides, safe by default.** It skips the
   proofs only if every file changed since `git merge-base HEAD main` is in
   `SURS`, the list above of what no proof reads. Changes count from the
   base to the work tree: commits, staged and unstaged changes, deletions,
   both paths of a rename, and untracked files git does not ignore. A path
   the list does not name runs the proofs, as does a change to the rule
   itself or to `spikes/m3-browser-drive/`. The `justfile` is read recipe by
   recipe, from `just --dump --dump-format json` of the base and of the work
   tree: it runs the proofs only when `navigateur-porte`, or a recipe it
   depends on to the end, changes its parameters, dependencies or body
   (the comment line above a recipe does not count), when `local` or
   `default` changes (they route through the rule, and are not in
   `navigateur-porte`'s closure: a branch that broke `local`'s switch would
   otherwise skip its own proofs), or when anything outside the recipes
   changes (variables, settings, `unexport`, aliases). If git, the base,
   either dump or the gate recipe cannot be read, the proofs run. **On
   `main` itself**, `git merge-base HEAD main` is HEAD, so commits would not
   count and a gate run there would read « 0 fichier(s) changé(s) » whatever
   they changed: the base there is taken against `origin/main`, unpushed
   commits count, and without `origin/main` the proofs run. `N3_EPREUVES=toutes` forces them; any other
   value stops the gate. Exit 0 runs, 3 skips, and any other exit stops the
   gate: a rule that failed skips nothing. The skip message names the base,
   the number of changed files and the command that forces the proofs.
2. **`local` calls the rule, then `navigateur-porte`.** The nine recipes left
   `local`'s dependencies. Its body runs the rule after every other recipe,
   and on exit 0 runs `just --timestamp navigateur-porte`, which depends on
   seven drivers, each with `--porte`. `manette-garde` (all of it the touch
   pad at seven phone and tablet sizes) and `planche-garde` (all of it the
   mascot) left the gate whole.
3. **Each step carries its kind, in its driver.** Beside its steps, each
   driver of the gate writes a `SORTES` table: `bureau` (the gate runs it,
   including a desk step that also measures a phone beside the desk),
   `partout` (held in hand, but what it guards holds for every player: in
   the gate), `tenu` (phone, tablet, touch), `ain` (a mascot scene), and
   `mesure` (run only by name, `just cadre-mesure`). `porte.mjs`
   (`etapesChoisies`) refuses to start a driver whose table misses a step,
   names a step that no longer exists, or holds an unknown kind: a step
   added later cannot leave the gate by being forgotten. `salle-telephone`,
   whose steps are blocks guarded by `part(name)`, refuses an unknown part
   name, and its end refuses a kind that no part asked for. Without an
   option a driver runs every step as before; `--porte` runs the gate's,
   `--hors-porte` the others, `--lister` prints each step's kind.
4. **`just navigateur-hors-porte`** runs what the gate no longer runs: each
   driver with `--hors-porte`, then `manette-garde` and `planche-garde`. Run
   it when a change touches the phone, the tablet or the mascot.

**Steps left out of the gate**, by driver (every other step stays):

- `focus-navigateur`: `telephone`, `tablette`, `connexion-telephone`.
- `etats-navigateur`: `chargement-paysage`, `lien-qui-cale`,
  `arrivee-courte`, `ouverture-tablette`.
- `parcours-navigateur`: `ancres-start-cachees`, `preparation-telephone`,
  `cibles-tactiles` (held); `ancres-start`, `avant-salle-ain` (mascot).
- `reglage-navigateur`: `place-tenu`, `feuille-reglage`.
- `cadre-navigateur`: `tenu-rien-sur-image`, `etiquette-manette`,
  `etiquette-travers`, `manette-branchee`, `manette-vraie`,
  `feuille-curseur`, `feuille-clip` (held); `repos-attention`,
  `ain-immobile`, `maison-en-vue`, `ain-pose-cle` (mascot). Kept as
  `partout`: `mascotte-hors-image`. Kept as `bureau`: `ain-mise-en-page`,
  which holds the same promise at desk sizes after Ctrl enlarges the
  picture (its red page left the bubble on the enlarged picture).
- `salon-navigateur`: `sans-defilement-320`, `carnet-320`, `rayon` (held); `ain-logo`, `attention`, `depot-scene`,
  `demo`, `depot-glisse`, `carnet-range` (mascot).
- `salle-telephone`: the parts `salle`, `plein-ecran`, `liaison`, `voile`,
  `arrivee-telephone`, `pastille`, `entree`, `touches`, `menu-etroit`,
  `menu-etiquette`, `chargement`, `spectateur`, `demande`. Kept: `theme`
  (step 19, `partout`), `pc`, `toujours`, `ctrl`, `places-sous-image`,
  `arrivee`, `clic-court`, and the guard's own twins, which open the page
  before any part.
- `manette-garde` and `planche-garde`: whole.

**Three steps read at a phone size stay in the gate, as `partout`.** The
first version left them out with the phone; the review of the same day
found that each is the only proof of something the desk also shows:
`arrivee-refusee` (« La salle 1 ne répond pas. » on a refused arrival, and
the curtain's two exits), `entete` (the lobby header's links on its three
pages, « Tu es Nour » without an address, and its anonymous and rightless
twins: the defect of 5fae6b0) and `places` (the links of the lobby's free
seats). They take a few seconds (`arrivee-refusee` 5.7 s). The decision was
to drop the phone, not what the desk shows. `lien-qui-cale` stays out:
`offre-agrandie`, at a desk size, watches the same stalling link, the offer
and its « proposé ». `ancres-start` runs at 1440 × 900 but stays out with
the mascot: its defect, an anchor on the picture, makes the planner refuse
the scene, which falls back; « Aïn never on the picture » stays held by that
refusal and by `mascotte-hors-image`.

**The cut is by step, not by size.** A desk step that also measures a phone
keeps that size under `--porte`: `mascotte-hors-image` (three of its seven
cases), the `arrivee` part of `salle-telephone` (three of six),
`menu-en-colonne`, `jeux-par-console`, `fiche-lancer` and `une-seule-forme`
in `focus-navigateur`. A defect seen only on a phone there still turns the
gate red. Cutting those sizes would save time and was not done: each twin
would need rereading.

**Proof.**

- `tools/test_epreuves_navigateur.py`, in `outils-test` and therefore in
  `check` and CI: 49 tests on throwaway git repositories with a `main` and a
  work branch, the real `git` and the real `just`. Each skip has its twin that
  runs: a docs commit skips and a page commit runs; every safe corner skips
  and every read corner runs (page, built page, consoles, lobby settings,
  drivers, the rule itself); an unknown path, `docsx/`, a deletion, both
  paths of a rename; uncommitted, staged and untracked files, an ignored file
  that does not count; in the `justfile`, a recipe outside the proofs skips,
  a proof's body, a dependency of a proof, the gate's list, a proof's
  argument, a variable, a missing gate recipe, an unreadable or deleted
  `justfile` run, and a comment line above a proof skips; the forcing
  variable, an unknown value refused with exit 2; no `main` runs. After the
  review: `local`'s body, `default` and an `unexport` run, and a dependency
  of `local` outside the proofs skips; on `main` with an `origin/main`, a
  page commit runs and a docs commit skips with a message naming
  `origin/main`, and without `origin/main` the proofs run.
- **The switch itself.** `local`'s body, cut from the real `justfile`, runs
  under the real `just` in a throwaway repository with the real rule and a
  `navigateur-porte` that leaves a mark: a page change leaves it, a docs
  change does not and prints `ÉPREUVES CHROME SAUTÉES`, and a failed rule
  stops the gate without it. The first test only read `local`'s text, and
  the review's two mutants (a `case` that skips on 0 as on 3; the rule
  commented out and `decision=3`) stayed green on it.
- The safe list against the real tree, at every `check`: the lobby's three
  pages assembled under an `open` audit hook open nothing in `SURS` (the hook
  must see `accueil.html` and `consoles/consoles.json`, and its twin opens a
  file of `docs/` and is caught); every relative path written in `front/` and
  `spikes/m3-browser-drive/` leads outside `SURS` (its twin, a driver that
  names `../../docs/…`, is caught, and so is `../../docs` written without its
  slash). The real `justfile`: `navigateur-porte` depends on exactly the
  seven recipes, each with `--porte`, each running its driver, and no Chrome
  proof is a dependency of `local`. What the owner kept is pinned:
  `theme` in `salle-telephone.mjs` and `mascotte-hors-image` in `cadre.mjs`
  carry a kind that `porte.mjs` launches, read from the tables themselves.
- Twenty named mutants of the rule, each applied in place and restored, each
  red on its named test: untracked files ignored; an unknown path safe; a
  prefix without its slash; the `justfile` always safe; always read;
  the forcing variable ignored; commits only (no work tree); direct
  dependencies only; the drivers safe; the doc comment counted; variables
  ignored; the black box read; the rule itself safe; an undecided rule that
  skips; the base `justfile` ignored; a missing gate recipe accepted; a
  deleted `justfile` that crashes; `consoles/`, the lobby's settings, the
  lobby's fonts made safe (these three also red in the safe-list tests).
  Eleven more after the review, each red on its named test: the review's two
  mutants of `local`'s switch; `theme` tagged `tenu`; `mascotte-hors-image`
  tagged `ain`; `partout` no longer launched; `salle-telephone` and
  `cadre-navigateur` removed from `navigateur-porte`; the base taken against
  `main` on `main`; `local` and `default` not compared; `unexport` ignored;
  a directory without its slash not seen; an empty `--porte` accepted.
- `spikes/m3-browser-drive/porte-test.mjs` (`node --test`, in `outils-test`):
  14 tests of the step choice, each choice with its twin, and the refusals of
  a step without a kind, a kind without a step, an unknown kind, combined
  options, an unknown named step, and a `--porte` that chooses nothing (a
  driver counts its results against its chosen steps, 0 against 0, and
  would have passed green); `--porte` prints how many steps it left out.
- The `-rouge` recipes name 382 steps; each still exists in its driver
  (read from the drivers' step tables). No step was added, removed or
  renamed. Every driver changed how it picks its steps, so two negative
  controls ran with the new code, `reglage-navigateur-rouge` and
  `salon-navigateur-rouge`: every step still fails on its named defect.
  After the review the five others ran too, one by one, 13:07:54 to
  13:41:32 UTC, each green on « rouge comme attendu » with nothing missing
  and no precondition: `focus-navigateur-rouge` (9 pages),
  `etats-navigateur-rouge` (15), `parcours-navigateur-rouge` (20),
  `cadre-navigateur-rouge` (14) and `mascotte-navigateur-rouge` (2).
- Each driver run with `--lister` accepts its table (36, 38, 37, 11, 22 and
  23 desk steps in `focus`, `etats`, `parcours`, `reglage`, `cadre` and
  `salon`, six desk parts and `theme` in `salle-telephone`). A tag removed
  from `reglage.mjs` stops it at start (« l'étape place-tenu n'a pas de
  sorte »), and a part renamed in `salle-telephone.mjs` stops it too.
- `just navigateur-hors-porte`, once, green, 11:56:42 to 12:12:38 UTC
  (15 min 56 s): the 37 steps left out of the six step drivers, the 13 held
  parts of `salle-telephone`, `manette-garde` and `planche-garde`.

**Measured.**

One run of each, not alternated: a trend, not a comparison.

- **Before**, the owner's gate on the workshop branch, 07:57:40 to 08:47:57
  UTC: 50 min 17 s, about 5 min 30 s outside Chrome and 44 min 45 s for the
  nine Chrome proofs. Their time per recipe was not known; it was taken on
  `main` (1e16a3c) from 09:59:29 to 10:45:13 UTC, the nine recipes one after
  the other: `focus-navigateur` 212 s, `etats-navigateur` 933 s,
  `parcours-navigateur` 118 s, `salle-telephone` 399 s, `manette-garde`
  42 s, `reglage-navigateur` 66 s, `salon-navigateur` 84 s,
  `cadre-navigateur` 654 s, `planche-garde` 235 s: 45 min 43 s. A LaTabdhir
  CI run (47802011287, 10:37:33 to 11:12 UTC, on this machine's runner)
  overlapped `cadre-navigateur` and `planche-garde`; `cadre-navigateur`'s
  desk steps took 317 s there and 315 s in the run below.
- **After**, `just --timestamp local` on this branch, 11:12:42 to 11:46:48
  UTC, green: **34 min 6 s**. Outside Chrome, 4 min 38 s with a warm Rust
  cache: `check` 190 s (`moteurs-test` 68 s, `front-test` 39 s, `control`
  33 s, `test` 18 s, `salles-dore` 14 s, `outils-test` 7 s), `gpu-test`
  1 s, `clip-audio-test` 4 s, `switch-saves-test` 1 s,
  `switch-capture-test` 19 s, `xbox360-test` 6 s, `playstation-test` 38 s,
  `abri-test` 17 s, `deploy-check` 2 s, the rule under 1 s. The Chrome proofs,
  **29 min 28 s**: `focus-navigateur` 184 s, `etats-navigateur` 707 s,
  `parcours-navigateur` 108 s, `salle-telephone` 157 s, `reglage-navigateur`
  52 s, `salon-navigateur` 50 s, `cadre-navigateur` 510 s. A watcher read the
  machine every 10 s: no room, Jellyfin's transcoder running throughout,
  load at most 9.1 (during `front-test`), and one LaTabdhir CI run (11:20:31
  to 11:21:41) during the first minute of `etats-navigateur`, with the
  processor's pressure under 1 %.
- **After the review**, with its fixes and the three steps back as
  `partout`, `just --timestamp local` again on this branch (25d1af6),
  12:33:33 to 13:07:38 UTC, green: **34 min 5 s**. Outside Chrome 4 min
  32 s; the Chrome proofs 29 min 33 s: `focus-navigateur` 183 s,
  `etats-navigateur` 712 s, `parcours-navigateur` 108 s, `salle-telephone`
  157 s, `reglage-navigateur` 52 s, `salon-navigateur` 51 s,
  `cadre-navigateur` 510 s. No room ran; Jellyfin's transcoder ran
  throughout. Each driver printed its count (`porte : 39 étape(s)
  lancée(s), 4 laissée(s)` for `etats-navigateur`, 25 and 9 for
  `salon-navigateur`).
- Four steps make a third of what is left: `offre-agrandie` 202 s and
  `gel-sans-proposition` 68 s (both wait for the lighter-picture offer),
  `mascotte-hors-image` 195 s, and the `arrivee` part of `salle-telephone`
  113 s.
- **Skipped**, on a branch that touches nothing the proofs read, the gate is
  the part outside Chrome: about 4 min 40 s with a warm cache. In a throwaway clone of
  the repository whose own `main` was this branch (20550dd), one commit that
  changed `docs/abri.md` alone: the rule printed `ÉPREUVES CHROME SAUTÉES : 1
  fichier(s) changé(s) depuis la base 20550dd21e12`, exit 3, and
  `just --timestamp local` ran green in 5 min 7 s (11:48:14 to 11:53:21 UTC),
  with no Chrome proof in its log. With `N3_EPREUVES=toutes` the same rule
  printed `forcées` and exit 0. A first try of that proof ran the proofs,
  rightly: the link `spikes/m3-browser-drive/node_modules`, which a fresh
  clone does not ignore (the main repository excludes it in
  `.git/info/exclude`), was an untracked file of a read folder.
- A first attempt of the run above, from 10:47:45, was withdrawn: the same
  LaTabdhir run's Flutter tests took the machine to a load of 17.8, and two
  `marge.test.ts` simulations passed Vitest's 5 s limit (5.2 and 8.3 s).
  The page was not changed by this branch; the run was taken again once that
  CI run had ended.

**Not proven.**

- The safe list holds for the drivers and recipes of 2026-12-07. Its tests
  trace the lobby's assembly and the relative paths written in `front/` and
  the drivers; they do not trace what Chrome, Vite or `uv` open at run time,
  nor a path a driver would build from an absolute name or a variable. A new
  driver, or one that starts reading a new folder, needs its line checked.
- `core/` stays read as a whole, though the proofs read only the built page:
  a Rust-only branch runs them. The CSP step checks a copy of the worker's
  policy (`politiqueDe` in `salle-telephone.mjs`), not `page.rs` itself; a
  policy change runs the proofs (it is in `core/`), but the copy must still
  be changed by hand.
- Mixed steps keep their phone views (above). `mascotte-hors-image`, the
  longest step kept (195 s on `main`), plays its 16 scenes in seven cases,
  three of them phone sizes; cutting those under `--porte` was not done, nor
  measured.
- The skip proof ran in a throwaway clone whose own `main` was this branch:
  a worktree shares `main` with the real repository, which this change must
  not move.

**Merged** into `main` by fast-forward at 82c83be, around 13:50 UTC on
2026-12-07, on the owner's go, with no room running.

### D83: « ma sauvegarde » is offered from the lobby's list of the person's saves, and the lobby refuses a resume with no save, 2026-12-07

The owner, 2026-12-07, word for word: « Je viens de voir que pour les jeux,
on peut choisir "ma sauvegarde" alors qu'on a pas de sauvegarde et "ma
sauvegarde" si on en a pas devrait être différente car genre ça devrait
afficher qu'on a pas de sauvegarde et si on en a plusieurs, ça devrait
afficher la liste des sauvegardes ».

**What was there** (`main` 60f43c3). `launchPicks(personal, unlocked)`
(`front/src/lib/saves.ts`) offered « ma sauvegarde » (code 2) to every known
identity, and `RubriqueJeux.tsx` called it with `login !== null`: the page
never asked whether a save existed. Chosen without one, code 2 reaches
`personal::begin` (`core/crates/emulator/src/personal.rs`), which creates an
empty folder when no new game is requested: a new game, without saying so.
The lobby already knew: `GET /api/me/sauvegardes` returns one `Emplacement`
per game, with `cle` added (D19) « pour qu'une page sache si « ma
sauvegarde » existe pour le jeu qu'elle montre », and no room page called it.

Today a person has **at most one** save per game: « nouvelle partie » moves
the old one into `history/`, which no room shows. Several named saves per
game is a separate, larger change (`~/nel3ab-labo/sauvegardes-multiples/
proposition.md`, waiting for the owner's answers); this decision does not
make it, but its data path is a list per game, not a boolean.

**Decision.**

1. **The card reads the lobby's list.** `useLectureDesSauvegardes`
   (`components/menu/crochets.ts`) reads `/api/me/sauvegardes` beside
   `/saves` and the identity, when a game card can open, under the same read
   key plus the login: a list read before the identity arrived, or for
   another one, does not count for this one. It is re-read whenever the
   others are (each opening of the menu, each card of the idle shelf). It
   is read only with a known identity (the lobby answers 401 without one).
   `readMine` (`lib/saves.ts`) bounds it at 5 s (`LISTE_DELAI_MS`): a list
   that never answered left the card grey for good. The card asks for the
   **strict** list, `GET /api/me/sauvegardes?strict=1` (`MA_LISTE`, added
   after the review below): there the lobby answers 503, with a detail that
   names the consoles, when it cannot vouch for the list, that is when it
   does not read the save root of a console the freshest catalogue has games
   of (its adapter configuration missing, unreadable, or naming a relative
   `state`; a root that exists and does not open), or when no room has a
   readable catalogue (`sauvegardes.liste_incomplete`). Since the second
   review the lobby also writes that detail into its journal, as a WARNING
   (`api/routes/profil.py`): the page does not show it. `trouver` skips such
   a root without a word, which the carnet can live with: it shows what it
   finds. The card cannot: it would read « no save » of a game that has one.
   The carnet (`/profil`) and the route without `strict` do not change. A
   root that does not exist yet is a console where nobody has a save (the
   adapter creates it on the first launch), not an unreadable one; that
   choice is also the strict list's limit (Not proven). One
   console the lobby cannot read mutes the line for every game, Dolphin
   ones included: the cost of a lobby misconfigured against its workers,
   which the note says on every card.
2. **A game is linked to a save by its key.** The page's `Game.key` is the
   worker's `rom.file`, the file name it publishes in `/roms` (D23). The
   lobby's key comes from the freshest `catalogue.json`, written by the same
   scan with the same field, and from the play journal. For GameCube and
   Wii the worker's folder is `<personal_save_root>/<saves::key(file)>/
   joueur-…` (`main.rs`), and the lobby maps the folder back through
   `cle(key)`, the same cleaning held by the shared vectors. For an adapter
   console the folder is `<state>/<registered title>/joueur-…`, and the
   lobby maps it back through `(console, title_id)`. Both maps kept only the
   **last** key reaching a folder: two files of one Switch title, or two file
   names that clean alike, lead the worker to the same folder, and the card
   of the other would have said « no save », with « nouvelle partie » ready
   to move the real one into `history/`. A new field, `Emplacement.cles`,
   lists every key that leads to that folder; `cle` keeps its old meaning.
   The page files each save under each of its `cles`, or under `cle` from a
   lobby that does not send `cles`. A malformed entry rejects the whole list
   (`emplacementLu`), rather than keeping half and saying « no save » of a
   game that has one. **A key is not enough** (review below): the carnet's
   catalogue adds the journal's games, so an old GameCube launch of
   `Game.iso` puts `Game.iso` in the `cles` of the Dolphin save `game-iso`,
   even when `Game.iso` is today a registered PS2 disc. The page therefore
   links a save to a game by its key **and** the folder its console uses,
   `familleDeSauvegarde` (`lib/consoles.ts`): the engine's root for an
   internal console (GameCube and Wii share Dolphin's, so a save the lobby
   calls Wii is the GameCube disc's when a key leads there), the console
   itself for an adapter console. The lobby files its saves the same way
   (`Trouvee.famille`, `presence`). `Emplacement.console.code` and the page's
   `Game.console` are the same codes, the manifest's; comparing them
   directly would have broken the GameCube and Wii case, since the lobby
   names a Dolphin save after the last game that reaches its folder.
3. **What the card shows**, identity known (`launchPicks(perso, unlocked,
   now)`, `MA_SAUVEGARDE` in `lib/mots.ts`):
   - the list has a save of this game: « ma sauvegarde », choosable, with
     « ta progression, écrite hier soir » (`moment`, the device's clock), or
     « ta progression, encore vide : le jeu n'y a rien écrit » when its
     `derniere_ecriture` is null, or « ta progression, sans date d'écriture
     lisible » for a date that does not parse; a date ahead of the device's
     clock is said by its day;
   - the list has none: the line stays, greyed, « pas encore de sauvegarde
     de ce jeu : « nouvelle partie » la crée ». `Choix.disabled` renders a
     disabled radio (`Fiche.tsx`, `data-indisponible`), whose label carries
     the reason a screen reader reads; the keyboard's arrows skip it
     natively, the menu's pad skips `:disabled` (`Menu.tsx`), the card never
     opens checked on it (`premierChoix`), and `onAgir` refuses it;
   - the list does not answer, in time or as a list, or the lobby refuses
     the strict list: no line, and under the choices « Tes sauvegardes ne
     se lisent pas pour l'instant : « ma sauvegarde » n'est pas proposée. ».
     The other choices stay;
   - the game has no key (a worker from before 2026-11-21): no line, and
     its own reason, « La salle ne donne pas le nom de fichier de ce jeu :
     « ma sauvegarde » ne peut pas s'y relier. » (`MA_SAUVEGARDE.sansCle`);
     until the review it said that the saves did not read, while the list
     had answered;
   - while the list is being read the card is busy, like `/saves` (B6a),
     and the line says « on regarde si tu as une sauvegarde de ce jeu »
     (`MA_SAUVEGARDE.lecture`): until the review it kept « ta progression,
     dans cette salle comme dans une autre », a promise made before the
     answer.
   « nouvelle partie » says « nouvelle partie pour ton compte ; la
   précédente reste conservée » only when the list has a save of this game;
   with none, « nouvelle partie pour ton compte »; when the page does not
   know (reading, mute, no key), « … ; si tu en avais une, elle reste
   conservée » (`NOUVELLE_PARTIE` in `lib/mots.ts`). Until the review the
   first sentence showed to every identity, written in `lib/saves.ts`.
   Without an identity nothing changes.
4. **The lobby refuses a resume with no save.** A page from before this
   change still offers code 2 to everyone. `begin` (`api/ws/handlers.py`)
   asks `reprise_refusee`: without an identity, « Sans compte reconnu, tu
   n'as pas de sauvegarde à toi. Choisis « nouvelle partie ». » (the worker
   would play the shared new game); otherwise `sauvegardes.presence`
   composes the path the worker will use and reads it with two `lstat`
   (a link is not a save, as in `trouver`), the title of an adapter console
   coming from the freshest catalogue by key and console. Absent: « Tu n'as
   pas encore de sauvegarde de ce jeu. Choisis « nouvelle partie » : elle la
   commence. ». The page shows the lobby's `error` as it is, in the menu's
   block or above the idle shelf (`preparationError`). A reading the lobby
   cannot judge, `inconnue` (no key, a title missing from the catalogue or of
   another console's shape, a console without a root, an unknown console),
   **lets the launch pass**: refusing it could refuse a real resume, and the
   worker keeps its behaviour of before. Not `trouver` or the carnet: they
   list every game and measure every save.
5. **An unlinked save** (`relie` false, `cle` null, `cles` empty): a save
   on disk whose game the lobby cannot find in the catalogue nor the
   journal. The page files it under no game. That is right when its game
   has left the library: the worker would resume it for no game of the
   room. It is wrong in one degraded case: when no room has a readable
   `catalogue.json` (or its title is unregistered), every save is unlinked,
   and every card would say « pas encore de sauvegarde » of games that have
   one. The lobby, which composes the worker's path directly, would still
   let a resume pass for Dolphin; for an adapter console it reads
   `inconnue` and lets it pass too. The carnet already shows such saves as
   « pas relié ». Since the review, the strict list refuses that case (no
   readable catalogue) and the card says the saves do not read; the carnet
   still lists such saves as « pas relié ».

**Review, 2026-12-07 evening.** An independent review of 082b80e (122d382
since the branch was rebased onto 32d6b82, below) found seven defects; each
is fixed above or below, or said not fixed.

1. (Medium) A console whose root the lobby does not read vanished from the
   list without a word, and the card greyed « ma sauvegarde » and advised
   « nouvelle partie » for a game whose save the worker would resume. Fixed
   by the strict list (point 1). The page treats the refusal as a mute
   list: no line, the note, the other choices.
2. (Low) A save was linked to a game by its key alone. Fixed: key and
   console folder (point 2).
3. (Low) Three guards no test held: `presence`'s `_dossier(jeu)`, the
   console in `reprise_refusee`'s title lookup, and the login in the read
   key of `useLectureDesSauvegardes`. Each has a test now (Proof).
4. (Low) Documentation: the `begin` mutant counted four red cases, there
   are five; `marge.test.ts` said the gate went red, it was the whole
   Vitest suite run by hand; the logbook used a pronoun for the owner.
5. (Low) A keyless game said the saves did not read. Fixed (point 3).
6. (Trifle) The line promised « ta progression » while the list was read.
   Fixed (point 3).
7. (Before this branch) « la précédente reste conservée » showed with no
   previous save, written outside `lib/mots.ts`. Fixed (point 3).

**Second review, 2026-12-07 night.** A second independent review, of
05cbcd5 (0dc9ccc since the rebase), found only low defects. Each is fixed
or said not fixed.

1. (Low) `_ouvrable`'s permission guard had no test. A Switch root in mode
   000 now answers 503 strict and `[]` without `strict`; its twin, the same
   root readable, gives the save to both. The test restores the mode in a
   `finally`, and first requires that the mode really refuses the read (as
   root it would refuse nothing, and prove nothing).
2. (Low) Documentation: the limit was written as « another existing
   folder ». It is wider: a lobby `state` naming an absolute path that does
   not exist answers `200 []` too. Written exactly in Not proven, with why
   the behaviour stays.
3. (Low) Documentation: the ship order said that a new page facing an old
   lobby « keeps the behaviour of 082b80e ». It does not, and it is worse
   there; corrected in Ship order, which also says why the order suffices
   and gives the steps.
4. (Low) Documentation: « 111 steps » counted four of the seven proofs;
   the seven passed 179 steps. The logbook's and the state page's « 22
   pages » were 22 runs over 18 distinct pages. Recounted in the logs,
   corrected below (Measured).
5. (Low) `trouver`'s two link guards, on the Dolphin game's folder
   (`_dossier(dolphin / jeu)`) and on an adapter title's folder
   (`_dossier(racine / titre)`), had no test. One test, a link in place of
   the game's folder for Dolphin and for Switch, each with its ordinary
   twin.
6. (Trifle) The 503's detail, the console the lobby does not read, was read
   by nobody. The lobby writes it into its journal (point 1); a test reads
   the record, its level, and that it names no address, nickname, print,
   personal folder or path, and its twin that a read root writes nothing.

The branch was also rebased onto `main` 32d6b82 (D81's templates, documents
only) the same night, with `git rebase main`. The logbook and state page
conflicted where both added an entry; both texts are kept, in date order.
The rebase renamed every commit of the branch: 082b80e is 122d382, and
`parcours-navigateur-rouge`, which read the first D83 page with
`git show 082b80e`, now reads it from 122d382, the same page byte for byte
(sha256 c2000728…). The old name still resolved in this repository, from
its reflog, but no branch or tag contains it, so a clone does not carry it. `tools/adr-numeros.py` is green; no work site holds D83 on
`main`.

**Proof.**

- Lobby, `control/tests/ws/test_lobby.py`
  (`test_ma_sauvegarde_sans_sauvegarde_est_refusee_par_le_salon`), through
  the real socket and the real control port, nine cases: Dolphin and Switch
  with a save launch code 2; without one, with only another game's save, or
  with only another person's save in this game's folder, refused with the
  reason and nothing reaches the worker, then « nouvelle partie » on the
  same page launches; without identity refused; a title missing from the
  catalogue and a keyless game let it pass; since the review,
  `test_le_titre_de_la_reprise_vient_de_la_console_du_jeu`: a catalogue can
  never hold one key twice (`catalogue.read_one` rejects it), but the
  freshest may come from another room, scanned after the file moved from
  the Switch folder to the Switch 2 one; the page's room still says Switch,
  both consoles have sixteen-digit titles, and read by key alone the Switch
  2 title composed a Switch path where the person has nothing: a real
  resume refused. `tests/test_sauvegardes.py` pins `presence` on ten inputs
  and a link in place of the save; since the review, a link in place of the
  GAME's folder (`<root>/<key>`), for Dolphin and Switch, with its ordinary
  twin.
  `tests/api/test_profil.py`: `cles` for a Switch title in two formats and
  two Dolphin names, the twins of another game and of an unlinked save; and
  `test_la_page_lit_la_reponse_du_vrai_salon` writes the real route's answer
  into `front/src/test/emplacements-salon.json`
  (`N3_EMPLACEMENTS_ECRIRE=1`) and fails when the file no longer matches;
  since the review it holds the `Game.iso` collision (a GameCube launch in
  the journal, a registered PS2 disc in the catalogue) and two files, one
  GameCube and one Wii, that clean alike. The strict list,
  `test_la_liste_stricte_*`: the reviewer's case (a Switch save on disk, the
  lobby's Switch configuration absent, not JSON, naming a relative `state`,
  or naming a file), 503 naming « Switch », and the same request without
  `strict` still `[]`; its twin with the root read, the save listed; a
  library of GameCube games only with no adapter configuration at all and
  no Dolphin root yet, 200; a file in place of the Dolphin root, « GameCube,
  Wii »; no catalogue, 503.
- Page, Vitest: `lib/saves.test.ts` serves that file to `readMine` (the two
  formats under both keys, the empty folder, another game with no save, the
  unlinked one under none, an older lobby without `cles`; a 401, a 502, a
  non-list, a malformed entry, an HTML page, a network error and the 5 s
  bound, each mute), and pins the three states, the notes and the no-identity
  case. Since the review: the strict address; the PS2 `Game.iso` gets no
  save while the GameCube one does; the Wii-named Dolphin save serves the
  GameCube disc, not a Switch 2 game of the same key; a 503 naming Switch
  is mute; an entry without a console code rejects the list; a keyless game
  is `sansCle`; the reading line and the three « nouvelle partie » notes. `components/menu/rubriques.test.tsx` pins `ficheDuJeu`.
  `components/menu/ma-sauvegarde.test.tsx` mounts the real chain, the hook,
  `ficheDuJeu`, `Rayonnage` and `Fiche`, with only `fetch` replaced. Fiche
  and Menu tests pin the disabled radio and the pad. Since the review, the
  chain test serves a lobby that behaves like the real one when it does not
  read the Switch root (503 with `strict`, the list without the save
  otherwise): Tennis's card shows no greyed line, no « nouvelle partie la
  crée », the note, and « nouvelle partie » in the conditional; its twin,
  the root read, offers the line. Another changes the identity without a
  reload: the list read for Alice no longer counts for Benoît. In the page
  the known identity changes only through a rename's answer (`useRename`,
  which carries the address the proxy gives at that moment), so the case is
  rare; the hook's rule holds anyway.
- Browser: `parcours.mjs fiche-ma-sauvegarde` (desk, in the gate): on Mario
  Kart Wii, which has no save, the greyed line says why, a real click at its
  hit-tested centre does not check it, five arrow presses never land on it,
  and « Lancer » sends `save: 0`; on Mario Party 4 the dated line is checked
  by a real click and sends `save: 2`; with the list mute, no line and the
  note. Red on the page of 60f43c3 (« « ma sauvegarde » se propose sans
  sauvegarde de ce jeu »), added to `parcours-navigateur-rouge`. Since the
  review, the bench's « sans-racine » state answers like a lobby that does
  not read the Dolphin root, and the step requires no line and the note on
  Mario Party 4's card. The page of 082b80e (122d382 since the rebase),
  which read the list without `strict`, is red there (« le salon ne lit
  pas la racine GameCube, et la fiche de Mario Party 4 grise « ma
  sauvegarde » »), and joined `parcours-navigateur-rouge`.
  `save-options.mjs` (real idle worker, four consoles) checks the line per
  console against the list it serves, and the mute case
  (`just save-options-test`, green).
- The drivers and benches changed, so their negative controls ran one by
  one after the gate, 16:48:17 to 17:23:44 UTC, each « rouge comme
  attendu » with nothing missing and no precondition:
  `parcours-navigateur-rouge` (21 runs over 17 distinct pages, the new
  page included, 2 min 7 s), `focus-navigateur-rouge` (9 pages, 1 min 57 s),
  `etats-navigateur-rouge` (15 runs over 14 pages, 15 min 50 s),
  `reglage-navigateur-rouge` (6, 1 min 4 s), `cadre-navigateur-rouge` (14
  red runs on 14 pages, and the guard's own green run on 03b21c0, 9 min
  17 s), `mascotte-navigateur-rouge` (2, 5 min 12 s); counted again in
  their logs at the second review, where the first text said « pages » of
  runs. `salon-navigateur-rouge` did not run: its bench and
  driver did not change. `just navigateur-hors-porte` did not run either,
  though `salle-telephone.mjs`'s held parts use its changed interception.
- The benches that give an identity (`etats-banc.mjs`, `parcours-banc.mjs`,
  `salle-telephone.mjs`, `save-options.mjs`) serve `/api/me/sauvegardes`;
  `sauvegardes-banc.mjs` builds each entry and stops the bench if its fields
  differ from the real lobby's file. The games of `etats-banc.mjs` gained
  their key, as every worker since 2026-11-21: without it they linked to
  nothing.
- Mutants, each applied in place and seen red on its named test, then
  restored. Lobby: `begin` without the check (five cases red, replayed
  after the review: the three GameCube refusals, the Switch refusal and
  `refus-compte`; the first text said four); the
  game's folder read instead of the person's; `inconnue` read as absent (the
  two pass cases red); no identity let through; `presence` without the
  title's shape; an unknown console read as Dolphin; a followed link; `cles`
  keeping the last key (Switch, Dolphin), keyed by title without console,
  or filled for an unlinked save. Page: the no-save line not disabled; a
  mute list offering the line; the game linked without its key; `cles`
  ignored; the list read without the login in the key and without the
  identity guard (the combined mutant: red; the login removed from the key
  alone, guard kept, stayed green until the review's identity-change
  test); the list never handed on; the card free while reading;
  `onAgir` launching a greyed pick; `Fiche` without `disabled`; the pad
  landing on it; the card opening on a greyed choice; no note; no 5 s
  bound; the identity ignored. Wiring in `App.tsx`, built into throwaway
  pages and run through `fiche-ma-sauvegarde`: the hook given `null` for
  the login, and `miennes: null` in `entreeJeux`, both red (« la fiche du
  jeu 2 reste grisée »). `save-options.mjs` red on a page whose no-save
  line is not disabled (line 229, the Wii fixture).
- Mutants of the review, each seen red, then restored. Lobby: the route
  ignoring `strict` (six of the eight strict tests); no catalogue read as
  complete (`test_la_liste_stricte_refuse_sans_bibliotheque`); a root that
  does not open read as readable (the file cases); every manifest console
  judged instead of the library's (seven red); a missing root read as
  unreadable (`…ne_juge_que_les_consoles_de_la_bibliotheque`); a `None`
  root skipped (the three configuration cases); `presence` without
  `_dossier(jeu)` (both link cases, `test_sauvegardes.py:232`); the title
  looked up by key alone (`test_le_titre_de_la_reprise_vient_de_la_console_du_jeu`,
  « Tu n'as pas encore de sauvegarde de ce jeu »). Page: the list read
  without `strict` (the address pin and the chain test, « expected <input
  id="ficheJeu-2"> to be null »); the console ignored (the collision and the
  Switch 2 twin); the console code compared as is (the GameCube and Wii
  test, and `rubriques.test.tsx`); a keyless game read as mute (two tests);
  the reading line's old promise; « la précédente » always; the login
  removed from the read key, guard kept (« expected false to be true » in
  the identity test); an entry without a console code accepted; the keyless
  note dropped.
- Mutants of the second review, each applied in place, seen red, then
  restored (`git diff` empty after each). `_ouvrable` reading
  `PermissionError` as openable (`except (FileNotFoundError,
  PermissionError): return True`): `[sans-droits]` red at
  `test_profil.py:1612`, « assert (200, []) == (503, 'le sal...i en ont
  une') », the only failure of `test_profil.py` and `test_sauvegardes.py`
  (1 failed, 105 passed). `trouver` without `_dossier(dolphin / jeu)`:
  `[dolphin]` red at `test_sauvegardes.py:266`, « assert [('dolphin',
  'melee-iso')] == [] », `[switch]` green. `trouver` without
  `_dossier(racine / titre)`: `[switch]` red at the same line, « assert
  [('switch', '...de00862a000')] == [] », `[dolphin]` green. The journal
  line removed: `test_le_refus_de_la_liste_stricte_est_ecrit_au_journal_du_salon`
  red at `test_profil.py:1637`, « assert [] == [(30, 'liste ... en ont
  une')] ».
- The limit of the second review's point 2, reproduced once in a throwaway
  lobby test (deleted after): a Switch save on disk, the lobby's `state`
  naming `<tmp>/nulle-part/etat-switch`, whose parent does not exist
  either: strict `200 []`; the same with an empty existing folder:
  `200 []`.

**Measured** (synthetic folders, never the machine's saves; a PS3 room ran
on the machine, `rpcs3` at 350 to 660 % of a core).

- `reprise_refusee`: 0.47 ms median for a Dolphin game, 6.2 ms for a Switch
  game (four catalogues of 200 games read, max 37 ms), over 50 runs.
- The route's disk work (`_assembler`, then `emplacements()`), 10 Dolphin
  saves, 10 Switch saves of 400 files and a journal of 5,000 lines: 43 to
  68 ms median over 20 runs. The card waits for it, beside `/saves`.
- The gate, `just --timestamp local` on this branch, three runs. The first
  (15:02:33 to 15:03:27 UTC), while the owner's PS3 room ran, stopped at
  `test`: `browser::controller::tests::a_seat_that_goes_quiet_shows_its_gap_and_no_other_seat_does`
  read a 120 ms silence as 119.87 ms (the server's thread dated the frame
  before the silence late). Alone it passed 30 times out of 30 under the
  same load; the transport crate's tests passed 9 times out of 10, the
  tenth on another timing test (`staying_counts_as_a_gesture_and_reaches_no_game`),
  with the processor's pressure at 56 to 77 %. This branch touches no Rust;
  those tests were not changed. The second (15:29:58 to 16:05:41), with two
  to four RPCS3 processes until about 15:58 (pressure 62 to 78 %), was green
  outside Chrome and through six proofs, `fiche-ma-sauvegarde` included, and
  stopped in `cadre-navigateur` on a precondition of `mascotte-hors-image`
  (« 375×548: la barre est montée »); that step alone, twice, once the rooms
  had stopped: green (196 s and 195.6 s). The third, **green**, 16:12:54 to
  16:47:43: **34 min 49 s**, 4 min 30 s outside Chrome, 30 min 19 s for the
  seven proofs (`focus-navigateur` 184 s, `etats-navigateur` 720 s,
  `parcours-navigateur` 123 s, `salle-telephone` 166 s,
  `reglage-navigateur` 54 s, `salon-navigateur` 55 s, `cadre-navigateur`
  517 s). No room ran, Jellyfin had no transcoder, and the processor's
  pressure stayed under 33 % (read every 30 s).
- After the review: `liste_incomplete`, the strict check, 0.037 ms median
  (max 0.070 ms) over 200 runs, eight consoles and a library of 400 games,
  throwaway folders. The gate, `just --timestamp local` on 6dd64d2 (before
  the rebase) with the documentation still unwritten, **green** at the first
  run, 18:09:31 to 18:43:51 UTC: **34 min 20 s**, 4 min 34 s outside
  Chrome, 29 min 46 s for the seven proofs (`focus-navigateur` 184 s, `etats-navigateur` 714 s,
  `parcours-navigateur` 112 s, `salle-telephone` 159 s,
  `reglage-navigateur` 53 s, `salon-navigateur` 52 s, `cadre-navigateur`
  512 s), **179 steps**, all green, none on a defect or a precondition:
  `focus-navigateur` 36 « passe », `etats-navigateur` 39 « ok »,
  `parcours-navigateur` 38, `salle-telephone` 7 parts, `reglage-navigateur`
  11, `salon-navigateur` 25 and `cadre-navigateur` 23, each equal to the
  « N étape(s) lancée(s) » line of its driver (the first text said « 111
  steps ok », the four drivers that write `"resultat":"ok"`). Jellyfin
  transcoded during the whole run (three `jellyfin-ffmpeg` processes); an
  RPCS3 process of another work site showed in 4 of 69 readings; the
  processor's pressure (`some`, 10 s) peaked at 35 % during the gate's own
  Vitest and stayed under 16 % in Chrome. `parcours-navigateur-rouge`,
  the only control whose driver changed, 18:44:15 to 18:46:35: 22 runs
  over 18 distinct pages (`main.html`, the page of 03b21c0, serves five
  runs), 50 steps on their named defect, each run « rouge comme attendu »,
  none missing, none on a precondition, the 082b80e page included (the
  logbook and the state page said « 22 pages »). `just save-options-test`:
  green.
- After the second review: the gate, `just --timestamp local` on d7b9195
  (the branch rebased, the lobby fixes and tests, the red control's new
  name; the documentation still unwritten), **green** at the first run,
  19:16:02 to 19:50:50 UTC: **34 min 48 s**, 4 min 51 s outside Chrome,
  29 min 57 s for the seven proofs (`focus-navigateur` 187 s,
  `etats-navigateur` 718 s, `parcours-navigateur` 112 s, `salle-telephone`
  158 s, `reglage-navigateur` 51 s, `salon-navigateur` 53 s,
  `cadre-navigateur` 518 s), 179 steps, all green (36, 39, 38, 7, 11, 25
  and 23, each equal to its driver's « lancée(s) » line), none on a defect
  or a precondition. The lobby's suite: 1,935 tests. Jellyfin did not
  transcode; an RPCS3 process showed in 3 of 70 readings. The processor's
  pressure (`some`, 10 s, read every 30 s) peaked at 49 % during the gate's
  own Vitest and stayed under 21 % in Chrome, except 37 % at 19:48 and 54
  to 56 % at 19:50, during `cadre-navigateur`'s last steps, which passed;
  at 19:51 the busiest processes were another work site's LittleBigPlanet
  server tests (`dotnet`, `postgres`). `parcours-navigateur-rouge`, run
  because its recipe now reads 122d382, 19:51:10 to 19:53:22: 22 runs over
  18 distinct pages, 50 steps on their named defect, each run « rouge comme
  attendu », none missing, none on a precondition; its `sans-strict.html`
  is c2000728…, the page of 082b80e. The other controls did not run: no
  driver or bench changed.

**Also.** `front/src/media/marge.test.ts`: its five replays of 2 × 120
simulated seconds took 5.3 to 6.2 s in the whole Vitest suite while the PS3
room ran (1.9 to 3.9 s alone), past Vitest's 5 s, and turned the suite red
twice out of two without a defect (D82 had met the same during a CI of
another project). They now have 30 s. The limit judges nothing: the
assertion is on the instant the page gives up.

**Not proven.**

- No real room, no real lobby and no real save were used: the lobby's
  tests use throwaway folders, the drivers simulated lobbies and the idle
  worker of `save-options`. The words were read in a browser, not by a
  player or a screen reader.
- The degraded case of point 5 (no readable catalogue) is reproduced in a
  lobby test since the review, not on the machine.
- The strict list vouches for the root that the lobby's own
  configuration names, not for the worker's. When that configuration names
  an absolute path other than the worker's, the strict list answers
  `200` without the save in two cases (the first text named only the
  first): the path is a folder the lobby can list, or **nothing exists at
  that path**, even its parent: `_ouvrable` reads `FileNotFoundError` as
  « nobody has played this console yet ». Both reproduced (Proof). Refused:
  a configuration that is missing, not JSON, or names a relative `state`; a
  root that is a file; a root the lobby may not list (mode 000). The
  missing root is kept on purpose: an adapter creates its root at its first
  launch, so a console of the library that nobody has launched on this
  machine yet has none (the PS2's, before the first PS2 game), and
  refusing it would mute « ma sauvegarde » for every game of every room;
  `test_la_liste_stricte_ne_juge_que_les_consoles_de_la_bibliotheque`
  pins it for Dolphin. Telling a root the worker will create from a path
  the worker never uses would need the worker's own configuration, which
  the lobby reads only through its own setting.
- One console the lobby does not read mutes « ma sauvegarde » for every
  game of the room, Dolphin ones included. No room was seen in that state.
- `POST /api/salles` with `sauvegarde: 2` (D17) is not checked: no page
  calls it.
- The 5 s bound and the costs are floors on synthetic data; the real list's
  time on this machine was not read (it would read the real saves).

**Ship order** (CLAUDE.md, « A page and its lobby ship in order »): the
lobby first, then the worker, which carries the page. An old page facing
the new lobby still offers « ma sauvegarde » everywhere; chosen without a
save, the launch is refused and the page shows the lobby's sentence. The
new page facing an old lobby reads `cle` (no `cles`) and gets no refusal
from `begin`: it works, short of the two-files case. An old lobby also
ignores `strict` and answers the plain list, which the page cannot tell
from a new lobby's answer. If that old lobby does not read a console's
root, the page does not « keep the behaviour of 082b80e », as first
written: it greys « ma sauvegarde » with « pas encore de sauvegarde de ce
jeu : « nouvelle partie » la crée », and its note says « nouvelle partie
pour ton compte » with no word of the previous save, which 082b80e's page
mentioned to every identity. « nouvelle partie » would then move the real
save into `history/`, where it stays but no room shows it.

That case needs the order broken. The page lives in the worker's binary:
it reaches a browser only once the worker is rebuilt and a room starts on
it, so a lobby restarted first never meets it. The order therefore
suffices, and the page does not test for a strict lobby. Doing so would
need a mark that an old lobby cannot send (a response header: the answer
is a bare list, and an empty list carries no field), read by the page and
served by the four benches that answer the list (`etats-banc.mjs`,
`parcours-banc.mjs`, `salle-telephone.mjs`, `save-options.mjs`), with
their negative controls: a wider change than this review's, for a case the
order already excludes. A lobby rolled back alone after the worker would
open it again: roll back the worker first.

The steps, in this order. The owner runs each of them; only the third
needs sudo.

1. No room open: no `nel3ab-worker@N` active and no room container. The
   main tree changes only by a fast-forward merge while no room runs.
2. In `/home/souhib/nel3ab-retro`, on `main`:
   `git merge --ff-only chantier/ma-sauvegarde`.
3. `sudo bash deploy/mettre-en-service.sh`: it installs the units, imports
   the lobby with the interpreter systemd will run, restarts the lobby, the
   black box and Caddy, and ends with `just deploy-check`. Go on only if
   that check is green, which says that the lobby runs the merged code.
4. `cd core && cargo build --release -p nel3ab-worker`, without sudo and
   still with no room open. The page is in this binary; the next room
   start takes it.
5. `just deploy-check` again: no service runs older code than it executes.
6. In a real room, a game with a save shows « ma sauvegarde » with its
   date, and a game without one shows the grey line.
   `journalctl -u nel3ab-control | grep "liste stricte"` stays empty;
   otherwise it names the console whose root the lobby does not read.

**Extended by D86 (2026-12-08):** a person keeps up to five numbered saves
per game, and the card shows each one. « At most one save per game » above
holds until D86 goes live; D83's strict list, its link by key and console
family, and its grey line without a save stay as they are.

### D84: Our Refresh: the official v3.7.2 image with three rebuilt assemblies that add the 2023 archive's counters to level statistics, 2026-12-07

The owner, 2026-12-07, word for word: « Oui je veux les chiffres de
l'archive dans les compteurs, car du coup quand je veux afficher les "plus
likés" y'a pas de classement », then « tu peux faire une version de refresh à
nous ».

**What Refresh does.** Its rankings sort on `GameLevelStatistics`: most
hearted on `FavouriteCount` (`GameDatabaseContext.Levels.cs:405`), highest
rated on `Karma` (`:450`), most played on `UniquePlayCount` and `PlayCount`
(`:428`, `:439`), each with a `> 0` filter. Those counters are recalculated
from Refresh's own relations (`GameDatabaseContext.Statistics.cs:158-191`). A
play marks the level for recalculation five minutes later
(`Relations.cs:583-596`, `Statistics.cs:209-216`), and a `Version` other than
`LevelStatisticsVersion` (4 in v3.7.2, `Statistics.cs:91`, `:100`) does too;
the statistics job recalculates 500 levels a minute (`ObjectStatisticsJob`).
The workshop's server is read-only (D81): hearts and ratings are refused, so
every ranking but « newest » stayed empty, and numbers written into the
database would have been erased at the next recalculation.

**Decision.**

1. **A minimal patch of revision 4060ec45**
   (`moteurs/rpcs3/lbp/refresh/0001-chiffres-de-l-archive.patch`, 471 lines,
   SHA-256 `5dd57ba1…`, since it also removes the welcome text's operator
   line, « The operator line » below; 452 lines and `19a9c37c…` before).
   When Refresh recalculates a level's statistics, it
   adds the archive's counters to its own: hearts to `FavouriteCount` and
   `FavouriteCountExcludingPublisher`, plays, unique plays (both), completions,
   thumbs up and down (both); karma is computed after. The thumbs are added in
   the rating recalculation itself, which `RateLevel` also calls. The
   counters come from a read-only JSON file named by
   `NEL3AB_ARCHIVE_STATISTICS`, keyed by each level's root resource (its
   SHA-1). Without the variable, Refresh is upstream: same counters, version 4.
   With it, a missing, unreadable or invalid file stops the server before it
   touches its database (`Environment.Exit(1)`, like a broken configuration),
   with a critical line that names the cause; the parser refuses unknown
   keys, duplicate keys, a root that is not 40 lowercase hex digits, a count
   outside 0 to 2³¹−1, and a star rating outside 1 to 5 or null. The level
   statistics version becomes the first four bytes of the file's SHA-256 with
   the sign bit set: negative, so upstream's version (positive, counting up)
   never equals it, and another file gives another version. The statistics job
   therefore recalculates every level once when the file arrives, again when
   it changes, and again when the variable is removed. The counters it adds
   also feed « Cool Levels » and the text search (below, « What the archive
   also changes »).
2. **The archive's columns** (`importer.py chiffres`, `slot` table of
   `dry.db`): `hearts` = `heartCount`; `plays` = `playCount`, which is the sum
   of the three games' plays on all 2,534 levels; `uniquePlays` =
   `uniquePlayCount` (LBP2's) + `lbp1UniquePlayCount` +
   `lbp3UniquePlayCount`, a player counted in two games counting twice;
   `completions` = `completionCount`; `yay`, `boo` = `thumbsup`,
   `thumbsdown`. Not carried: review, comment and photo counts (no content
   behind them), and the creators' hearts (user rankings; the archive's
   creators have no account here).
3. **LBP1's stars.** LBP1 shows `averageRating`, which Refresh computes from
   ratings (`GameLevel.CalculateAverageStarRating`: 5 a yay, 1 a boo, 3 a
   neutral). From the archive's thumbs alone, most levels would read 4.8. The
   archive holds the real LBP1 average (2.88 to 4.79 on our 729 LBP1 levels)
   but not how many ratings make it, so a local rating cannot be weighed
   against it. For a level whose file entry has `lbp1StarRating` (LBP1 levels
   whose average is between 1 and 5: all 729), LBP1 shows the archive's
   average, and a local rating does not move it; other levels keep Refresh's
   formula, over live and archive thumbs. This takes one line in
   `GameMinimalLevelResponse.FromOld` (`Refresh.Interfaces.Game`). Ratings are
   refused anyway while the server is read-only.
4. **One writer for the file.** `importer.py chiffres` writes
   `~/.local/share/nel3ab/lbp/chiffres-archive.json` (`services.CHIFFRES`,
   mode 600, keys sorted: the same inputs give the same bytes, hence the same
   version). It refuses, writing nothing, unless the import receipt is that of
   the same plan (`plan_sha256`), with no failure, and counts every titular
   level of the plan as published or already present; each archive row must
   carry its plan root and game. Its journal line gives the file's SHA-256 and
   the version Refresh will print at startup.
5. **The services.** `IMAGES["refresh"]` names our image by its identifier.
   `demarrer` and `import-demarrer` refuse (10) before any container if the
   image is missing or lacks our labels (`ETIQUETTES_REFRESH`: the recipe, the
   patch's SHA-256, the source archive's SHA-256), naming the build command;
   `demarrer` also refuses, before Docker and with the cause, a missing file
   or one Refresh would refuse. Refresh itself would stop, but the probe
   would only say so after 90 s, as « refresh ne répond pas », with the cause
   in Refresh's kept log alone (103.5 s, code 11, on the second lab).
   `services.lire_chiffres` applies the patch's rules: at most 64 MiB, UTF-8
   JSON without byte-order mark, comment or trailing comma, at most eight
   levels of nesting; the keys `format` (exactly the format), `source` (an
   object, optional) and `levels` (a non-empty object), no other key and no
   duplicate; each root 40 lowercase hex digits, once; each level the seven
   fields, once each: six integers from 0 to 2³¹−1 (not a boolean, not `1.0`)
   and `lbp1StarRating`, null or a number from 1 to 5. Its 61 shared vectors
   (`refresh/vecteurs-chiffres.json`, 18 accepted, 43 refused, among them a
   byte-order mark, `NaN`, `-0`, `1e2`, nine levels of nesting, of objects
   or of arrays, and a duplicate key inside `source`, which Refresh accepts)
   get the same answer from it and from the C# parser, each run by its own
   tests. `importer.py chiffres`
   checks its own bytes with it before writing. Only the unit's Refresh gets
   the file (read-only mount) and the variable; the import's Refresh and the
   command line run as upstream. The import publishes before the file can
   exist (it is written from its receipt); the statistics its Refresh
   recalculates carry version 4, and the unit's Refresh recalculates them
   once. `preparer.py` names the build command, not a `docker pull`, when our
   image is missing; `outils.json`, whose `refresh_cli` names the image,
   changes. Each refusal of a missing or foreign image names the whole
   remedy (`services.CONSTRUIRE_REFRESH`): rebuild from a worktree, then put
   the new identifier from `manifeste.json` into `IMAGES["refresh"]`, commit
   both and merge by `git merge --ff-only`, since a rebuilt image has another
   identifier.
6. **`verifier.py --chiffres`** first reads the file with
   `services.lire_chiffres`. Hearts, thumbs up and thumbs down, from the API
   v3 list it already reads, must EQUAL the file's: the server is read-only
   (D81), nobody can give a heart or a rating, so a larger number means the
   archive counted twice, not a player. Unique plays (same list) and plays
   (`playCount` of LBP3's « newest » game list, logged in as `archive`, which
   sees the three games and its own sub-levels; API v3 does not give plays)
   must be AT LEAST the file's: a play is allowed while read-only, and a LBP1
   play counts two (below). Completions are NOT read: only each level's game
   page carries them, 2,534 requests that Refresh's rate limits would spread
   over tens of minutes; the report says so (`chiffres_regles`), and the C#
   tests and the first lab saw them in the database. A level whose plays the
   list does not show is named « plays non lues », never counted right.

**The build** (`moteurs/rpcs3/lbp/refresh/`). `construire.py` checks the
GitHub archive of the revision (SHA-256 `7ce940cd…`) and its 788 files
(sorted list `7741d11f…`), writes the revision's git identity (`.git/HEAD`,
the `origin` address, no git object), applies the patch with `patch
--fuzz=0`, and runs `docker build` of the `Dockerfile`
(`--provenance=false`, `BUILDX_GIT_INFO=false`): the compile stage starts
from `mcr.microsoft.com/dotnet/sdk@sha256:89b44d89…` (9.0.312, runtime
9.0.14, the compiler and runtime the official PDBs name: Roslyn
4.14.0-3.26064.1, runtime 9.0.14+19c07820), mirrors upstream's build stage
(`/build`, the same `restore` and `publish`), and has network only for the
NuGet restore; the image is `FROM` the official image by digest, with only
`Refresh.Database`, `Refresh.GameServer` and `Refresh.Interfaces.Game`
(`.dll`, `.pdb`) copied over, with the owner and mode these six files have
in the official image, 1001:1001 and 0644, and our labels (title « Refresh
(nel3ab) », a description that says it is modified). The first build copied
them in 0744, which this text then called upstream's; the review of
2026-12-07 found that 0744 is the mode of the 54 NuGet DLLs, and that the
twenty files the project builds, these six among them, are 0644
(`docker save` of the official image). The image was rebuilt with
`--chmod=0644` the same evening. One difference from upstream's build: the
restore runs with `NuGetAudit=false`. On 2026-12-07 the audit failed the
restore of
`Refresh.Core` (warnings as errors) on seven advisories published since the
official build: MailKit 4.14.1 (GHSA-9j88-vvj5-vhgr, moderate) and
SixLabors.ImageSharp 3.1.12 (GHSA-j3p4-wp97-rph4, -j9gm-c75j-xc9q,
-jjfr-hcj7-qf5w, -v76p-62qx-wwq2 high; -gwg2-r3hj-4w44, -wmxv-xphr-5c9g
moderate). Those packages are the official image's: its
`Refresh.GameServer.deps.json` names MailKit 4.14.1 and SixLabors.ImageSharp
3.1.12 (read 2026-12-07), so the image the workshop has run since D81
already carried all seven advisories. The patch changes none, and upgrading
them would be another decision. `manifeste.json`, written by
the recipe alone, records the source, the SDK, the patch, the six copied
files' SHA-256, the 113 NuGet packages restored (version and `.nupkg`
SHA-256), and the image: since the operator line's removal,
`nel3ab/refresh:v3.7.2-archive.1-20261207T204234Z`,
`sha256:6effa4f86126fb134a5f52f269f5887e803c17b2c4d964edd3dc932ff9f7980c`,
built 2026-12-07 20:42:34 UTC. Before it, `nel3ab/refresh:v3.7.2-archive.1`,
`sha256:49188038e61af403a044352cf5f6a3d8c6297a1a80fd0f052ee239bc05d47cc4`,
built 18:39:54 UTC, still on the machine under its tag (the first build,
`sha256:43c0c21d…`, 15:54:40 UTC, mode 0744, is the one the two labs ran;
its six files have the same bytes as 18:39's, the manifest's `assemblages`
did not change then; it is no longer on the machine since the rebuild took
its tag, below). Tests require
`services.py`, the manifest, the patch file and the `Dockerfile`, its mode
included, to agree. The manifest is a tracked file: `construire.py` refuses
(10), before building, to run from a repository's main working tree
(`arbre_principal`: git's directory equals the common directory), since this
machine's, `~/nel3ab-retro`, is where the services take their code and it
changes only by `git merge --ff-only`. From a worktree, or a `git archive`
copy without git (the first lab), it runs; any other failure of git refuses
(10). The image exists only in this machine's Docker. Three things lose it:
`docker image prune -a` (it removes every image no container uses), a
reinstall, and a rebuild that takes its tag, the one seen: the rebuild of
18:39 tagged its image `nel3ab/refresh:v3.7.2-archive.1`, the first image's
only tag, and since then `docker image inspect sha256:43c0c21d…` answers
« No such image » (Docker's containerd image store; why an untagged image
went at once was not looked into). Lost, LBP stops at its next start until
a rebuild (network for NuGet) and a commit of the new identifier. Since the
second review, each build gets a tag of its own, the recipe and the build's
UTC instant (`construire.etiquette_de`, for example
`nel3ab/refresh:v3.7.2-archive.1-20261208T090000Z`, recorded in the
manifest), so a build moves no tag. The image of that evening was not
rebuilt then; the operator line's removal built a new one under its own tag,
and `sha256:49188038…` kept its tag and stayed on the machine (checked after
that build). Network use for all of it: the
SDK image and the NuGet packages, plus, for the provenance check only, the
GitHub archive, one GitHub API call and the MCR tag list.

**Proofs** (lab `~/nel3ab-labo/playstation/essais/lbp-niveaux/refresh-archive/`,
2026-12-07, 14:55 to 16:16 UTC, recipe run from a `git archive` copy of the
branch's tree):

- **The source is the image's.** The lab's clone of the revision has the tree
  `9dd6f608…` that GitHub gives for 4060ec45, and its 788 files equal the
  GitHub archive's. Rebuilt unpatched by the recipe (`construire.py --amont`,
  24 s), the 75 published files equal, byte for byte, the 75 files of
  `/refresh/app` in the official image, read by `docker save`
  (`preuves/comparaison-amont.json`).
- **What the patch changes.** Patched, 16 files differ from that rebuild: the
  three patched projects, and five that only reference `Refresh.Database`
  (`Core`, `Interfaces.APIv3`, `Interfaces.Internal`, `Interfaces.Workers`,
  `Workers`), whose PDB records the referenced assembly's identifier
  (MVID), and whose DLL records its PDB's checksum. Their source did not
  change and no member they call changed signature, so the image keeps the
  official bytes of those five. Our image against the official one: 69 files
  equal, 6 different, all six the patched build's
  (`preuves/comparaison-retouche.json`).
- **Refresh's own tests**, in the SDK container (`--network
  container:` of a test PostgreSQL 17 in `--network none`; the test pool
  learnt an existing server, `NEL3AB_ESSAI_PG`, in
  `0002-essais.patch`, instead of Testcontainers, which needs Docker inside):
  seven new tests (`Tests/Nel3ab/ArchiveStatisticsTests.cs`), green; eleven
  mutants of the patch, each red on the test that names its defect (no
  counters added; a non-upstream version without the file; the larger of the
  two counts instead of the sum, red only on « a play after the archive
  counts once »; an absent level given another's counters; a silent
  fallback; a negative count; the job expecting upstream's version; LBP1's
  stars as upstream; the thumbs forgotten; upstream's version stamped; an
  unchecked root). The whole suite on the patched build: 574 passed, 2
  skipped by upstream itself, none failed, 230.5 s.
- **On a copy of the third final lab's database** (2,534 levels, the plan
  `44ee045b…` that production imported), our image with the file written by
  the real `importer.py chiffres` (2,534 levels, 729 LBP1 star ratings,
  508,669 bytes, SHA-256 `5b1c7400…`, version −618892288). Refresh printed the
  same SHA-256 and version at startup, and its job recalculated the 2,534
  levels by itself in 5 min 7 s (batches of 500, about a minute apart).
  Then: the first 20 of the API's four rankings (hearts, karma, unique
  plays, plays) in the archive's exact order (266,665 hearts first); LBP2's
  « most hearted » first 10 too; the five most hearted LBP1 levels showing
  the archive's stars in the list and on the level page; a LBP2 play (allowed
  while read-only) took a level from 3,902,424 to 3,902,425 plays at once, and
  the job's recalculation at 16:10:23 kept 3,902,425 (one live play plus the
  archive), unique plays likewise. Started without the variable, Refresh went
  back by itself to upstream's counts in 5 min 20 s: rankings empty but for
  that one live play. With the variable towards a missing or an invalid file,
  it exited 1 in 1.2 s with its reason, in `--network none`, before looking
  for its database. Refresh used 115 to 133 MiB.
- **The nel3ab side**: `just moteurs-test` (696 tests) and `just
  playstation-test` green; 27 mutants of the importer, services, preparer,
  verifier, recipe and agreement tests, each red.
- **In the game** (second lab, 16:30 to 17:58 UTC,
  `refresh-archive/epreuve/rapport.md`, captures read): three rooms online
  through the real adapter, against our image and the file on a database
  copy. LBP1's « Most Hearted » and « Highest Rated », LBP2's « Most
  Hearted », « Highest Rated » and « Most Played », LBP3's « Community's
  Favorites » show the archive's levels in its order with its numbers
  (Bora Bora Island Water Sports first, 266,665 hearts); the official image,
  and our image without the variable, show « Sorry, no results were found ».
  The 50 first of the 16 lists (4 routes for LBP1, LBP2, LBP3 and API v3)
  matched the archive with no tie; every counter of the 2,534 levels matched
  in the database, the API and the game.

**After the review** (the evening of 2026-12-07, branch
`chantier/refresh-archive`). An independent review found the C# wiring
untested: every test brought its own provider (`TestGameDatabaseProvider`
replaces `GetContext`), so the default provider that receives the archive,
the variable and `Environment.Exit(1)` ran in no re-runnable test, and the
eleven mutants touched only pure code. Then:

- **`just refresh-essais`** (`moteurs/rpcs3/lbp/refresh/essais.py`, outside
  `local`): the source from the revision's archive, both patches with
  `patch --fuzz=0`, the NuGet restore in the SDK container (its only network
  step, packages kept in `~/.cache/nel3ab/refresh-essais/`), a test
  PostgreSQL in `--network none`, the tests in its network namespace, then
  each mutant, one at a time, required red on the tests it names, without a
  compile error (TRX report read, not the console). Its containers carry a
  label naming the run (pid, process start, random), removed at the end,
  even on a signal; a run killed by SIGKILL leaves them for the next run,
  which removes those whose process is gone. To run at each change of the
  patch, its tests, the shared vectors or the runner. First full run,
  18:45 to 19:04 UTC (19 min 18 s), with the runner as it was before its
  last change: the whole suite, 583 results in its TRX report, 581 passed
  and the same 2 skipped by upstream; the 14 nel3ab tests green; the 16
  mutants killed, each on the tests it names, with no compile error. That
  run's own `rapport.json` says 572 passed: the runner then counted distinct
  test names, and a parameterised test gives several results under one
  name. It counts results since 19:04; the committed runner then ran the
  suite alone (19:05, `--sans-mutants`, 158.3 s: 581 passed, 2 skipped, the
  14 nel3ab tests green), and the second review reran M12 to M16 with it,
  each red. The runs after the second review are below.
- **Seven more C# tests** (`0002-essais.patch`): `GameDatabaseProvider`
  itself gives the archive to every context, and its upstream constructor
  none; the real server (`Refresh.GameServer`, the program the image starts,
  from the test's output folder) in a child process, against a database of
  its own: with the variable, its statistics job recalculates a clean level
  at version 4 into the archive's counters by itself; without it, the same
  observation sees upstream's recalculation; a missing file and a root
  « ABC » make it exit 1 within 30 s with the critical line and its cause,
  and its database is never created. `RateLevel` after the archive keeps the
  archive's thumbs at once (a mutant that adds them only in the full
  recalculation is red). « Cool Levels » ordered by the archive (below). The
  shared vectors.
- **Five more C# mutants**, each red: M12, `GameDatabaseProvider.GetContext`
  without the archive (the review's line 59); M13, the `catch` without
  `Environment.Exit(1)` (« absent: still running after 00:00:30 »); M14, the
  default provider without the archive; M15, the variable not read; M16, the
  thumbs added only in the full recalculation (`RateLevel` then reads
  `YayCount` 0 instead of the archive's 744).
- **Four Python mutants that had survived**, each now red on its test: the
  LBP1 star bound removed (`importer.py`), a receipt without `echecs`
  accepted, a duplicate titular root not refused, and
  `seulement_officiels` left out of the source proof's differences
  (`construire.py`). Ten more mutants of this change's code, each red.
- **Our image against the official one, again** (`docker save` of both,
  18:40 UTC): nine shared layers plus ours, 5,240 entries each; only the six
  copied files differ, by content alone, with owner 1001:1001 and mode 0644
  on both sides; the configuration is identical but for the labels.

**After the second review** (the same evening). A second review of these
corrections found no defect of medium weight, two weak ones and four minor
ones; the license was the owner's (above). Then, each mutant run on a copy
without git and seen red:

- **The runner's cleanup, tested.** The fake Docker of `test_essais.py`
  answered every `docker ps` with nothing, so no test saw a container
  removed. It now keeps its containers as Docker does: `docker run` creates
  one under its name and label, `--rm` removes it when the command ends but
  not when it is interrupted, `docker ps` filters by the label. Two other
  runs' PostgreSQL are there at the start, one whose process lives (this
  test's own, as a run from a second worktree would be) and one whose pid
  now has another start time. A green run removes the dead one by name,
  then its own PostgreSQL by identifier, and leaves the live one; an
  interrupted run removes its PostgreSQL and the interrupted test container.
  Mutants E1 (`if nom:`, a live run's containers removed too) and E2
  (`retirer` removes nothing) are red.
- **The image lost by a rebuild**: written above (« The build »), with a
  tag per build. Mutant T1 (one tag for every build) is red.
- **Nesting by arrays.** The vectors nested objects only; a mutant whose
  depth ignored arrays (P5) passed the 59, and Python would then have
  accepted a file the C# parser refuses. Two vectors were added,
  `profondeur-8-tableaux` (`"source": {"a": [[[[[[]]]]]]}`, 8 levels,
  accepted) and `profondeur-9-tableaux` (9 levels, refused). P5 is red on
  the vector test and on the start's refusal test. On the C# side, with
  the committed runner: `just refresh-essais --sans-mutants` (19:49 UTC,
  174.1 s), the whole suite 581 passed and the same 2 skipped, the 14
  nel3ab tests green, the vector test among them on the 61; then, from a
  copy whose two new vectors had their expected answers swapped
  (`--sans-suite --sans-mutants`, 46.7 s), that test red on these two and
  on no other (« profondeur-8-tableaux: expected refused, got accepted »,
  « profondeur-9-tableaux: … The maximum configured depth of 8 has been
  exceeded »): the C# side reads them and agrees. Then the 16 mutants with
  the same runner (`--sans-suite`, 19:53 UTC, 1,021.9 s): the 14 nel3ab
  tests green, each mutant red on the tests it names, with no compile
  error, M6 and M11 also on the vector test. These two runs together cover
  all of `just refresh-essais` with the committed runner; no container was
  left after either.
- **`verifier.py` reads the plays page after page.** The test plan had
  fewer than 100 levels, so one page sufficed, and a mutant reading one
  page (P1) passed. A test against the fake Refresh with 135 levels reads
  the oldest at the end of the second page, and its twin, one play fewer,
  is named. P1 is red.
- **`arbre_principal` when git fails for another reason.** Real git on a
  folder that does not exist (« cannot change to ») makes the recipe refuse
  (10) before any Docker. Mutant C1 (`return None`) is red. The check reads
  git's English message; a translated git would refuse a `git archive`
  copy, a cautious refusal, and this machine's git is not translated.
- **A run cited by its right numbers**: the first full run's paragraph
  above now says which runner it ran with.

`just moteurs-test` (727 tests) and `just playstation-test` green on the
branch after these changes.

**The operator line removed** (the same night, 20:30 to 21:05 UTC; the
decision is under « License » below). Each heavy step ran with no room
container on the machine.

- **The patch.** Regenerated from a git copy of the revision: the 452 lines
  of before come out byte for byte, then one section for
  `WelcomeEndpoints.cs` (471 lines, `5dd57ba1…`).
- **The image**, built by `construire.py` from the worktree at 20:42:34 UTC
  (18.5 s; the restore and the publish really ran, 4.7 s and 9.4 s):
  `nel3ab/refresh:v3.7.2-archive.1-20261207T204234Z`, `sha256:6effa4f8…`.
  In the manifest, only `Refresh.Interfaces.Game.dll` and `.pdb` changed;
  the four other copied files came out byte for byte as at 18:39. By
  `docker save`: against the official image, its nine layers plus ours,
  5,240 entries each, only the six copied files differ, by content alone,
  0644 and 1001:1001 on both sides, and the configuration is the same but
  for the labels, its creation date and its history; against
  `sha256:49188038…`, only the two `Refresh.Interfaces.Game` files and the
  label `nel3ab.refresh.correctif`. The six files in the image are the
  manifest's. After the build, `docker image inspect sha256:49188038…`
  still answers, under its tag `nel3ab/refresh:v3.7.2-archive.1`.
- **The source proof** (`construire.py --amont`) does not involve the patch,
  and the recipe does not ask for it at a rebuild. Rerun anyway (3.6 s): 75
  files equal of 75, but Docker took every step from its build cache (the
  same context as an earlier run that day), so it is a re-read, not a new
  compilation.
- **`just refresh-essais`, complete** (20:44:08 to 21:04:33 UTC, 1,225.5 s):
  the whole suite 583 passed and the same 2 skipped by upstream (585
  results, 131.0 s); the 16 nel3ab tests green, the two welcome text tests
  among them; the 18 mutants killed, each on the tests it names, with no
  compile error, M17 and M18 included. No container was left.
- **The runner's new mount**, tested without Docker: the argument and the
  variable are in the test command, and the fake Docker reads, at each
  `dotnet test`, a file equal to `preparer.LICENCE`. Four mutants red: the
  mount removed, the variable removed, the file not written, the file
  holding only the first line.
- **The rest**: `just moteurs-test` (728 tests) and `just playstation-test`
  green; the whole gate, `just --timestamp`, green in 4 min 26 s (21:07:19
  to 21:11:45 UTC), its Chrome proofs skipped by D82's rule (none of the 27
  changed files is read by them).

**What the archive also changes: « Cool Levels » and search.**
`CoolLevelsJob` (every ten minutes) scores each level from
`YayCountExcludingPublisher`, `BooCountExcludingPublisher`,
`UniquePlayCountExcludingPublisher` and `FavouriteCountExcludingPublisher`
(`CoolLevelsJob.cs:140-146`, `:184`), which now carry the archive: a heart
weighs 10 points (15 in LBP3), a yay 2.5, 7.5 or 30 (LBP1, LBP2, LBP3), a
unique play 0.1, a boo a penalty of 5; the archive's levels are all team
picks (+100) and re-uploads (×0.8). The total is multiplied by a decay in
the publication date, nearly the same for the 2,534 levels, which the
import published within about fifteen minutes (845 s at the lab's import).
Before the archive, they all tied (80 times the decay). Now « Cool
Levels » (`/lbp/slots/cool`, LBP3's « Cool Levels ») and the text search,
which sorts on the same score
(`SearchForLevels`), follow the archive's counters weighted by game. A level
a player publishes later starts at 15 points with a decay near 1; the
archive's levels fall to the floor of 0.005 after about five months, where
one with more than about 370 hearts, thumbs aside, still outscores it. The
C# test
`CoolLevelsFollowTheArchive` shows the tie without the archive and the order
with it; no room has looked at these lists.

**Behaviour to know.**

- A LBP1 play counts two plays: LBP1 sends `enterLevel` then `play`, and
  Refresh v3.7.2 counts each (`MatchingEndpoints.cs:111-135`, upstream, not
  the patch). Plays are therefore archive + 2 after a LBP1 play, archive + 1
  after a LBP2 play; unique plays +1 (second lab).
- Refresh limits lists per address (`LevelListEndpointLimits`, 50 lists in
  240 s, then 180 s blocked). A lab client that read 60 pages from the
  address Docker then gave to a room's porter made LBP1 show « Sorry, no
  results were found » on 429s for three minutes. A room has its own
  address; whether a person browsing fast can reach 50 lists in 240 s was
  not measured.
- Out of scope, noted only: after a RPCS3 crash at LBP2's first start, the
  room's `capture.pid` stayed, and the next start of the same slot failed in
  5.4 s when the new container gave that pid to another process
  (`capture_control.py:40`, « capture PID now belongs to another process »).

**License.** Refresh is AGPL-3.0. In plain words, and not as legal advice:
anyone may run and change it; whoever lets people use a modified version
over a network must offer those users the source of that version, under
the same license, and mark it as modified. Our players reach it through
their games on the tailnet. The source is in this repository: the patch, the
recipe, and the upstream archive's digest. The image's labels say it is
modified (`title`, `description`, `version`).

**License: the owner's decision, 2026-12-07.** The review found that the
going live, as first written, did not meet that obligation: its steps merged
without pushing, so the running version's source was online nowhere, and
nothing told the players where it was. Asked, the owner answered, word for
word: « le projet est public juste histoire de dire que je travaille dessus
mais il est pas voué à être partagé, mais oui tu peux faire comme tu as
dit ». What had been proposed, and what the steps below now do: push `main`
to the public repository before the restart that puts a version in service,
and add one line to the server's welcome text, the EULA that
LittleBigPlanet 2 shows at login (`LicenseText`, which `preparer.py` writes
into `refreshGameServer.json`). The line says that this server is a modified
Refresh under AGPL-3.0, and where its code is:

```
Ce serveur est une version modifiee de Refresh (licence AGPL-3.0), dont le code est sur https://github.com/Souhib/nel3ab-retro
```

It is in ASCII like the line above it, which the lab wrote without accents
because it never tried one in that text. It stands on a line of its own:
Refresh builds the whole EULA as one text broken into lines
(`WelcomeEndpoints.cs:29-55`), and the lab saw those breaks on screen; this
is one more. Refresh's own copyright and AGPL notice follow it in the same
EULA. Nothing else is added: the project is announced nowhere else. Left as
they are:

- `/api/v3/instance` still names upstream's repository, and its
  `ContactInfo` still gives Refresh's default contact (« Administrator »,
  « refresh@example.com »); changing either would patch a fourth assembly,
  `Refresh.Interfaces.APIv3`, on a route the games do not read.
- The image's labels `org.opencontainers.image.source` and `.url` name
  upstream's repository, and `.created` keeps the official image's date
  (2026-04-04T13:13:14.017Z), inherited from it. Only a rebuild could
  change them, and a rebuild gives another identifier. The rebuild for the
  operator line (below) left them as they were: it carries the owner's one
  change and nothing else. They remain to set in the `Dockerfile` at a later
  build.
- The same EULA said « nel3ab is operated by Administrator, who you can
  email at refresh@example.com »: Refresh's defaults in `contactInfo.json`,
  which nothing of ours writes (read 2026-12-07). Removed since, on the
  owner's decision (« The operator line », below).

The line is tested: `preparer.py` writes it, ASCII, as the last line of
`LicenseText` (mutant L1, the line removed, red); a file written before it
is refused, naming `LicenseText`, unchanged; removed, it is rewritten with
the line and every other file stays byte for byte (mutant L2, `poser_json`
overwriting instead of refusing, red). Not seen in the game yet.

**The operator line: the owner's decision, 2026-12-07.** `WelcomeEndpoints.License`
(`WelcomeEndpoints.cs:29-55`) always adds, after an empty line,
`{InstanceName} is operated by {AdminName}, who you can email at
{EmailAddress}.`; `contactInfo.json` can change those values, not remove the
line, and production showed Refresh's defaults. The list above first kept
it. Asked about it, the owner answered, word for word: « Retire cette
ligne ». The patch removes that line and the empty line before it, and
nothing else, in `Refresh.Interfaces.Game`, an assembly it already changed.
Our `LicenseText`, the two Discord lines, the copyright and the AGPL notice
stay as upstream writes them. The Discord values are null here, so they show
nothing; set, « Alternatively, you can also contact … on Discord. » would now
follow our text directly. The change goes into `0001` rather than a third
patch: the recipe, the image's label `nel3ab.refresh.correctif`,
`ETIQUETTES_REFRESH`, the manifest and `essais.py` each carry one image
patch and its SHA-256, and a second one would double each of them, for six
lines in an assembly the patch already changes. The file keeps its name.
What LittleBigPlanet 2 now receives at `/lbp/eula`, composed by the real
endpoint in the C# test below, each line ending in a line break:

```
Serveur LittleBigPlanet de nel3ab, local et hors ligne. Niveaux de l'archive dry23 (fevrier 2023), sans publication.
Ce serveur est une version modifiee de Refresh (licence AGPL-3.0), dont le code est sur https://github.com/Souhib/nel3ab-retro
===================================
Copyright (C) 2024 LittleBigRefresh

This program is free software: you can redistribute it and/or modify
it under the terms of the GNU Affero General Public License as published
by the Free Software Foundation, either version 3 of the License, or
(at your option) any later version.

This program is distributed in the hope that it will be useful,
but WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
GNU Affero General Public License for more details.

You should have received a copy of the GNU Affero General Public License
along with this program.  If not, see <https://www.gnu.org/licenses/>.
```

It is tested in C# (`Tests/Nel3ab/WelcomeTextTests.cs` in
`0002-essais.patch`). The test server takes `preparer.LICENCE`, from a file
that `essais.py` writes and mounts read-only (`NEL3AB_LICENCE`), the
instance name `nel3ab` and Refresh's default contact, as production has
them. Its `/lbp/eula` must be exactly our text, then the copyright and the
AGPL notice: no « is operated by », no « refresh@example.com ». The twin
sets both Discord values: both Discord lines show, the operator line does
not. Mutant M17 (the line and its empty line put back) is red on both,
its message showing the production line again (« nel3ab is operated by
Administrator, who you can email at refresh@example.com. »); M18 (the
Discord line removed with it) is red on the twin.

**Weighed and not taken.**

- *Writing the counters into the database*: erased at each recalculation.
- *A database column for the archive's star average*: a migration that
  upstream would not know, for a value the file already carries.
- *Copying all sixteen rebuilt files*: the five unpatched ones differ only
  by recorded identifiers; keeping the official bytes keeps the change to
  what the patch touches. The mixed set is what the database copy ran.
- *A process-wide holder for the file*: the tests run in parallel, with and
  without the file; the provider passes it to each context instead.
- *The command line on the official image* (`outils.json` unchanged): one
  Refresh for everything was preferred; the cost is one step at going live.

**Not proven.**

- A real game played in RPCS3 after which the counters move: the second lab
  browsed the rankings in three rooms (seen, above), but its plays were HTTP
  requests sent as the game sends them.
- The order beyond the first 50, LBP2's date filters (« This Week »), and
  LBP3's « Highest Rated » and « Starter Pack » lists past their first card.
- « Cool Levels » and the search in a room (shown by a C# test only).
- The patch's runtime in production, and the going live below.
- The welcome text on screen: `preparer.py` writes its line, and a C# test
  composes the whole EULA through the real endpoint, but no
  LittleBigPlanet 2 has shown it yet.
- That the five official assemblies and our three behave together in every
  path: the database copy exercised startup, the statistics job, the API v3
  lists and the game's level pages and lists; the full test suite ran on a
  build where all sixteen were rebuilt.
- The rule for LBP1's stars if ratings are ever allowed: a local rating would
  then not move the archive's average.
- The archive's thumbs on LBP1 levels come from LBP2 and LBP3 players; LBP1's
  « highest rated » sorts on that karma.

**Going live** (not done; production untouched by this change). The first
order (merge, then write the file) left a window: between them, any start
of the unit refuses in 10, and `nel3ab-lbp.service` has
`Requires=docker.service`, so a reboot or a Docker restart would have left
LBP stopped. The file is now written before the merge, and the merge and
the restart follow each other. The license decision (above) puts two steps
between them: the push, and the rewrite of the two files the new code
writes differently. Both come before the restart, because Refresh reads its
welcome text at its start only.

1. From the worktree, services still on the old `main`, which neither
   mounts nor reads the file:
   `docker image inspect sha256:6effa4f8…` must answer with our labels
   (`nel3ab.refresh.correctif` `5dd57ba1…`);
   then the file into the production home, `cd
   ~/nel3ab-chantiers/refresh-archive && /usr/bin/python3 -B -m
   moteurs.rpcs3.lbp.importer chiffres --plan
   ~/.local/share/nel3ab/lbp/import/plan.json --recu-import
   ~/.local/share/nel3ab/lbp/import/recu.json --archive
   ~/nel3ab-labo/playstation/essais/lbp-niveaux/base/archive/dry.db`. Its
   journal line gives the SHA-256 and the version Refresh will print.
2. With no room container running: `git merge --ff-only` in
   `~/nel3ab-retro`. `main` moved after this branch began (60f43c3, then
   32d6b82 on the evening of 2026-12-07, then 9dc8129 that night, the
   controllers' D85, while the operator line was removed here): rebase the
   branch on it first, this branch's D84 taking the place of the
   reservation that `main` keeps for it, and run the gate and
   `just refresh-essais` again on the rebased tree.
3. The push, the owner's decision: `git -C ~/nel3ab-retro push origin
   main`, then `git -C ~/nel3ab-retro ls-remote origin refs/heads/main` must
   print the identifier that `git -C ~/nel3ab-retro rev-parse main` prints.
   The welcome text names the repository from step 5 on; the code it names
   is online before.
4. With no LittleBigPlanet room open, from `~/nel3ab-retro`: remove
   `~/.local/state/nel3ab/lbp/refresh/refreshGameServer.json` and
   `~/.config/nel3ab/lbp/outils.json`, then rerun the `preparer` command of
   D81's step 3. It rewrites both, and everything else is « déjà là ».
   Without the removals it refuses (10), « …/refreshGameServer.json existe
   avec d'autres valeurs pour LicenseText », at the Refresh settings, before
   it reaches `outils.json`: `preparer` never overwrites a product that
   differs. Removing the settings file loses nothing: the production file,
   written at 09:23 on 2026-12-07, is byte for byte what `preparer` writes
   with the old text (compared that evening, read only; Refresh added no
   key to it). `outils.json` carries the code tree's
   path (the relay, `redemarrer_refresh`, the import commands, `--chdir`),
   so it cannot be written from the worktree, nor before the merge;
   rewritten here, its command line runs our image. Until then, the account
   sync and the import run the command line on the official image, which
   behaves as ours without the variable: keep that image on the machine
   until this step. From the removals to the end of `preparer`, a few
   seconds, a start of the unit would refuse (the settings file missing).
5. At once: `sudo systemctl restart nel3ab-lbp` (**sudo**). The stop writes
   a `pg_dump` copy; the start checks the file (`lire_chiffres`) and the
   image, and Refresh reads the new welcome text. From step 2 on, a start
   of the unit finds the file and the image.
6. After about six minutes (2,534 levels at 500 a minute): `verifier.py`
   with `--chiffres ~/.local/share/nel3ab/lbp/chiffres-archive.json`
   (hearts and thumbs equal, unique plays and plays at least, completions
   not read); then `just deploy-check`. The welcome text's last line can be
   read in `refreshGameServer.json`; LittleBigPlanet 2 shows it at the next
   login.
7. The reservations for D83 and D84 were replaced by the real decisions when
   this branch was rebased onto `main` (a34d28a, then 9dc8129).

Only step 5 needs **sudo**. To go back: the previous `main`, step 4 again
(that `main`'s `preparer` writes the old welcome text and the official
image's command line), and the restart (**sudo**); upstream's job
recalculates every level back to its own counts (5 min 20 s on the database
copy).

**In service** since 2026-12-07, 23:00:10 UTC, on the owner's go
(« Et je te donne mon go »). The counters file was written from the branch at
21:22:25 UTC (2,534 levels, 729 LittleBigPlanet 1 star ratings, SHA-256
`fb541278…`, statistics version −78376328); `main` was fast-forwarded to
497bc20 and pushed (the remote names the same commit); `refreshGameServer.json`
and `outils.json` were kept beside themselves as
`*.avant-refresh-archive-2026-12-07`, removed and rewritten by `preparer`
(its welcome text ends with the license line); the owner ran
`sudo systemctl restart nel3ab-lbp`. Refresh started on
`sha256:6effa4f8…` and logged « chiffres de l'archive pour 2534 niveaux »
with the same SHA-256 and version. At 23:07:07 UTC, `verifier.py --chiffres`
said `bon: true`: 2,534 levels present, roles at 0, hearts, yays and boos
equal to the archive for every level and no gap in plays or unique plays;
`deploy-check` green. Not seen yet: the rankings and the welcome text on a
real screen.

### D85: An empty seat is an unplugged controller for RPCS3, shadPS4 and Xenia, read from the worker's `seats` file, 2026-12-07

**Status.** Written on `chantier/manettes-branchees`: 71dc6cc for the code,
549c266 for the golden files, e1bd2c6 and 07b4665 for the documents; then,
after the review of the same evening, 5f7b249 (the review's weak points),
48b40c3 (the PS3 golden files) and 62e2c9b (the players' order at start),
with the documents in the two commits that follow them (the second also
corrects a comment of the follower); then, after the second review, 5c835f9
(the tests of four surviving mutants) and the commit that follows it (the
start window's measures, recounted). Tried by three labs on
frozen copies: the implementation lab (549c266), the branch lab (07b4665,
real worker and real pages) and the order lab (48b40c3 against 62e2c9b).
Not merged, not in service: the order of going live is at the end.

**Context.** The owner, 2026-12-07, playing LittleBigPlanet 1 alone: « on a
directement 4 sacboy, alors que je joue tout seul, faudrait que les consoles
ne détectent pas le nombre de joueur si y'en a pas qui sont connecté ». Every
external room gives its engine four virtual pads (`pads.py`), connected for
the whole game. The worker already writes, in every external room, the seats
it wants connected: `/pads/seats` (`Connected` and `write_seats`,
`ingress.rs`). A taken seat is in it at once, a left seat 5 s later
(`SEAT_GRACE`), and seat 1 when nobody sits. Ryubing reads that file since
2026-09-10 (`ryubing-seats.patch`); no other engine did.

The study (`nel3ab-labo/manettes-branchees/proposition.md`) proposed three
options: (a) a pad exists only while its seat is taken, (b) the pad exists but
is unplugged for the engine, (c) only the seats taken at start. The owner's
answers to its six questions, the same day:

1. PS3 first, for LittleBigPlanet: « oui mais fait bien tout ».
2. A pad whose page left 5 s ago is unplugged for the game too: « oui ».
3. Keep pad 1 connected when 1P is empty and 2P plays: no, « Je pense c'est
   mieux que la personne switch elle même sur la manette 1 dans ce cas la ».
   No rule for seat 1: the file as the worker writes it.
4. PS4 and Xbox 360: « Tant qu'elle est branché elle reste si elle part elle
   se débranche dans l'idéal comme une vraie console ». Both ways.
5. GameCube, Wii and PS2: « Pour l'instant oui on le fait pas ».
6. A LittleBigPlanet lab with captures, the Sackboy count and its twin,
   before going live: « oui ».

**Mechanism lab** (`nel3ab-labo/manettes-branchees/labo-mecanisme/rapport.md`,
14:57 to 15:58 UTC, frozen `main` 60f43c3, real room scripts, production
engines and images, no production room running):

- RPCS3 0.0.44-20683-26c0f450 tests `access(R_OK)` on each bound node at each
  pass: a container node set to 0000 gives « Joystick … is not present or
  accessible anymore » then « Evdev device N disconnected », and 0600 gives
  « Opened joystick » then « Evdev device N connected », in 0 to 72 ms. The
  host node stays 0600: the container node is another inode.
- LittleBigPlanet 1, read on captures whose scene was checked: twins A1 and
  F0 with no follower, four Sackboy at the intro's projector and in the pod;
  seat 1 alone (B1, F1), one; seat 2 alone (G1), one, moved by pad 2. The game
  also sends a 255 rumble to each pad whose Sackboy enters.
- During play, a plugged seat makes a Sackboy enter with no press; an
  unplugged one leaves its Sackboy on screen, still, at least 19 s, and the
  game does not pause, seat 1 included. Replugged, the pad takes back the
  same Sackboy, and rumble comes back.
- A node unreadable at an `Init` of the pad thread is never bound after it.
  Black Ops II changes program (exitspawn) and RPCS3 runs a new `Init` 1.2
  to 1.9 s after `_sys_process_exit2`: a follower that reopened the nodes
  only at the new `Init` lost seats 2 to 4 for good (red twin E0); one that
  reopens at « SYS: Stopping emulator » or `_sys_process_exit2(` kept them
  (E1).
- A `chmod` does not remove an open SDL controller (Cuphead and Sonic
  twins): SDL drops a device only when its path disappears (IN_DELETE of its
  inotify watch on /dev/input) or answers ENODEV. What worked, both ways: the
  four nodes enter the container as /dev/nel3ab/p1..p4 (the same `--device`,
  another path), /dev/input is an empty tmpfs of the engine's account, and a
  follower places or removes one link per seat. Cuphead: Mugman joins, then
  « WIRELESS CONTROLLER DISCONNECTED, Player 2 », then resumes. Sonic: 2P
  joins, an unplugged pad stops acting, and acts again once replugged.
  Inside the container: no capability, `NoNewPrivs: 1`, `mknod` refused, and
  `docker inspect` shows only the render node and the four pads as devices.

**Decision.** Option (b), one follower for three engines.

1. **One seat follower, in the room's tools.**
   `spikes/switch-room/manettes_branchees.py`, mounted as `/probe` in every
   external room, runs inside the engine's container under its account,
   started by the engine's launcher before its `exec`: it has no right the
   engine lacks. It reads `/pads/seats` every 100 ms, strictly (numbers 1 to
   4, distinct, at least one, 64 bytes at most), and `/pads/devices.json`
   (four distinct `/dev/input/eventN`). It returns to the launcher once in
   place (exit 0, printing its child's pid and start time, or 1 with its
   reason), and its child follows the game until the launcher's process,
   which `exec` keeps for the engine, ends.
2. **RPCS3 (`noeuds`): the node's mode.** `rpcs3.sh` starts it after
   yesterday's log is put away. It leaves the four nodes readable until the
   four « Evdev device N connected » that follow an « Input: Using input
   configuration », then sets 0000 for an empty seat and 0600 for a taken
   one. At `_sys_process_exit2(` or « SYS: Stopping emulator » it reopens all
   four at once, and waits for the next `Init`. An `Init` that no stop line
   announced reopens all four too: only a chance for a seat RPCS3 has not yet
   searched (in E0 an `Init` searched P1 to P4 62 to 117 ms after its line at
   the start, 4 to 35 ms after the exitspawn, and the follower reads every
   100 ms), but it keeps the rule that the four nodes stay readable until the
   four are bound since the last `Init`. Every exitspawn writes both
   lines, whether liblv2 runs LLE (the default, the system call at
   `sys_process.cpp:397`) or HLE (`exitspawn` ends in `_sys_process_exit2`,
   `sys_game_.cpp:143`). The lab's third pattern, `exitspawn(`, was removed
   on the review: in HLE it also matched `_sys_process_atexitspawn(`, a mere
   registration at a game's start (`sysPrxForUser.cpp:38`), which would have
   reopened the four nodes for the whole game. A refusal (unreadable
   `devices.json`, missing node) leaves the four pads plugged, as before D85,
   and the game starts; a line on the room's output says so. The Docker
   command does not change.
3. **« Keep pads connected: false » is written, and still checked.** It is
   RPCS3's default and the only reason a node change reaches the game
   (`PadHandler.cpp:883-894`). Since the review, the adapter writes it in
   `config.yml` (`CONFIG_YML`, section `Input/Output`) and filters it out of
   every per-game entry (`CLES_IMPOSEES`), like the renderer and the shader
   mode: another value can no longer come from the room (rule 3). The per-game
   base names no such key; rebuilt from its original, only its `regle` and
   `pourquoi` texts change. `rpcs3.sh` still gives it to the guard as a
   `--reglage`, a second net: another value is written in `garde.json` and on
   the engine's output, the game goes on.
4. **shadPS4 and Xenia (`liens`): one link per taken seat.**
   `EngineLaunch.manettes_par_liens`, false by default, is set by the PS4
   plan (`moteurs/shadps4`) and both Xbox 360 plans (`docker/xbox360-room.py`,
   which the service runs, and the socle canary `moteurs/xenia`).
   `controller_devices` turns it into `--device <host>:/dev/nel3ab/pN`,
   `--tmpfs /dev/input:uid=…,gid=…,mode=0755` and
   `-e NEL3AB_MANETTES_PAR_LIENS=1`: one decision gives both the Docker form
   and the launcher's switch, so they never disagree. The function has an
   identical copy in `docker/switch-room.py`, whose `serve` the Xbox 360 room
   in service still runs; `test_differentiel.py` compares the two. The link
   keeps the host node's name, the one `SDL_JOYSTICK_DEVICE` lists. No
   capability, no device rule and no mount of the host's /dev is added: a
   link can only lead to a node the engine already holds.
5. **The console's player order at start (PS4, Xbox 360).** shadPS4
   v.0.21.0 gives an arriving pad the first empty slot
   (`controller.cpp:303-323`); Xenia Edge 01ca7a5 takes SDL's player index,
   itself the first free one (`sdl_input_driver.cc:760-775`,
   `SDL_joystick.c:2399` of SDL 3.4.8, `:2466` of the SDL shadPS4 builds,
   d5af35e). At its own start, SDL opens the paths of `SDL_JOYSTICK_DEVICE`
   first, in seat order (`SDL_sysjoystick.c:1008-1023`, the same file in both
   SDLs): a seat taken before that pass enters in seat order whatever the
   order of arrival. A seat 1 taken after that pass, behind a seat 2 the
   engine already saw, became the console's player 2. For `DEPART_S` (5 s)
   after the follower is in place, a seat that arrives below a higher
   plugged seat makes the follower remove and replace the higher seats'
   links after its own; in every pass, links leave first and arrive by
   rising seat, the order SDL reads from inotify. After those 5 s nothing
   moves: a pad that arrives mid-game takes the first free slot, like a real
   console. A page can come back after SDL's first pass (one in 44 at the
   lab's timings, below), so the window is needed. Five seconds cover a page coming back at least 6.5 s after the
   worker's start, about three times the slowest seen, and end well before
   Cuphead opens its first pad (`scePadOpen`, 10.3 to 11.3 s after the
   follower: branch lab c1, order lab c1 to c3). The cost: a higher seat
   removed and replaced during the logos. When Sonic first reads its pads is
   not measured. The measures, recounted on the second review (2026-12-07).
   At a game change the worker restarts, and pages already in the room take
   their seat back 0.10 to 2.22 s after its « nel3ab worker starting » line:
   44 held seats taken back over the 37 restarts that follow a « booting
   another game » in room 1's worker journal, 2026-11-20 to 12-07 (room 2: 6,
   from 0.35 to 0.78 s). The slowest is seat 2 on 2026-11-30, start at
   11:20:06.711, back at 11:20:08.929: a seat 2, harmless, but a seat 1 as
   slow would have been player 2 (room 1 played Switch games then, without a
   follower: the page's timing is the worker's, the SDL's is the lab's). In the order lab (runs c1, c2, x1, x2) the
   follower is in place 1.51 to 1.68 s after that worker line (`worker.log`,
   then the trace's `debut`). The engine's first pad line, the trace of SDL's
   first pass, comes 0.27 to 0.55 s after the follower is in place (Xenia
   0.27 to 0.41 s, shadPS4 0.45 to 0.55 s, eight starts of the branch and
   order labs), so 1.81 to 2.14 s after the worker's start in those four
   runs.
6. **An SDL engine never starts without its links.** `shadps4.sh` (through
   `commun.sh`) and `xenia.sh` exit 150 when the follower is not in place.
   150 is 128 + SIGTTOU, a signal that stops a process without ending it, and
   no engine or tool around it gives that code (shadPS4 0, 133 or 255,
   python3 1 or 2, Docker 125 to 127, the guard 154, a forced stop 137). The
   follower's first pass must succeed whole: a /dev/input where it can place
   nothing refuses at once instead of waiting.
7. **A failure never leaves a seated player without a pad.** An unreadable
   or malformed `seats` plugs all four; an exception plugs all four before
   the follower exits, with its traceback in the slot, in both modes. The
   cost is the pre-D85 behaviour: extra pads, and in LittleBigPlanet extra
   Sackboy.
8. **A failure is seen.** Since the review: a PS3 refusal writes a line on
   the room's output, like the SDL launchers' exit 150; a seat that RPCS3's
   `Init` could not bind (« evdev add_device in bindPadToDevice failed »,
   never the « add_motion_device » line of every start) is noted in
   `garde.json` (`--avertir`); and the guard of the PlayStation launchers is
   given the follower's child by its pid and start time
   (`--suiveur-des-places`, which the follower prints when in place), and
   notes in `garde.json` and says on the output if that child ends before
   the engine. Killed by a signal, the follower leaves the nodes or links as
   they were; it ends on its own only after the engine, and the guard looks
   at the follower before the engine, so a game's end gives no alert. The
   Xbox 360 room has no guard (`horodate.py` only dates lines): a follower
   killed there leaves nothing, a follower ending on an exception leaves its
   traceback in `manettes-branchees.err`.
9. **Where it writes.** `manettes-branchees.jsonl` in the slot, one JSON line
   per change (seats read, node or link changed, RPCS3's binding, an error
   written once in a row). The PlayStation launchers put it away before each
   start like the engine's logs (`tourner`, eight kept); `xenia.sh` appends
   to it, like its own timestamped log. `manettes-branchees.err` takes the
   follower's error output, never /dev/null, and is never put away: every
   start of every console appends to it.
10. **`serve` refuses links with one controller**, before any container: the
   follower links four seats, and the launcher would have refused with 150.
11. **Unchanged.** The worker, `pads.py`, the Switch (Ryubing reads `seats`
   itself), the Switch 2 (one pad), the PS2 (PCSX2 has no lever without a
   patch), GameCube and Wii (the owner's answer 5). The Docker commands of the
   Switch, Switch 2, PS2 and PS3 rooms are unchanged; 23 PS4 and Xbox 360
   golden files change the same way: the four `--device` values take the
   `/dev/nel3ab/pN` form, and four arguments follow (`--tmpfs`, its value,
   `-e`, the variable). The 34 PS3 golden files change by one line each, the
   hash of the slot's `config.yml` (855966a2b79edac5 to 7dc272ad8dfb86dc, and
   d26f4c94c20bd3ff to 9b892e12c1e31a9a for the two online LittleBigPlanet
   scenarios, whose file adds the Net section).

**Seat 1** (answer 3). No rule: the file as the worker writes it. A free
seat in the room's row is a button that takes it: `gesteDe` gives
« prendre » for a free seat (`front/src/lib/places.ts`), the button calls
`session.input.take(port)` (`App.tsx`), which reopens the input socket with
`&take=N` (`media/input.ts`), and `take_seat` takes the named seat
(`core/crates/transport/src/browser/pad.rs`). Its name is « Place 1, libre :
la prendre » (`PLACES.libre`). The branch lab took it by a real click, its
centre hit-tested, in 0.16 to 0.30 s, in two rooms. The pad of seat 1 plugs
at once; the left seat unplugs 5 s later.

That answer holds without reservation only for the PS3: RPCS3 binds each pad
by name, so seat N is always pad N. On the PS4 and the Xbox 360 the console
numbers pads by arrival, and changing seat does not make one the console's
player 1:

- a player alone in seat 2 holds console slot 0. Taking seat 1 links it
  while seat 2 is still plugged, so seat 1 gets slot 1; 5 s later seat 2
  leaves and slot 0 empties. The player is now the console's player 2, and
  player 1 is gone (deduced from the code and from c1's journal, not driven
  in a lab);
- in the branch lab's Cuphead room (c1), player A in seat 1 left first:
  « WIRELESS CONTROLLER DISCONNECTED, Player 1 ». B then took seat 1 and got
  slot 0, the first free one (handle 11 at 17:23:06.54; the lab report's
  « slot 1 (handle 10) » was B's earlier return to seat 2). The game resumed,
  then 5 s later B's old seat 2 left: « Player 2 disconnected », and Cuphead
  waited for Mugman's pad. On the PS3, the same gesture blocked nothing.

**Tests** (rule 4; each named mutant was applied and seen red on its test,
then restored):

- `spikes/switch-room/test_manettes_branchees.py` (19 tests, in
  `playstation-test` and `switch-capture-test`): `seats` read strictly, and
  its twins; `devices.json` refused unless four distinct event nodes; the
  binding read on the real lines of the lab's RPCS3.log (a « connected »
  before any `Init` does not count, the start's exitspawn exports are not a
  stop); the log read across a replacement that reuses the inode number; an
  exception plugs all; links in both directions, a foreign file under a
  seat's name replaced, an unwritable /dev/input refused.
- `spikes/playstation/test_lanceurs.py` runs `rpcs3.sh` with a fake RPCS3
  that binds and follows its nodes as the real one does: unreadable at
  `Init` means never bound. Seat 1 alone unplugs 2 to 4, never 1; « 1 2 »
  plugs 2; « 2 » unplugs 1 (no rule for seat 1); four taken seats unplug
  nothing; an `Init` one second late still binds four; an exitspawn rebinds
  four at its new `Init` and the seats apply again; « Keep pads connected:
  true » is reported; a refused follower leaves the game and four pads, its
  reason in the slot. `shadps4.sh` sees only taken seats at start and follows
  both ways; without the variable, nothing happens; without placeable links,
  150 and the engine never ran. `spikes/xbox360/test_xenia_sh.py` does the
  same for `xenia.sh`. `moteurs/socle/test_manettes.py` pins both Docker
  forms; `docker/test_salles_dore.py` checks them in each console's normal
  scenario, with four new bench mutants (each plan's flag, the tmpfs).
- Mutants seen red: applying `seats` before the binding; no reaction to the
  stop (the lab's v1, E0); a binding counted before any `Init`; seat 1 always
  plugged; no « Keep pads connected » check; `shadps4.sh` and `xenia.sh`
  starting without links; links added but never removed; no plug-all on
  exit; a duplicate seat accepted; an unreadable `seats` plugging nothing; a
  tolerant first pass of the links; the exitspawn exports taken for a stop.
- Added after the review (28 follower tests, 44 launcher tests), each with
  its mutant seen red: the plug-all of the links mode on an exception
  (`finally: pass`, red on `SuiviDesLiens`); yesterday's RPCS3.log without a
  stop line put away before the follower (the follower moved before
  `tourner`: three seats never bound, « 3 != 0 », red five runs out of
  five); `_sys_process_atexitspawn(` not a stop and an HLE exitspawn stopped
  at its `_sys_process_exit2(` line (`exitspawn(` put back, and
  `_sys_process_exit2(` removed, both red); the PS3 refusal's line on the
  room's output, an unbound seat noted in `garde.json` and its twin that the
  motion line is not, a killed follower said by the guard (each line of
  `rpcs3.sh`, `commun.sh` and `garde.py` removed, and the pattern widened to
  every « bindPadToDevice failed », red); the follower's child keeping its
  parent's output (the launcher blocks before the engine, red in 45 s; the
  test's cleanup now stops a game left running after 30 s, so a red test no
  longer hangs the suite); « Keep pads connected » out of `CONFIG_YML` or
  out of `CLES_IMPOSEES` (red); a one-controller plan by links in `serve`
  (red in `test_switch_room.py`, and on `test_differentiel.py` for the
  socle's copy); the start window (ignored, inverted, the reorder disabled,
  links laid in descending order, links added before removals: each red).
- Added after the second review (31 follower tests, 45 launcher tests), the
  four mutants it found green, each now red on its new test: the plug-all at
  an `Init` no stop line announced removed (`== "arret"`, red on the second
  pass: seats 2 to 4 still 0000 where all four should be 0600);
  the higher seats compared with the highest arrival instead of the lowest
  (`a_poser[-1]`, red when seat 2 is laid and « 1 2 3 » arrive at once: seat
  2 kept slot 0); the higher seats taken among all laid seats instead of
  those staying plugged (red when seat 3 leaves as seat 1 arrives: seat 3
  laid again); the guard comparing only the follower's number
  (`is None` for `!= depart`, red in 5 s on a live process whose start time
  differs, the case of a reused pid). The twin of the last one, the same
  process at its true start time, says nothing while it lives and alerts
  when it dies; a guard that always alerts is red on it.

**Implementation lab** (`nel3ab-labo/manettes-branchees/labo-mise-en-service/`,
16:32 to 16:43 UTC, frozen copy of 549c266 (`depot-549c266/`, 1,671 files),
the mechanism lab's tools copied with their paths changed; 430 guard checks,
no refusal, Jellyfin never transcoding, no CI job; other labs' containers
`ps-essai-refa-*` ran from 16:41, untouched). This time the follower ran as
the room runs it, launched by `rpcs3.sh`, `shadps4.sh` and `xenia.sh` in the
real containers:

- **i1, LittleBigPlanet 1, seat 1 alone.** `Init` at 0.48 s of RPCS3, four
  « connected » at 0.62 s; the follower set the three free nodes to 0000 in
  the pass that read the fourth, and RPCS3's three « disconnected » came
  0.07 to 0.11 s after its last « connected » (its own clock);
  `cellPadInit(max_connect=7)` at 1:15. One entry rumble, seat 1, at 163.2 s;
  the projector scene at 166.4 s shows one Sackboy
  (`runs/i1/shots/petit-p-0166.4s-projecteur-un.png`), where the mechanism
  lab's twin F0 showed four on the same scene. « 1 2 »: the follower's 0600
  12 ms after `seats`, RPCS3's « Opened joystick 'nel3ab mb-i1 P2' », an
  entry rumble for seat 2 1.4 s later; during a move of pad 2 two Sackboy
  stand side by side (`p-0217.0s`). « 1 »: « Evdev device 1 disconnected ».
  The final stop reopened all four (« arret »), then the follower ended.
  No `garde.json`: the shader mode and « Keep pads connected: false » were
  read as expected. `manettes-branchees.err` empty.
- **i4, the four-seat twin.** Four « connected », no unplug, four entry
  rumbles at 92.7, 94.0, 94.2 and 94.4 s. A capture shows several Sackboy
  overlapping; a clean count of four on one capture was not obtained here
  (the camera zoomed out in the dark): the clean four are A1 and F0.
- **c1, Cuphead, PS4, seat 1 alone.** shadPS4: « 1 controllers are currently
  connected » at start. « 1 2 »: link placed, « 2 controllers », « Gamepad
  registered for slot 1 » 19 ms later; « 1 »: « 1 controllers » 1 ms after
  the removal; « 1 2 »: slot 1 again, 30 ms. In the container: two links in
  a /dev/input owned by the engine, four nodes under /dev/nel3ab in 0600,
  `CapPrm`, `CapEff`, `CapBnd` zero, `NoNewPrivs: 1`.
- **x1, Sonic, Xbox 360, through `docker/xbox360-room.py`** (the script and
  the `serve` of `switch-room.py` the service runs; the mechanism lab used
  the socle canary). Xenia (SDL 3.4.8): « Added at index 0 »; « 1 2 »: index
  1, 3 ms after the link; « 1 »: « OnControllerDeviceRemoved »; « 1 2 »:
  index 1; « 2 »: seat 1 removed; « 1 2 »: seat 1 back at index 0.
  `docker inspect`: devices = the render node and the four pads under
  /dev/nel3ab, `Tmpfs /dev/input`, no device rule, `CapDrop ALL`, no
  `CapAdd`, `no-new-privileges`, network `none`, user 1000:1000, not
  privileged.
- Every room ended on code 0 when its stdin closed; no lab container, no
  virtual pad « nel3ab mb-* » and no lab process remained at 16:42:50 UTC.
  The lab wrote nothing under the production roots; the production black
  box wrote 19 capture files there while the lab's engines ran (it watches
  every engine on the machine), and the LittleBigPlanet services 16 files.

**Branch lab** (`nel3ab-labo/manettes-branchees/labo-branche/rapport.md`,
17:00 to 18:05 UTC, frozen copy of 07b4665, twin 60f43c3; 2,468 guard
checks, no refusal). New: the real worker binary held the seats, on lab
ports and folders, and the players were real room pages in headless Chrome,
one browser context each. Every gesture took the real path: page,
`take_seat`, the 5 s grace, `seats`, follower, engine.

- **One player, one Sackboy (LittleBigPlanet 1).** At the intro's projector
  the branch shows one Sackboy (b1, g1), the twin a heap (t1 at 119.0 s);
  the same gestures on seats 2 to 4 then gave the twin four Sackboy (t1 at
  186.2 s) and the branch still one (g1 at 141.4 s). The lab's plate
  `planche-jumeau4-branche1-memes-gestes.png` pairs t1 186.2 s with g1
  112.8 s, two different scenes: the pairs above are the right ones. The
  positive twin g4, four pages seated: four entry rumbles, one per page.
- **Arrival, departure, reload.** `seats` changed 0.02 to 0.11 s after a
  take and the follower acted within 0.1 s. A closed page left `seats` 4.93
  to 5.01 s later (12 departures, three consoles). A reload under 5 s took
  the seat back in 0.24 to 0.25 s and changed nothing in `seats` (PS3, PS4,
  Xbox 360). In a real level, « First Steps » (The Gardens, n2), B's
  Sackboy entered on B's cross with its entry rumble; B's departure did not
  pause the game and left the Sackboy still; B came back 18 s later and
  drove the same Sackboy. n1, the same gesture with the camera stuck, was
  inconclusive.
- **Seat 1 by a real click**: see « Seat 1 » above. On the PS3 the entry
  rumble of seat 1 reached B's page 1.36 s after the replug.
- **Rumble to the page.** On the PS3, LittleBigPlanet's rumble after a
  replug went through `pads.py`, `rumble.sock` and the worker to the page,
  which called `navigator.vibrate` (the phone's path) in headless Chrome.
  Not proven to a real phone's motor; Cuphead's house and Sonic's menus
  never rumbled, so the SDL engines' rumble after a replug is not proven.
- **PS4 and Xbox 360 both ways** with the real worker: Mugman joined, the
  page closed gave « WIRELESS CONTROLLER DISCONNECTED, Player 2 » after 5 s,
  the page back resumed the game; Sonic's 2P joined, left and came back as
  another character.
- **Start time and cost.** Six PS3 starts alternating twin and branch: no
  measurable difference (pairs -0.45 to +0.30 s on a machine loaded by
  another lab). The follower used 0.32 to 0.40 % of a core and 12 to 13 MB.
- **A defect older than this work site** (report §11.1): served by the
  worker alone, without the lobby, a room page that pressed « Entrer » took
  seat 1 from player A (`fromWorkerAlone` describes four free seats). In
  production the lobby marks held seats; the case would need `/api/room`
  not to answer. Not fixed here.

**Order lab** (`nel3ab-labo/manettes-branchees/labo-ordre/`, 19:22 to 19:36
UTC, frozen copies of 48b40c3, the code before the start window, and of
62e2c9b; the branch lab's tools copied with their paths changed, plus three
named deviations: the lab worker restarts on a file as the lobby restarts
the worker at a game change, `suivi.py` follows the new private folder,
and an optional « go » file holds the room script; 1,123 guard checks, no
refusal, Jellyfin never transcoding, 422 Docker commands through the
filter, none refused). In each run, B entered by « Prendre la place 2 »,
then the worker restarted: B's page took its seat back asking for seat 2
(`prefer=2`), exactly as pages do at a game change. A had no page yet.

- **Cuphead, the twin 48b40c3 (c1)**: follower in place with `seats` « 2 »,
  shadPS4's first pass 0.45 s later gave seat 2 slot 0; A's seat 1 was
  linked 0.36 s after that pass, and shadPS4 gave it slot 1. Captures read: A's cross
  left the title on « Press Any Button », B's cross opened the menu marked
  « Joueur 1 »; in the menu A's down arrow moved nothing, B's moved the
  cursor to OPTIONS.
- **Cuphead, the start window 62e2c9b (c2)**: the same until A sat, 1.23 s
  after the follower; 0.08 s later the follower removed seat 2's link and
  laid seats 1 then 2; shadPS4 then gave slot 0 to handle 9 and slot 1 to
  handle 10, the two links in the order they were laid.
  Captures read: B's cross twice left the title, A's opened the menu; B's
  down arrow moved nothing, A's moved the cursor.
- **Cuphead, the twin with both seated before the room (c3)**: the room
  held until `seats` read « 1 2 », B having arrived first. The old code
  gave seat 1 slot 0: B's cross left the title, A's opened the menu. This is
  the ordinary game change, where pages are back before the follower. This
  run does not separate SDL's `SDL_JOYSTICK_DEVICE` order from the order in
  which the follower laid the links: both were seat order here.
- **Sonic, the twin (x1)**: Xenia logs each pad's SDL GUID, whose bytes 2
  and 3 are the CRC-16 of the device's name, so each line names its seat.
  Seat 2 « Added at index 0 », then A's seat 1 « Added at index 1 ». Sonic's
  title took START from index 1, and its next screen asked to sign in or
  continue without saving: the lab has no signed-in profile (its key cannot
  read them), so this run shows that a Sonic player can be any index, not
  which profile would save.
- **Sonic, the start window (x2)**: seat 2 at index 0; A sat 1.11 s after
  the follower; Xenia removed seat 2 from slot 0, added seat 1 at index 0
  and seat 2 at index 1, 43 to 55 ms after the follower's gestures.
- Two attempts set aside and kept: c-jumeau, where B's page held seat 1 for
  about 0.1 s before taking seat 2 (the page takes the first free seat,
  then the one asked, `App.tsx`), so the scenario never happened; and a run
  whose name made the worker's socket path longer than `SUN_LEN`.

**Xbox 360 profiles and saves: the risk, and the options.** The room signs
four offline profiles in at Xenia's start, « Joueur 1 » to « Joueur 4 », one
per console slot (`--logged_profile_slot_N_xuid`, `docker/xbox360-room.py`
and `moteurs/xenia`), all four in the slot of the session. A game's save is
written under the profile signed in at the user index it passes
(`ContentXuid`, `xam_content.cc:103-113` of Xenia Edge 01ca7a5:
`content/<xuid>/<title>/...`), and Xenia's user index is the pad's console
slot. Sonic takes the pad that pressed START as its player, whatever its
index (x1 above). Before D85, seat N was always index N-1, so profile
« Joueur N ». Since D85, a player's progression goes under the profile of
the console slot they hold, which follows arrival:

- alone in seat 2, 3 or 4 from the start: index 0, « Joueur 1 », where it
  was « Joueur 2 » to « 4 » before;
- a seat taken more than 5 s after the follower while a lower seat is
  empty, or after another player left: the first free index, possibly a
  profile that already holds someone else's save;
- a seat change (2 to 1): the new seat gets the next free index, and the
  old one frees its index 5 s later.

The data is not lost: the four profiles stay in the same slot, and the slot
keeps its last twenty copies (D80). What a player risks is to find no save,
or another player's save, and to save over it. The PS4 has the same shape,
read and not tried: shadPS4 logs console slot N in as the user of player
index N+1, user 1000+N in the room (`controller.cpp:315-327`), and the slot
keeps one `home/100N/savedata` per user. The options, for the owner to
choose; this branch keeps `manettes_par_liens` for both consoles:

1. keep the links on the Xbox 360 as they are: the start window gives seat 1
   « Joueur 1 » at start, and mid-game arrivals take the first free slot
   and its profile;
2. give the Xbox 360 back its four plugged pads (`manettes_par_liens=False`
   in its two plans): seat N is « Joueur N » again, and a game sees four
   pads, which Xbox 360 games do not turn into players without a press
   (Sonic's 2P joins on START or A);
3. keep the links, and tell players to sit at the same seat from the start;
   a progression then stays under the same profile as long as nobody leaves
   and comes back.

**What players will see.**

- LittleBigPlanet and other PS3 games: one Sackboy per seated player at the
  game's pad initialisation. A player who arrives gets a Sackboy without a
  press. One who leaves for more than 5 s leaves a still Sackboy, and the
  game does not pause.
- Cuphead and other PS4 games: a player gone more than 5 s blocks Cuphead on
  « WIRELESS CONTROLLER DISCONNECTED » until a pad comes back, like a real
  console. This is what the owner asked; it is to be told to them.
- shadPS4 and Xenia: the seats taken in the first 5 s after the follower is
  in place enter in seat order, seat 1 first (order lab). After that, a pad
  that arrives takes the first free console slot, like a real console: with
  seat 1 empty, seat 3 becomes console player 1, and changing seat does not
  make anyone player 1 (« Seat 1 » above).
- Xbox 360: a progression goes under the profile of the console slot the
  player holds (« Xbox 360 profiles » above).

**Not proven.**

- LittleBigPlanet 1 beyond the start of « First Steps », LittleBigPlanet 2
  and 3, and any online room (RPCN). An absence longer than 18 s in a level.
- The exitspawn margin for a game other than Black Ops II (1.2 to 1.9 s
  seen): a game whose new `Init` came less than about 0.2 s after « Stopping
  emulator » would lose its free seats until the next `Init`, which the
  guard would now note (« bindPadToDevice failed »).
- Rumble to a real phone's motor, and rumble of the SDL engines after a
  replug.
- Sonic and Cuphead with real profiles and users: which profile a game saves
  under was read in Xenia's and shadPS4's code, not seen. The seat change
  of a player alone in seat 2 on the PS4 or Xbox 360 (deduced). When Sonic
  first reads its pads, against the 5 s window. A race in SDL's start: a
  link laid between SDL's first scan of /dev/input and its inotify watch
  (`SDL_sysjoystick.c:1029` to `:1085`) would never be seen; never observed.
- The start window with Xenia's start-up for the order lab's twin with both
  seats taken before the room (run only on Cuphead).
- Four remote pages through the lobby and Caddy, and the lobby's own seat
  advice.
- The follower's cost on the capture, and its own start time.
- A follower killed in the Xbox 360 room leaves nothing; the guard covers
  only the PlayStation launchers.

**Order of going live** (the owner's go, no room running):

1. Merge by `git merge --ff-only`, with D83 and D84 here replaced by their
   own work sites' decisions. `main` moved after this branch's base
   (60f43c3): the branch must be rebased first, and the logbook's last entry
   of D81 (« un Sackboy que personne n'a habillé ») kept beside this one.
2. Nothing to restart for the code: every external room reads its script,
   the socle and `/probe` from the main tree at each start. The worker and
   the lobby are untouched.
3. First evening: a LittleBigPlanet room with one player, then a second
   joining and leaving; read `manettes-branchees.jsonl` and RPCS3.log in the
   slot. Then Cuphead and Sonic, each with a player leaving for more than
   5 s.
4. Rollback: `git revert` of the work site's eleven commits (`git log
   --oneline 60f43c3..chantier/manettes-branchees`); no state to undo. The
   PS3 slots' `config.yml` is rewritten at each start.
5. Before Xbox 360 evenings: the owner's choice among the three options in
   « Xbox 360 profiles ».

**Merged** into `main` by fast-forward at 94094c3, around 20:55 UTC on
2026-12-07, on the owner's go, with no room running; it takes effect at the
next PS3, PS4 or Xbox 360 room, which reads its script from `main` when it
starts. The owner kept the real-console behaviour on PS4 and Xbox 360 after
reading the Xbox 360 profile risk: « On garde le comportement d'une vraie
console ».

#### D85, Switch exception for a repeated controller request, 2026-12-23

Mario Kart 8 Deluxe kept requesting exactly two controllers every 50 ms
after seat 2 left. It received one and kept presenting the same frame.
Restoring the neutral port in the live room at 19:49:10 UTC ended that
loop. The game showed Resume. The lobby still had only seat 1 held.

Keep the worker's five-second grace and its file. On Ryubing alone the
supervisor mirrors the file into the container's private runtime and
forwards the game's output. Only a decrease in connected seats opens a
three-second window. The first refusal in the recorded incident came
26 ms after disconnection. Two consecutive matching replies below the
exact requested count allow the supervisor to restore only the missing
ports among those just removed. It never writes the worker's file or
sends an input. A seat change or a new game updates the list again.
Keeping all four connected at startup would force doubles in Mario Tennis.
A neutral port can still count in a later menu before the seats change.
In a private 50cc Grand Prix on Mario Kart Stadium, two input sockets
held the seats. Closing the second during the race and later on the pause
screen left only 1 in the worker's file. Ryubing reconnected port 2 after
251 and 250 ms respectively from unplugging, after the worker's grace.
The game accepted two controllers on both occasions. Player 1 accelerated,
player 2 rejoined and accelerated, and player 1 could resume from pause
after the second departure. Both the worker and the game exited cleanly.

### D86: A person keeps up to five numbered saves per game, `joueur-<key>-s<n>` beside the first, numbered by the lobby at launch and named in the carnet, 2026-12-08

The request is D83's second half: « si on en a plusieurs, ça devrait afficher
la liste des sauvegardes ». The proposal (`~/nel3ab-labo/sauvegardes-multiples/
proposition.md`, 2026-12-06, on `main` 6a32a8b) asked the owner ten
questions. The answers, 2026-12-07 around 23:20 UTC, word for word where
there are words (`decisions.md` of the same folder):

1. « nouvelle partie » creates one more save instead of moving the old one to
   `history`: « oui ».
2. The default name: « numéro » (« Sauvegarde 2 »).
3. Where to rename: « carnet seulement ».
4. « Ranger » (to `history`, never deleted), in a second step: « oui ».
5. At most five live saves per game and per person: « 5 c'est bien ».
6. Other players see the name of your save: « non ».
7. Two saves of one game, for one person, in two rooms at once: « non ».
8. The LittleBigPlanet account found from the person: « laisse comme ca a
   été fait » (D81's `personne()` in `moteurs/socle/emplacement.py`).
9. No answer. Each new LittleBigPlanet save already receives the model (D81).
10. Fix the three defects first, apart: « oui règle les problèmes »
    (`chantier/defauts-sauvegardes`, D32, D36 and D38 amended 2026-12-07 and
    2026-12-08).

On the cap of five in the first step, without « Ranger », the owner, around
23:30 UTC: « applique juste la recommendation de l'agent ». Applied around
00:45 UTC on 2026-12-08 under that instruction: the cap from the first step
(question 1 of `contrats.md` §8), the lobby refusing, with its reason, a game
the same person already plays in another room (question 2), and the card's
order (question 3, the saves just under « nouvelle partie », « tout
débloqué » last). The owner can change questions 2 and 3; nobody has asked
yet.

**What was there** (`main` 74ec223 plus the defects branch, 8b63f61). A
person had at most one save per game, `joueur-<key>`. With an identity,
« nouvelle partie » (code 0) moved it whole into `history/<folder>-<digits>`
and began an empty one (`personal::begin`); no page showed `history`. The
launch line carried the code as one digit, read by `parse::<u8>`, which also
accepted `+2` and `02`.

**Decision.** The contracts (`contrats.md`, 2026-12-07 at night, on 74ec223)
are the law of the work site; each point cites its section.

1. **The folder** (§1). The first save keeps today's name to the byte,
   `joueur-<key>`: nothing moves on disk, and what each person has today
   becomes « Sauvegarde 1 ». Saves 2 to 99 are `joueur-<key>-s<n>`, ASCII
   digits, no leading zero, in the same game folder (Dolphin's
   `<NEL3AB_PERSONAL_SAVE_ROOT>/<key>/`, an adapter's `<state>/<title>/`).
   A real key ends in 64 hexadecimal digits, and `s` is not one: the suffix
   never reads as a key. The longest name is 100 characters (120 with an
   archive suffix). Save 1 without a usable person falls back to `neuve`, as
   before; a number from 2 without a person has no folder and is refused, so
   that « reprendre n°3 » never plays the common new game without a word.
   Archives keep their form, `history/<folder>-<digits>`; today's readers
   anchor the exact slot name and then require digits, so they never mix the
   first save's archives with another's. The socle's `SLOT` pattern, its
   copies and Dolphin's `saves/*/joueur-*` already accept these names.
2. **The field « sauvegarde »** (§2). It is `0`, `1`, `2`, `0-<n>` or
   `2-<n>` (n from 2 to 99), one writing per value, everything else refused
   (31 refused values in `save-field-vectors.json`, `00`, `+2`, `2-1`,
   `2-07`, `2−3` with a Unicode minus among them). It travels in the launch
   line (fifth field, in the middle, so a cut cannot erase it and leave a
   valid line), in the open order of D17 (third line), and in the session
   file `chosen-save`, which now carries this very text in one rename. The
   proposal wanted a second file, `chosen-save-number`; two files written one
   after the other can disagree after a power cut between them, one cannot.
   A number from 2 requires a person on the line and in the order. The worker
   types it in `nel3ab_protocol` (`SaveNumber`, 1 to 99; `SaveChoice`, new
   game n, unlocked, or resume n), parsed byte by byte without
   `parse::<u8>`, written back by `Display`. `ORDER_MAX` goes from 866 to
   869 bytes (`2-99` or `0-99` instead of `2`); `OPEN_ORDER_MAX` stays 512,
   the longest order going from 339 to 342 bytes.
3. **The worker** (§2.5, §6.1). `0-n` writes a new-game request that names
   the numbered folder; `2-n` opens it if it exists. A missing save from 2 is
   a third answer of `personal::begin`, `Absent`: the room stays on its menu
   with a journal line that names the number only, never the address, and
   nothing is created; an error would restart the worker on the same files in
   a loop. A missing save 1 is still created on resume, because a lobby of
   before counts on it. The lock is always `.personal-locks/<name of save 1>`,
   computed apart and never cut from the folder name: one person never plays
   two saves of one game at once (answer 7), and a worker of before holding
   save 1 excludes them all. Another person plays the same game freely. A
   `chosen-save` that the grammar refuses leaves the room on its menu instead
   of falling back to `Fresh`: only the worker writes it, from a validated
   choice, so a refused value is a damaged file, and a guess would be worse. A
   link, a pipe, more than 4 KiB or invalid UTF-8 still read as absent, as
   `Together::undo` (D38 amended) restores. The value is no longer trimmed:
   a hand-written `2\n` now stays on the menu. A failed write of `chosen-save`
   cancels the launch. `prepare_launch`'s guard `save > 2` disappears into
   the type; a guard « a number without a person » replaces it, with its
   test, and `remember_choice` refuses, before any write, a number whose
   person has no usable key (`...`).
4. **The lobby numbers, lists and names** (§3, §4). « nouvelle partie » for a
   known person takes its number in `lancer`, at launch and not at `begin`
   (a preparation can stay open for minutes), under one lock per person held
   from the « already playing » check to `rooms.lance`: 1 + the largest number
   ever seen, live or in `history`, so a number never serves twice and a
   chosen name never sticks to a reused one. It sends `0` only when nothing
   exists; when it cannot read the game folder it refuses
   (`DOSSIER_INCONNU`) rather than send a bare `0` that would move save 1 to
   `history`. Without an identity, `0` is the common new game, as before.
   `begin` takes `numero` (an `int` from 2 to 99, with `save: 2` only;
   `numero: 1`, a boolean or `null` are refused) and refuses early a missing
   save (`REPRISE_INTROUVABLE`), the cap (`PLAFOND`) and the same game of the
   same person in another room (`DEJA_EN_JEU`); `lancer` counts the cap
   again under the lock and refuses past 99 (`NUMEROS_EPUISES`). The lock
   alone was not enough: the worker creates the folder only after its
   restart, and `lancement_courant` sees the game only once the library is
   updated. `Tablee.lancement_actif` counts a launch the worker took as
   « on its way » until the next game change, for at most `EN_ROUTE`, 60 s,
   a chosen value and not a measurement. `booting` goes to the room without
   the launcher's page and without number or name; the launcher's page gets
   the same message plus `saveNumero`. `Preparation` keeps the number in a
   private attribute. The play journal's `lancement` and `place_debut` lines
   gain `numero` for the launcher's save (a line without it is save 1), and
   `_meme_partie` compares it. `POST /api/salles` takes `numero_sauvegarde`
   (`numero` was already the room's number) and follows the same rule under
   the same lock.
   `GET /api/me/sauvegardes?numeros=1` returns every live save with
   `numero`, `nom` (or `null`), `nom_par_defaut` (« Sauvegarde n », the word
   `carnet.sauvegardeN`) and `id`, 16 lowercase hexadecimal digits, an HMAC
   under the `reperes` machine secret with the person's digest: opaque,
   stable, different per person, and carrying no folder name. Order: last
   written first, an empty save last, then the largest number first. Without
   `numeros`, only the entries of save 1 come back: that is what a page of
   before reads (it shows the first entry and resumes with `2`, save 1).
   `Profil.sauvegardes` counts every live save, and `JeuProfil.sauvegarde`
   shows the most recently written. `PUT /api/me/sauvegardes/nom`, called by
   the carnet only (answer 3), answers 200 with the updated entry, 401, 403
   (the origin guard), 404 `inconnue` (another person's `id` included), 409
   `pris`, 422 `trop_long`, `caractere` or `reserve`, 503
   `fichier_illisible`, and 503 `ecriture` when the write fails (the
   contracts asked for an error without naming its code). The names live in
   `NEL3AB_NOMS_SAUVEGARDES_FILE` (default
   `~/.local/state/nel3ab/sauvegardes-noms.json`, so already in the NAS
   copy), keyed by the person's digest and `<family>/<game folder>/<n>`; the
   worker never reads it. The disk says which saves exist, the file only
   names them: losing it loses names. A name is NFC, trimmed with Rust's
   rule, at most 32 code points, without a character of the Cc, Cf, Cs, Co,
   Cn, Zl or Zp categories; empty, or equal to its own default name, it is
   removed; equal to another number's default name it is `reserve`; equal to
   another live save's chosen name of the same game, ignoring case, it is
   `pris`. Rules 1 to 4 make the file unreadable at reading; rules 5 to 7
   depend on the other live saves, so two equal names stay legal when one of
   the two saves is put away. Writes go one at a time under a lobby lock,
   whole into a temporary file in mode 600, `fsync`, `os.replace`, `fsync` of
   the folder. An unreadable file shows the default names, writes a WARNING
   without name, address or path, and is never rewritten. Reading is bounded
   at 1 MiB, without following a link and without waiting.
   The carnet groups the saves by game, each with a « Renommer » button
   whose accessible name says which save it renames (« Renommer « … » »),
   and a dialog like the nickname's. Names are set as text, never HTML.
5. **The page** (§5.1, §5.2, §3.10). The card reads
   `?strict=1&numeros=1` and decides its mode on the list it read: at least
   one entry with `numero`, numbered; none, D83's mode; both, the list is
   refused whole, like a malformed entry, as are two entries of one folder
   with the same number. A numbered card offers « nouvelle partie », then the
   person's saves in the lobby's order under `nom` or `nom_par_defaut` with
   their date, then « tout débloqué » last; at five saves « nouvelle partie »
   is greyed and says why, and the cursor goes to the first choosable line.
   The choices' identifiers are `0`, `1`, `2` and `2-<n>`, read strictly; an
   identifier it does not know launches nothing. It sends `{save: 2}` for
   save 1, `{save: 2, numero: n}` from 2, `{save: 0}` for a new game, and
   `numero` only in numbered mode. The launcher's loading screen says « Sur
   « Run 100 % ». »; the others still read « l'a lancé sur sa sauvegarde. ».
   The Wii relaunch after the launcher's own launch uses `saveNumero`; without
   it, facing a list that numbers, it refuses and sends to the library rather
   than resume save 1. In D83's mode « tout débloqué » also goes last: an
   empty list says nothing of the lobby, and both modes must then show the
   same card (§3.10), which holds only with one order.
6. **LittleBigPlanet and the socle** (§6.2). No code changes. `personne()`
   of `joueur-<key>-s<n>` gives `joueur-<key>`, so a numbered save plays
   online under its person's account, and each new save without
   `<profile>_USER1` receives the model. LittleBigPlanet 2 and 3 are two
   games: one person may play both at once, and D81's condition 5 sends the
   second room offline.

**Found on the way.**

- §2.6 wrote the same receipt four times in the longest line. The lobby's
  `seat_receipts` refuses two equal assignments, so `launch_prepared` sent
  nothing. The base commit uses four different 53-byte receipts; the line
  stays 869 bytes.
- The card checked its first choice on opening, from the list it had. At the
  cap, a re-read greyed « nouvelle partie », still checked: nothing was
  checked and « Lancer » launched nothing, silently. In Chrome that happens
  when another room creates the fifth save between two openings of the card,
  or on a click before the first read. `choixCoche` keeps the checked choice
  while it can be checked, otherwise takes `premierChoix`.
- A 32-character name overflowed the card: 32 « W » measure 467 px, and the
  fieldset kept that width. The card went out by 133 px at 1024, 1280×720 and
  1280×800 on the shelf (a 352 px card), by 69 px from 1366 to 1680 (416 px),
  and by 224 px in the menu at every size (261 px); 1920 held. `overflow-wrap:
  anywhere` alone fixes it: the name takes two lines, 66 px instead of 42.
  `min-width: 0` and `min-inline-size: 0` added nothing and were removed.
- §3.11 and §7.2 together did not hold in B's branch: rewriting
  `emplacements-salon.json` broke four of C's Vitest tests and the shape check
  of `sauvegardes-banc.mjs`, which stopped five Chrome drivers. With the old
  file put back for the run (SHA-256 checked), those five were green. At the
  integration, C's bench accepts both shapes, and the page's D83 tests read
  the numbered file as it is; the form of a lobby of before, `AVANT`, is
  derived from it (save 1 entries without the four fields). On 2026-12-08 it
  was equal, as read JSON, to the file the lobby wrote at 11c44e2.
- The line splits on blanks: 5 of the 31 refused values (`""`, ` 2`, `2 `,
  `2\n`, `2-3 `) cannot be tried in place on it. `SaveChoice::parse` refuses
  them; the line test says it tries 26 and sets aside exactly those 5. The
  open order tries all 31.

**Proof.** Shared vectors written once by the base commit (11c44e2):
`person-key-vectors.json` gains `numerotes` (21 folders: three addresses at
numbers 1, 2, 9, 10, 42 and 99, plus `...`, `""` and `"   "` at number 2 with
no folder, and 13 suffixes that are not a number), with `vecteurs` unchanged
to the byte; `save-field-vectors.json` is new (9 accepted fields, 31 refused,
9 refused combinations, 3 lines, 1 refused line, 2 orders, 2 refused orders).
Rust (`saves.rs`, `control.rs`, `library.rs`, the protocol), the lobby
(`test_personnes.py`, `test_champ_sauvegarde.py`) and the socle
(`test_emplacement.py`) read them. The 869-byte line crosses the real
control socket whole and each received field is compared; the lobby's
`launch_prepared` writes every vector line exactly to a fake control port.
Seven new golden files (`switch-`, `switch2-`, `x360-`, `ps2-`, `ps3-` and
`ps4-joueur-numerote`, `ps3-lbp-en-ligne-numerote`) beside today's, which
stayed identical to the byte (152 before, 159 after); a throwaway script
showed that, apart from the slot path, each numbered golden equals its
`*-joueur` one, except Switch's `save7.dat` digests (the preparation writes
the slot name into it) and one stderr line for LBP's archives. Mutants seen
red, each on its named test: 24 in the worker (the number ignored, 0 and 100
accepted, `2-1`, `2-07`, `+2`, `1-1`, `2-` accepted, `ORDER_MAX` left at
866, the lock on the numbered name, an absent save created, save 1 no longer
created on resume, a damaged `chosen-save` falling to `Fresh`, a failed write
not cancelling, a number without a person accepted by the line, the order or
`prepare_launch`, save 1 written `0-1`, save 1's folder moved); 39 in the
lobby, 38 in its script plus the origin guard (`trouver` taking `-s1`,
`-s100`, a link or another person's folder, the next number forgetting
`history`, the cap at six and its twin at five, the `inconnue` new game
sending `0`, `saveNumero` to another page and its twin, the published
preparation carrying the number, the per-person lock removed, another person's
names read, a taken, reserved, too long, Cc or Cf name kept, an unreadable
file rewritten, and the fixture without
`NEL3AB_NOMS_SAUVEGARDES_FILE`); 25 in the page, 15 in Vitest, 8 page
mutants built apart and run in Chrome (`relance-numerotee`,
`fiche-numerotee`, `fiche-nom-32`) and 2 in `save-options.mjs` on the real
worker; 3 in the socle (`NUMEROTE` accepting `-s1`, `personne`
keeping the suffix, which sends the numbered LBP golden offline, and a room
playing save 1 for a numbered name); 6 at the integration, on the adapted
tests (the numbered mode no longer filtering the console, twice; a game
without a key linked to nothing; `AVANT` keeping its numbers, twice; an
empty numbered save's note). Red pages added to the gate's controls:
11c44e2 for `fiche-numerotee` and `relance-numerotee`, 4e4d6c8 (the card
without the cut) for `fiche-nom-32`, and 11c44e2 for the carnet's
`renommer` step. One mutant stays green in Chrome: « the rename dialog does
not give the focus back », because Chrome gives it back itself when a
`<dialog>` closes; it is red in jsdom.

**Integration** (2026-12-08). `integration/sauvegardes-multiples` starts at
the base commit 11c44e2 and received E, A, B and C in that order, by merge
commits, without rewriting theirs: the red pages named in the `justfile`
(11c44e2, 4e4d6c8) keep their hashes as long as the branch is merged by
fast-forward and not rebased. Only the built page and its stamp conflicted,
at C; they were rebuilt, never edited (`just contract-check` changed nothing,
`just front-build` left Aïn's bundle as it was). `N3_EMPLACEMENTS_ECRIRE=1`
rewrote `emplacements-salon.json` with the same JSON, which `oxfmt` formats
back to B's bytes, and `N3_SALON_ECRIRE=1` changed no copy. The page's D83
tests were adapted as said above (d3f3e8a), and the red pages joined
`parcours-navigateur-rouge` and `salon-navigateur-rouge` (087edcd). The whole
gate, `just --timestamp`, on that tree: exit 0, 05:21:49 to 05:57:55 UTC
(36 min 6 s). Rust 728 tests passed, 1 ignored; the lobby 2,140; Vitest
2,741 in 199 files; `salles-dore` 24; `moteurs-test` 732; `gpu-test`,
`clip-audio-test`, the Switch, Xbox 360, PlayStation and `abri` tests and
`deploy-check` green (`deploy-check` reads the services of the main tree, not
this worktree). The Chrome proofs ran, since `core/`, `control/`, `front/`
and the drivers changed (D82): 184 steps launched, none failed,
`fiche-numerotee`, `fiche-nom-32`, `relance-numerotee`, `renommer`,
`relance-nouvelle-partie` and `fiche-ma-sauvegarde` among them. `just
save-options-test` passed at 05:58 (20 s, the worker built from this tree).
Then, one by one, the seven red controls, since every one of their drivers or
benches changed (`sauvegardes-banc.mjs` is read through `etats-banc.mjs` and
`parcours-banc.mjs`): parcours 26 passes, the lobby 10, focus 9, states 15,
frame 14, mascot 2, controls 6, each red on its named defect, from 05:58:53 to
06:36:15. Conditions: no production room container before or during (a
watcher every 30 s, 164 readings from 05:21 to 06:43, all empty);
`nel3ab-worker@1` failed, @2 and @3 inactive; the production LittleBigPlanet
services ran; Jellyfin at 0.01 % CPU at 05:21 and 06:43; load average 0.1 to
7.5, CPU pressure avg10 up to 31 % during the Rust build. A waiting loop of
mine spun one core from about 05:59 to 06:13, during the first four red
controls; they are not timing proofs, and all were red as expected.

**Measured** (2026-12-08, UTC):

- Lengths, by the tests: the longest launch line with `2-99` or `0-99`, 869
  bytes (866 with `2`); the longest order, 342 bytes; the longest folder,
  100 characters.
- The names file: the longest legal name weighs 402 bytes with its key, an
  ordinary one 42; 1 MiB holds 2,608 of the first and 24,966 of the second.
- The carnet's list (`_assembler` then `emplacements`), on throwaway folders
  (10 Dolphin games and 10 Switch titles, 400 files per Switch save, a
  5,000-line journal, a 20-game catalogue), 20 runs per measure, 4
  alternating rounds, 04:03:01 to 04:03:32. Medians: 11c44e2 with 20 saves,
  86.5 / 72.7 / 71.2 / 73.6 ms; the branch with 20 saves, 75.2 / 74.5 / 72.7
  / 74.6 ms; the branch with 100 saves (5 per game, the cap), 163.4 / 164.2 /
  162.9 / 158.5 ms (max 204.6). Listing each game folder costs nothing
  visible at an equal number of saves. The time doubles at five per game,
  where five times more files are measured; the share of each step was not
  separated. The machine was loaded by the other work sites (load average 5
  to 7, CPU pressure avg10 from 0.5 to 21 %): a trend, not a fine comparison.
- The card in Chrome after the fix: 352 px from 1024 to 1280×800 on the
  shelf, 416 px from 1366 to 1680, 634 px at 1920; 261 px in the menu; a
  32-character line 66 px high (72 px at 1920 on the shelf, on one line).

**Not proven.** The labs of `contrats.md` §7.6 are still to come: no real
room has played a numbered save. Nothing has run a real Ryubing, Dolphin or
RPCS3 on `-s2`, nor sent a launch from the real lobby to the real worker: the
two languages meet only through the vectors, and the Rust side through the
real control socket. `run()`'s wiring is held by no test, because it starts
Docker: `Busy` and `Absent` leading to the menu, the `-s<n>` name passed to an
external room's script, Dolphin's mount of a `-s<n>`. The Switch lab must see
`joueur-<a>-s2` born from the template with save 1's tree unchanged, the
resume of each, the rename seen in the card and not on Bo's page, two rooms
of one person refused, a restarted worker coming back on save 2 (after a new
game n°2, `chosen-save` reads `0-2`, not `2-2`, and the room reopens `-s2`
without putting anything away), and the cap. The PS3 lab must see a `-s2`
online on a lab Refresh (D84's production holds 10.213.62.0/24 and
10.213.63.0/24, so the lab takes other subnets and a lab patch), save 1's
`_USER1` unchanged, and a killed room's loan returned to `-s2`. The Dolphin
lab must see the `.gci` in `-s2`, the Wii NAND linked to save 2, and a device
change after a new game n°n resuming save n. Switch 2, Xbox 360, PS2 and PS4
have only E's golden files. Also not proven: going back to a worker of before
with `chosen-save` at `2-3` (§7.5 excludes it); `spikes/switch-room/bridge`,
which depends on the protocol for `PlayerSlot` only, was not rebuilt; phone
sizes (D82), emoji and CJK names; the 60 s of `EN_ROUTE`; gitleaks did not
run on this machine.
(The review and the three labs followed the same morning, and two branches
corrected what they found: « D86, review and labs, 2026-12-08 » below.)

Known gaps, outside the contracts: a reloaded page whose list has not
answered yet, is mute, or has no identity on the route still relaunches
`{save: 2}`, save 1, on a Wii device change. The lobby could tell the number
to the launcher's page alone in `Room.lancement` (`vue_par`); §3.6 says
nothing of it, and it is a question for the next step. The preparation line
« Sauvegarde : ma sauvegarde » does not name a numbered save, since the
published preparation carries the code only. `saves.mjs`, a live-room driver,
targets `#picker` and has been stale since before this work; it was neither
fixed nor run. A permanent test comparing each `*-numerote` golden to its
`*-joueur` one, and the socle's mutants in `docker/test_salles_dore.py`'s
`MUTANTS`, are left to decide.
(The reload gap and the preparation line were corrected on 2026-12-08,
below.)

Until « Ranger » (answer 4, second step), freeing a place at the cap is the
owner's: move the folder, with no room of that person open on that game, to
`history/<its name>-<digits>`, the name `personal::begin` gives. Each Switch
save costs about 452 MB even empty (measured 2026-11-20; about 455 MB in
the Switch lab of 2026-12-08, below), five of them about 2.3 GB per person
and per title. `history/` may not exist yet: create it first.

**Going live** (`contrats.md` §7.5, by the owner; only step 4 needs sudo):

1. No room open: no active `nel3ab-worker@N`, no room container. The
   production LittleBigPlanet services (`nel3ab-lbp-*`) stay as they are.
2. In `/home/souhib/nel3ab-retro`, on `main`: `git merge --ff-only
   integration/sauvegardes-multiples`. The defects branch comes with it: its
   own steps (D32, D36 amended; `docs/etat-du-projet.md`, 8 December) apply,
   the Switch lists raised to the title level among them.
3. **The worker first**: `cd core && cargo build --release -p nel3ab-worker`.
   The page is inside it; the next start of a room takes it. A new worker in
   front of the old lobby does what today's does (§3.10).
4. **The lobby next**: `sudo bash deploy/mettre-en-service.sh`, which ends
   with `just deploy-check`; go on only if it is green. In the other order, a
   new lobby in front of an old worker would refuse every « nouvelle
   partie » of a person who already has a save (`0-n` and `2-n` fail
   `control::parse`).
5. `just deploy-check` again.
6. In a real room: a game with a save shows the list; « nouvelle partie »
   creates `-s2`; `journalctl -u nel3ab-control | grep "liste stricte"` stays
   empty.

Rollback in the reverse order (the lobby first, then the worker), with no
room open. No new dependency, so nothing to add to the Souverain environment
(`deploy/salon-importable.sh` checks it anyway).

#### D86, review and labs, 2026-12-08: what the review and three labs saw, what was corrected, and what remains

**The review** (06:45 to 07:17 UTC, on a frozen copy of 305c24c; the
worktree was not touched). Twelve points.

1. Medium. A game folder that exists but cannot be listed (no read right,
   EIO, EMFILE) counted as empty: `_enfants` swallowed every `OSError`. The
   lobby then sent `0` for « nouvelle partie », and the worker moved save 1
   into `history`: what answer 1 excludes, and what `DOSSIER_INCONNU` was
   meant to prevent. The cap fell too: five live saves and an archive of
   save 6 gave `0-7`. `trouver` had the same cause and hid every save of
   such a game, where 74ec223 still found save 1.
2. Medium, the known gap above: a reloaded page relaunched `{save: 2}`,
   save 1, on a Wii device change when its list had not answered yet, was
   mute, or the route had no identity.
3. to 10. Weak, mostly guards without a test of their own. `begin`'s early
   cap refusal: its mutant (B3) stayed green, because `lancer` refuses too;
   the « cap at six » mutant counted in **Proof** above changed both at
   once, so that paragraph overstated what the lobby's mutants proved
   (CLAUDE.md: « Two guards that each suffice hide each other's mutant »).
   The « tout débloqué » filter of `deja_en_jeu` (B2 green). Renaming
   without a change (B4 green). Reserved names tried from 1 to 9 only (B5
   green), and look-alikes passing rule 6: « Sauvegarde 4 » with a no-break
   space, U+2007, two spaces or a fullwidth digit. A temporary names file
   left for good by a SIGKILL between its creation and `os.replace` (B6
   green). The worker's numbered open order (D17): A1, bringing `2-n` and
   `0-n` back to save 1, stayed green on 306 tests. `POST /api/salles` with
   `cle` followed the numbering rule, not `DEJA_EN_JEU`. The identity filter
   of `derniere` (C1 green).
11. Documentation: the manual `mv … "history/…"` of `docs/switch-room.md`
    and `docs/playstation.md` fails when `history/` does not exist, which is
    now common, since « nouvelle partie » moves nothing.
12. Recorded, not counted: a `chosen-save` that is a link, a pipe, over
    4 KiB or invalid UTF-8 still reads as absent, so `0`, save 1, and not
    the menu of §2.5 (`Together::undo`, Decision 3 above).

**The labs** (`~/nel3ab-labo/sauvegardes-multiples/labo-{dol,sw,ps3}/`,
each on a frozen copy of 305c24c, the worker built from it, the lobby's code
from it, Chrome with real clicks, containers under a lab prefix, never a
production room).

- Dolphin, 06:46 to 07:20 UTC. GameCube saves 1 and 2 each wrote their
  `.gci` into their own slot and resumed it. The Wii NAND link pointed at
  save 2, but nothing wrote: the EXDEV defect, older than D86, now the
  amendment of « 10 November 2026: imported saves and account ownership ».
  A Wii device change after « nouvelle partie » n°n resumed save n from the
  real page, and its reloaded twin refused. Two rooms of one person were
  refused by the lobby, and by the worker's lock for a line sent by hand. A
  GameCube and a Wii file with one cleaned key were listed together.
  `Absent` kept a room on its menu; a worker killed on `0-3` came back on
  save 3; a new lobby before an old worker refused every new game, as
  **Going live** says.
- Switch, 06:50 to 07:23 UTC, Mario Kart 8 Deluxe. The nine points of
  §7.6: `-s2` born from the template with save 1's tree unchanged, each save
  resumed with its own Mii, the rename in the card and never on Bo's page, a
  restarted worker back on `-s2`, the cap greyed and refused (the page of
  11c44e2 sent `save: 0`, and the lobby refused it). Found: a page flagged
  « banc » escaped `DEJA_EN_JEU`, which read `lancement.par`, empty for such
  a page, while the line still carried the proxy's login (the worker's lock
  held); an old race, `pads.py` writing `devices.json` with `write_text`
  (empty, then filled) while `serve` read it as soon as it existed, which
  stopped a room with `JSONDecodeError` before its engine on a loaded
  machine; the launcher's page left on « … démarre » after the worker
  refused; and a slot born from the template that the game never wrote,
  listed « écrite le 8 septembre », since `copytree` keeps the template's
  dates.
- PS3, 06:47 to 07:50 UTC, LittleBigPlanet 2 against a lab Refresh on other
  subnets than production's. A new game made `-s2`, online under the
  person's account with no `-s2` account file, the lab's levels on screen;
  save 1's profile and its 489 files unchanged, and save 1 online again
  after; two saves of one person in one game refused by the lobby (ordinary
  pages) and by the worker's lock, while Bo played the same game in the
  second room; the room script killed by SIGKILL during save 2 with its loan
  out, and the next start stopped the orphan and returned the loan to
  `-s2`. Found: the same « banc » gap; one RPCS3 crash on the first start
  after the orphan's stop (« RSX Worker 7: … Unimplemented BEM class
  instruction », exit 154), cause not established, nothing linking it to
  numbered saves, and the next identical start played; and a page that
  never learnt its room was back on its menu (« Aucune image en 6 min 06 »).

**Measured in the labs** (2026-12-08, the three labs at once on one
machine, CPU pressure avg10 up to 85 to 87 %: orders of magnitude, not
comparisons).

- A new Switch save weighs about 455 MB on disk (455.1 to 458.0 MB per
  slot), nearly all of it the template's copy (452.8 MB, 240 files). Mario
  Kart 8 Deluxe's save itself is 263,264 bytes at birth and 951,264 once
  written. Five saves of one title: about 2.3 GB per person. This is the
  latest figure for the « about 452 MB » measured on 2026-11-20.
- Copying the template (`initialise` of the frozen copy, 7 runs on
  throwaway slots): 0.275 to 0.304 s, median 0.293 s, for 452.7 MB, with the
  page cache warm (seven starts had just read the template). A cold cache was
  not measured: emptying it needs root. In the real rooms, from the script's
  start to its first `docker`: 0.27 to 0.58 s when the slot is born, 0.03 to
  0.07 s when it exists.
- A new LittleBigPlanet 2 save in layout C (D77): 1.24 GB on disk
  (1,240,133,632 bytes at the lab's end), mostly `dev_hdd0/game/NPEA00243`,
  1.1 GB that RPCS3 installs from the disc into the new slot at its first
  start; that first start reached RPCN after 2 min 33 s. The 1.24 GB
  reading was Bo's save 1 after a resumption. Ana's save 2, in the room
  that writes the share, weighed 23 MB after its first game. Both readings
  are for LittleBigPlanet 2.

**Corrected** on two branches from 305c24c, each fix with its failing test
first, its twin and its mutants seen red.

- `chantier/sm-corrections-wii`. The Wii NAND (638d3a7, the amendment named
  above). And `devices.json` (88a668d): `pads.py` publishes it under a fresh
  name created from the folder's descriptor (`O_EXCL | O_NOFOLLOW`), then
  `os.replace`, which replaces a link instead of writing through it;
  `read_devices`, in `docker/switch-room.py` and in the socle's
  `lancement.py`, rereads a missing, empty or unfinished file every 50 ms
  until its 10 s deadline, without following a link or waiting on a pipe, at
  most 64 KiB, and `test_differentiel` keeps the two copies equal. On the
  code of 305c24c the new test fails with the lab's very trace,
  `JSONDecodeError: Expecting value: line 1 column 1 (char 0)`. Sixteen
  mutants: N1 to N8 for the NAND (N8 red in the lab only), W1 to W3, R1,
  R2, D1, S1 and S2 for `devices.json`, all red. In
  `just switch-controls-test`, the helper with real virtual pads left a
  regular, root-owned `devices.json` in mode 644 and no provisional file.
  The second review tested the rename itself through the helper's entry point.
- `chantier/sm-corrections-salon`, the lobby. Defect 1: only an absent
  folder is empty; any other error raises `DossierIllisible`, so `begin`
  and the launch answer `DOSSIER_INCONNU`, the strict list answers 503
  naming the console family (the journal's WARNING names nothing), and the
  carnet skips that game; the review's two `chmod 0311` reproductions are
  tests, by function and by the real socket. Defect 3: a test of `begin`
  without `direct`. Defect 4 and the labs' « banc » gap: a launch keeps
  `personne`, the digest of the identity the worker received, only for a
  personal save, in memory and never published or written, and
  `deja_en_jeu` compares it; the lobby refuses only what the worker would
  refuse, and a bench page's journal stays empty. Defect 5: renaming to
  the same name, or changing its case, answers 200. Defect 6: rules 5 and
  6 compare under NFKC, case folded, every decimal digit brought to ASCII,
  blanks reduced to one space, up to 99; the kept name stays as written.
  Defect 7: `retirer_provisoires`, at the lobby's start, removes only
  regular files named exactly `.<name>.<12 hex>`. Defect 9: `POST
  /api/salles` with `cle` answers 409 `DEJA_EN_JEU` under the person's
  lock. The template's dates: a file with the template's path, size and
  nanosecond date counts in the size, not in the last write; the template
  is the `template` key of the room's configuration, read by `lstat`
  without following links. « Older than the slot's birth » was rejected:
  Python does not read a birth time on Linux, and a restore
  (`switch-saves.py restore`) copies dates too, so a restored save would
  call itself empty. The preparation's save: `Room.numero_prepare`, only on
  the preparer's page; the published preparation does not change. A launch
  the worker did not start: each `booting` carries a launch identifier, and
  `Room.demarrage_rate` publishes the failed one to every page when a new
  worker, started after the agreement, serves its menu or another game, the
  rule `Demarrages.vu` already held for the start habit (D43, point D05);
  it now answers `"ailleurs"`, and `follow_seats` broadcasts when it
  changes.
- The same branch, the page. Defect 2: `Room.lancement.numero`, filled only
  by `Room.vue_par` for the launcher's own page (Bo reads `null`); the page
  relaunches that number after a reload too, refuses a present field it
  cannot read (`null`, 0, 100, a boolean, a text), and relaunches save 1
  only for a lobby of before whose list does not number. The preparation
  line names the save on the preparer's page (« Run 100 % »,
  « Sauvegarde 1 », « ma sauvegarde » without a list) and reads « la
  sauvegarde de Bo » elsewhere. The loading screen says at once « Le jeu
  n'a pas démarré : la salle est revenue sur son menu. », with « Choisir un
  jeu » for whoever chooses. Defect 10: `crochets.test.tsx`. Chrome:
  `relance-numerotee` rewritten for the review's three cases,
  `preparation-numerotee` and `chargement-revenu` new.
- Forty-one mutants on that branch, each red on its named test, five of
  them page mutants built apart and run in Chrome. One was green first:
  « the broadcast follows the game only », hidden by `follow_seats`'s first
  broadcast; the test now waits two rounds before changing `/roms`, and a
  unit test in `test_idle_room.py` joined it.
- Defect 11: `mkdir -p history` before the `mv` in both guides.

**Integration** (2026-12-08). Merge commits again, no rebase, so the red
pages named in the `justfile` keep their hashes: f478ead merged
`chantier/sm-corrections-wii`, 309d603 `chantier/sm-corrections-salon`. No
conflict, since the two branches share no file; `just contract-check`
changed nothing and the page's stamp was up to date, so nothing generated
had to be remade. b247865 adds the page of 305c24c to
`parcours-navigateur-rouge` for `relance-numerotee`,
`preparation-numerotee` and `chargement-revenu`. The whole gate, `just
--timestamp`, on b247865: exit 0, 10:07:48 to 10:43:37 UTC (35 min 49 s).
Rust 735 tests passed, 1 ignored (653 in the workspace, 81 GPU, 1 clip,
counted as above); the lobby 2,208; Vitest 2,748 in 200 files;
`salles-dore` 24; `moteurs-test` 732; `switch-capture-test` 112, with
`test_pads_devices.py`; `gpu-test`, `clip-audio-test`, the Switch saves,
Xbox 360, PlayStation and `abri` tests green; `deploy-check` green, saying
this worktree is not the tree the services run. The Chrome proofs ran (77
files they read differ from `main`): 186 steps launched, none failed, the
three new ones among them. `just save-options-test` passed, 10:45:19 to
10:45:38. Then, one by one, the red controls whose driver or bench changed
(`parcours.mjs`, and `parcours-banc.mjs`, which `reglage.mjs` and
`cadre.mjs` read too): parcours 27 passes (58 steps), controls 6 (13),
frame 14 (31, and its guard `garde-voit` green on 03b21c0, as it must be),
mascot 2 (5), each red on its named defect, 10:45:44 to 11:05:06. The
documentation commit after b247865 changes only `docs/`, which no recipe of
the gate reads. Conditions: no production room container and no active
`nel3ab-worker@N` before or during (a watcher every 30 s, 111 readings from
10:07:47 to 11:04:56, all empty; `nel3ab-worker@1` failed, @2 and @3
inactive); Jellyfin from 0.00 to 2.99 % of a core during the gate, up to
20.09 % during the red controls, not touched; load average up to 7.39, CPU
pressure avg10 up to 29.6 %. The red controls are not timing proofs.

**What remained before the second review.**

- Defect 8: the worker's numbered open order had no test of its own;
  no page calls that route yet.
- Defect 12, as recorded.
- The reason of a worker's refusal (the person's lock, a missing save, the
  Switch held, a crash before the engine) is written only in the worker's
  journal: `/roms` does not publish it, and publishing it needs a field on
  the core side. A page that launches outside a preparation (an unknown
  console) has no launch identifier for its own screen. The path « refusal,
  then the worker serves its menu, then `demarrage_rate` » was seen only
  against a fake `/roms`; it depends on the machine's two wall clocks; the
  few milliseconds where a new worker publishes the game as `current`
  before `mark_idle` are not measured; and an engine that crashes after its
  start, as in the PS3 lab, was not tried against it.
- After a lobby restart during a game, the lobby no longer knows who plays:
  `DEJA_EN_JEU` falls back on the worker's lock, without a word to the page.
- A reloaded bench page refuses the Wii relaunch: its launch has no marker.
- The template rule holds for Switch only. PS3's LittleBigPlanet model is
  written with fresh dates, so a PS3 slot never played reads as written on
  the day it was born; and a remade Switch template would give older slots
  the old template's dates back.
- The Wii limits written in the amendment above.
- The `devices.json` race is reproduced on a fake clock with a slow writer,
  not on a really loaded machine; the socle's copy of `read_devices` is held
  by the equality of its syntax tree with switch-room's, not by a test of
  its own `serve`.
- The RPCS3 RSX crash; the template's copy with a cold cache; LittleBigPlanet
  1 and 3 on a numbered save; Switch 2, Xbox 360, PS2 and PS4 numbered saves
  in a real room; phone sizes (D82).
- « Ranger », the second step.

**Going live** does not change. The Wii fix is in the worker; `pads.py` is
mounted from the main tree at each room start (`TOOLS`); the lobby's new
fields (`lancement.numero`, `numero_prepare`, `demarrage_rate`, the launch
identifier of `booting`) are absent from a lobby of before, and the new page
then does what it did: save 1 when the list does not number, and the loading
screen of before.

#### D86, second review, 2026-12-08: a personal Dolphin save cannot fall back to the room's save

The review of 43618d1 reproduced a personal Wii launch in a session path
containing `=`. The worker refused the value because Dolphin would cut
the path at that character. It logged the failed preparation and still
launched Dolphin, which could use the room's NAND. In the earlier lab,
removing the argument also sent the personal save's write to the room's
shared slot. A failure to prepare a personal Dolphin save now keeps the
room on its menu, clears the mount
receipt and releases the person's lock before waiting. A shared save keeps
its previous handling. The worker also refuses a present but unreadable
`chosen-save`; a missing file still uses the default for older sessions.

The tests follow the worker's launch path through a process that records
Dolphin's arguments. Opening on `0-2` and `2-2` passes the second save's
exact NAND path. An invalid NAND path keeps the room on its menu with the
common save intact. The two real Wii games that proved saving and resuming ran in
the earlier lab. The helper's entry point is also tested with simulated
input devices, checking the complete list at the rename and before
serving commands.

The whole local gate passed from 21:17:15 to 21:52:59 UTC (35 min 44 s),
with 186 Chrome steps. Removing the NAND argument or dropping the number
from an open order each failed the new worker test. Restoring the direct
write of `devices.json` in the helper's entry point failed the atomic
publication test. The tests of the bad NAND path and unreadable save
choice also failed before their respective corrections.

**In service, 2026-12-08 at 22:01 UTC.** Main advanced to 6b1e2fb while
the lobby was stopped and no room was running. The six Switch update lists
and the two add-on lists were installed and read back at title level
(99 add-ons for Smash, one for Mario Kart 8 Deluxe). The three personal
Smash saves and their per-slot lists had the same bytes before and after the
deployment. Each slot takes the new lists at its next launch. The worker
was rebuilt before the lobby restarted at 22:01:04 UTC. `deploy-check`
passed and the deployed HTTPS endpoint answered 200. The same release
worker served the new save cards in an isolated browser test with
disposable saves. Production saves were observed without launching a game.

#### D86, recovering a personal-save refusal after a lobby restart

The worker holds the same file lock for all saves of one person and game.
Restarting the lobby used to lose its in-memory launch record. Someone asking
to play that game from a second room could get as far as the loading screen
before the worker refused the duplicate. The lobby now reads the device and
inode of that person's first-save lock and asks the other numbered rooms
which worker holds it. The query goes through the worker's private control
port and also reaches rooms whose players have yet to reconnect to the lobby.
An old lock file is insufficient. The answer comes from the lock file
descriptor still held by the worker. The control thread reads its identity
without extending the life of the save or taking over Dolphin's cleanup.
The browser uses the existing refusal message. The original launch record
still covers the interval before the worker takes its lock.

The regression starts a new lobby registry with the first room's worker still
holding save 2, then tries to resume from the second room. It expects the
first room's number and no launch order sent. Releasing the lock while
leaving its file in place lets the second room resume. The new private query
works after the worker upgrade. An old worker keeps the existing launch
behavior and safety lock.

### D87: A quick FPS and latency toggle, and a separate service health probe, 2026-12-10

Since 2026-12-13, the room column offers « FPS et latence » in its main
controls, next to the clip button during a game. The switch is off on
first use and remembers the choice in the browser. The numbers reuse the
existing half-second media snapshots and the cadence calculation from
« Ta liaison ». FPS counts canvas paints over at least one second. Latency is
the network round trip to the worker, measured on the input socket. A missing
measurement is a dash. A full measurement window with zero paints shows zero
FPS. The numbers live in the column, outside the picture.

The black box already records gameplay and machine activity. A separate
systemd timer checks that the catalogue responds locally and through HTTPS,
that open rooms answer the lobby, that the ROM and save filesystems have
space, that the black box still writes, and that the NAS backup has a recent
successful receipt. It persists only its latest report and journals confirmed
failures, changes of cause and recoveries. Two failed readings avoid an alert
during a normal restart. It runs once a minute without starting a room or
touching its files. Five live readings on lgf at rest took 131–141 ms elapsed
on 2026-12-10. See [surveillance](../surveillance.md) for what each check proves.
