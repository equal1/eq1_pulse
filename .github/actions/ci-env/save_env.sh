#!/usr/bin/env bash
# Save a newly built conda env to the runner's local cache, as <base>/<key>/<env dir name>/: where
# equal1/local-cache/restore (the "Restore the env" step of action.yml) finds it.
#
# A newer push cancels the running CI (cancel-in-progress), and a save cut short used to leave a partial entry under
# the right key, carrying the env's stamp: every later job on that runner restored a broken env. So:
# - the copy runs detached. setsid puts it in a session of its own, outside the process tree the runner kills when
#   the job is cancelled, and an empty RUNNER_TRACKING_ID keeps it out of the runner's clean-up of orphan processes at
#   the end of the job. Cancelling the job doesn't stop it;
# - it copies into a temporary directory next to the entry and renames that into place once complete, so a copy that
#   dies anyway (with the machine) never leaves a partial entry.
# The step waits for the copy and fails when it fails; a cancelled step stops waiting, the copy carries on.
#
# usage: save_env.sh ENV_PATH CACHE_BASE KEY
set -euo pipefail

# The detached part: copy, then swap the entry in.
copy() {
    local env_path=$1 entry=$2 tmp=$3 old=""
    rsync --archive --delete "$env_path/" "$tmp/$(basename "$env_path")/"
    # Under a lock: the copy of a cancelled job, still running, may finish at the same time as this one.
    exec 9>"$entry.lock"
    flock 9
    if [ -e "$entry" ]; then
        old="$entry.old.$BASHPID"
        mv -T "$entry" "$old"
    fi
    mv -T "$tmp" "$entry"
    flock -u 9
    if [ -n "$old" ]; then rm -rf "$old"; fi
}

if [ "${1:-}" = --detached ]; then
    shift
    env_path=$1 entry=$2 tmp=$3
    echo "$BASHPID" >"$tmp.pid"
    set +e
    (set -e && copy "$env_path" "$entry" "$tmp")
    echo $? >"$tmp.status"
    exit 0
fi

env_path=${1:?ENV_PATH} base=${2:?CACHE_BASE} key=${3:?KEY}
entry="$base/$key"
mkdir -p "$base"
# What copies that never finished left behind (they died with the machine), a day old or more.
find "$base" -maxdepth 1 \( -name "$key.saving.*" -o -name "$key.old.*" \) -mmin +1440 -exec rm -rf {} +
tmp=$(mktemp -d "$entry.saving.XXXXXX")

echo "Saving $env_path to $entry (detached: cancelling the job doesn't stop it)"
RUNNER_TRACKING_ID="" setsid --fork bash "$0" --detached "$env_path" "$entry" "$tmp" >"$tmp.log" 2>&1 </dev/null

start=$SECONDS
until [ -s "$tmp.status" ]; do
    if [ -s "$tmp.pid" ] && ! kill -0 "$(cat "$tmp.pid")" 2>/dev/null && [ ! -s "$tmp.status" ]; then
        cat "$tmp.log"
        echo "The copy died before it finished; $entry is unchanged" >&2
        exit 1
    fi
    sleep 1
done
code=$(cat "$tmp.status")
cat "$tmp.log"
rm -f "$tmp.status" "$tmp.pid" "$tmp.log"
if [ "$code" != 0 ]; then
    rm -rf "$tmp"
    echo "Saving the env failed (exit code $code); $entry is unchanged" >&2
    exit "$code"
fi
echo "Saved in $((SECONDS - start)) s: $(du -sh "$entry" | cut -f1)"
