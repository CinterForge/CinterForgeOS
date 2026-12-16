# CinterForge — Beta 1 Engineering Handoff

**Date:** 2026-11-07  
**Type:** Implementation status, evidence and open decisions. This is **not** an architectural contract.  
**Source baseline:** Ten user-supplied repository ZIPs extracted under `CinterForgeWorkspace/`, and separately supplied Converter UI Launch changed-files ZIP. No access to live HOPE-DEV Build receipts, deployed Website, or the newly created Desktop repository.

## Accepted architecture decisions

1. **CFOS Ubuntu first.** Recover pinned Ubuntu 24.04 AMD64 and validate Linux/Windows toolchains, WebKitGTK, reproducible Builds/VM locations and retained upstream apps. Do not start a Mac-only/file-only Host prototype.
2. **One Python Host Application Shell** supporting macOS `WKWebView`, Linux WebKitGTK, Windows WebView2 and the optional Steam HTML Surface backend. Preserve complete Steam-derived input/window/JS event semantics, not the game engine.
3. **Real HTTP service path.** The existing Python Host launches a private named Python environment and Python HTTP service. The Shell waits for readiness, navigates the browser to the service URL, enables approved JS capabilities, and supervises shutdown on all three platforms.
4. **Desktop and Converter** are separate product repositories/owners consuming the shared Host. OS uses the same framework with CFOS-specific guest controls. Applications ship directly or optionally through Steam.
5. **Steam repository becomes a Steam SDK adapter/example.** Steamworks SDK, callbacks, auth and `ISteamHTMLSurface` stay there; SpaceWar/game behavior and app-specific code/artwork leave; all first-party product behavior lives in HTML/JS and product-owned services.
6. **`cinter-curl`** is a general native HTTP API with GET/POST/PUT/PATCH/DELETE/HEAD/OPTIONS/custom methods, streaming, cancellation, TLS verification and optional Cloudflare support with external credentials; unrelated to UI and usable by headless clients.
7. **Document, do not presume away, repository dependencies.** The [Repository Dependency Graph](CinterForge%20Repository%20Dependency%20Graph.md) differentiates observed source/script edges from proposed artifact interfaces. Do not replace any edge without an explicit owner/behavior decision.

## Evidence from supplied source and terminal output

| Area | Evidence | Confidence / what it does not prove |
| --- | --- | --- |
| Python Host | Uploaded Host includes `CPH inject`, `verify-app`, named `cinterenv`/`convertenv` example manifest and release `2026.7`; prior report said 22/22 host tests passed | Code presence and prior report, **not** a fresh test executed on HOPE-DEV here |
| Converter native Mac build | User terminal shows successful `./CC build mac` native CMake/Swift/lipo and smoke | Build passed in the supplied run; not a release or complete app |
| Converter macOS Stage | User terminal shows `Cannot distribute missing self-contained engines: assimp, ffmpeg, ffprobe, magick` | Explicit blocking failure; `--allow-partial` is development-only |
| Converter macOS Test | User terminal shows failure: expected staged `.app/Contents/MacOS/ConverterCLI` absent | Consequence of failed Stage, not independent backend success |
| Converter Mac UI launch patch | Separate `CinterForge_Converter_Linked_Python_Host_UI_Launch_Changed_Files_2026-11-07.zip` supplied; prior report claimed 50/50 tests | Uploaded canonical Converter ZIP does **not** establish patch application; reconcile current HOPE-DEV files before modifying |
| Steam | Uploaded Steam source contains `CHTMLSurface`, game-engine components, Steamworks and generic service/networking features | Reuse inventory needed before extraction; no claim that generic Host shell is implemented |
| Repository edges | Server → CFOS CLI, CFOS → Server `cf` code and WebApp packaging, WebApp → Code/Voxel/Plugins, Converter → Server/Plugins/WebApp | Verified as static file references only, summarized in the Dependency Graph |
| Website and Desktop | ZIP contains older `cii_website`, not current `cinterforge_website`; no new Desktop ZIP | Cannot certify their latest local state or exact dependency graph |

## Required engineering sequence and gates

| Priority | Work and owner | Completion evidence required |
| --- | --- | --- |
| **0** | CFOS: recover Ubuntu 24.04 AMD64 environment | Fresh/setup replay, boot, SDK/toolchain validation, actual upstream Linux app launches, Linux/WebKitGTK and Windows compilation/test runtimes, signed/hashed receipts |
| **1** | Python Host + Steam extraction: shared full Application Shell on all targets | Shared C/C++ contract, real Python HTTP service, browser load, mouse/keyboard/resize/focus/navigation/JS bridge, process exit and resource cleanup; real macOS/Linux/Windows execution |
| **2** | Desktop + Converter: independently packaged applications | Desktop serves staged WebApp + Server; Converter serves its own UI/backend with pinned conversion engine closure; both pass Setup/Build/Stage/Test/Launch on each target |
| **3** | Steam: thin adapter and SDK Example | Steam-native `ISteamHTMLSurface` parity; optional Steamworks JS capabilities; no SpaceWar game/product code; direct apps unaffected |
| **4** | Distribution + Beta product acceptance | Installable package closure, publish/restore, source/license privacy, website/Collection/Cinter/Forge/Code/Voxel/OS and native product checks |

Product/content WebApp work can continue independently of the CFOS native prerequisite. Platform acceptance is simultaneous in design and test matrix: no Windows “success” based solely on Linux cross-compilation; real Windows launch needed.

## Architecture decisions still open — do not auto-refactor

- Server ↔ CFOS cycle: preserve until ownership of `cf` IO and native orchestration is explicitly decided.
- WebApp's source-based browser producers: decide per Code/Voxel/Plugins edge whether to retain direct source build or publish a separate producer artifact.
- Converter's Server indexing/publisher and Plugins/WebApp input paths: decide what moves to generic Host, what stays domain-owned and whether direct assets are staged first.
- Corporate Website canonical checkout and actual Desktop repository: inspect current sources before updating the graph or supplying source patches.
- Steam extraction inventory, renderer and JS API compatibility: catalog method/event surface and compare with full Mac/Linux/Windows Host backends before deleting any native code.

## Patch discipline

Use latest applied HOPE-DEV source as authoritative; uploaded ZIP snapshots can lag behind prior patches. Do not reapply prior drops, change files unrelated to the requested work, or replace newer source with an older snapshot. Future implementation drops must include changed source, updated public HopeDocs architecture and a dated handoff; public architecture documents describe the design, this handoff records implementation evidence. Generated artifacts go only under sibling `<repo>/../Builds` or installed `steamapps`, not into source checkouts.


## November 7 — CinterForgeTerminal repository rename and command work

The new requested repository identity is **CinterForgeTerminal**, superseding
`cinterforge-python-host` as a checkout/repository name. The native
`CinterForgePythonHost` library and `cph_*` C ABI stay stable for existing
consumers; GitHub remote rename and consumers' source checkout relocation
require coordination outside this extracted workspace.

The current extracted source now contains a Python terminal command helper,
Bash/zsh/PowerShell shell-init bindings generated under Builds, a real Bash
PTY command test, and authenticated Bedrock status/EULA/install/start/stop
routes. `help`, `help debugger` and `help bedrock` describe only implemented
request operations. Test acceptance of a Bedrock EULA is isolated in a
throwaway Builds test area; no real EULA acceptance, download, or Bedrock
server launch has been performed for the user.

**Scope limitation:** source/HTTP/PTY tests do not establish that a native
WebView window, macOS guest shell selection, Windows ConPTY, Steam adapter,
or cross-platform launch is complete. Native inspector opening likewise
requires a client-side WebView implementation that consumes the queued
`debugger` request. All three-platform acceptance remains open pending the
pinned `webview/webview` runtime and target execution environments.

**Validation performed in the mounted Linux execution environment:**
`./CPH build`, `./CPH stage`, and `./CPH test` passed for Linux/x64 with
29 Python tests passing. CMake's two native smoke tests also passed.
The new immutable staged artifact is
`Builds/Python/Host/linux/x64/2026.8`, including the complete authored
`examples/shell` service and `help`/`debugger`/`bedrock` helpers.
EULA installation tests use an isolated test `Builds` root and perform no
real download or license acceptance for an end user. There is no evidence
of actual macOS/Windows launch certification or Bedrock server start.

## November 7 — Companion-style Cloudflare publishing

The extracted `CinterForgeTerminal` source has a new channel-selecting publisher
at `host/publishing/release.py`, using the existing, proven Companion R2 sync
transport migrated into `host/publishing/cloudflare_r2_sync.py`. The
`./CPH publish all` command chooses `--channel dev|production` and
`--product terminal|host-sdk`. Development maps to `cdn-assets-dev`;
production to `cinterforge`. The product default is the **executable**
CinterForgeTerminal application, not the SDK. Three platform stages, exact member
hashes, safe paths, immutable ZIPs and channel manifests are required.
Production also requires application rights, native (not Wine) receipts tied
to the stage hash and an explicit promotion flag. Host SDK is dev-only.

**Implementation evidence in this execution environment:** Linux/x64
`./CPH build`, `./CPH stage`, `./CPH test` passed on the updated
`2026.9` Host stage, with 37 Python tests passing and native RPC, queues,
Zeroconf and publishing tests passing. A Linux native test receipt was
recorded in `Builds/Python/Host/Tests/linux/x64/2026.9/receipt.json`.
Publishing tests used mock R2 responses and throwaway Builds directories.

**Not verified / blocked:** No live Cloudflare transfer was performed (no
credentials supplied). The mounted tree contains a Linux/x64 Host stage but
not current Mac, Windows or three-platform **CinterForgeTerminal application**
stages. A real `./CPH publish all` therefore correctly refuses to publish
incomplete outputs. Nor does it establish a runnable WebView/terminal app
on any additional platform. The unified Server `./Cinter publish ...`
dispatch has not been altered; the new publisher is currently the owning
`./CPH` lifecycle command. The CinterForgeTerminal Application Stage, target
execution receipts and exact install/restore path remain the next release
integration work. This change does not modify Cloudflare configuration or
existing Server/Companion publisher source.


## CinterForgeTerminal copy-first LinuxKit/PowerShell migration (November 7, follow-up)

**Implemented in the latest extracted workspace:** copied `CinterForgeOS/build/linux/` into `CinterForgeTerminal/linuxos/`, the complete CraftMaster Bedrock installer/validator/guest bootstrap, the intact CFOS Setup and Colima scripts under a retained legacy subdirectory, and the original Server `setup_cinterforge.sh` for requirements migration inspection. Added CinterForgeTerminal's LinuxKit-only dispatch, extra bundle stage under `Builds/CinterForgeTerminal`, EULA guard before Bedrock acquisition, PowerShell package manifest/provisioning, Mac toolchain PATH facade, and Server-owned requirements staging into the existing Host environment manager. Original CFOS and Server working code remain unchanged.

**Not implemented/certified:** native macOS LinuxKit/Rosetta execution on HOPE-DEV, a three-target Python environment and runtime bundle from a clean machine, the complete PowerShell portable runtime fetch and actual shell smoke on all targets, a target Windows runner, installed Windows GUI, and Server's final cutover from legacy Setup. The copied source still includes dormant Ubuntu code and a preserved Ubuntu glibc compatibility-container step; CinterForgeTerminal dispatch does not build an Ubuntu guest. CinterForgeTerminal currently depends on existing host `linuxkit`, Docker/Colima and Xcode tools. Do not delete the original CFOS scripts or present the target bundle as production-ready until the consumer handoff is verified.


## November 7 — Bedrock developer Setup EULA prompt

**Implemented in the available CinterForgeTerminal source:** the existing LinuxKit Setup and direct LinuxKit acceptance script now share `linuxos/bedrock_consent.py`. When no Bedrock acceptance receipt exists, an interactive developer invocation prints the official Minecraft EULA, Privacy Policy and Bedrock download links, and accepts only the literal `accept` response. The helper uses the existing BedrockManager receipt under sibling `Builds`; packaged users retain the existing trusted WebView flow. Decline or noninteractive invocation without recorded consent stops before the legacy downloader is entered. The existing Bedrock/Rosetta installer and LinuxKit VM pipeline are not replaced.

**Validation scope and caveats:** unit tests exercise acceptance, decline, noninteractive refusal, reuse of the shared receipt, and link presentation without downloading Bedrock. No Bedrock server download or Mac LinuxKit launch was performed in this environment. On HOPE-DEV the next `./Cinter setup all` should now prompt only when consent has not already been recorded; all downstream environment and runner prerequisites remain independently required.


## November 7 — HOPE-DEV Setup log: target-runner prerequisite

The November 7 uploaded `CinterForgeTerminal-setup-all.log` shows CMake
reconfigured automatically after the renamed checkout was detected. It shows
LinuxKit's real Bedrock server startup, console/list interaction, and orderly
shutdown. The next blocking line is `CPH setup all --bootstrap`: the implementation
required a manually provisioned `Builds/CinterForgeTerminal/Input/setup-runners.json`
that had not been created by any owning Setup step.

**Implemented in the cumulative extracted CinterForgeTerminal source:** The
bootstrap now automatically searches for actual staged Linux and Windows runner
executables under `Builds/CinterForgeTerminal/Toolchains/TargetRunners/<target>/run`.
`setup-runners.json` is an optional verified override, not a compulsory Setup
input. The orchestration gathers platform-specific unresolved prerequisites and
refuses to emit a complete three-platform result without actual target smoke
receipts. The macOS Bedrock bundle now consumes the executed LinuxKit acceptance
receipt, validating kernel, initrd, command line and VM launcher hashes against
the staged Mac guest, rather than requiring a duplicate BedrockManager install.

**Not implemented by this change:** automatic creation/provisioning of a full
Linux Python/PowerShell target runner or the Windows/Wine target runner. The
copied LinuxKit Bedrock appliance cannot substitute for either runtime. The
portable CPython environment closure, native PowerShell provisioning and the
three-platform application bundle remain to be exercised on the actual Mac and
target environments. No claim of complete Setup or product launch is made.


## November 7 — HOPE-DEV Setup log: immutable Host stage revision

The most recent uploaded `CinterForgeTerminal-setup-all.log` shows actual LinuxKit
Bedrock startup, console interaction and orderly shutdown. The CPH CMake
configuration and native target build complete. `CPH stage` then rejects an
existing immutable Host stage at `Builds/Python/Host/mac/arm64/2026.11` because
its payload differs from the newly built source. This is a missing release
revision in the cumulative source, not a failed compilation or reason to erase
valid cached builds.

**Implemented in this changed-source drop:** `host/__init__.py` now provides
one shared `HOST_RELEASE` value (`2026.11.1`) for Host build/stage/test/publish
and the CinterForgeTerminal bootstrap bundle. The preceding `2026.11` artifact
is retained, and `--clean` remains confined to the CMake intermediates. The
existing stage immutability check is preserved: changed bytes at the same
release still fail closed rather than replacing previously staged SDKs. A
release change must be deliberate and consistent across targets. Added source
contract tests for the shared release and staging safety.

**Not verified:** actual `CPH stage` and subsequent Python/PowerShell bundle
execution on HOPE-DEV. The Linux and Windows full environment runners remain
unprovisioned. The next target log will identify whether Python, PowerShell,
or runner prerequisites block full `setup all`.


## November 7 — Host release folder replacement policy

The prior handoff paragraph describing permanent retention of `2026.11` is
superseded by the repository owner's explicit direction: **new release, new
folder, delete the older stage**. `HOST_RELEASE` is now `2026.11.1` and is
shared by the CPH stage and application bootstrap. During `CPH stage`, the new
version is first assembled in a temporary candidate, promoted into
`Builds/Python/Host/<platform>/<arch>/<release>`, and validated against the
complete file-hash manifest. Only afterward are older numeric-release Host
stage folders for that *same target* deleted. Newer releases, other targets,
unknown directories, toolchains, environments and unrelated stages are not
pruned. Same-version collisions remain an error; failed staging does not
delete the old release. Host staging is not equivalent to native runtime test
or completed bootstrap bundle acceptance.

This is the currently implemented source policy. Native HOPE-DEV staging and
following setup phases require another execution log; no success certification
is implied by this source change.


## November 7 — Host stage retirement and Code product clarification

The user confirmed the final Host release retention contract: **new version,
new folder, delete the old version only after the newly staged artifact is
verified**. CinterForgeTerminal's `host/__init__.py` now defines release
`2026.11.1` for both the Host and bootstrap bundle. `CPH stage` promotes a
candidate into its new `Builds/Python/Host/<platform>/<arch>/<release>` folder,
verifies every staged file against the complete SHA-256 manifest and retires
recognized earlier numeric versions only for the same platform/architecture.
Unknown directories and other targets remain; same-version conflicts fail
without deleting the older release. Source contract tests exercise retirement,
reused new releases, verification failure, conflicts and symlink protection.

The standalone **CinterForgeCode** product is specifically an **Inform IDE**,
with IFPlayer, native/guest shells and debugger inside one Code application.
No additional user-facing terminal program/window is part of that product.
CinterForgeTerminal remains its shared runtime/Host provider and its optional
shell app is only a developer harness. Public architectural ownership docs
were updated to reflect this boundary. There is no CinterForgeCode checkout
in this uploaded workspace; the IDE application itself was **not edited** in
this source correction.

**Execution evidence:** the uploaded HOPE-DEV Setup log shows LinuxKit Bedrock
server startup, shell commands and clean shutdown, then failure at an existing
`2026.11` Host stage collision. The new `2026.11.1` source/staging policy is
implemented here but not yet run on HOPE-DEV. Full cross-platform Python and
PowerShell staging still requires real platform runners and runtime closures.
No end-to-end success claim is made from the source-only correction.


## November 7 — copied Code-OSS producer, historical menu and private Lagomorph stage

**User-directed change:** Eliminate the proposed mini IF editor. The modern
view is the **existing Code-OSS/VS Code workbench**, not a newly authored
editor. CinterForgeTerminal `setup all` must reuse its existing Builds artifact
or invoke the **working copied build pipeline** when absent. The classic
terminal/emulator selector is called **Computer History Museum**, sorted by
first-release year with decade dividers, and only its 1993 Quadra 650 profile
attaches the private Lagomorph content image.

**Current extracted source changes:** The 1,731-line original Code-OSS producer
was copied from `CinterForgeServer/cf/ifserver/maintenance/install/codeoss_install.py`
to `CinterForgeTerminal/codeoss/producer.py`, retaining Git pin
`645f29cc3176500b4b5762ba887cf2a7f0ffdf2c`, pinned Node/npm, source
patches, Gulp Web compile, extension packaging, cache tests and original
`Builds/InteractiveFiction/CodeOSS/Web` target. The original CinterForge Code
extension and `extension_bundle.py` were also copied, so the Terminal producer
has no Server/WebApp source import. Only path/process/import adapters differ.
`./Cinter setup all` now invokes `codeoss/setup.py`; it validates/reuses an
existing stage or calls the original producer when missing or invalid.

The local HTML shell's museum JSON identifies original first-release years for
all provided classic and emulated profiles and the VS Code (2015) entry. The
UI opens Code's *existing* staged workbench via the local HTTP service; it
exposes no source checkout. The private Mac-only Lagomorph image builder is
called during Setup with source preference
`Builds/Lagomorph/Lagomorph 1.0`; only the Quadra 650 image receives the game.
The existing HFS/ISO builder preserves resource forks on macOS. The server
implements byte-range reads for the one staged ISO.

The Host's next release is `2026.11.2`. New release folders are verified by
SHA-256 before older same-platform Host releases are retired; no in-place
replacement or broad Builds cleanup is part of this change.

**Evidence boundary:** local mock/unit tests cover source-copy policy, reuse vs
rebuild delegation, chronological menu inventory, HTTP asset scoping/ranges,
Host release-stage retirement and dispatch. The complete upstream Code build
was not run in this container, and the actual Infinite Mac guest/CD mounting,
Code-OSS IF routes, integrated PTY within Code, portable app packaging and
Mac/Linux/Windows native acceptance have not been demonstrated. The uploaded
HOPE-DEV Setup log's last blocker remained a Host stage collision; no updated
HOPE-DEV Setup log exists for this revision. Native tests and target-specific
runners remain required. The original Server and WebApp producers are left
untouched until their consumers are explicitly migrated.

## November 8 — 16-title external IF manifest and user-on-demand command delta

Current mounted `CinterForgeTerminal` now owns `examples/shell/if_titles.json`, extracted from the 16 rows of `Playable Z + Inform` in the previously supplied WebApp source CSV. The runtime does not read another repository. Filename stems (including `zork1`, `zork2`, `zork3`) become shell commands with `install`, `start`, `stop`, and `status`; `games` lists them. Three GitHub HTML Zork URLs were corrected to raw-file URLs. Download is end-user-initiated, bounded, HTTPS-only and written atomically under the configured or default host Steam `steamapps/common/CinterForge/InteractiveFiction/Titles`, never Setup `Builds` or Cloudflare. The packaged Host stage now includes the manifest. 

**Acceptance boundaries:** `start` uses a real already-installed `bocfel`/`frotz` interpreter in the foreground PTY; it is not bundled/provisioned by this delta. `stop` instructs Ctrl+C in the playing session and is **not yet** Bedrock-style supervised process stop. No remote downloads, actual game execution or target native acceptance were performed in this container; the 16 URLs and game byte formats must be checked live. Do not claim complete platform support from source/mock tests.


## November 8 — Bedrock user-install Steam root and diagnostic streaming delta

Updated the **existing** mounted `CinterForgeTerminal/examples/shell/bedrock.py`, `server.py`, `command_cli.py` and `tests/test_terminal.py` in place. The runtime `CinterShellServer` now opts into a user-install BedrockManager. It writes official server packages, Run/world directories, EULA receipts, installer log and server console log under the **host** `<steamapps>/common/CinterForge/Servers/Bedrock/` rather than the staged application's `Builds`. An installed application's real Steam library takes priority over configured defaults; developer launches can use `CINTER_STEAMAPPS` / `CFOS_STEAMAPPS`; missing Steam libraries fail visibly rather than redirecting content to Builds. Shell session environment also conveys the actual Steam library for the independently implemented 16-title IF downloader. The developer LinuxKit/Bedrock Setup manager retains its original Builds-managed behavior.

Previously implemented bounded progress events and authenticated `/api/bedrock/events?cursor=...` remain the Terminal streaming mechanism, with a real log open/flush/fsync verification before starting a download. Log paths and errors are returned through the existing status/log APIs. Updated existing manual and architectural document; no new source modules. **Verification scope:** focused local tests of nonstandard Steam destinations, installed-app path precedence, missing Steam library refusal, log persistence, cursor events and permission failures. This does not prove a live Mojang download or native Mac/Linux/Windows execution; those require the next real installed-app test on HOPE-DEV. No previously staged user worlds or downloads were moved or deleted automatically.

## November 8 — CFTVM HOME-derived Steam root blocked native startup (current correction)

The uploaded HOPE-DEV transcript shows four actual ZIPs produced and staged in Steam, followed by a native Mac application startup failure because Bedrock attempted to resolve a default library under the managed `Builds/CFTVM/home` instead of the account's actual `~/Library/Application Support/Steam/steamapps`. This was a regression from eager BedrockManager creation in `CinterShellServer`, not proof of a Mojang download failure. The mounted source now discovers Steam from the installed application's path first, honors `CINTER_STEAMAPPS` for nonstandard development libraries, and uses the OS login-account home from `pwd.getpwuid()` rather than the sandboxed `HOME` on macOS/Linux. The shell's exported default `CINTER_STEAMAPPS` uses the same login-home rule. The optional Bedrock manager can report an unavailable library without failing the Terminal HTTP/WebView startup. Bedrock endpoints remain authenticated and fail explicitly rather than writing to Builds; developer Setup remains separate.

Focused local regressions cover login-home detection despite redirected HOME, nonstandard installed-app precedence, a custom configured library, and Terminal service construction with a missing library. This is source-level/local validation; HOPE-DEV must run the real native UI and Bedrock download to certify the fix. No user Bedrock worlds or Steam-installed content was modified. Per-target incremental ZIP reuse in the existing packager remains an independent performance issue; this correction does not alter DevTools contents.


## November 8 — macOS Taskgated invalid-signature launch crash

The user's native HOPE-DEV crash report for `CinterForgeTerminal` release `2026.11.23` records `EXC_CRASH (SIGKILL (Code Signature Invalid))`, termination namespace `CODESIGNING`, code `1`, `Taskgated Invalid Signature`, approximately 126 ms after launch. This is a pre-main macOS signing failure, not an Infinite Mac/Bedrock/Python service failure. The actual faulting certificate or sealed file is not identified by the report.

The current canonical source in `host/mac_app.py` assembled `Contents/MacOS/CinterForgeTerminal`, `Contents/Resources/AppIcon.icns`, and `Contents/Info.plist` without an end-of-stage code-signing pass. The existing stage now runs ad-hoc `codesign --force --sign - --timestamp=none` after these files are finalized, requires `codesign --verify --strict`, and preflights that signature before native UI acceptance or ordinary launch. The existing Mac test suite gains local mocked signing-order and verification-failure regressions. This is a **local developer application signing correction**, not verified on macOS in this container.

**Distribution caveat remains:** The four-ZIP packager appends `Contents/Resources/Builds` to the packaged macOS `.app` after the local app stage. That can invalidate the bundle's resource seal; a fully assembled distribution `.app` must be signed and checked independently before its ZIP can be called native-launch accepted. No fresh four-ZIP production build or HOPE-DEV launch is claimed here. The 2026.11.23 release identifier is unchanged under the current same-version Build/Stage reconciliation policy, and the 5.2 GiB DevTools package is unaffected by this macOS signing-source correction.


## November 8 late follow-up — native signatures, Bedrock guest closure, and Git Z-machine

**Source authority:** Changes applied to the same cumulative mounted `CinterForgeTerminal` tree after the Steam-home startup correction. This pass is not a refreshed old archive. The existing Bedrock/IF 16-title manifest, custom Steam location resolver, logging events, and original Lagomorph stage are preserved. The complete source delta is limited to files modified since this pass began plus the updated existing HopeDocs and manual.

**Implemented in source:** `host/bootstrap_bundle.py` provisions the upstream Daniel Lockard `daniellockard/zmachine` Git source (checks package version 0.3.2, records resolved commit and compiled file SHA-256s) into sibling Builds during `./Cinter setup all`; there is no WebApp source dependency. LinuxKit's already-owned Docker/probe/glibc operations now provision the guest loader/NetherNet probe independently of any Bedrock server package or EULA consent. The complete Mac app runtime closure, Code-OSS, independent Lagomorph ISO/PDF, portable Python, and ZMachine JS are copied into `.app` before signing; the four-ZIP Mac packager only reads the signed app. Mac Steam extraction verifies the installed signature. The running app puts shell run state outside the signed `.app`, under the resolved host Steam library; developer builds still use sibling Builds. The existing `command_cli` starts/stops the requested filename-stem IF title via the authenticated HTTP server's isolated browser Z-machine instead of Bocfel/Frotz; `*.zblorb` stories are passed through bounded ZCOD extraction. The `lagomorph` command downloads an independent original PDF to the real host Downloads folder on every invocation.

**Local validation:** Focused Python tests for the Git receipt reuse, no-WebApp source policy, simulated IF commands and ZBlorb, authenticated HTTP baseline, signed-app resource assembly fixtures, nonstandard Steam writable-state location, and two independent manual downloads: **60 focused tests, zero failures**, including the signed-Mac-asset collector, four-ZIP fixture publish, and legacy Terminal UI mocks. `node --check examples/shell/terminal.js` passed. GitHub source acquisition, actual Apple code signing, real four ZIP output after this pass, the official Minecraft server download and LinuxKit guest launch, native IF gameplay and real host Downloads handling **were not executed in the Linux runner** and remain HOPE-DEV gates. This was intentionally a focused test pass rather than full cross-target certification.

**Next:** On HOPE-DEV run `./Cinter setup all` to provision the upstream interpreter and LinuxKit guest dependencies; then `./Cinter stage mac` for complete app assembly and signing, `./Cinter test mac` for native UI acceptance, and only then the four-archive Build/Stage path if distribution is required. DevTools contents are unchanged by these source updates and its previous ZIP should be reused if independently verified clean. The source contract cannot claim DevTools rezip performance or Bedrock launch success until actual target logs establish it.

## November 8 — Windows bare EXE packaged runtime startup (current delta)

**HOPE-DEV Windows observation:** User launched `CinterForge Terminal.exe` directly from a desktop extracted release. It immediately printed `Packaged Python interpreter, worker, HTTP service and Builds root required` even though a sibling `Builds` payload was present. This was a launcher argument gap, not evidence that Python files were absent: the package's `Terminal.cmd` provided `--builds`, `--python`, `--worker`, and `--service`, but the native EXE's main entrypoint only applied automatic packaged defaults on macOS.

**Applied to the canonical current tree:** `src/cinterforge_terminal_main.cpp` now resolves its own Windows executable directory via `GetModuleFileNameW` (Linux via `/proc/self/exe`), sets the adjacent packaged runtime and Host worker/service paths, and sets the bundled Windows WebView2 fixed runtime location if an explicit override is absent. Explicit four-path developer launches remain authoritative. `src/CinterApplicationShell.cpp` now names the individual missing prerequisite instead of emitting one generic error. `tests/test_terminal.py` adds focused packaged-executable startup contract tests. The existing manual and this handoff document the distinction between the adjacent packaged read-only `Builds` payload and the separately resolved Steam user-data library. No restructuring of release paths, DevTools ZIP changes, or unrelated source was performed.

**Validation:** Two new local source-contract tests passed; the C++ entrypoint passed Linux `g++ -std=c++17 -fsyntax-only`. No real Windows WebView2 callback, native Windows executable launch, or rebuilt Windows distribution is claimed from this Linux container. On HOPE-DEV rebuild the Windows target and repackage/re-stage the Windows app, then launch the bare `.exe` on Windows to verify. DevTools contents are unaffected and must not be recompressed merely for this native-entrypoint change.

## November 9 — Build-final ZIP / Stage-only unzip correction

The latest HOPE-DEV log shows all four distribution ZIPs built with DevTools
reused, but the installed macOS application fails code-signature verification
with a sealed-resource mismatch. The prior `stage_four` merged ZIP entries into
an existing `.app` and preserved untracked stale files under its resource seal.
This is incompatible with the Build/Stage contract. Current canonical source
changes: `Cinter build all` prepares and signs the macOS bundle before creating
release ZIPs; `Cinter stage mac` now consumes only the finished macOS ZIP;
`Cinter stage all` consumes all four completed ZIPs. For macOS, Stage extracts
to a fresh candidate, validates hashes and (on macOS) the actual signature,
then replaces the installed `.app` without editing its contents. Existing
installed app remains if candidate signature verification fails. Staging
receipts remain outside the signed bundle. No re-signing or packaging occurs
in Stage. No user-installed Bedrock worlds or IF title directories are touched.

Local focused four-artifact fixtures: 23 tests, no failures; they include
stale resource removal and rejection of an invalid candidate without replacing
the installed app. A real HOPE-DEV signed ZIP extraction/launch is not tested
here, and the exact origin of the HOPE-DEV signature error is not conclusively
proven until that execution. DevTools reuse is retained; no native success
claim is made.


## November 9 — Windows packaged Bash and Bedrock process-versus-network reporting

The user's Windows executable found its adjacent packaged Python/HTTP runtime,
but its interactive shell expected `CinterForgeTerminal/Toolchains/Windows/MSYS2`
from the *optional* DevTools archive. The newly patched Windows release collector
now copies MSYS2's verified shell `usr/bin` closure and selected runtime data
into the **Windows app ZIP** under `Builds/CinterForgeTerminal/Runtime/MSYS2`;
Terminal service uses that location, retaining toolchain fallback for developer
Setup. No SDK/DevTools archive regeneration is required because its inputs did
not change. This is a Build change: Stage only verifies/extracts ZIPs.

The Mac screenshot confirms a SHA-256-verified Bedrock download in the user's
Steam library and successful `start`, `stop`, `start` launcher operations.
It does **not** establish a reachable Minecraft multiplayer world: macOS
LinuxKit uses Virtualization.framework NAT and the current runtime's
`subprocess.Popen` success checks only launcher process liveness. Bedrock
status now returns `server-name`, `level-name`, server UDP ports from the actual
mutable `server.properties` and explicitly marks network readiness unverified.
The start command no longer claims Minecraft itself is ready. LAN discovery,
host UDP relay, and real RakNet response still require HOPE-DEV native checks.

Local tests: two focused Windows shell/Bedrock configuration regressions pass;
seven Bedrock-focused tests pass. The full Terminal suite, real Windows launch
of the newly packaged Bash, and Mac Bedrock UDP reachability have not been
retested. No Bedrock installation or user worlds were modified in this
workspace.

## November 9 — IF player iframe policy correction

The native Web Inspector showed the Zork player blank because `/if/player/zork1` returned the general HTTP security headers (`X-Frame-Options: DENY`, CSP `frame-ancestors 'none'`) even though the parent Terminal UI embeds the player in a same-origin iframe. In the current canonical `examples/shell/server.py`, only this dedicated player document now receives `SAMEORIGIN` and `frame-ancestors 'self'`; the other application and API endpoints remain non-frameable. The port is the existing ephemeral loopback Python service, not an additional game server. A live HTTP regression in the existing `tests/test_terminal.py` verified the player headers and unmodified default restrictions (1 test passing). The broader MuseumAssets suite exceeded execution time and is **not** claimed passing. Actual macOS WebView gameplay remains unverified pending a rebuilt/staged app and a real test with Zork. No Z-machine or game binary was changed; no DevTools archive rebuild is necessary for this source fix.

## November 9 — Terminal IF autosave integration and launch resilience

The canonical `CinterForgeTerminal/examples/shell/terminal.js` now uses the
existing IFPlayer Quetzal API (`createQuetzalSave`, `parseQuetzalSave`,
`verifySaveCompatibility`) at the JavaScript VM's input boundary. The
authenticated service persists the `cinterforge.conv.if.v1` card at
`<steamapps>/common/CinterForge/InteractiveFiction/Saves/<title>/autosave.conv.json`
using a temporary file, fsync and atomic replacement; it preserves the previous
autosave. Resumption validates the story SHA-256 and VM story identifiers.

A missing/unwritable/corrupt save or failed resume no longer aborts starting
the story: the browser shows an explicit diagnostic and creates a clean VM.
The browser computes the story fingerprint independently, and write failures
remain visible rather than claiming a successful save. These changes are not
part of the previously delivered IF iframe CSP patch. A subsequent user
screenshot reporting another Zork launch problem was received while this
source-only save work was in progress; the image's precise diagnostic has not
been verified here, so no claim that the pictured issue was fixed is made.

Validation: `node --check examples/shell/terminal.js` passed; 6 focused
`IFSteamAutosaveTests` and `UpstreamJavaScriptPlayerTests` passed in the Linux
container. Native macOS/Windows Z-machine execution and save/restore gameplay
remain unverified. No real user's save file was accessed or altered.

## November 9 — Zork browser module imports returned HTTP 404

The user's macOS Web Inspector showed a repeatable `[IF] Importing a module script failed` with 404s for `/zmachine/core/ZMachine`, `/zmachine/core/errors`, `/zmachine/io/TestIOAdapter`, `/zmachine/core/memory/Memory`, and related imports. The upstream TypeScript compilation emits extensionless relative ESM imports while the Terminal HTTP route previously required an exact on-disk filename; packaged output is stored as `.js`. This is distinct from the earlier iframe CSP refusal and from autosave/Quetzal.

Changed the existing `examples/shell/server.py` scoped `/zmachine/` handler to resolve requests without extensions to the compiled `.js` member or directory `index.js`, preserving traversal rejection and its existing loopback-only security boundary. No interpreter, app design, story binaries, saves, or DevTools input was changed. Added a live loopback regression in the existing `tests/test_terminal.py`, covering direct `.js`, extensionless file and directory module requests, missing paths and traversal rejection. The module-serving regression and four existing live IF/autosave tests completed with **5 tests, 0 failures** in the isolated Linux environment. No native macOS Zork gameplay or after-move Quetzal restore was executed; those remain required for acceptance. Build must package the entire compiled ZMachine `dist` dependency tree, not just `index.js`.
