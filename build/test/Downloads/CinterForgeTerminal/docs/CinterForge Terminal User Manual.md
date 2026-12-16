# CinterForge Terminal — User Manual

CinterForge Terminal provides a real operating-system shell inside a native application, with a computer selector, a JavaScript debugger, the Code-OSS editor, and optional Bedrock server and development-tool management. Commands are entered at the Terminal prompt; the shell is the primary interface.

## Start and navigate

Open **CinterForge Terminal** for your operating system. Type `help` to see the application commands and the operating system/shell you are using.

Use these ordinary directory commands in the active shell:

| Task | macOS / Linux Bash | Windows Bash (MSYS2) | PowerShell session |
|---|---|---|---|
| Show current directory | `pwd` | `pwd` | `Get-Location` or `pwd` |
| List files | `ls` or `ls -la` | `ls` or `ls -la` | `dir` or `ls` |
| Change directory | `cd path` | `cd path` | `cd path` |
| Go up one directory | `cd ..` | `cd ..` | `cd ..` |
| Go to home directory | `cd ~` | `cd ~` | `cd ~` |
| Clear the terminal | `clear` | `clear` | `Clear-Host` or `cls` |

Use quotes around paths containing spaces: `cd "My Projects"`. Relative paths are resolved from the shell's current working directory. Terminal-specific commands appear alongside the normal commands accepted by that shell.

## Application commands

### `help`

Displays the application's commands and identifies the active platform/shell. For detailed usage, type `help debugger`, `help bedrock`, or `help devtools`.

### `debugger`

Opens the JavaScript inspector for the live native WebView. Use it to inspect the Terminal page, console messages, network requests, and the Code-OSS workbench.

| Command | Purpose |
|---|---|
| `debugger` or `debugger open` | Open the native JavaScript inspection interface |
| `debugger status` | Report inspection availability |
| `debugger help` | Show debugger commands |

macOS uses WebKit inspection; Safari's **Develop** menu is an alternative entry point. Windows uses WebView2 Developer Tools, and Linux uses the WebKitGTK inspector. The debugger targets the current Terminal application, not an unrelated browser tab.

### `code`

Opens the Code-OSS (VS Code) workbench within Terminal. Files and terminal sessions run in their respective environments.

- On **macOS**, the workbench provides three terminal sessions representing macOS, Linux, and Windows. A guest or managed toolchain must be available for the corresponding platform.
- On **Linux** and **Windows**, the workbench provides one native-platform terminal session.

Use `debugger` when you need the workbench's JavaScript console or network diagnostics.

### `bedrock <option>`

Manages the Minecraft Bedrock Dedicated Server without requiring a separately downloaded server archive. The first installation presents the official license in the application. Download begins only after you explicitly accept the license.

| Command | Purpose |
|---|---|
| `bedrock` | Show server state or request installation consent |
| `bedrock status` | Display installed/running state and server details |
| `bedrock eula` | Open the license for review |
| `bedrock install` | Download/install the official server after consent |
| `bedrock start` | Launch the installed server |
| `bedrock stop` | Stop the running server |
| `bedrock help` | Show Bedrock commands |

Use the live Terminal session to observe server output and interact with the running server. Server worlds and user configuration should survive application rebuilds and restaging.

### `devtools <option>`

Manages the optional **single unified DevTools bundle**, which contains development environments for macOS, Linux, and Windows. The native Terminal applications can be installed without that bundle.

| Command | Purpose |
|---|---|
| `devtools install` | Reuse the installed bundle or download it from the public release after showing size and destination and asking for confirmation |
| `devtools uninstall` | Uninstall the managed DevTools bundle without removing native Terminal apps or user projects |
| `devtools list` | Print the included tool names and versions in Terminal |
| `devtools report` | Produce a Markdown report of tools, versions, locations, and verification evidence, then print the report path |
| `devtools help` | Show DevTools options |

`install devtools` is an alternative command form for the installer. A public download is never triggered by simply opening Terminal. The installer verifies the published artifact before extracting it.

## External Interactive Fiction titles

Terminal carries a **16-title source manifest**, `examples/shell/if_titles.json`, with original HTTPS acquisition URLs and expected Z-machine story filenames. No game binary is included in Terminal, downloaded by Setup, or republished on CinterForge Cloudflare. Each story's **case-sensitive filename stem** is its shell command (for example `Advent`, `HugeCave`, `zork1`, `404-Life_not_found`). Type `games` for the complete list.

| Command | Action |
|---|---|
| `games` | List the 16 titles |
| `Advent install` | Download `Advent.z5` directly from IF Archive into the resolved user's `steamapps` library |
| `Advent start` or `Advent` | Run the installed story interactively in the existing Terminal PTY using an available Z-machine interpreter (`bocfel` or `frotz`) |
| `Advent stop` | Remind the player to stop the foreground game using Ctrl+C in its playing session |
| `Advent status` | Display local installation status and destination |

Replace `Advent` with any filename stem listed by `games`. Downloads are bounded, HTTPS-only and atomically installed after basic Z-code/Blorb signature checks. On-demand installation is under `<steamapps>/common/CinterForge/InteractiveFiction/Titles/<file-stem>/`, not under Setup's `Builds`. Set `CINTER_STEAMAPPS` to the user's nonstandard Steam library. `./Cinter setup all` checks out Daniel Lockard's upstream `daniellockard/zmachine` Git repository and builds the pure JavaScript interpreter version 0.3.2 in sibling `Builds`. Native Stage includes its compiled modules inside the signed or packaged application; no native Bocfel or Frotz binary is required. `start` requests an isolated in-app WebView player and `stop` closes that player, including its JavaScript VM. The player also exposes a Stop game button. Native gameplay of all 16 titles remains a separate acceptance step.

## Build and publish commands (source checkout)

The developer commands below are run from the CinterForgeTerminal source repository rather than from a regular user shell session inside the installed application.

| Command | Action |
|---|---|
| `./Cinter build all` | Build three native applications and one unified DevTools ZIP |
| `./Cinter stage all` | Install or refresh all four bundles in Steam's CinterForge application directories |
| `./Cinter status all` | Show the four ZIPs and the Steam stage receipts |
| `./Cinter test mac` | Run macOS native WebView acceptance |
| `./Cinter all mac` | Build all four, stage all four, and test the Mac application |
| `./Cinter publish all` | Publish to the private development Cloudflare location and verify the return download |
| `./Cinter publish public` | Explicitly publish all four archives and manifest to the public location, verify them, and print the public URLs |
| `./Cinter fetch public` | Retrieve published public release archives back into Builds |

Distribution packages and test artifacts live under the workspace's sibling `Builds` directory. Steam installations use `steamapps/common/CinterForge/Applications/<platform>/CinterForge Terminal/<release>/`, where the platform is `macOS`, `Linux`, `Windows`, or `DevTools`.


## Bedrock on-demand installation (host Steam library)

`bedrock` prompts for the Minecraft EULA on first use. After explicit acceptance, `bedrock install` obtains the official server, verifies its SHA-256 and installs under the host Steam library at `<steamapps>/common/CinterForge/Servers/Bedrock/Packages/<target>/current`. `bedrock start` maintains user worlds and mutable runtime files in `<steamapps>/common/CinterForge/Servers/Bedrock/Run/<application>/`. Download events appear in the Terminal as they occur; `bedrock log` reads `<steamapps>/common/CinterForge/Servers/Bedrock/Logs/bedrock-install.log`. Running-server console output is logged in the same `Logs` directory.

When launched from a Steam-installed app, the application location selects the Steam library even when it is nonstandard. For development launches outside Steam, use `CINTER_STEAMAPPS` (or the existing `CFOS_STEAMAPPS`) to select a real Steam library; missing locations are reported rather than redirected into `Builds`. Developer Setup still stages LinuxKit/toolchains in `Builds`; it is separate from on-demand user content. The actual Minecraft download and native LinuxKit boot must be tested on a user Mac before being counted as accepted.

### Steam library detection and startup

Terminal starts its native WebView and shell even when an optional Bedrock user-install library is unavailable. Bedrock install/status then reports a specific host-Steam-library error; it never falls back to a temporary `Builds/CFTVM/home` or downloads into `Builds`. When running from an installed Steam application, its actual containing library takes priority, including nonstandard volumes. Otherwise, `CINTER_STEAMAPPS` selects an existing library; on macOS/Linux the operating-system login account home is used for default discovery, not the sandboxed Terminal `HOME`. User-requested Bedrock data, worlds and logs remain in the resolved Steam library.

## Native application signatures and user content

The macOS Stage assembles the complete application (Host, portable Python, Code-OSS, LinuxKit guest and probe, ZMachine JS, and Lagomorph ISO/PDF) **before** ad-hoc development signing and strict signature verification. Release packaging must archive the exact completed app rather than add resources afterward. Installation in `steamapps` verifies the resulting app signature on a macOS host. Development ad-hoc signing is not Developer ID notarization.

Read-only runtime resources remain inside the signed `.app`, while writable Terminal shell state goes to `<steamapps>/common/CinterForge/Applications/TerminalState/`; user-installed Bedrock worlds/packages/logs and IF titles stay in their separately owned Steam folders. Developer runs continue using sibling `Builds` for writable state. No Bedrock binaries or story packages are downloaded during Setup.

### Windows and Linux packaged executable launch

The installed `CinterForge Terminal.exe` on Windows and `CinterForge Terminal` on Linux can be launched directly, without `Terminal.cmd` or `Terminal.sh`. Each executable discovers its packaged Python runtime and HTTP worker/service by resolving its own installed executable directory. On Windows it also configures the bundled fixed WebView2 runtime when no runtime override exists. Developer invocations supplying all four explicit `--builds`, `--python`, `--worker`, and `--service` paths retain those paths. The `Builds` folder alongside a distributed executable is the current **read-only packaged runtime payload**, not the developer workspace's sibling `Builds` and not the Steam user-install library. Keep that folder with the executable when copying the application; it is required by the current release layout. Installed IF titles, Minecraft worlds, and user logs remain in the separately resolved host `steamapps` library.

## Build versus Stage (November 9, 2026)

`./Cinter build all` produces the four complete release ZIPs. All macOS
resource assembly and code signing must finish **before** ZIP creation.
`./Cinter stage mac` only verifies and extracts the finished macOS ZIP into
the resolved Steam library; `./Cinter stage all` extracts the four finished
ZIPs. Stage never adds resources, runs an app builder, or re-signs an app.
For macOS the extracted `.app` is replaced as one complete bundle after its
signature is checked, rather than merged into an old signed bundle. User
content outside the app remains untouched. A native Mac launch is still
required to establish acceptance.


## Windows runtime Bash and Bedrock connectivity — November 9

The Windows distribution includes its own MSYS2 `usr/bin` shell closure at
`CinterForge Terminal/Builds/CinterForgeTerminal/Runtime/MSYS2/`. Users do not
need the optional DevTools download to run the bundled interactive Bash.
Developer Setup continues to use its staged Windows MSYS2 toolchain in Builds.
The `Builds` directory beside a Windows executable is packaged, read-only
runtime content, never the user's installation or log destination.

`bedrock status` prints the world and configured UDP port from the live
`server.properties`, plus the launcher PID. A successful `bedrock start` means
the LinuxKit launcher process was created, **not** that a Bedrock RakNet server
is network-reachable. On macOS the guest currently uses Virtio NAT; LAN
broadcast and host-side UDP forwarding are not automatically established.
Do not present a running launcher as a discovered Minecraft world. The actual
server output is in the host Steam library's `Servers/Bedrock/Logs` folder.

### IF module-load diagnostics

If the IF player reports `Importing a module script failed`, inspect the browser's Network panel for `/zmachine/index.js` and its `/zmachine/core/...` imports. The packaged service supplies explicit `.js` module URLs where compiled modules exist; 404 responses still indicate a stale installed app, a missing packaged `dist` member, or a different route. Rebuild the Terminal app ZIP and stage that completed ZIP to test source changes; Stage itself does not rebuild or modify the signed application.
