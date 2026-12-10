#!/usr/bin/env bash
# Publish the tail of a running step's log every 2 minutes, so a run can be followed while it is
# still going (GitHub only shows logs through its API once a job ends).
#
#   tools/live-log.sh <logfile> <name>          # keeps publishing until killed
#   tools/live-log.sh --once <logfile> <name>   # publish once (at the end of the step)
#
# Each publish replaces branch live-log-<name> with one commit holding <name>.log (the last 800 lines
# plus a header), so the branch never grows. Read it with:
#   gh api repos/<owner>/<repo>/contents/<name>.log?ref=live-log-<name> -H "Accept: application/vnd.github.raw"
# Never fails the job: every error is ignored.
once=""
if [ "$1" = "--once" ]; then once=1; shift; fi
LOG="$1"; NAME="$2"
[ -n "$LOG" ] && [ -n "$NAME" ] || exit 0

publish() {
  [ -f "$LOG" ] || return 0
  {
    printf '# %s  run %s  updated %s UTC  (%s lines so far)\n' "${GITHUB_WORKFLOW:-}" "${GITHUB_RUN_ID:-}" \
      "$(date -u +%Y-%m-%dT%H:%M:%S)" "$(wc -l < "$LOG" | tr -d ' ')"
    tail -n 800 "$LOG"
  } > "/tmp/live-$NAME.log" 2>/dev/null || return 0
  blob=$(git hash-object -w "/tmp/live-$NAME.log" 2>/dev/null) || return 0
  tree=$(printf '100644 blob %s\t%s.log\n' "$blob" "$NAME" | git mktree 2>/dev/null) || return 0
  commit=$(git -c user.name=jobs-crawler -c user.email=jobs-crawler@users.noreply.github.com \
           commit-tree "$tree" -m "live log: $NAME" 2>/dev/null) || return 0
  git push -q -f origin "$commit:refs/heads/live-log-$NAME" >/dev/null 2>&1 || true
}

if [ -n "$once" ]; then publish; exit 0; fi
while true; do
  sleep 120
  publish
done
