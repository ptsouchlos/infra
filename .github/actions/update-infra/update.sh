#!/usr/bin/env bash
# Move every infra embed in the working tree to an infra release, move exact infra action refs to
# it (floating `@vN` refs only on a major change), and relock actions.lock when refs moved.
# Writes the PR title/body to GITHUB_OUTPUT; never forces embd.
# Env: TAG (empty = latest non-prerelease), INFRA_REPO (default ptsouchlos/infra),
#      INFRA_URL (git URL for tag lookup), DRY_RUN (print embd commands instead of running them).
set -euo pipefail

repo="${INFRA_REPO:-ptsouchlos/infra}"
url="${INFRA_URL:-https://github.com/$repo}"
out="${GITHUB_OUTPUT:-/dev/null}"

tag="${TAG:-}"
if [ -z "$tag" ]; then
  tag="$(gh release list -R "$repo" --exclude-pre-releases --exclude-drafts --limit 1 \
    --json tagName --jq '.[0].tagName')"
fi
if [[ ! "$tag" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "::error::Not a release tag: '$tag'"
  exit 1
fi
major="${tag%%.*}"

# Annotated tags list the tag object; the peeled ^{} line is the commit.
refs="$(git ls-remote "$url" "refs/tags/$tag" "refs/tags/$tag^{}")"
target="$(awk '/\^\{\}$/ {print $1; found=1} END {}' <<<"$refs")"
[ -n "$target" ] || target="$(awk 'NR==1 {print $1}' <<<"$refs")"
if [ -z "$target" ]; then
  echo "::error::Tag $tag not found in $url"
  exit 1
fi

# `remote = "git@github.com:o/r.git"` or "https://github.com/o/r" -> o/r
embeds=()
while IFS= read -r f; do
  remote="$(sed -n 's/^remote *= *"\(.*\)"/\1/p' "$f" | head -n 1)"
  slug="${remote#git@github.com:}"
  slug="${slug#https://github.com/}"
  slug="${slug%.git}"
  [ "$slug" = "$repo" ] && embeds+=("$f")
done < <(find . -name .embd -not -path './.git/*' -not -path '*/node_modules/*' | sort)

changed=()
body=""
for f in "${embeds[@]}"; do
  dir="$(dirname "$f")"
  old="$(sed -n 's/^commit_hash *= *"\(.*\)"/\1/p' "$f" | head -n 1)"
  if [ "$old" = "$target" ]; then
    echo "$dir already at $tag"
    continue
  fi
  if [ -n "${DRY_RUN:-}" ]; then
    echo "+ embd update $dir --rev $tag"
  else
    embd update "$dir" --rev "$tag"
  fi
  changed+=("$dir")
  body+="- \`$dir\`: \`${old:0:7}\` → \`$tag\` (\`${target:0:7}\`)"$'\n'
done

# Rewrite infra action and reusable-workflow refs: an exact `@vX.Y.Z` pin moves to the release tag,
# and a floating `@vN` moves to the release's major (so a minor release leaves it alone).
ref_re="($repo/\.github/(actions/[A-Za-z0-9_-]+|workflows/[A-Za-z0-9_.-]+))"
bumped=""
major_bump=""
if [ -d .github/workflows ]; then
  while IFS= read -r wf; do
    # -i.bak and cmp: GNU and BSD sed disagree on a bare -i.
    sed -E -i.bak \
      -e "s#$ref_re@v[0-9]+\.[0-9]+\.[0-9]+([^0-9A-Za-z.+-]|\$)#\1@$tag\3#g" \
      -e "s#$ref_re@v[0-9]+([^0-9.]|\$)#\1@$major\3#g" "$wf"
    if ! cmp -s "$wf" "$wf.bak"; then
      bumped+="- \`$wf\`: infra refs → \`@$tag\` (exact pins) / \`@$major\` (floating)"$'\n'
      # A ref on another major means breaking input changes may apply.
      grep -Eq "$ref_re@v[0-9]" "$wf.bak" \
        && grep -E "$ref_re@v[0-9]+" "$wf.bak" | grep -Evq "@$major([^0-9]|$)" \
        && major_bump=1
    fi
    rm -f "$wf.bak"
  done < <(find .github/workflows -name '*.yml' -o -name '*.yaml' | sort)
fi

# Moved `uses:` refs need new lockfile pins, or the lockfile check fails on the PR.
if [ -n "$bumped" ] && [ -f .github/workflows/actions.lock ]; then
  if [ -n "${DRY_RUN:-}" ]; then
    echo "+ gh actions-lock"
  else
    gh actions-lock
  fi
fi

if [ ${#changed[@]} -eq 0 ] && [ -z "$bumped" ]; then
  echo "Nothing to update for $tag."
  echo "changed=false" >>"$out"
  exit 0
fi

{
  echo "changed=true"
  echo "tag=$tag"
  echo "title=chore(infra): update infra to $tag"
  echo "body<<EOF_BODY"
  echo "Moves this repo to [$repo $tag](https://github.com/$repo/releases/tag/$tag)."
  echo
  [ -z "$body" ] || printf '%s\n' "$body"
  [ -z "$bumped" ] || printf '%s\n' "$bumped"
  [ -z "$major_bump" ] || echo "Major version change: read the release notes for breaking input changes."
  echo "EOF_BODY"
} >>"$out"
