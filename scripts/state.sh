#!/usr/bin/env bash
# Keeps the publishing history on a separate git branch, one JSON-lines file per channel.
#   state.sh pull <file>   fails if the branch exists but cannot be read, so that a run never
#                          starts with an empty history by accident
#   state.sh push <file>
# GITHUB_OUTPUT receives found=true|false after a pull.
set -euo pipefail

action=$1
file=$2
branch=${STATE_BRANCH:-automation-state}
name=$(basename "$file")

branch_exists() {
  local code=0
  git ls-remote --exit-code --heads origin "refs/heads/$branch" >/dev/null || code=$?
  case $code in
    0) return 0 ;;
    2) return 1 ;;
    *) echo "Cannot reach the remote (git exit code $code)" >&2; exit 1 ;;
  esac
}

case $action in
  pull)
    found=false
    if branch_exists; then
      git fetch --quiet --depth=1 origin "refs/heads/$branch"
      if git cat-file -e "FETCH_HEAD:$name" 2>/dev/null; then
        mkdir -p "$(dirname "$file")"
        git show "FETCH_HEAD:$name" >"$file"
        found=true
      fi
    fi
    echo "State found: $found"
    echo "found=$found" >>"${GITHUB_OUTPUT:-/dev/null}"
    ;;
  push)
    [ -s "$file" ] || { echo "Nothing to save: $file is missing or empty" >&2; exit 1; }
    work=$(mktemp -d)
    trap 'git worktree remove --force "$work/tree" 2>/dev/null || true; rm -rf "$work"' EXIT
    for attempt in 1 2 3; do
      git worktree remove --force "$work/tree" 2>/dev/null || true
      if branch_exists; then
        git fetch --quiet --depth=1 origin "refs/heads/$branch"
        git worktree add --quiet --detach "$work/tree" FETCH_HEAD
      else
        empty=$(git -c user.name=bot -c user.email=bot@localhost commit-tree \
          "$(git hash-object -t tree /dev/null)" -m "Start automation state")
        git worktree add --quiet --detach "$work/tree" "$empty"
      fi
      cp "$file" "$work/tree/$name"
      git -C "$work/tree" add -f "$name"
      if git -C "$work/tree" diff --cached --quiet; then
        echo "State unchanged"
        exit 0
      fi
      git -C "$work/tree" -c user.name="github-actions[bot]" \
        -c user.email="41898282+github-actions[bot]@users.noreply.github.com" \
        commit --quiet -m "Update $name"
      if git -C "$work/tree" push --quiet origin "HEAD:refs/heads/$branch"; then
        echo "State saved to $branch/$name"
        exit 0
      fi
      echo "Push attempt $attempt failed" >&2
      sleep $((attempt * ${STATE_RETRY_SECONDS:-5}))
    done
    exit 1
    ;;
  *) echo "Usage: $0 pull|push <file>" >&2; exit 2 ;;
esac
