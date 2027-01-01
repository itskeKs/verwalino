#!/usr/bin/env bash
# The review worktree of a PR: the first and the last step of a fresh review.
#
#   scripts/review-worktree.sh create <PR>
#   scripts/review-worktree.sh remove <PR>
#
# `create` runs the head's build code on this machine (`uv sync`), so it builds exactly one commit, the head SHA it
# checked, of an open PR from a branch of this repository that the repository owner opened, and only when GitHub's list
# of pushes to that branch is a gapless chain from the creation of the branch to the checked head and names only the
# owner. The list is GitHub's activity list of the ref, read in full; of a branch that was deleted and made anew, the
# chain starts at the newest creation and what came before it does not count. Limits: the list says who moved the
# branch, not whose commits a move carries, so a branch the owner creates, restores or merges into at someone else's
# commits passes; it trusts GitHub's list as far as the chain shows; and it does not cover someone who controls the
# owner's account or token. A refusal ends with the command that shows the PR's diff, of which nothing runs here.
#
# It also refuses a directory that already exists (an existing review worktree means that PR is under review).
# Otherwise it fetches that commit, adds the detached worktree ../verwalino-review-<PR> beside the main checkout on
# the SHA itself, compares the worktree's HEAD with it, installs the locked backend environment there and prints the
# directory and the line that loads the test environment. A failed `git worktree add` or install removes the worktree
# again, so that a second call is not refused because of it.
#
# `remove` needs no network. It removes the worktree only when its tree is clean and no process has a file or
# its working directory in it; otherwise it names what keeps it and changes nothing.
#
# Neither command takes a lock, starts a database or runs a test.
set -euo pipefail

REPO=itskeKs/verwalino
OWNER="${REPO%%/*}"

usage() {
  cat <<'EOF'
usage: scripts/review-worktree.sh create <PR>
       scripts/review-worktree.sh remove <PR>
EOF
}

usage_error() {
  [ $# -eq 0 ] || echo "review-worktree: $1" >&2
  usage >&2
  exit 2
}
die() { echo "review-worktree: $*" >&2; exit 1; }

create() { # PR
  local pr="$1" dir="$BASE/verwalino-review-$1" facts state cross branch oid author activity newest head
  local when type before after actor from listed="" created=""
  local unread="no review worktree was made. To read its diff, of which nothing runs here: gh pr diff $1 -R $REPO"
  if [ -e "$dir" ] || [ -L "$dir" ]; then
    die "$dir exists: PR #$pr is under review there, or it is a leftover; nothing was changed"
  fi
  facts="$(gh pr view "$pr" -R "$REPO" --json state,isCrossRepository,headRefName,headRefOid,author \
    --template '{{.state}}:{{.isCrossRepository}}:{{.headRefName}}:{{.headRefOid}}:{{.author.login}}')" \
    || die "cannot read PR #$pr from GitHub"
  # No ref name, SHA or login contains a colon, and an empty field stays its own.
  IFS=: read -r state cross branch oid author <<< "$facts"
  [ "$state" = OPEN ] || die "PR #$pr is ${state:-unknown}, not open; no review worktree was made"
  [ "$cross" = false ] || die "PR #$pr comes from a fork, its head is not a branch of $REPO; $unread"
  [ -n "$branch" ] || die "PR #$pr has no head branch; $unread"
  [ -n "$oid" ] || die "PR #$pr has no head commit; $unread"
  [ "$author" = "$OWNER" ] \
    || die "PR #$pr was opened by ${author:-an author without a GitHub login}, not by $OWNER; $unread"
  # Every change of the head branch that GitHub lists, newest first: when, what, from and to which commit, and who.
  activity="$(gh api -X GET "repos/$REPO/activity" --paginate -f "ref=refs/heads/$branch" -f direction=desc -f per_page=100 \
    --template '{{range .}}{{.timestamp}} {{.activity_type}} {{.before}} {{.after}} {{with .actor}}{{.login}}{{end}}{{"\n"}}{{end}}')" \
    || die "cannot read who pushed branch $branch of PR #$pr; $unread"
  [ -n "$activity" ] \
    || die "GitHub lists no push to branch $branch of PR #$pr, so who pushed it cannot be checked; $unread"
  read -r _ _ _ newest _ <<< "$activity"
  [ "$newest" = "$oid" ] \
    || die "the newest push GitHub lists for branch $branch of PR #$pr is $newest, not its head $oid; $unread"
  # GitHub's list can omit a push, so walk it back from the head: each entry has to end where the one above it
  # started, down to the newest creation of the branch.
  from="$oid"
  while read -r when type before after actor; do
    [ "$actor" = "$OWNER" ] \
      || die "branch $branch of PR #$pr was pushed by ${actor:-an account without a GitHub login}, not only by $OWNER; $unread"
    [ "$type" != branch_deletion ] \
      || die "GitHub lists a deletion of branch $branch of PR #$pr and no creation of it since; $unread"
    [ "$when $before $after" != "$listed" ] || continue # GitHub lists some entries twice
    [ "$after" = "$from" ] \
      || die "GitHub's list of pushes to branch $branch of PR #$pr has a gap: no listed push moves it from $after to $from; $unread"
    listed="$when $before $after"
    from="$before"
    if [ "$type" = branch_creation ]; then
      created=yes
      break
    fi
  done <<< "$activity"
  [ -n "$created" ] \
    || die "GitHub's list of pushes to branch $branch of PR #$pr does not go back to the creation of the branch; $unread"
  # The checked commit by its SHA, never by a name: the branch may have moved, and a tag can shadow a short name.
  git -C "$MAIN" fetch --quiet origin "$oid" || die "cannot fetch commit $oid of PR #$pr from origin; $unread"
  # Made here, atomically, so that the clean-up below can never remove a worktree another run has made meanwhile.
  mkdir "$dir" || die "cannot make the directory $dir; nothing was changed"
  if ! git -C "$MAIN" worktree add --quiet --detach "$dir" "$oid"; then
    # git clears up after a failed checkout itself, but keeps the worktree when its post-checkout hook fails.
    if [ -e "$dir" ] && ! git -C "$MAIN" worktree remove --force "$dir" 2>/dev/null && ! rmdir "$dir"; then
      die "git could not add the worktree $dir and what it left could not be removed; remove $dir by hand"
    fi
    die "git could not add the worktree $dir for PR #$pr; $unread"
  fi
  head="$(git -C "$dir" rev-parse HEAD)"
  if [ "$head" != "$oid" ]; then
    git -C "$MAIN" worktree remove --force "$dir"
    die "the new worktree of PR #$pr is at $head, not at the checked commit $oid, and was removed again; $unread"
  fi
  if ! ( cd "$dir/backend" && uv sync --locked --extra dev --extra ops ); then
    if git -C "$MAIN" worktree remove "$dir"; then
      die "installing the backend environment failed; the new worktree $dir was removed again"
    fi
    die "installing the backend environment failed; remove $dir with: make review-worktree-remove PR=$pr"
  fi
  echo "review worktree for PR #$pr ($branch): $dir"
  printf 'load the test environment: cd %q && source scripts/test-env.sh\n' "$dir"
}

remove() { # PR
  local pr="$1" dir="$BASE/verwalino-review-$1" registered status processes rc=0 kept=0
  [ -e "$dir" ] || die "no review worktree for PR #$pr at $dir"
  registered="$(git -C "$MAIN" worktree list --porcelain)"
  if [ -L "$dir" ] || [ ! -d "$dir" ] || ! grep -Fxq "worktree $dir" <<< "$registered"; then
    die "$dir is not a worktree of this repository; left in place"
  fi
  status="$(git -C "$dir" status --porcelain)" || die "cannot read the state of $dir"
  if [ -n "$status" ]; then
    kept=1
    echo "review-worktree: $dir is not clean:" >&2
    awk 'NR <= 10 { print "  " $0 } END { if (NR > 10) print "  ..." }' <<< "$status" >&2
  fi
  processes="$(lsof -w -F pc +D "$dir" 2>/dev/null)" || rc=$?
  case "$rc" in
    0 | 1) ;; # lsof exits 1 when nothing is open there
    *) die "lsof failed (exit $rc); cannot tell whether a process uses $dir; left in place" ;;
  esac
  if [ -n "$processes" ]; then
    kept=1
    echo "review-worktree: processes use $dir:" >&2
    awk '
      /^p/ { pid = substr($0, 2) }
      /^c/ { line = "  pid " pid " " substr($0, 2); if (!seen[line]++) print line }' <<< "$processes" >&2
  fi
  [ "$kept" -eq 0 ] || die "$dir was not removed"
  git -C "$MAIN" worktree remove "$dir"
  echo "removed $dir"
}

[ $# -eq 2 ] || usage_error
case "$1" in
  create | remove) ;;
  *) usage_error "unknown command: $1" ;;
esac
[[ "$2" =~ ^[1-9][0-9]*$ ]] || usage_error "PR must be a positive number, e.g. make review-worktree PR=123"

# The review worktree sits beside the main checkout, also when this script runs in another worktree of it.
MAIN="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && cd "$(git rev-parse --git-common-dir)" && cd .. && pwd -P)"
BASE="$(dirname "$MAIN")"
"$1" "$2"
