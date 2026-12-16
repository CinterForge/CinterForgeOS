# CinterForge Creative Suite Bundle

This directory is a self-contained local prototype of the **CinterForge Creative Suite** experience. It brings together application discovery and installation, a shared CinterForge visual style, and searchable creative data sources behind one small local web server.

The goal of the bundle is to demonstrate how a collection of independent creative applications and open asset sources can behave as parts of one coherent suite without requiring those applications to be forked or rewritten.

## What is here

### Applications

The main page presents the creative applications that make up the suite. The application catalog is defined in `apps.json`.

The local server provides the backend used by the page to inspect installation state, download supported applications, install or stage them in the managed `Installed` area, apply the available CinterForge style package, and launch applications where that workflow is currently supported.

The current application set includes tools for image editing, illustration, page layout, 3D, video, compositing, and audio.

### Data Sources

The **Data Sources** page is the search front end for the creative asset indexes prepared elsewhere in the CinterForge build.

`search_backend.py` searches those indexes and returns normalized results to the browser. Depending on the source, results can include SVG/image previews, audio previews, metadata, licensing information, and links back to the originating project.

The searchable database catalogs are independently published to Cloudflare. Each Data Source card downloads its database on demand into `Builds/Media/<Provider>Search/`. Search uses these local databases, not the surrounding build tree. Individual Poly Haven models, materials and HDRIs remain remote until selected.

### CFStyleGenerator

`CFStyleGenerator` contains the common CinterForge style definition and the adapters/generated output used to make the independent applications feel like members of the same product family.

`CFStyle.json` is the shared style definition. `generate_cf_styles.py` translates that definition into the formats understood by the individual applications. `Generated/` contains the resulting application-specific style packages and manifests.

The adapters intentionally distinguish between styling that can be applied directly and styling that can only be staged or approximated. The presence of a generated style file does not imply that every application supports automatic runtime activation in the same way.

### Installed

`Installed/` is the managed local destination used by the prototype for applications and staged style material. It is runtime state, not source code.

### Local server

`server.py` is the entry point for the combined site. It serves both the Applications and Data Sources experiences and implements the local API used by the browser.

`search_backend.py` contains the shared search implementation.

`DataSources/data_sources_server.py` is the standalone Data Sources server implementation retained with the Data Sources portion of the prototype.

The `assets/` directory contains the shared site CSS, JavaScript, and CinterForge artwork.

## Running the bundle

From the root of the Cinter source tree:

```bash
python3 CinterForge/Builds/CreativeSuite/server.py --builds CinterForge/Builds
```

Then open:

```text
http://127.0.0.1:8090/
```

The two primary views are:

```text
Applications   http://127.0.0.1:8090/
Data Sources   http://127.0.0.1:8090/sources
```

The server is intentionally local. Database search uses only installed catalogs in `Builds/Media/<Provider>Search/`; `--builds` is retained for optional local media-file previews. Download buttons require a configured Cloudflare client and network access. Poly Haven assets are CC0; the catalog uses its public API and the interface credits Poly Haven.

## Directory overview

```text
CreativeSuite/
├── README.md
├── server.py
├── search_backend.py
├── index.html
├── sources.html
├── apps.json
├── data_sources.json
├── assets/
│   ├── site.css
│   ├── site.js
│   └── cinterforge.png
├── DataSources/
│   ├── index.html
│   ├── data_sources.json
│   └── data_sources_server.py
├── CFStyleGenerator/
│   ├── CFStyle.json
│   ├── generate_cf_styles.py
│   ├── README.md
│   └── Generated/
└── Installed/
```

## What this bundle is demonstrating

This is not a new monolithic creative application. It is an integration layer around existing specialist tools.

The prototype is demonstrating four ideas together:

1. **One suite experience** — applications are presented and managed from a common home.
2. **A shared visual language** — independent applications can be configured toward a recognizable CinterForge family appearance.
3. **Searchable open creative resources** — prepared asset indexes can be searched from one interface while retaining source and license information.
4. **Local ownership and orchestration** — the suite runs locally and coordinates tools and assets rather than moving the creative workflow into a required cloud service.

Some integrations are intentionally still prototype-level. Application installers differ by platform, style activation capabilities differ by application, and some data sources depend on build products or source archives outside this directory. Code should report those distinctions rather than pretending unsupported behavior is complete.

## Poly Haven catalog

Update Data generates `Builds/Media/PolyhavenSearch/polyhaven_index.db` from the official Poly Haven `/assets` API. Publish uploads it independently under `search-indexes/PolyhavenSearch`. The Creative Suite Data Sources card installs the database on demand into `Builds/Media/<Provider>Search/`, and searches use that local copy. Models, textures and HDRIs are not bundled. API use requires a visible “Powered by Poly Haven” credit; individual assets are CC0.
