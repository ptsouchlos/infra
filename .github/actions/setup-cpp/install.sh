#!/usr/bin/env bash
# Install a C++ toolchain on a GitHub runner and export CC/CXX.
# Inputs arrive as environment variables so the action and the unit tests share one path:
#   COMPILER (gcc|clang|appleclang|msvc), VERSION, CMAKE_VERSION, VCPKG, LINKER (default|mold|wild),
#   RUNNER_OS, RUNNER_TEMP, GITHUB_ENV, GITHUB_PATH
#   DRY_RUN=1 prints the commands instead of running them.
set -euo pipefail

: "${COMPILER:?COMPILER is required}"
: "${RUNNER_OS:?RUNNER_OS is required}"
: "${VERSION:=}"
: "${CMAKE_VERSION:=}"
: "${VCPKG:=false}"
: "${LINKER:=default}"
: "${RUNNER_TEMP:=/tmp}"
: "${GITHUB_PATH:=/dev/null}"
: "${WILD_VERSION:=0.11.0}"
: "${GITHUB_ENV:=/dev/null}"
: "${DRY_RUN:=0}"

run() {
    if [ "$DRY_RUN" = 1 ]; then
        echo "+ $*"
    else
        "$@"
    fi
}

case "$RUNNER_OS:$COMPILER" in
    Linux:gcc | Linux:clang | macOS:appleclang | Windows:msvc | Windows:clang) ;;
    *)
        echo "::error::compiler '$COMPILER' is not supported on $RUNNER_OS (Linux: gcc|clang, macOS: appleclang, Windows: msvc|clang)"
        exit 1
        ;;
esac

suffix=""
if [ -n "$VERSION" ]; then
    suffix="-$VERSION"
fi

case "$RUNNER_OS:$COMPILER" in
    Linux:gcc)
        run sudo apt-get update
        run sudo apt-get install -y "gcc$suffix" "g++$suffix"
        {
            echo "CC=gcc$suffix"
            echo "CXX=g++$suffix"
        } >>"$GITHUB_ENV"
        ;;
    Linux:clang)
        run sudo apt-get update
        run sudo apt-get install -y "clang$suffix"
        {
            echo "CC=clang$suffix"
            echo "CXX=clang++$suffix"
        } >>"$GITHUB_ENV"
        ;;
    macOS:appleclang)
        {
            echo "CC=clang"
            echo "CXX=clang++"
        } >>"$GITHUB_ENV"
        ;;
    Windows:msvc)
        # The action's ilammy/msvc-dev-cmd step sets up the environment.
        ;;
    Windows:clang)
        # LLVM targets the MSVC runtime, which the msvc-dev-cmd step provides. Without a version the
        # runner's preinstalled LLVM is used; that can lag the image's MSVC STL, which rejects older
        # Clangs (STL1000). Chocolatey needs an exact version, and installs into the
        # C:\Program Files\LLVM directory already on PATH. upgrade --allow-downgrade moves an
        # existing install to that version in either direction, or installs it fresh.
        # choco exits 0 when its feed is unreachable ("upgraded 0/1"), which would leave the old
        # LLVM in place, so retry and check the clang on PATH reports the requested version.
        if [ -n "$VERSION" ]; then
            if [[ ! "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
                echo "::error::Windows clang needs an exact LLVM version for Chocolatey (for example 22.1.8), got '$VERSION'"
                exit 1
            fi
            attempts=3
            for attempt in $(seq 1 "$attempts"); do
                run choco upgrade llvm --version "$VERSION" --allow-downgrade -y --no-progress || true
                if [ "$DRY_RUN" = 1 ]; then
                    break
                fi
                installed="$(clang --version 2>/dev/null | head -n 1 || true)"
                if [[ "$installed" == *"clang version $VERSION"* ]]; then
                    break
                fi
                if [ "$attempt" = "$attempts" ]; then
                    echo "::error::LLVM $VERSION did not install after $attempts attempts; clang on PATH reports '$installed'"
                    exit 1
                fi
                echo "::warning::LLVM $VERSION not installed yet (clang reports '$installed'); retrying"
                sleep "${RETRY_DELAY:-20}"
            done
        fi
        {
            echo "CC=clang"
            echo "CXX=clang++"
        } >>"$GITHUB_ENV"
        ;;
esac

# Runner images ship CMake and Ninja; install only what is missing or pinned.
# PIP_BREAK_SYSTEM_PACKAGES covers Ubuntu's externally managed system Python.
python_bin="$(command -v python3 || command -v python || true)"
pip_args=()
if [ -n "$CMAKE_VERSION" ]; then
    pip_args+=("cmake==$CMAKE_VERSION")
fi
if ! command -v ninja >/dev/null 2>&1; then
    pip_args+=(ninja)
fi
if [ "${#pip_args[@]}" -gt 0 ]; then
    if [ -z "$python_bin" ] && [ "$DRY_RUN" != 1 ]; then
        echo "::error::python is required to install ${pip_args[*]}"
        exit 1
    fi
    PIP_BREAK_SYSTEM_PACKAGES=1 run "${python_bin:-python3}" -m pip install --upgrade "${pip_args[@]}"
fi

# vcpkg: keep a VCPKG_ROOT the job already set, otherwise clone and bootstrap a fresh one. The
# runner images' own copy is not used: it can predate a manifest's builtin-baseline, and macOS
# images do not ship it.
if [ "$VCPKG" = true ]; then
    root="${VCPKG_ROOT:-}"
    if [ -z "$root" ]; then
        root="${RUNNER_TEMP:-/tmp}/vcpkg"
        run git clone https://github.com/microsoft/vcpkg.git "$root"
        if [ "$RUNNER_OS" = Windows ]; then
            bat="$root/bootstrap-vcpkg.bat"
            if command -v cygpath >/dev/null 2>&1; then
                bat="$(cygpath -w "$bat")"
            fi
            run cmd.exe //c "$bat" -disableMetrics
        else
            run "$root/bootstrap-vcpkg.sh" -disableMetrics
        fi
    fi
    # CMake reads $env{VCPKG_ROOT} on Windows too, so hand it a C:/... path, not /c/...
    if command -v cygpath >/dev/null 2>&1; then
        root="$(cygpath -m "$root")"
    fi
    echo "VCPKG_ROOT=$root" >>"$GITHUB_ENV"
fi

# Linker: mold and wild are Linux-only. This installs the binary; the build selects it
# (pt_configure_linker with PT_USER_LINKER_OPTION=MOLD or WILD).
case "$LINKER" in
    default) ;;
    mold | wild)
        if [ "$RUNNER_OS" != Linux ]; then
            echo "::warning::linker '$LINKER' is only supported on Linux; keeping the default linker on $RUNNER_OS"
        elif [ "$LINKER" = mold ]; then
            run sudo apt-get update
            run sudo apt-get install -y mold
        else
            case "$(uname -m)" in
                aarch64 | arm64) arch=aarch64 ;;
                *) arch=x86_64 ;;
            esac
            dir="$RUNNER_TEMP/wild-bin"
            tarball="wild-linker-$WILD_VERSION-$arch-unknown-linux-musl.tar.gz"
            run mkdir -p "$dir"
            run curl -fsSL --retry 3 -o "$dir/wild.tar.gz" \
                "https://github.com/wild-linker/wild/releases/download/$WILD_VERSION/$tarball"
            run tar -xzf "$dir/wild.tar.gz" -C "$dir" --strip-components=1
            # Clang looks for ld.wild when given -fuse-ld=wild.
            run ln -sf "$dir/wild" "$dir/ld.wild"
            echo "$dir" >>"$GITHUB_PATH"
        fi
        ;;
    *)
        echo "::error::linker must be default, mold or wild, got '$LINKER'" >&2
        exit 1
        ;;
esac
