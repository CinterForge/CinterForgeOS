# CinterForgeTerminal — Shared Python Host architecture

`CinterForgeTerminal` is an independent repository and the sole owner of
reusable Python environment provisioning and native process hosting.

The shared workspace is `<workspace>/Builds/Python`, with `Input` declarations,
`Toolchains`, platform/architecture-specific `Environments`, application-staged
`Services`, and versioned host `Host` outputs. Every application can define
multiple named environments and services. `cinterenv` remains the complete
CinterForgeServer environment; consumers may share or isolate environments
according to ABI and dependency compatibility. Requirements are platform
specific, pinned by app ownership, and fingerprinted for incremental Setup.

Native applications consume the C++ library's process/RPC interface. Processes
are isolated and managed independently with explicit start, communication,
health and shutdown. Messages use newline-delimited JSON; large artifacts
remain in verified file storage, not in RPC. Desktop release products copy
runtime code and all native dependency closure into the installed application.
An installed app never needs another checkout or external Python installation.

Setup may acquire the owning repository from a pinned Git commit but builds
its outputs under Builds. No application executes scripts from a sibling
source tree. Cross-platform envs use a common semantic contract but distinct
OS/architecture binaries. Existing `Builds/cinterenv` must not be removed
until a validated replacement and all consuming call sites are migrated.


## Zero-prerequisite macOS sample bootstrap

The macOS bootstrapper assumes **only Xcode** is installed. It first provisions
pinned, conventional Python/Node/CMake/Ninja packages into sibling
`Builds/CinterForgeTerminal/Toolchains/mac` and installs a working container
backend when one is not available. Provisioning and real tool-version checks
are part of `./Cinter setup all`, not instructions for the user to run first.

The build produces three native-format WebView samples from one authored C++
source: a Mach-O executable launched by macOS, an x64 Linux ELF built/run inside
a managed Linux environment, and a Windows x64 PE built using upstream
WebView's MinGW CMake toolchain and run under Wine. Each launches its platform
shell directory listing; native macOS and Linux additionally execute the real
WebView JavaScript/native callback. Mac-generated Wine output is explicitly
compatibility evidence, not native Windows WebView2 acceptance.

The root `./Cinter setup all` command runs every `host` lifecycle entry
point using Python package-module execution (`python -B -m host.<module>`)
with the repository as the working directory. This preserves absolute
`host.*` imports when Setup transitions from tool provisioning to WebView
build, Windows cross-execution, staging, and universal packaging. The Mac
bootstrap has its own Docker-engine readiness probe and does not import
cross-build orchestration to check the engine. A direct file invocation must
not be required to resolve any sibling package imports.

The toolchain closure is restricted to this bootstrapper. OS-specific
Creative Suite and broader Linux OS development tools remain owned by
CinterForgeOS. The Linux and Windows images and their integrity receipts are
retained under sibling Builds for reuse without unnecessary rebuilding.

## Unified upstream WebView Application Shell

Terminal owns one cross-platform C++ WebView implementation in
`src/CinterApplicationShell.cpp` built from upstream `webview/webview` 0.12.0
through the `webview::core` CMake target. CinterForge does not fork three
parallel browser implementations. Upstream selects Cocoa/WebKit on macOS,
GTK/WebKitGTK on Linux, and Win32/WebView2 on Windows. The same `--smoke-js`
entry point executes the native JavaScript callback contract on every target.

The Windows native build uses MSYS2 UCRT64 Bash, GCC, CMake and Ninja. The
macOS-to-Windows cross-build uses upstream's pinned MinGW toolchain file;
only the Linux-specific hardcoded sysroot is overridden outside the source
tree on macOS. Microsoft WebView2 headers are acquired as a pinned
`1.0.1150.38` package during Setup, stored under sibling `Builds/Toolchains`
and integrity checked before reuse. CMake builds are explicitly offline:
missing SDKs cause a hard failure instead of fetching from NuGet during Build.

Each native platform distribution contains the minimal self-hosting development
closure needed to rebuild its **own Terminal bootstrapper**; the macOS
developer package contains the additional Linux and Windows closures with
Xcode assumed preinstalled. This scope does not include general Creative
Suite toolchains. A successful cross-compile/Wine CLI smoke is recorded
separately from native Windows WebView2 runtime and JS-bridge acceptance.

## Optional LAN discovery module

The same host library optionally includes an independent C ABI and C++ RAII
interface in `include/CinterZeroconf.h`, next to the existing Python host
headers. Its implementation is in `src/CinterZeroconf.cpp` and uses mDNS/DNS-SD
UDP multicast; Python process management is not needed for discovery. Consumers
link the same staged host library and use standard `_Cinter._tcp.local.`
records for Bonjour interoperation. Build configuration gates the feature;
the immutable staged artifact manifest declares whether it is enabled.

Discovery never grants an authenticated session. Application protocols, HTTP,
RPC, and permissions remain the responsibility of each consumer. The initial
IPv4-only LAN implementation is a focused Beta interface, with RFC-compliant
multi-interface/IPv6/name-collision and OS interoperability acceptance remaining
separate requirements before retiring existing production DNS-SD adapters.

## Simple linked application API

Applications link the staged native library and include `CinterPythonHost.h`.
The public `PythonHost` C++ facade has `onEvent`, `start`, `call`, `running`,
and `stop`, delegating to the one existing `cph_*` C ABI implementation.
Callers own their Python service module and select a matching staged interpreter
and worker. One host instance supervises one Python process; applications may
create several instances with distinct environments and service modules.
The optional `CinterZeroconf.h` facade publishes and discovers network
services separately. No Python process is needed for LAN discovery.
The CLI is a testing and automation tool using the same library, not a separate
messaging implementation.

## Reusable Python environment and application lifecycle

A Python Host release publishes its native libraries, public headers, worker
protocol and its own reusable `CPH` lifecycle under
`Builds/Python/Host/<platform>/<architecture>/<release>`. Consumers call the
staged lifecycle during Setup and Stage, never a sibling repository checkout.

A consuming application owns an application-specific project manifest, pinned
common and OS-specific requirements, and authored service code. It publishes
those *inputs* to `Builds/Python/Input/Applications/<application>` and
`Builds/Python/Services/<application>` before requesting host provisioning.
Named environments under `Builds/Python/Environments/<os>/<arch>/<name>` are
independent (`cinterenv` for Server and `convertenv` for Converter). Shared
runtime toolchains and caches remain under `Builds/Python`; do not copy them
into source repositories.

The host's `inject` operation packages exactly the selected environment and
service closure into an existing staged application and writes a file-hash
manifest. The interpreter, `sys.prefix`, `sys.base_prefix`, standard library
and site-packages must resolve inside the *relocated* runtime. External Python
symlinks, missing service inputs, wrong-platform environments and unverified
prior bundle modifications are refused. The runtime and its metadata are
staged atomically, with rollback on verification failure. No installed app
may require another repository, a developer venv, Homebrew or shared Builds.

Native-library closure verification, signing and platform launch acceptance
remain additional consumer Stage/Test responsibilities: successful environment
injection alone is not a certification of distributability. This policy
applies equally to macOS `.app` resources and Windows/Linux application
packages. The host owns generic environment and service staging; application
code owns its front end and service-specific behavior.


## CinterForgeTerminal application and command surface

The repository is `CinterForgeTerminal`, while the reusable library and C ABI
remain `CinterForgePythonHost` and `cph_*` for binary compatibility. The `CPH`
CLI remains the internal lifecycle interface. The application sample uses
Python Host's existing HTTP worker, a native WebView wrapper and a real POSIX
PTY / Windows ConPTY shell; it is not a static HTML-only viewer.

The terminal's additional commands are `help [debugger|bedrock]`,
`debugger [open|status|help]`, and
`bedrock [status|eula|install|start|stop|help]`. These are bound in the real
interactive shell; normal shell commands continue to use the host OS. The
Bedrock manager lives in the Python Host service layer. No server package is
preinstalled or bundled. The typed `bedrock` command requests the EULA;
explicit acceptance in the WebView starts an asynchronous download of the
official Linux/Windows Bedrock ZIP, validated against independently recorded
SHA-256 metadata, and installs it into sibling Builds. A user-created
`package.json` is never a prerequisite.
The typed `debugger` command enables the native WebView inspector path within
its own authenticated Terminal service. Windows uses WebView2's native
`OpenDevToolsWindow`; Linux uses WebKitGTK's inspector; macOS enables
WKWebView inspectability and attempts the available native inspector, with
Safari's supported Develop menu as fallback. The Terminal never substitutes
a JavaScript `debugger;` pause for opening an inspector. No user-supplied
environment variable is necessary.

The same capability contract is exposed to hosted WebApps through the JS
bridge. macOS may also expose managed Linux and Windows-compatible guest shell
sessions; those sessions must execute in their actual respective runtimes,
never merely change the color palette. All generated state remains under the
shared sibling `Builds/` location. No platform is silently excluded from
Setup, Build, Stage or Test.

## CinterForgeCode and the Computer History Museum

`CinterForgeCode` is the maintained, branded VS Code/Code-OSS workbench, not a
new independent mini IF editor. Its authored Inform extension, IFPlayer
integration, project lifecycle, source editing and debugging belong to the
existing Code product. The familiar Code workbench is one selectable historical
computer/workbench view; its integrated terminal sessions use the same shared
Host PTY/ConPTY lifecycle as Kevin's Apple II, IBM PC and VT100 presentations.

The **Computer History Museum** selector includes all of Kevin's existing
presentation profiles, the supported Infinite Mac machine catalog and the
Code-OSS workbench. Every entry shows its originating hardware/software release
year. The combined menu is ordered by year, with decade dividers. A Macintosh
Quadra 650 (1993) entry alone mounts the private Lagomorph 1 HFS/ISO content
disk. Its Finder desktop receives the original game, icon, Battles 1–6 and
Lagomorph Manual.pdf. No other emulated Mac or terminal view sees that disk.

`CinterForgeTerminal` owns the shared application host, local HTTP server,
portable Python/PowerShell environments, terminal sessions and minimal LinuxKit
lifecycle. Its Setup also **invokes the copied existing Code-OSS Web producer**
that was formerly owned by Server/WebApp: the original pinned Git/Node/Gulp
build, CinterForge patch sequence, compiled Web artifact validation, extension
bundling and caching semantics are preserved. The minimal ownership adapter
changes only repository paths/imports and places the authored extension within
this repository, not in another sibling checkout. Setup reuses the validated
artifact at `Builds/InteractiveFiction/CodeOSS/Web`; missing or incomplete
artifacts trigger the original producer. The static HTTP service exposes only
the validated Web runtime and the fixed Quadra image, not source/toolchains.

Code itself owns product packaging and its complete IF/terminal application
services. The generic `examples/shell` UI and CinterForgeTerminal window are
SDK/developer harnesses, not an additional required user-facing terminal app.
The classic game remains private unless rights and publishing scope are
explicitly approved; Apple operating-system/ROM images are not redistributed
with the owner-created Lagomorph content disk.

## Active four-ZIP Build → Stage → Cloudflare round-trip (November 8)

Three independent apps and one unified DevTools ZIP, plus a `four-artifacts.json`
receipt, are the **only** active Terminal distribution objects. Build stores them in
`Builds/CinterForgeTerminal/Distribution/<release>/` and prints byte-based ZIP/
verification progress. Stage prints per-target archive verification/extraction
progress and installs in the same layout as CFOS Creative Suite apps:
`steamapps/common/CinterForge/Applications/<platform>/CinterForge Terminal/<release>/`
where platforms are **macOS, Linux, Windows**, plus **DevTools** for the shared
optional developer bundle. A previous Terminal-only Stage root is migrated
by rename for verified matching ZIPs, preserving unknown user files. All Stage
receipts are written inside each platform's installed release directory.

`./Cinter publish all` uses the existing Companion-derived R2 transport to
mirror the exact five distribution files into private `cdn-assets-dev` under
`CinterForgeTerminal/Distribution/<release>/`. It then downloads them back to
`Builds/CinterForgeTerminal/Publish/Downloaded/dev/<release>/`, verifies each
SHA-256 and ZIP member manifest, and writes a separate publishing receipt.
`./Cinter publish public` is the separate, explicit publication of the same five files to the public `cinterforge` bucket, with a verified download into `Builds/CinterForgeTerminal/Publish/Downloaded/public/<release>/`. `./Cinter fetch public` retrieves the production bucket. Validate redistribution rights for the unified DevTools ZIP and target-native acceptance before public posting. `./Cinter fetch all` restores the private R2 version into the normal Builds
Distribution location. `./Cinter all all` performs Build → Stage → private
Publish/Download → Mac Test; `./Cinter all mac` is local-only. Credentials
are external to the repo; never publish DevTools or third-party assets to
public production without explicit rights/native acceptance. The developer R2
round-trip does not establish Windows/Linux native GUI certification.

### Native macOS launch and CodeOSS resource path

In the macOS `.app`, `Contents/MacOS/CinterForgeTerminal` is an actual
**Mach-O executable** (`CFBundleExecutable`), not a shell script. Its native
entry point locates `Contents/Resources/Builds` when installed, or the shared
sibling `Builds` root for local debugging, and resolves the pinned Host release
through `Contents/Resources/HostRelease.txt`. No `.native` sidecar is shipped.
The visible Finder application name is **CinterForge Terminal.app**.

The Code-OSS browser workbench is staged directly into
`Contents/Resources/Builds/CodeOSS/` on macOS and `Builds/CodeOSS/` inside the
Linux/Windows app packages. The shipped app contains **no**
`InteractiveFiction/CodeOSS/Web` wrapper. The local Code-OSS Setup producer
may continue using its existing shared-Builds input directory. The service
serves `/codeoss/` from `Builds/CodeOSS` when bundled and falls back to the
local producer path when developing. This is a path/layout correction; full
native VS Code workbench startup still requires real WebKit testing.

## Historical SDK/channel-scoped application publication (legacy API)

CinterForgeTerminal owns the reusable Companion-derived AWS Signature V4 / Cloudflare
R2 upload/download transport. The transport supports multipart upload,
resumable retrieval, retry, progress and remote verification; per-application
publication policy is layered above it. Authenticated R2 operations use
externally supplied providers, never secrets in a source checkout or
application bundle. Providers must match the selected bucket exactly.

The application publisher consumes **producer-staged manifests**, not arbitrary
files found by walking all Builds. Three platform identities (`mac`, `linux`,
`win`) must each have at least one complete staged application before a
development candidate can be published. Stage manifests specify the
entrypoint, complete member list, SHA-256 values and release permissions.
`CinterForgeTerminal/Publish/Outbox` holds deterministic release ZIPs and manifest;
no compilers, source trees or caches are mirrored to Cloudflare.

The channel chooses the R2 bucket: `dev` → `cdn-assets-dev`,
`production` → `cinterforge`. Only approved, licensed CinterForgeTerminal
**application** packages may be promoted to production, and each target must
have a native test receipt bound to the staged manifest digest. Wine results
are explicitly emulated, not native Windows acceptance. The Host SDK is a
separate development-only product. Release objects use immutable versioned
keys and a single mutable channel pointer; upload failure cannot advance
that pointer. Channel authorization, content rights and supported release
closure are producer/publisher policy, not generic cinter-curl behavior.

Both native clients and CLI tools can use the same published manifest to
restore an exact tested version; their installation lifecycle verifies the
archive's SHA-256 and file manifest before launching. LinuxKit/guest
bootstrapping, native launch and post-install receipts are separate
acceptance responsibilities and may not be inferred from successful upload.

## Bootstrap product, offline closure, and product composition

Terminal is the smallest self-hosting native product: WebView Application Shell,
real native terminal, JavaScript/Python interpreters, and the C++/C ABI Host.
Every platform must build, stage, launch and test the actual native shell.
PowerShell and Wine are independently managed runtime capabilities. Neither
Wine execution nor the Bedrock-specific LinuxKit appliance is a substitute for
Windows or general-purpose Linux native acceptance.

The macOS developer package assumes Xcode is installed, and carries the other
Terminal-specific tools, pinned sources and Linux/Windows launch environments
necessary for offline rebuilding and launching all three variants. The Linux
and Windows runtime packages carry only their own app, terminal and required
execution closure. CinterForgeOS, rather than Terminal, owns broad SDKs and
toolchains for building the Creative Suite applications.

Desktop composes the WebApp frontend with the Server backend. Converter composes
asset search, conversion, Blockify and the unchanged Voxel functionality. OS
composes Terminal and Converter, then adds OS environments and C++ applications.
All product repositories consume staged artifacts, never sibling source trees.
See `HopeDocs/CinterForge Platform/1 CinterForge Engineering Infrastructure/`
for the public bootstrap architecture contract.

## The terminal bootstrap build contract

Terminal is the minimal self-hosting base for the CinterForge product family:
first Bash and the native C++/Python/JavaScript WebView application shell;
then Converter's formats and assets; then OS and the C++ creator applications.
The platform contract is Setup → Build → Stage → Test with no virtual success.

Windows uses MSYS2's UCRT64 login Bash to expose native Windows CMake, Ninja,
GCC and G++, alongside the system WebView2 runtime and the pinned C++
`webview` source. Linux uses native Bash, CMake, Ninja and GCC with WebKitGTK.
macOS assumes Xcode is installed and additionally carries staged Linux and
Windows cross-build inputs. The bundled build tools should be conventional
complete installations where possible, with no unnecessary compiler rebuild.
PowerShell is an optional shell capability, not a foundation requirement.

The single public `./Cinter setup all` command invokes the native toolchain
sign-of-life **first**, automatically creating the sibling `Builds` root if
necessary. Each required executable is run for its version and path, and
real Bash prints the working directory and `ls -la`. Setup logs both JSON
and readable evidence under `Builds/Logs/CinterForgeTerminal/`, reports all
missing tools, and stops before any product build if prerequisites fail. The
standalone check is a developer-only diagnostic, never a required manual step.

All native platforms emit a real toolchain sign-of-life receipt with absolute
executable paths, version outputs, target identity and a Bash `pwd; ls -la`
listing of the runtime working directory. An interactive terminal also prints
and records its working directory at launch. The same actual native WebView
executable must pass a JavaScript `2+2` → C++ callback before acceptance; no
headless mock substitutes for a graphical platform WebView. Mac cross-builds
add a real MinGW-w64-compiled PE executable executed under Wine with a Windows
`dir` listing; this is strictly separate from native Windows acceptance.

Product bundles are immutable and contain the reproducible, offline tools,
source and dependencies needed for the target's own bootstrap build. macOS
contains all three build closures. Linux and Windows contain their own.
Source repositories only contain authored source; all installation, staging,
execution, caches and logs are under sibling `Builds` (or approved installed
runtime). Missing tools, browsers, platform runners or unverified receipts
abort setup rather than disabling required acceptance gates.


## Three-platform sample execution and target-runner evidence

On macOS, `./Cinter setup all` first provisions and tests the identical
WebView sample on macOS, Linux/x64, and Windows/x64. The Linux sample's
verified Docker image is then used to stage a real Linux target lifecycle
runner under `Builds/CinterForgeTerminal/Toolchains/TargetRunners/linux/run`.
The Linux runner mounts the staged source and `Builds`, executes the target
bootstrap with a **Linux Python process**, and requires the Linux runtime to
produce its own native WebView/JavaScript and relocated Host receipts. It
cannot emit acceptance on the Mac's behalf; the user-facing release fails
when any required native result is absent. The Linux Python package is
prefetched and hash-verified before starting the network-isolated runner.

All sample process execution has a bounded timeout with streamed logs. A
WebView that opens but fails to send its JavaScript callback must terminate
with a failure receipt, not leave Setup blocked indefinitely. A Windows
PE/Wine test is compatibility evidence only and cannot replace actual
Windows WebView2 acceptance.


## Windows hermetic closure contract

`Cinter setup all` creates a complete x64 Windows compiler/runtime closure in
sibling Builds. macOS provisions a relocatable Colima/Lima/VZ Docker backend
instead of relying on Docker Desktop or Homebrew. The Windows build image,
Wine/Xvfb dependencies, native MSYS2/UCRT64 installation and package database,
WebView C++ source, WebView2 SDK, Microsoft Fixed Version x64 runtime,
Python/Node runtimes and application DLL imports are all explicit required
inputs. The Windows ZIP contains the actual browser and recursive non-system
DLL closure, not references to external installers or machine-global paths.

Acquisition is online during the initial Setup, followed by pinned, hashed
staging for offline use. The true acceptance test compiles both Windows PE
programs, relocates the output, launches it under Wine and requires the real
console directory output and JavaScript-to-C++ callback. Compatibility under
Wine does not substitute for native Windows acceptance. Missing prerequisites
fail the single lifecycle and preserve diagnostic receipts.


### Native Terminal UI bridge and acceptance

The staged `examples/shell` page is the product UI. It continues to use the authenticated loopback Python endpoints for real terminal PTY I/O, debugger/Bedrock commands, and the chronological museum machine selector. The cross-platform `CinterApplicationShell` binds `cinterNative` **before** navigating to this page; the JS only reports readiness, selected machine, opened terminal, or error. The bridge is not a shell-command execution endpoint. Selecting an Infinite Mac model uses the existing iframe and Quadra 650-only Lagomorph CD route. `--accept-ui` navigates to the real loopback page with the test-only `accept-ui` URL parameter (rather than relying on platform-specific injected script timing) and exercises these real page controls; a native callback verifies the menu and PTY transition. A native browser engine, display server, staged Python service, and a working PTY are required. A successful callback does not establish the external emulator booted a ROM or mounted the disk.

### Terminal loopback authorization and optional Bedrock command (November 8)

The Terminal HTTP server generates a per-launch bearer token and inserts it
into the top-level page's `data-cph-token` attribute. The shipped same-origin
JavaScript reads the token from the DOM without depending on an inline script
that a platform CSP implementation might reject. Every API request still
requires that exact token and the loopback `Host`, a matching `Origin` if
supplied, and a request not classified as cross-site. WebKit's `same-site`
classification is not by itself a rejection when all three checks succeed.
Unauthorized requests write boolean-only diagnostics to the hosted service's
stderr, never the token. Browser-only previews have no native bridge.

There is **no Bedrock status/menu/control UI on application startup**.
`bedrock` is a real shell command. When no server is installed it reports
that fact and asks the hosted Python server to present the EULA; that request
is carried along the existing authenticated PTY poll response. Only then
may the EULA dialog appear. **Accepting the EULA is the install action**:
it starts the download and verified install immediately, with progress returned
only to the active Terminal session. `bedrock install` is an optional retry
for an already accepted EULA after a failed download. No startup
Bedrock status poll, auto-download or consent bypass occurs. This preserves
an authenticated trusted native WebView requirement for license acceptance.

The native macOS acceptance test still has to run on HOPE-DEV; Linux-side
HTTP/JS tests verify contract behavior but cannot establish actual WKWebView
rendering, keyboard/mouse input or emulator boot.

## Four-artifact Build and Steam Stage (2026-11-08)

`./Cinter build all` orchestrates actual macOS, Linux and Windows terminal
builds before packaging three independent lightweight native app ZIPs and one
unified optional DevTools ZIP. CMake on macOS resolves the active Xcode macOS
SDK using `xcrun --sdk macosx --show-sdk-path` and passes its absolute path as
`CMAKE_OSX_SYSROOT` to both C++ and Objective-C++ compiler checks. A missing
SDK/libc++ fails early and explicitly instead of creating a false build
success. `./Cinter stage all` checks every ZIP manifest/hash, then installs all
four extracted artifacts into the configured Steam `steamapps` release tree.
The `./Cinter all mac` orchestrator runs **Build → Stage → native Mac Test**
so a later UI-test failure cannot obscure or prevent already-built release ZIPs
and installed files.
`./Cinter status all` is a read-only four-target build/staging audit,
reporting each ZIP's path/presence and recorded size alongside its Steam
stage-receipt state. It never downloads, builds, or mistakes a generated cache
for release corruption; definitive acceptance still requires on-platform
execution and archive checksum verification.
The Steam release is a mutable, version-labelled working installation. Stage
refreshes changed build-owned files even with the same release number while
preserving untracked files, caches and unrelated user data. Build similarly
refreshes existing same-version ZIPs after source changes instead of rejecting
modified outputs. The archive SHA-256 and safe-path checks remain mandatory.
A `test mac` for a missing Host release instructs the caller to stage that
release first rather than reporting a raw missing `profiles.json`.

The final visible application name is **CinterForge Terminal** on every OS: `CinterForge Terminal.app` on macOS, the installed `CinterForge Terminal.exe` on Windows, and the Linux `CinterForge Terminal` executable/desktop entry. The repository, C++ library and internal executable targets keep their existing `CinterForgeTerminal` identifiers. The Steam application directory is `steamapps/common/CinterForge/Applications/CinterForge Terminal/<release>/`; generated release ZIP identifiers remain stable and machine-friendly. The runtime files are always quoted when launched from their paths.

The pinned standalone CPython input may contain circular `share/terminfo` aliases. Do not call `TarFile.extractall()` on these inputs: validate the entire archive, materialize only regular files and directories first, then create in-root link placeholders in a Builds-owned scratch tree for a separate recursive flatten pass. Archive members nested under link paths fail before extraction. Extraction validates all archive links and recursively flattens resolvable in-root links to real files; only cyclic or dangling optional `share/terminfo` aliases are omitted. A cycle in Python executable/stdlib or any external link remains a hard error. No symlinks survive into the ZIP.

No Bedrock executable/package is part of any of these four artifacts.
The installed app alone may fetch the official server after its user accepts
the EULA. Mac packaging may contain the existing LinuxKit/Rosetta guest, but
must not include server data or presume EULA acceptance.

## Native File menu, icons, and Bedrock install contract (2026-11-08)

- The existing Kevin retro Terminal owns the always-visible in-window **File** menu: **New Terminal**, separator, **Quit**. The same existing C++ host also creates the macOS native File menu. New Terminal creates a separate native process, with an independently managed Python HTTP service, PTY and token; Quit terminates the current WebView so the managed service shuts down normally. Windows/Linux use the same clickable and keyboard-accessible in-window File menu, backed by an allowlisted native bridge.
- Source branding is **`resources/AppIcon.png` in this repository**, as shown in the author's Finder view. macOS Stage converts it using `sips` + `iconutil` to `Contents/Resources/AppIcon.icns` and sets `CFBundleIconFile`; Windows CMake/MinGW produces an embedded `.ico` resource; Linux CMake creates `AppIcon.png` alongside its executable and a `CinterForge Terminal.desktop` launcher. Conversion intermediates belong only under sibling `Builds`. A missing authored PNG is an explicit failure; do not silently substitute another product's icon.
- `./Cinter stage mac` stages the existing LinuxKit/Rosetta guest *before users ask for Bedrock*. On the `bedrock` command, the WebView EULA is shown if needed; explicit acceptance starts exactly one background official-server ZIP download, checks SHA-256, installs read-only package bytes into `Builds/Servers/Bedrock/Packages/linux/current` on macOS, and reports progress through the Terminal. `bedrock start` copies missing immutable server runtime members into the writable `Builds/Run/Bedrock/CinterForgeTerminal` without overwriting existing world/configuration files, then launches the **existing** guest. No authored `package.json`, no pre-consent download and no always-visible Bedrock UI.
- Native macOS Objective-C++ File menu/icon conversion, Windows WebView2 resource linking, Linux desktop/GTK presentation, official Bedrock network transfer and guest boot are target-machine acceptance gates. Source tests alone are not evidence of native UI success.

### Public DevTools on-demand install and published URL acceptance (2026-11-08)

The four-ZIP distribution is still built and staged locally. A public release is
an **explicit** `./Cinter publish public` into the `cinterforge` R2 bucket, not
part of default `all mac`/`all all`. Publication round-trips all four ZIPs and
the manifest through authenticated R2, then probes unsigned HTTPS HEAD for
all five `https://cinterforge.ucreg.io/CinterForgeTerminal/Distribution/<release>/`
objects plus an exact public GET/hash of `four-artifacts.json`. Only after these
checks pass does it print testable URLs. A missing public route or stale manifest
is reported, not advertised as a successful public release. Public distribution
rights and target-native testing remain release-owner responsibilities.

When DevTools are absent, the **typed** command `install devtools` (also
available as `./Cinter install devtools`) obtains the current release manifest
anonymously via the public domain; it does not depend on source checkout,
Cloudflare credentials, or a preexisting distribution ZIP. Before any download
it shows exact compressed GiB, destination Steam path, and asks for literal
`INSTALL` confirmation. The HTTP download can resume, validates the public
manifest's SHA-256 and size, verifies each member of the `DevTools/` ZIP, and
installs into the same CFOS-compatible DevTools Steam destination used by Stage.
The shell's generated HOME is distinct from the real user's HOME, so the Host
passes the actual Steam root explicitly through the session environment.
Verified local DevTools are reused. No startup auto-download, no parallel
platform-specific DevTools ZIPs, and no Bedrock server content in release ZIPs.

### ZIP and Steam executable permission contract (2026-11-08)

A distributed app carries a native entrypoint plus a separately staged Python service interpreter, and DevTools carries executable compilers/CLIs. Four-ZIP packaging must reflect every source executable bit in the ZIP Unix metadata and its per-file manifest; the native Terminal and shipped macOS/Linux Python entrypoints are explicitly executable. Every ZIP is read back to validate permissions and checksums. Rebuilding under the same release compares modes as well as hashes and refreshes outdated archives. Steam Stage repairs permission drift on byte-identical files and keeps unrelated files; mode mismatches are not reasons to bump releases or abandon staging. `install devtools` respects the same per-member mode contract on extraction. macOS Finder launch and native service readiness remain independent target-machine tests.


### Coordinated WebView HTML/JavaScript startup contract (2026-11-08)

The native Terminal serves its interactive page and `terminal.js` from the
**same staged Host `examples/shell/` directory**. Frontend revisions that
introduce a required DOM element must deliver the corresponding HTML **and**
JavaScript together in the next changed-files-only drop. In particular, the
Code-OSS failure surface is `#computer-error` inside `#computer-view`; the
workbench health message handler must not dereference a missing element. For
relocatable or previously installed mixed-revision packages, the JavaScript
creates that optional diagnostic element on startup if absent. This repair
only affects error presentation: it never converts a Code-OSS failure into a
false ready signal.

The `--accept-ui` native test must still reach genuine `ready`, Quadra machine,
and VT100 PTY callbacks through the authenticated loopback service. Regressions
include a JavaScript simulation of the historic shipped Mac ZIP that lacked
`#computer-error` but included the newer JS. `./Cinter all mac` must continue
to Build all four ZIPs, reconcile Steam Stage, and then run the real macOS
WebView test; an upstream UI failure must remain visible rather than be
silenced.

## Quadra media, native debugger and Bedrock diagnostics (November 8, 2026)

The Quadra emulator's optional CD-ROM is a public HTTPS ISO, published separately from the four Terminal artifacts. The packaged service checks `CINTER_LAGOMORPH_CDROM_URL`, then `Builds/CinterForgeTerminal/Input/Lagomorph/CDROM_URL.txt`, then derives the verified production URL `https://cinterforge.ucreg.io/CinterForgeTerminal/Distribution/<release>/Lagomorph-Quadra650.iso`. The local game image stays outside the release ZIPs. Release identity is obtained from the staged Host service path; source-development fallback uses the current release. Public delivery must support CORS and byte ranges; R2 source-byte verification is necessary but not sufficient.

macOS enables `WKWebView.inspectable` before first navigation. Typed `debugger` reaches the authenticated Python queue and a native UI-thread dispatcher. Windows uses WebView2 and Linux WebKitGTK; macOS first attempts WebKit `_WKInspector` `connect`/`attach` dynamically, retaining Safari > Develop as a supported fallback. Native inspector UI behavior is subject to HOPE-DEV testing; successful queueing is not proof of an opened inspector.

Bedrock acceptance is shown only when a fresh EULA decision is required. Accepted consent is retained per application and need not be shown again on retry. Bedrock downloads from official sources with verified SHA-256, bounded read timeouts, HTTP-range resume attempts, progress status, and persistent diagnostic log at `Builds/Logs/CinterForgeTerminal/bedrock-install.log`. Authenticated `GET /api/bedrock/log` exposes a bounded tail to the typed `bedrock log` command; not a general filesystem read API. No Bedrock server binaries are bundled in releases.

## Code-OSS URI revival and classic Quadra media (November 8, 2026)

The Code-OSS 1.137 browser workbench calls `URI.revive(config.folderUri)`.
Supply `folderUri` as URI *components* (`{"scheme":"cinterforge","path":"/"}`), never a `cinterforge:/` string: URI.revive interprets the latter as an illegal scheme and aborts workbench initialization. The static workbench validator rejects old HTML and forces Setup to restage the cached compiled Code output. The existing compiled filesystem provider still owns `cinterforge:`. This is a Web output regeneration, not a change to the virtual filesystem's name.

The Quadra 650 mounts the published Lagomorph ISO over HTTPS correctly, but the 2026-11-08 HOPE-DEV session showed the guest requesting disk initialization. The authored Lagomorph producer currently generates `hdiutil makehybrid -hfs -iso` and Apple's `-hfs` option means **HFS+**, not classic HFS. Classic Mac OS 7.6 cannot mount an HFS+ volume. The image must be recreated in a verified classic-HFS-compatible format with resource forks, inspected in the guest, and republished separately. Do not format the guest image or treat a successful public HTTP 206 response as guest filesystem acceptance.


## Classic Macintosh media

The Quadra 650 runs Mac OS 7.6 and requires an HFS Standard (classic HFS)
content volume. Modern HOPE-DEV macOS reports that `hdiutil -fs HFS`
substitutes HFS+ and cannot produce valid System 7.6 media. Instead,
`host.lagomorph_setup` provisions `hfsutils` from an existing managed
installation or one-time Homebrew 3.2.6 bootstrap, stages the executable
tools at `Builds/CinterForgeTerminal/Toolchains/mac/hfsutils/bin/`, and
calls managed `hformat` against a partitionless raw image. `hcopy -m`
imports MacBinary II files with data/resource forks and Finder metadata,
`hls` checks the staged desktop folder, and the raw media must contain
HFS Standard MDB `BD` at byte 1024. The published object retains the
historical name `Lagomorph-Quadra650.iso` although its bytes are raw HFS.
It is independently uploaded only through the explicit Lagomorph publish
operation; no Apple system disk is bundled. The unified optional DevTools
archive includes these managed tools via its existing mac toolchain tree.
The owner's original `Lagomorph.zip` is a classic application archive, **not**
a disk image. Its zero-byte data fork is intentional: the executable code is
in `__MACOSX/._Lagomorph`'s AppleDouble resource fork; Finder type `APPL`
and creator `KILL` must be retained. To supply this independently from the
manual/Battles assets, place the original ZIP in
`Builds/CinterForgeTerminal/Input/Lagomorph.zip`. Stage explicitly restores
its AppleDouble Finder info/resource fork, replaces the game executable in
the assembled content while retaining the existing other inputs, and refuses
a missing/non-APPL/empty-resource application. After `hcopy -m`, the producer
round-trips `:Desktop Folder:Lagomorph 1` out of the finished HFS image and
compares the exact original resource-fork bytes and creator/type before stage
commit. This catches the otherwise mountable disk whose application shows
a generic icon or "creator application could not be found" in Finder.

The prior published hybrid is untouched until Stage produces and validates
new bytes. A real Mac OS 7.6 guest mount and resource-fork execution check
remain necessary. The format may still need an emulator-compatible wrapper.

`hfsutils` is GPL-2.0-or-later; public redistribution of the optional
DevTools bundle must include corresponding license notices and satisfy
GPL source requirements for the exact binary distributed. Do not infer
that Homebrew bootstrap alone establishes those obligations.

### Incremental distribution dirty checks

The four release artifacts have independent dirty decisions. `build all` compares each
ZIP's manifest against that target's source file digests and execute modes; changing
a native app never recompresses the unchanged unified DevTools ZIP. Build updates
only dirty ZIPs and commits the four-artifact receipt last. On Steam Stage, the
DevTools receipt records archive identity and a fingerprint of each installed file's
size, permissions and nanosecond modification time. An unchanged DevTools install
skips archive rehash, decompression and extraction. Missing or changed files or
archive metadata invalidate the shortcut and trigger full cryptographic verification
and reconciliation. Generated content remains under Builds or Steam.

### Canonical Lagomorph inputs and IF command catalog (2026-11-08)

Lagomorph's only default source is the already-staged sibling
`Builds/Lagomorph/Lagomorph 1.0/Lagomorph/` directory. Its adjacent
`Lagomorph.zip` supplies the original `APPL` type, `KILL` creator and
resource fork; the game, all six Battles, icons and manual are read in place.
`Builds/CinterForgeTerminal/Input/Lagomorph.zip` is **not** a prerequisite.
The HFS builder writes only a derived disk to its owned generated location.

Bedrock is separate from the Interactive Fiction downloads: after explicit
EULA acceptance and only when no installed server is present, it retrieves
the official binary using verified metadata and records its installed receipt.
It must not scan IF downloads, search other `Builds` directories for a
`bedrock-server` ZIP, or silently reuse arbitrary archives. Existing verified
installed server files remain reusable; retries report network diagnostics.

The IF download catalog is a separate user-command source. Each curated
story filename must resolve to its own typed command and be displayed by
`help`. Terminal must consume staged catalog data/artifacts, not execute
sibling Server source. Acquiring and launching any entry requires a real
Z-machine runtime and should not be represented as working until that
interface is connected and exercised.

### Darwin Python extended attributes (Lagomorph)

The Lagomorph HFS Standard builder must preserve `com.apple.FinderInfo` and
`com.apple.ResourceFork` (including resource-only `APPL` executables). Do not
assume the selected macOS Python interpreter exposes `os.getxattr` or
`os.setxattr`: HOPE-DEV's pyenv Python 3.11 does not. The builder uses native
Darwin `libSystem` extended-attribute APIs when those Python methods are
missing. A missing resource fork or invalid application type remains a hard
failure before replacing the staged disk. The canonical authored source is
`Builds/Lagomorph/Lagomorph 1.0/Lagomorph/`; no duplicate input is needed.

## Git-owned JavaScript interpreter and signed runtime closure (2026-11-08 design)

Terminal Setup checks out the upstream MIT-licensed `https://github.com/daniellockard/zmachine.git`, checks the package version against 0.3.2, records the resolved Git commit and hashes the compiled JavaScript distribution under `Builds/CinterForgeTerminal/Dependencies/ZMachine/0.3.2/`. No runtime or Setup import reaches into CinterForgeWebApp. Build/Stage consumes that verified local output for all three app packages. Story downloads occur only on explicit user request and remain in the user's actual resolved `steamapps` library. Filename stems are executable commands; the in-app iframe player loads the Z-machine from its own staged assets and can be terminated by `stop`/the Stop game button.

The existing Bedrock LinuxKit launcher remains the guest owner. Setup provisions the independent ARM64 NetherNet probe and x86-64 glibc guest closure under `Builds/CinterForgeTerminal/Dependencies/LinuxKit/mac/arm64/GuestRuntime/`, without acquiring Bedrock or accepting its license. Stage embeds this alongside LinuxKit kernel/initrd. After EULA consent, the running app downloads a verified official Bedrock package into the host Steam library and launches it through the staged guest.

On macOS all package resources are placed into `Contents/Resources/Builds` before signing. App ZIP construction never writes into `Contents`; stage on Mac verifies the installed signature. The signed resource closure must remain immutable during runtime, so writable terminal state lives outside the `.app`, under host Steam, rather than the embedded Builds assets. The unified optional DevTools artifact remains independent of these app/runtime changes.

### Browser ESM URL compatibility (November 9, 2026)

The ZMachine HTTP service confines module requests to the SHA-verified staged `dist` tree. It supports extensionless legacy requests and, when sending JavaScript modules, resolves local relative `import`/`export ... from` specifiers to explicit `.js` or directory `index.js` URLs when the corresponding compiled target exists. This response-only normalization does not alter upstream staged bytes, source receipts, or the distribution closure. Native WebKit/WebView2 module-graph acceptance requires an installed Build/Stage run.
