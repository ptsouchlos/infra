#!/usr/bin/env bash
# Deletes preinstalled SDKs from a GitHub-hosted Linux runner.
#   DOTNET, ANDROID, HASKELL select what goes ("true" deletes).
#   DRY_RUN=1 prints the commands instead of running them.
set -euo pipefail

: "${DOTNET:=true}"
: "${ANDROID:=true}"
: "${HASKELL:=true}"
: "${RUNNER_OS:=}"
: "${RUNNER_ENVIRONMENT:=}"
: "${DRY_RUN:=0}"

# A self-hosted machine's SDKs belong to its owner, so only throwaway runners are touched.
if [ "$RUNNER_OS" != Linux ] || [ "$RUNNER_ENVIRONMENT" != github-hosted ]; then
    echo "::warning::free-disk-space only runs on GitHub-hosted Linux runners; nothing deleted"
    exit 0
fi

run() {
    if [ "$DRY_RUN" = 1 ]; then
        echo "+ $*"
    else
        "$@"
    fi
}

# Not /opt/hostedtoolcache: setup actions install tools there, kache among them.
paths=()
if [ "$DOTNET" = true ]; then
    paths+=(/usr/share/dotnet)
fi
if [ "$ANDROID" = true ]; then
    paths+=(/usr/local/lib/android)
fi
if [ "$HASKELL" = true ]; then
    paths+=(/opt/ghc /usr/local/.ghcup)
fi

run df -h /
if [ ${#paths[@]} -gt 0 ]; then
    run sudo rm -rf "${paths[@]}"
fi
run df -h /
