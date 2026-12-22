#!/bin/sh
# Print the notes of a version tag as Markdown: what changed since the version before it.
# Usage: sh .github/release-notes.sh v0.7.0
# Only changes that matter to users are listed; tests, docs, CI and chores are left out.
set -eu

tag=$1
git rev-parse --verify --quiet "$tag^{commit}" > /dev/null || { echo "no such tag: $tag" >&2; exit 1; }
# Tags with a letter after the v, such as v1.0.0rc1, are pre-releases: the final version lists
# everything since the last stable one.
previous=$(git describe --tags --abbrev=0 --match 'v*' --exclude 'v*[a-z]*' "$tag^" 2>/dev/null || true)
range=${previous:+$previous..}$tag

# section HEADING TYPE [!]: the commits of one Conventional Commit type, oldest first.
section() {
  lines=$(git log --reverse --no-merges --format=%s "$range" |
    sed -nE "s/^($2)\(([^)]*)\)${3:-}: (.*)/- **\2:** \3/p; s/^($2)${3:-}: (.*)/- \2/p")
  if [ -n "$lines" ]; then
    printf '## %s\n\n%s\n\n' "$1" "$lines"
  fi
}

notes=$(
  section 'Breaking changes' '[a-z]+' '!'
  section 'New' feat
  section 'Fixed' fix
  section 'Faster' perf
)
printf '%s\n' "${notes:-Small internal changes only.}"
if [ -n "$previous" ]; then
  printf '\n**All changes:** https://github.com/%s/compare/%s...%s\n' \
    "${GITHUB_REPOSITORY:-jzr-supove/jzr-tools}" "$previous" "$tag"
fi
