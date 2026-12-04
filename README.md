# infra

This repo is a set of re-usable components for projects of different languages. It's intended to be included in other projects with [embd](https://www.github.com/ptsouchlos/embd).


## C++ / CMake

`cpp/cmake/` holds independent, includable CMake modules; `cpp/just/` holds `cmake.just` (build recipes), `format.just` (`format`, `format-check` via `clang-format`), `tidy.just` (`lint` via `clang-tidy`), and `coverage.just` (`coverage` via `gcovr` or `llvm-cov`) — the `just` recipes in this repo need `just` 1.27.0 or newer, for the `[doc]` attribute.
Vendor the repo with embd, then in your project:

```cmake
list(APPEND CMAKE_MODULE_PATH "${CMAKE_SOURCE_DIR}/<embedded-path>/cpp/cmake")
include(prevent_in_source_builds)   # before project()
project(my_project VERSION 1.0.0 LANGUAGES CXX)
include(project_settings)
include(compiler_warnings)
include(sanitizers)
include(hardening)

# Helpers configure INTERFACE libraries that your targets link against.
add_library(my_project_options INTERFACE)
add_library(my_project_warnings INTERFACE)
pt_set_project_warnings(my_project_warnings ON "" "" "" "")
pt_enable_sanitizers(my_project_options ON OFF ON OFF OFF)  # address leak ubsan thread memory
pt_enable_hardening(my_project_options ON OFF)              # global, ubsan minimal runtime
target_link_libraries(my_exe PRIVATE my_project_options my_project_warnings)
```

Notes: empty warning lists use the defaults; `pt_enable_hardening(... ON ...)` applies globally and so
must run before the targets it should affect are created, as must `pt_enable_ipo()`.

| Module | Provides |
| --- | --- |
| `compiler_warnings` | `pt_set_project_warnings(iface_target warnings_as_errors msvc clang gcc cuda)` |
| `sanitizers` | `pt_enable_sanitizers(iface_target address leak ubsan thread memory)` |
| `coverage` | `pt_enable_coverage(iface_target)` (`--coverage` on GNU, `-fprofile-instr-generate -fcoverage-mapping` on Clang) |
| `hardening` | `pt_enable_hardening(iface_target global ubsan_minimal_runtime)` |
| `static_analyzers` | `pt_enable_clang_tidy`, `pt_enable_cppcheck`, `pt_enable_include_what_you_use` |
| `cache`, `linker`, `ipo` | `pt_enable_cache()` (`CACHE_OPTION`: `ccache`, `sccache` or `kache`), `pt_configure_linker(target)` (`PT_USER_LINKER_OPTION`, including `MOLD` and `WILD`; `WILD` uses `-fuse-ld=wild` before CMake 4.4, which needs GCC 16+ or Clang with `ld.wild`), `pt_enable_ipo()` |
| `project_settings` | default build type, `compile_commands.json`, colored diagnostics |
| `prevent_in_source_builds` | fails configure in the source tree |
| `cpm` | bootstraps CPM.cmake (`PT_CPM_VERSION`, `PT_CPM_HASH_SUM`) |
| `install_library` | `pt_install_library(<prefix>.<name> TARGETS ...)` |
| `telemetry` | opt-in build instrumentation (CMake >= 4.3, needs bash and jq) |
| `enable_import_std` | experimental `import std` support |
| `toolchains/*` | gnu, llvm, llvm_libcxx, appleclang, msvc; pass via `CMAKE_TOOLCHAIN_FILE` |

See `NOTICE.md` for upstream attribution.

### CMake presets

`cpp/presets/CMakePresets.json` wraps the toolchain files in presets (format 6, CMake 3.25+).
Include it from your own `CMakePresets.json`:

```json
{
  "version": 6,
  "include": ["infra/cpp/presets/CMakePresets.json"]
}
```

That alone gives configure, build and test presets named `<compiler>-<variant>`, each shown only
on a host that can run it. They use Ninja and build into `build/<preset>`:

| Compiler (toolchain) | Host | Variants |
| --- | --- | --- |
| `gcc` (gnu) | Linux | `debug`, `release`, `relwithdebinfo`, `maxsan`, `tsan`, `debug-vcpkg`, `release-vcpkg` |
| `clang` (llvm) | Linux, Windows | same as gcc; `maxsan` and `tsan` on Linux only |
| `clang-libcxx` (llvm_libcxx) | Linux | `debug`, `release`, `maxsan`, `tsan` |
| `appleclang` | macOS | same as gcc |
| `msvc` | Windows | `debug`, `release`, `relwithdebinfo`, `maxsan`, `debug-vcpkg`, `release-vcpkg` |

`maxsan` and `tsan` are Debug builds with the toolchain's `PT_BUILDSYS_SANITIZER` set to `MaxSan`
or `TSan`. Use them as `cmake --preset clang-maxsan`, `cmake --build --preset clang-maxsan`,
`ctest --preset clang-maxsan`.

To compose your own presets, inherit the hidden mixins. Set `PT_INFRA_DIR` to the embedded infra
directory in a preset you list first, because `${fileDir}` expands in the file of the preset that
inherits, not in infra's:

```json
{
  "version": 6,
  "include": ["infra/cpp/presets/CMakePresets.json"],
  "configurePresets": [
    { "name": "infra", "hidden": true, "environment": { "PT_INFRA_DIR": "${sourceDir}/infra" } },
    { "name": "dev", "inherits": ["infra", "vcpkg", "ninja", "toolchain-llvm", "type-debug", "host-linux"],
      "cacheVariables": { "MY_PROJECT_BUILD_TESTS": "ON" } },
    { "name": "bench", "inherits": ["infra", "gcc-release"],
      "cacheVariables": { "MY_PROJECT_BUILD_BENCHMARKS": "ON" } }
  ],
  "buildPresets": [{ "name": "dev", "configurePreset": "dev" }],
  "testPresets": [{ "name": "dev", "configurePreset": "dev", "output": { "outputOnFailure": true } }]
}
```

| Mixin | Sets |
| --- | --- |
| `ninja` | Ninja generator, `binaryDir` `build/<preset>` |
| `toolchain-{gnu,llvm,llvm-libcxx,appleclang,msvc}` | `CMAKE_TOOLCHAIN_FILE` (through `PT_TOOLCHAIN_FILE`) |
| `type-{debug,release,relwithdebinfo}` | `CMAKE_BUILD_TYPE` |
| `sanitizer-{maxsan,tsan}` | `PT_BUILDSYS_SANITIZER` |
| `vcpkg` | `CMAKE_TOOLCHAIN_FILE` to `$env{VCPKG_ROOT}`'s `vcpkg.cmake`, chainloading the toolchain mixin |
| `host-{linux,macos,windows,not-macos}` | a host condition (build and test presets have the same names) |
| `infra-dir` | `PT_INFRA_DIR` for presets defined in infra's own file only |

Notes:
- Preset names share one namespace with the presets in your file, so a name that infra also
  defines (for example `gcc-debug` or `ninja`) is a duplicate-preset error. Rename yours.
- List `vcpkg` before the toolchain mixin: when two parents set the same cache variable, the
  earlier one wins.
- The vcpkg presets use manifest mode: add a `vcpkg.json` and set `VCPKG_ROOT`. vcpkg builds
  the ports with its triplet's compiler, not the chainloaded toolchain, so the sanitizer flags do
  not reach them and there is no `clang-libcxx` vcpkg preset.
- With the toolchain mixins, the infra modules are on `CMAKE_MODULE_PATH` after `project()`.
  `include(prevent_in_source_builds)` before `project()` still needs your own
  `list(APPEND CMAKE_MODULE_PATH ...)`.

## Rust / just

`rust/just/` holds recipes to `import` into your `justfile` (they need `just` 1.27.0 or newer):

```just
import 'infra/rust/just/cargo.just'
import 'infra/rust/just/format.just'
import 'infra/rust/just/clippy.just'
```

| File | Recipes |
| --- | --- |
| `cargo.just` | `build`, `build-release`, `run`, `run-release`, `test`, `check`, `clean`, `list-bins`, `list-targets` |
| `format.just` | `format`, `format-check` |
| `clippy.just` | `lint` |
| `coverage.just` | `coverage`, `crap`, `coverage-clean` (need `cargo install cargo-llvm-cov` and, for `crap`, `cargo-crap`) |
| `deps.just` | `deny`, `machete` (need `cargo install cargo-deny cargo-machete`) |

`build` and `run` use the `dev` profile; set `CARGO_PROFILE` to pick another. Set `CARGO_BIN` to
build or run a single binary of a multi-binary package (`CARGO_BIN=my-tool just run`); without it,
cargo's own default applies, and `run` needs a `default-run` when the package has several binaries.
Extra arguments pass through to cargo, so `just run -- --flag` hands `--flag` to your program and
`just build --target <triple>` or `just build --example demo` work too.

Set `CARGO_LINKER=mold` or `CARGO_LINKER=wild` (Linux) to link with that linker; the `cargo.just`
recipes append `-C link-arg=-fuse-ld=<linker>` to your `RUSTFLAGS`. `wild` needs GCC 16+, or Clang
with an `ld.wild` symlink. For a local compile cache, install [kache](https://github.com/kunobi-ninja/kache)
and run `kache init`, which sets `RUSTC_WRAPPER` in Cargo's config; C/C++ builds pick it up with
`-DCACHE_OPTION=kache`.

`deny` checks `licenses bans sources`; set `DENY_CHECKS` to change that, for example
`DENY_CHECKS=advisories just deny`. The `cargo-deps` action leaves advisories out by default, since
they fail pull requests for problems the change did not cause. Run them in a scheduled job with
`deny-checks: advisories`.

`list-bins` prints every binary in the workspace as `package<TAB>binary`, and `list-targets` prints
every target (lib, bin, example, test, bench) with its kinds. Both read `cargo metadata` and need
`jq`.

## Tests

`tests/` generates throwaway projects that exercise each module on Linux, macOS and Windows.
See [tests/README.md](tests/README.md).

## Shared CI actions

`.github/actions/` holds composite GitHub Actions for downstream repos. Reference them by tag:
`ptsouchlos/infra/.github/actions/<name>@v1`.

| Action | Inputs | Does |
| --- | --- | --- |
| `setup-cpp` | `compiler`, `version`, `cmake-version`, `vcpkg`, `linker` | installs the compiler (and CMake/Ninja when missing or pinned), exports `CC`/`CXX`, sets up MSVC on Windows; `linker: mold` or `wild` installs that linker on Linux (a warning elsewhere), and you select it with `PT_USER_LINKER_OPTION`; `vcpkg: true` exports `VCPKG_ROOT`, cloning and bootstrapping vcpkg into `RUNNER_TEMP` unless the job already set it |
| `cmake-build` | `source-dir`, `build-dir`, `build-type`, `preset`, `configure-args`, `test`, `install-prefix`, `ccache`, `kache`, `cpm-cache` | configure, build, ctest, optional install; `kache: true` caches C/C++ compiles with kache instead of ccache |
| `setup-rust` | `toolchain`, `components`, `targets`, `just`, `linker`, `save-cache` | rustup toolchain and targets (a Linux `-musl` target also installs `musl-tools`), a [kache](https://github.com/kunobi-ninja/kache) compile cache (`RUSTC_WRAPPER`), optional `just`; `linker: mold` or `wild` installs that linker on Linux and appends its flags to `RUSTFLAGS`; `save-cache: ${{ github.event_name != 'pull_request' }}` makes pull requests restore the base branch's cache without saving their own copies |
| `cargo-release` | `target`, `bin`, `bins`, `name`, `archive`, `working-directory`, `cargo-args`, `out-dir`, `release` | `cargo build --release` for one target, package one or several binaries (tar.gz, zip or the bare binary), write a `.sha256`, optionally upload to the tag's release; the `bin-dir` output is the directory holding just the built binaries |
| `package-nfpm` | `config`, `bin-dir`, `version`, `arch`, `name`, `formats`, `out-dir`, `nfpm-version`, `gpg-key`, `gpg-passphrase`, `release` | installs a pinned, checksum-verified nFPM and builds `<name>.deb` and `<name>.rpm` from your nFPM config plus prebuilt files (for example `cargo-release`'s `bin-dir`), with a `.sha256` each (and optional detached `.asc` GPG signatures via `gpg-key`); the config can use `${PKG_BIN_DIR}`, `${PKG_VERSION}` and `${PKG_ARCH}` (on `contents` entries with `expand: true`); Linux runners only |
| `package-appimage` | `bin-dir`, `exe`, `desktop-file`, `icon`, `arch`, `name`, `apprun`, `metainfo`, `out-dir`, `appimagetool-version`, `appimagetool-sha256`, `gpg-key`, `gpg-passphrase`, `release` | installs a pinned, checksum-verified appimagetool (and a pinned runtime) and builds `<name>.AppImage` from prebuilt binaries, a desktop file and a PNG icon, with a `.sha256` (and optional detached `.asc` GPG signature via `gpg-key`); every file in `bin-dir` goes to `usr/bin`, and the default `AppRun` starts `exe`, or another binary when the image is invoked under its name (symlink) or given it as the first argument; Linux runners only |
| `package-flatpak` | `manifest`, `bin-dir`, `app-id`, `arch`, `name`, `branch`, `runtime-repo`, `out-dir`, `release` | installs flatpak and flatpak-builder from the runner image's distribution and builds a single-file `<name>.flatpak` from your manifest, with a `.sha256`; the manifest's directory is copied to a scratch directory with `bin-dir` as `bin/` beside it, so the manifest uses `type: dir, path: bin` and references its desktop file, icon and metainfo relative to itself; runtimes come from Flathub, and the bundle records `runtime-repo` so installing it can fetch them; Linux runners only |
| `package-macos` | `bin-dir`, `merge-bin-dir`, `exe`, `app-name`, `bundle-id`, `version`, `info-plist`, `icon`, `name`, `sign-identity`, `notarize`, `notary-profile`, `notary-key-id`, `notary-issuer-id`, `notary-key`, `out-dir`, `release` | builds `<app-name>.app` from prebuilt binaries (all in `Contents/MacOS`, optionally `lipo`-merged with `merge-bin-dir` for universal binaries), an `Info.plist` template (placeholders `@APP_NAME@`, `@EXECUTABLE@`, `@BUNDLE_ID@`, `@VERSION@`, `@SHORT_VERSION@`, `@ICON_FILE@`) and a 1024px PNG icon (the `.icns` is derived), signs it (ad hoc by default; a Developer ID identity adds the hardened runtime and signs the `.dmg`), optionally notarizes and staples with `xcrun notarytool`/`stapler` (`notarize: "true"`), and wraps it in `<name>.dmg` with an `/Applications` shortcut, plus a `.sha256`; macOS runners only |
| `package-windows` | `bin-dir`, `wxs`, `version`, `name`, `arch`, `defines`, `accept-eula`, `wix-version`, `sign-cert`, `sign-password`, `sign-timestamp-url`, `out-dir`, `release` | installs a pinned WiX (default 7.0.1, the `wix` dotnet tool; WiX 7 needs `accept-eula: wix7`, which accepts the Open Source Maintenance Fee EULA: free under US$10,000 a year in revenue) and builds `<name>.msi` from your `.wxs`, which gets the preprocessor variables `$(BinDir)` and `$(Version)` (prerelease and build suffixes dropped) plus any `defines` (one `NAME=value` per line), with a `.sha256`; optionally Authenticode-signs binaries and the `.msi` via `signtool` when `sign-cert` is set; Windows runners only |
| `release-manifest` | `assets-dir`, `name`, `version`, `commit`, `signed`, `signed-oses`, `out-dir` | scans a directory of downloaded artifacts for assets named `<name>-<version>-<os>-<arch>[-<variant>].<ext>` (os `linux`/`macos`/`windows`, arch `x86_64`/`aarch64`; ext `msi`, `dmg`, `deb`, `rpm`, `AppImage`, `flatpak`, `zip` or `tar.gz`), checks each against its `.sha256`, and writes `<name>-<version>-manifest.json` (schema 1: version, prerelease, commit, and per asset file, os, arch, format, kind, size, sha256, signed — marked true when `signed` is true, `os` is in `signed-oses`, or a sibling `.asc`/`.sig` file exists); fails on a misnamed, unchecksummed or mismatched asset; needs python3 |
| `publish-release` | `assets-dir`, `manifest`, `tag`, `title`, `notes`, `generate-notes`, `prerelease`, `draft`, `attest`, `token` | creates (or reuses) a draft GitHub release for `tag` (`prerelease: auto` marks tags containing `-`), uploads every file under `assets-dir` plus `manifest`, optionally attests build provenance (`attest: "true"`, needs `id-token: write` and `attestations: write`), and publishes the release only once all uploads succeed so a half-built release is never visible; needs `gh` and `contents: write` |
| `cargo-build` | `build-type`, `working-directory`, `test`, `nextest`, `bin`, `args` | `just build` (debug) or `just build-release`, then `just test` (or `cargo nextest run` when `nextest: "true"`); needs `rust/just/cargo.just` imported and `just` installed |
| `cargo-deps` | `deny`, `deny-checks`, `deny-args`, `machete`, `machete-args`, `working-directory` | cargo-deny (`licenses bans sources` by default) and cargo-machete (unused dependencies); Linux runners only; your repo supplies `deny.toml` |
| `cargo-crap` | `working-directory`, `args`, `coverage-args`, `lcov`, `baseline`, `base`, `fail-regression`, `fail-above`, `comment`, `comment-marker`, `github-token` | runs `minikin/cargo-crap` (via `cargo llvm-cov` unless `lcov` is given), compares PRs against their base commit, posts/updates a PR comment (needs `pull-requests: write`), and gates on regressions (`fail-regression: "true"`) or threshold (`fail-above: "false"`); outputs `crappy`, `regressed`, `report` |
| `cargo-check` | `working-directory`, `fmt`, `clippy`, `clippy-args`, `test`, `args` | `cargo fmt --check`, clippy, test (`args` goes to clippy and test, not fmt) |
| `check-version` | `manifest-path`, `packages`, `tag`, `require-tag` | verifies workspace crates in `Cargo.toml` agree on one version, checks an optional tag matches `v<version>`, and outputs `version` and `tag` |
| `free-disk-space` | `dotnet`, `android`, `haskell` | deletes those preinstalled SDKs (all by default) and prints `df -h /` before and after; run it before a large build; GitHub-hosted Linux runners only (a warning elsewhere) |
| `build-docs` | `working-directory`, `doxyfile`, `html-dir`, `publish` | Doxygen + Graphviz, build, optional Pages deploy |
| `update-infra` | `tag`, `token`, `branch` | moves the repo's infra embeds and exact `@vX.Y.Z` infra refs to a release (floating `@vN` refs only on a major), relocks `actions.lock` when it exists, then opens or updates a PR |

```yaml
jobs:
  build:
    strategy:
      matrix:
        include:
          - { os: ubuntu-latest, compiler: gcc, version: 14 }
          - { os: ubuntu-latest, compiler: clang, version: 18 }
          - { os: macos-latest, compiler: appleclang }
          - { os: windows-latest, compiler: msvc }
    runs-on: ${{ matrix.os }}
    steps:
      - uses: actions/checkout@v4
      - uses: ptsouchlos/infra/.github/actions/setup-cpp@v1
        with: { compiler: "${{ matrix.compiler }}", version: "${{ matrix.version }}" }
      - uses: ptsouchlos/infra/.github/actions/cmake-build@v1
        with: { ccache: "true", cpm-cache: "true" }
```

```yaml
jobs:
  rust:
    strategy:
      matrix:
        os: [ubuntu-latest, macos-latest, windows-latest]
        toolchain: [stable]
        include:
          - { os: ubuntu-latest, toolchain: beta }
          - { os: ubuntu-latest, toolchain: "1.85" }
    runs-on: ${{ matrix.os }}
    steps:
      - uses: actions/checkout@v4
      - uses: ptsouchlos/infra/.github/actions/setup-rust@v1
        with: { toolchain: "${{ matrix.toolchain }}" }
      - uses: ptsouchlos/infra/.github/actions/cargo-check@v1
```

```yaml
jobs:
  release:
    permissions:
      contents: write
    strategy:
      fail-fast: false
      matrix:
        include:
          - { os: ubuntu-latest, target: x86_64-unknown-linux-musl }
          - { os: ubuntu-24.04-arm, target: aarch64-unknown-linux-musl }
          - { os: macos-latest, target: aarch64-apple-darwin }
          - { os: windows-latest, target: x86_64-pc-windows-msvc }
    runs-on: ${{ matrix.os }}
    steps:
      - uses: actions/checkout@v4
      - uses: ptsouchlos/infra/.github/actions/setup-rust@v1
        with: { components: "", targets: "${{ matrix.target }}" }
      - uses: ptsouchlos/infra/.github/actions/cargo-release@v1
        with:
          target: ${{ matrix.target }}
          bin: my-tool
          release: ${{ startsWith(github.ref, 'refs/tags/') }}
```

To build and test across runners, toolchains and build types, call the reusable `rust-build.yml`
workflow. The three lists are JSON arrays, and every combination is one job. The repo's justfile
must import `infra/rust/just/cargo.just`:

```yaml
jobs:
  rust:
    uses: ptsouchlos/infra/.github/workflows/rust-build.yml@v1
    with:
      os: '["ubuntu-latest", "macos-latest", "windows-latest"]'
      toolchain: '["stable", "nightly", "1.85"]'
      build-type: '["debug", "release"]'
```

| Input | Default | Does |
| --- | --- | --- |
| `os`, `toolchain`, `build-type` | `["ubuntu-latest"]`, `["stable"]`, `["debug"]` | the matrix axes |
| `allow-prerelease-failures` | `true` | a `beta` or `nightly` leg can fail without failing the run |
| `working-directory`, `components`, `targets`, `linker` | `.`, none, none, `default` | where the crate is, and what `setup-rust` installs (`linker`: `mold` or `wild` on Linux) |
| `test`, `nextest`, `bin`, `args` | `true`, `false`, none, none | run `just test` (or `cargo-nextest` when `nextest: true`), build one binary, extra cargo arguments |
| `lfs` | `false` | fetch Git LFS files when checking out |

Add repo-specific steps, such as installing system libraries, by using `setup-rust` and
`cargo-build` in your own matrix instead.

For CMake projects, call the reusable `cpp-build.yml` workflow with a JSON array of
`{os, compiler}` legs (each leg may also set `version`, `build-type`, `preset`, `cmake-version`
or `configure-args`):

```yaml
jobs:
  cpp:
    uses: ptsouchlos/infra/.github/workflows/cpp-build.yml@v1
    with:
      targets: '[{"os":"ubuntu-latest","compiler":"gcc","version":"14"},{"os":"macos-latest","compiler":"appleclang"},{"os":"windows-latest","compiler":"msvc"}]'
      ccache: true
```

| Input | Default | Does |
| --- | --- | --- |
| `targets` | 4 legs (`gcc`, `clang`, `appleclang`, `msvc`) | JSON array of `{os, compiler}` matrix legs |
| `cmake-version`, `vcpkg`, `linker` | none, `false`, `default` | passed to `setup-cpp` |
| `source-dir`, `build-dir`, `build-type`, `preset`, `configure-args` | `.`, `build`, `Release`, none, none | passed to `cmake-build` (per-leg values win when set) |
| `test`, `install-prefix`, `ccache`, `kache`, `cpm-cache` | `true`, none, `false`, `false`, `false` | passed to `cmake-build` |
| `lfs` | `false` | fetch Git LFS files when checking out |

To run `cargo-deny advisories` on a schedule without failing pull requests on upstream advisory
updates, call the reusable `rust-advisories.yml` workflow:

```yaml
on:
  schedule:
    - cron: "0 7 * * 1"
  workflow_dispatch:

jobs:
  advisories:
    uses: ptsouchlos/infra/.github/workflows/rust-advisories.yml@v1
```

| Input | Default | Does |
| --- | --- | --- |
| `working-directory` | `.` | directory containing `Cargo.toml` |
| `deny-args` | `--all-features` | arguments passed to `cargo-deny` before `check` |
| `lfs` | `false` | fetch Git LFS files when checking out |

To score Rust functions by CRAP (complexity × untested code) on pushes and pull requests, call the
reusable `rust-crap.yml` workflow. On pull requests it scores the base commit, posts or updates a PR
comment, and fails on regressions by default (project-specific settings can live in
`.cargo-crap.toml`):

```yaml
permissions:
  contents: read
  pull-requests: write

jobs:
  crap:
    uses: ptsouchlos/infra/.github/workflows/rust-crap.yml@v1
```

| Input | Default | Does |
| --- | --- | --- |
| `os`, `toolchain` | `ubuntu-latest`, `stable` | runner label and Rust toolchain |
| `working-directory` | `.` | directory containing `Cargo.toml` |
| `args`, `coverage-args` | none | extra shell-word arguments for `cargo-crap` and `cargo llvm-cov` |
| `baseline` | none | baseline JSON file, relative to `working-directory`, instead of scoring the base commit |
| `fail-regression`, `fail-above` | `true`, `false` | fail when a function's score rises, or when any function exceeds the threshold |
| `comment`, `comment-marker` | `true`, `<!-- cargo-crap-report -->` | post/update a PR comment and identify it across runs |
| `lfs` | `false` | fetch Git LFS files when checking out |

Add repo-specific steps, such as installing system libraries or reusing an existing `lcov.info`, by
using `setup-rust` and `cargo-crap` in your own job instead.

To build, package, manifest and publish a Rust release across platforms, call the reusable `rust-release.yml` workflow:

```yaml
on:
  push:
    tags: ["v[0-9]+.[0-9]+.[0-9]+*"]

permissions:
  contents: write
  id-token: write       # needed only when attest: true
  attestations: write   # needed only when attest: true

jobs:
  release:
    uses: ptsouchlos/infra/.github/workflows/rust-release.yml@v1
    secrets: inherit
    with:
      name: my-app
      bin: my-app
      nfpm-config: packaging/linux/nfpm.yaml
      attest: true
```

It runs `check-version`, builds each entry in `targets` with `cargo-release`, optionally runs `package-nfpm`, `package-appimage`, `package-flatpak`, `package-macos` and `package-windows` (each enabled when its config input such as `nfpm-config`, `appimage-exe`, `flatpak-manifest`, `macos-bundle-id` or `windows-wxs` is non-empty), generates `release-manifest` (`signed-oses`), and publishes via `publish-release` on `refs/tags/v*` when `publish: true`. Signing secrets (`gpg-key`, `gpg-passphrase`, `macos-cert`, `macos-cert-password`, `macos-sign-identity`, `macos-notary-*`, `windows-sign-*`) are optional.

Notes:
- `toolchain` takes a channel (`stable`, `beta`, `nightly`) or a version (`1.85`). The cargo cache is keyed per rustc version, so toolchain legs never share a cache. Nightly sometimes ships without `rustfmt` or `clippy`, so mark a nightly leg `continue-on-error: true`.
- `cargo-release` builds for the runner's own architecture only; cross-linking (for example x86_64 to aarch64) is not supported, so run each target on a matching runner.
- `cargo-release` assets: the archive holds just the binaries at its root (set `bins: "app appd appctl"` to ship several together; `bins` wins over `bin`, the default name uses the first one, and `archive: none` needs a single binary), and `<asset>.sha256` holds `<hash>  <bare file name>`, so `sha256sum -c` works from the download directory.
- Supported compiler/OS pairs: Linux gcc and clang, macOS appleclang, Windows msvc and clang. Anything else fails fast.
- `configure-args`, `clippy-args`, `args` and `cargo-args` are split on spaces, so one argument cannot contain a space: write `--features=a,b`, not `--features "a b"`.
- With a `preset`, the preset runs the configure step, `build-dir` is ignored in favor of its
  `binaryDir`, and build and test presets of the same name run those steps when they exist.
- Use forward slashes in paths on Windows (`install-prefix`, `build-dir`).
- `build-docs` with `publish: true` needs `permissions: { pages: write, id-token: write }` and the `github-pages` environment.

### Keeping a consumer up to date

Call the reusable workflow from `.github/workflows/infra-update.yml`. The caller owns the triggers;
the token, checkout and PR steps live in infra, so fixes reach every consumer with the next `v1`:

```yaml
name: Update infra
on:
  repository_dispatch: { types: [infra-release] }
  schedule: [{ cron: "0 6 * * 1" }]
  workflow_dispatch:
concurrency: infra-update
jobs:
  update:
    uses: ptsouchlos/infra/.github/workflows/update-infra.yml@v1
    secrets:
      INFRA_BOT_PRIVATE_KEY: ${{ secrets.INFRA_BOT_PRIVATE_KEY }}
    with:
      tag: ${{ github.event.client_payload.tag }}
```

It mints a GitHub App token (not `GITHUB_TOKEN`, whose PRs do not trigger CI). Pass the key by
name: `secrets: inherit` only reaches a reusable workflow under the same owner, so it fails for a
consumer in another account or organization. To use the `update-infra` action directly instead,
pass it a token from `actions/create-github-app-token`.

Per consumer repo, install the App on it and run:

```sh
gh repo edit R --add-topic uses-infra
gh variable set INFRA_BOT_CLIENT_ID -R R
gh secret set INFRA_BOT_PRIVATE_KEY -R R < key.pem
```

`INFRA_BOT_CLIENT_ID` is the App's client ID, from its settings page. Repos that already set
`INFRA_BOT_APP_ID` keep working; it is read when the client ID is unset.

A release notifies consumers one installation at a time. For consumers outside this repo's owner,
install the App on their account or organization too, and list every owner in infra's
`INFRA_BOT_OWNERS` variable as a JSON array:

```sh
gh variable set INFRA_BOT_OWNERS -R ptsouchlos/infra --body '["ptsouchlos", "other-org"]'
```

Unset, it notifies this repo's owner only.

A drifted vendored file makes the step fail instead of being overwritten; fix it by hand.

Infra refs pinned to an exact tag (`@v1.11.1`, as `actions.lock` needs) move to each release in the
same PR as the embeds, so source and actions stay on one version. Keep Dependabot from opening a
second PR for them in the consumer's `.github/dependabot.yml`:

```yaml
  - package-ecosystem: "github-actions"
    directory: "/"
    ignore:
      - dependency-name: "ptsouchlos/infra*"
```

### Releasing

Push a `vX.Y.Z` tag. `release.yml` moves the floating `vX` tag to it and creates a GitHub release
with generated notes. Downstream repos pin `@vX` and get the update. The first release should be
`v1.0.0`; until it exists, `@v1` does not resolve.

## Author

| [<img src="https://avatars0.githubusercontent.com/u/6591180?s=460&v=4" width="100"><br><sub>@ptsouchlos</sub>](https://github.com/ptsouchlos) |
| :-------------------------------------------------------------------------------------------------------------------------------------------: |
