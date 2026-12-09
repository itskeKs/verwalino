# Take /tmp/verwalino-testdb.lock for the shell that sources this file; give it back when that shell ends.
#
#     ( . scripts/testdb-lock.sh issue-782 && . scripts/test-env.sh \
#       && cd backend && uv run --locked --extra dev --extra ops pytest tests/test_x.py -k name )
#
# Source it (bash or zsh) in a subshell or a make recipe, never in a long-lived shell: the lock is released when
# the shell that sourced it exits. It waits while another run holds the lock, then writes the line `<label> <UTC time>`
# to the lock's `info` and exports the same line as VERWALINO_TESTDB_LOCK_INFO. That variable is the proof a
# database-bound pytest run needs (backend/tests/testdb_lock.py): the run holds the lock exactly when the
# variable equals the first line of the lock's `info`. On exit only a lock that still carries this run's line is
# removed, so a run that already lost its lock cannot take another run's.
#
# The make targets that use the test database (make test-backend, test-bdd, test-browser, ...) source this
# file themselves. Never remove the lock by hand: see the message below.
testdb_lock_dir=/tmp/verwalino-testdb.lock
testdb_lock_poll=2

testdb_lock_holder() { # prints the first line of the lock's info, or says there is none
  local holder
  holder="$(head -n 1 "$testdb_lock_dir/info" 2>/dev/null)"
  if [ -n "$holder" ]; then printf '%s\n' "$holder"; else printf '%s\n' "(no info line: a crash remnant or an older recipe)"; fi
}

testdb_lock_release() { # only a lock that still carries this run's line
  [ -n "${VERWALINO_TESTDB_LOCK_INFO:-}" ] || return 0
  [ "$(head -n 1 "$testdb_lock_dir/info" 2>/dev/null)" = "$VERWALINO_TESTDB_LOCK_INFO" ] || return 0
  rm -f "$testdb_lock_dir/info"
  rmdir "$testdb_lock_dir" 2>/dev/null || true
}

testdb_lock_take() { # label
  case "${1:-}" in
    ''|*[!A-Za-z0-9._-]*)
      echo "testdb-lock: usage: . scripts/testdb-lock.sh <label>  (the label is one word: letters, digits, . _ -; for example issue-782)" >&2
      return 2 ;;
  esac
  local waited=0
  until mkdir "$testdb_lock_dir" 2>/dev/null; do
    if [ ! -e "$testdb_lock_dir" ]; then
      echo "testdb-lock: cannot create $testdb_lock_dir" >&2
      return 1
    fi
    if [ "$waited" = 0 ]; then
      {
        echo "testdb-lock: $testdb_lock_dir is held by: $(testdb_lock_holder); waiting."
        echo "  A holder named acceptance-env is an acceptance instance: it keeps the lock for hours, and its app (not a test process) uses the database."
        echo "  Before anyone removes the lock: read its info, check that the holder is gone ('ps -p' for a test run;"
        echo "  for acceptance-env the instance file /tmp/hausverwaltung-acceptance.lock/instance names the app's pid),"
        echo "  and end an acceptance instance only with scripts/acceptance-env.sh stop, in the session that started it."
      } >&2
      waited=1
    fi
    sleep "$testdb_lock_poll"
  done
  VERWALINO_TESTDB_LOCK_INFO="$1 $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  printf '%s\n' "$VERWALINO_TESTDB_LOCK_INFO" > "$testdb_lock_dir/info"
  export VERWALINO_TESTDB_LOCK_INFO
}

# The trap is set here, not inside the function: zsh runs a trap that a function sets when that function returns.
testdb_lock_take "$@" && trap testdb_lock_release EXIT
