#!/usr/bin/env bash
# Install a Rust toolchain with rustup, plus extra components and targets.
# Inputs arrive as environment variables so the action and the unit tests share one path:
#   TOOLCHAIN, COMPONENTS, TARGETS (space-separated), LINKER (default|mold|wild), RUNNER_OS,
#   RUNNER_TEMP, GITHUB_ENV
#   DRY_RUN=1 prints the commands instead of running them.
set -euo pipefail

: "${TOOLCHAIN:?TOOLCHAIN is required}"
: "${COMPONENTS:=}"
: "${TARGETS:=}"
: "${RUNNER_OS:=}"
: "${LINKER:=default}"
: "${RUNNER_TEMP:=/tmp}"
: "${GITHUB_ENV:=/dev/null}"
: "${WILD_VERSION:=0.11.0}"
: "${DRY_RUN:=0}"

run() {
    if [ "$DRY_RUN" = 1 ]; then
        echo "+ $*"
    else
        "$@"
    fi
}

args=()
for c in $COMPONENTS; do
    args+=(--component "$c")
done

musl=0
for t in $TARGETS; do
    args+=(--target "$t")
    case "$t" in
        *-musl) musl=1 ;;
    esac
done

if [ "$musl" = 1 ] && [ "$RUNNER_OS" = Linux ]; then
    run sudo apt-get update
    run sudo apt-get install -y musl-tools
fi

if [ "${#args[@]}" -gt 0 ]; then
    run rustup toolchain install "$TOOLCHAIN" --profile minimal --no-self-update "${args[@]}"
else
    run rustup toolchain install "$TOOLCHAIN" --profile minimal --no-self-update
fi
run rustup default "$TOOLCHAIN"

# Linker: mold and wild are Linux-only. RUSTFLAGS from the job is kept and extended, because setting
# it would otherwise replace any rustflags in the project's .cargo/config.toml.
case "$LINKER" in
    default) ;;
    mold | wild)
        if [ "$RUNNER_OS" != Linux ]; then
            echo "::warning::linker '$LINKER' is only supported on Linux; keeping the default linker on $RUNNER_OS"
        elif [ "$LINKER" = mold ]; then
            run sudo apt-get update
            run sudo apt-get install -y mold
            echo "RUSTFLAGS=${RUSTFLAGS:+$RUSTFLAGS }-C link-arg=-fuse-ld=mold" >>"$GITHUB_ENV"
        else
            # GCC before 16 has no -fuse-ld=wild, so point -B at a directory whose `ld` is wild;
            # that works with any GCC or Clang.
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
            run ln -sf "$dir/wild" "$dir/ld"
            echo "RUSTFLAGS=${RUSTFLAGS:+$RUSTFLAGS }-C link-arg=-B$dir" >>"$GITHUB_ENV"
        fi
        ;;
    *)
        echo "::error::linker must be default, mold or wild, got '$LINKER'" >&2
        exit 1
        ;;
esac
