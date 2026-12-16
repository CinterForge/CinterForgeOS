# CinterForge Beta 1 — November 9, 2026 ESM 404 follow-up

## Evidence

The user reports continued macOS Web Inspector 404s on extensionless ZMachine imports (`ZMachine`, `errors`, `Memory`, `Header`, `TestIOAdapter`, and others), with `[IF] Importing a module script failed`. The newly uploaded Terminal source already contains scoped server fallback for extensionless requests, but native failures persist. This does not by itself distinguish stale packaged runtime, missing dist members, or HTTP resolution behavior.

## Current source delta

Only the existing Terminal HTTP handler, its focused regression, and existing architecture/manual documentation were edited. The `/zmachine/` handler now resolves compiled relative JS import/export specifiers in HTTP responses to explicit `.js` or directory `index.js` URLs when they exist. Staged upstream ZMachine bytes and receipts are unchanged. The existing extensionless route remains. The HTTP regression now asserts returned explicit import specifiers as well as successful extensionless and direct requests.

## Local validation and native gate

`python -m unittest tests.test_terminal.ZMachineModuleServingTests -v`: one test passed in the supplied Linux environment. No real macOS rebuilt/staged signed app was run. On HOPE-DEV, rebuild the completed macOS app ZIP, Stage by extracting that ZIP, launch and inspect `/zmachine/index.js` response body and Network URLs; verify gameplay and CONV Quetzal restore. If 404s remain, compare exact requested URL with packaged `Builds/CinterForgeTerminal/Dependencies/ZMachine/0.3.2/dist` members and the loaded server's code version before asserting a root cause. Do not regenerate the unchanged DevTools archive.
