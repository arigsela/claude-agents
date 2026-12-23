#!/usr/bin/env bash
# The image smoke test: one real A2A task through the built docs-checker image, end to end,
# with no Anthropic key and no cluster.
#
#   bash docs-checker/scripts/smoke.sh                                # the current context
#   DOCKER_CONTEXT=colima-dcbuild bash docs-checker/scripts/smoke.sh  # another one
#
# The docker CLI reads DOCKER_CONTEXT, so every docker command here builds and runs in the
# context the caller names; the script never switches the current context, never pushes
# and never prunes. It builds docs-checker:dev (SMOKE_PLATFORM) and the image's build stage as
# a sidecar, then on a private docker network:
#
#   sidecar (tests/smoke_stack.py)                     agent (the image under test)
#     controller:8083      fake kagent controller <---  the config, runtime.control_plane_url
#     agent-docs-mcp:8090  fake agent-docs MCP    <---  the four read tools
#     the client           GET /readyz, A2A SendMessage  --->  docs-checker:8081, :80
#
# The agent gets what kagent v1.1.0 gives it: KAGENT_BOOTSTRAP_JSON (printed by the sidecar),
# the placeholder ANTHROPIC_API_KEY, the actor's name under /run/kagent/identity, and the
# default actor limits (1 CPU, 1 GiB). It runs twice on one /data volume, as Substrate runs
# it: a golden boot, which fetches the config and saves it, then a session, which reads it
# from there. Its model calls replay tests/fixtures/cassettes-smoke through
# DOCS_CHECKER_REPLAY_DIR (replay only: a request with no recording fails, nothing is
# sent). Each check prints "ok: ..."; the last line is "smoke ok". Containers, the volume,
# the network and temp files are removed on exit.
#
# Environment:
#   DOCKER_CONTEXT  docker context to use (default: the current one)
#   SMOKE_IMAGE     test this image (e.g. the pushed digest) instead of building
#                   docs-checker:dev; the sidecar is still built from this checkout
#   SMOKE_TIMEOUT   seconds for each wait: the agent's /readyz, then the task (default 300)
#   SMOKE_PLATFORM  the platform of both images (default linux/amd64, what the cluster runs)
#   SMOKE_CPUS, SMOKE_MEMORY  the agent's limits (default 1 and 1g)
#   SMOKE_BUILD_TIMEOUT  seconds for each image build (default 1800)
#
# Every docker command is bounded (a build by SMOKE_BUILD_TIMEOUT, any other by 120 s, the
# waits by SMOKE_TIMEOUT), so the script always ends: "smoke ok" or "smoke FAILED: <why>".
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
image="${SMOKE_IMAGE:-docs-checker:dev}"
sidecar_image="docs-checker:smoke-sidecar"
timeout="${SMOKE_TIMEOUT:-300}"
build_timeout="${SMOKE_BUILD_TIMEOUT:-1800}"
run_id="$$-${RANDOM}"
net="docs-checker-smoke-${run_id}"
sidecar="docs-checker-smoke-sidecar-${run_id}"
agent="docs-checker-smoke-agent-${run_id}"
golden="docs-checker-smoke-golden-${run_id}"
data="docs-checker-smoke-data-${run_id}"
platform="${SMOKE_PLATFORM:-linux/amd64}"
cpus="${SMOKE_CPUS:-1}"
memory="${SMOKE_MEMORY:-1g}"
stage="$(mktemp -d)"

# bounded SECONDS CMD...: CMD, stopped after SECONDS (macOS has no timeout(1)). The
# watchdog polls, so it ends within a second of CMD and leaves no sleeper behind.
bounded() {
  local limit=$1 status=0
  shift
  "$@" &
  local pid=$!
  (
    for ((i = 0; i < limit; i++)); do
      sleep 1
      kill -0 "$pid" 2>/dev/null || exit 0
    done
    echo "smoke: '$*' ran past ${limit} s; stopping it" >&2
    kill -TERM "$pid" 2>/dev/null
  ) >/dev/null &
  local watchdog=$!
  wait "$pid" || status=$?
  kill "$watchdog" 2>/dev/null || true
  wait "$watchdog" 2>/dev/null || true
  return "$status"
}
dk() { bounded 120 docker "$@"; }

cleanup() {
  local status=$?
  trap - EXIT INT TERM
  kill $(jobs -p) 2>/dev/null || true
  dk rm -f "$agent" "$golden" "$sidecar" >/dev/null 2>&1 || true
  dk volume rm "$data" >/dev/null 2>&1 || true
  dk network rm "$net" >/dev/null 2>&1 || true
  rm -rf "$stage"
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

fail() {
  echo "smoke FAILED: $*" >&2
  for name in "$sidecar" "$golden" "$agent"; do
    if dk inspect "$name" >/dev/null 2>&1; then
      echo "--- docker logs $name (last 60 lines)" >&2
      dk logs --tail 60 "$name" >&2 2>&1 || true
    fi
  done
  exit 1
}

running() { [ "$(dk inspect -f '{{.State.Running}}' "$1" 2>/dev/null)" = "true" ]; }

echo "smoke: docker context ${DOCKER_CONTEXT:-$(dk context show)}"

# --- the images --------------------------------------------------------------------------
if [ -z "${SMOKE_IMAGE:-}" ]; then
  bounded "$build_timeout" docker build --quiet --load --platform "$platform" -t "$image" \
    "$here" >/dev/null || fail "docker build of $image failed"
  echo "ok: built $image ($platform)"
fi
bounded "$build_timeout" docker build --quiet --load --platform "$platform" --target build \
  -t "$sidecar_image" "$here" >/dev/null || fail "docker build of the sidecar failed"
echo "ok: built $sidecar_image (the image's build stage, for the sidecar)"

user="$(dk image inspect -f '{{.Config.User}}' "$image")"
case "${user%%:*}" in
  "" | 0 | root) fail "the image's user is '${user}': it would run as root" ;;
esac
echo "ok: the image's user is ${user}"
entrypoint="$(dk image inspect -f '{{json .Config.Entrypoint}}' "$image")"
[ "$entrypoint" = '["/app/.venv/bin/docs-checker"]' ] || fail "the entrypoint is ${entrypoint}"
echo "ok: the entrypoint is ${entrypoint}"

# --- what each container gets ------------------------------------------------------------
mkdir -p "$stage/sidecar/tests/fixtures" "$stage/smoke" "$stage/kagent/identity" \
  "$stage/golden/identity"
cp "$here/tests/__init__.py" "$here/tests/fake_controller.py" "$here/tests/smoke_stack.py" \
  "$stage/sidecar/tests/"
cp -R "$here/tests/fixtures/smoke-repo" "$stage/sidecar/tests/fixtures/"
cp -R "$here/tests/fixtures/cassettes-smoke" "$stage/smoke/cassettes"
session="$( (uuidgen 2>/dev/null || cat /proc/sys/kernel/random/uuid) | tr 'A-Z' 'a-z')"
printf 'session-%s\n' "$session" >"$stage/kagent/identity/name"
printf 'docs-checker-smoke-golden\n' >"$stage/golden/identity/name"
# docker cp keeps these modes, and a non-root runtime must read them.
find "$stage" -type d -exec chmod 755 {} + && find "$stage" -type f -exec chmod 644 {} +

# --internal: the containers reach each other, and nothing reaches out.
dk network create --internal "$net" >/dev/null

# --- the sidecar: the fake controller, the fake agent-docs server, the client --------------
dk create --name "$sidecar" --network "$net" \
  --network-alias controller --network-alias agent-docs-mcp \
  --platform "$platform" --workdir /smoke --entrypoint /app/.venv/bin/python \
  "$sidecar_image" -m tests.smoke_stack sidecar \
  --agent docs-checker --session "$session" --timeout "$timeout" >/dev/null
# --workdir made /smoke already: copy into it, not under it.
dk cp "$stage/sidecar/." "$sidecar:/smoke" >/dev/null
dk start "$sidecar" >/dev/null
deadline=$((SECONDS + timeout))
# grep reads all its input (no -q): an early exit would fail the pipe under pipefail.
until dk logs "$sidecar" 2>&1 | grep '^sidecar: ' >/dev/null; do
  running "$sidecar" || fail "the sidecar exited before it served"
  [ "$SECONDS" -lt "$deadline" ] || fail "the sidecar did not start in ${timeout} s"
  sleep 1
done
dk logs "$sidecar" 2>&1 | grep '^sidecar: '
descriptor="$(dk exec "$sidecar" /app/.venv/bin/python -m tests.smoke_stack descriptor)" ||
  fail "the sidecar could not print the runtime's bootstrap descriptor"

# --- the agent: the image under test, configured the way kagent configures it -------------
# create_agent NAME IDENTITY-DIR [ARG...]: the container, with its projected identity.
create_agent() {
  local name=$1 identity=$2
  shift 2
  dk create --name "$name" --network "$net" "$@" \
    --platform "$platform" --cap-drop ALL --security-opt no-new-privileges \
    --cpus "$cpus" --memory "$memory" --memory-swap "$memory" \
    --mount "type=volume,source=$data,destination=/data" \
    -e KAGENT_BOOTSTRAP_JSON="$descriptor" \
    -e KAGENT_IDLE_TIMEOUT=300s \
    -e ANTHROPIC_API_KEY=kagent-credential-injected \
    -e DOCS_CHECKER_REPLAY_DIR=/smoke/cassettes \
    "$image" >/dev/null
  dk cp "$identity" "$name:/run/kagent" >/dev/null
  dk cp "$stage/smoke" "$name:/smoke" >/dev/null
  dk start "$name" >/dev/null
}
dk volume create "$data" >/dev/null

# --- the golden boot: fetch the config, save it, answer /readyz ----------------------------
create_agent "$golden" "$stage/golden"
probe='import urllib.request as u; u.urlopen("http://127.0.0.1:8081/readyz", timeout=5)'
deadline=$((SECONDS + timeout))
until dk exec "$golden" /app/.venv/bin/python -c "$probe" >/dev/null 2>&1; do
  running "$golden" || fail "the golden boot exited before /readyz answered"
  [ "$SECONDS" -lt "$deadline" ] || fail "the golden boot was not ready in ${timeout} s"
  sleep 1
done
dk exec "$golden" test -s /data/kagent/bootstrap/bundle.pb ||
  fail "the golden boot answered /readyz without the bootstrap bundle on /data"
if dk exec "$golden" test -e /data/docs-checker/checkpoints.sqlite; then
  fail "the golden boot opened the checkpoint db: a session would inherit the connection"
fi
dk stop -t 60 "$golden" >/dev/null
code="$(dk inspect -f '{{.State.ExitCode}}' "$golden")"
[ "$code" = 0 ] || fail "the golden boot ended with exit ${code} on SIGTERM"
echo "ok: the golden boot answered /readyz with the bundle on /data and no db open, and stops on SIGTERM"
dk logs "$golden" 2>/dev/null | sed -n 's/^docs-checker front: \(the server is ready after .*\)/ok: golden boot: \1/p'

# --- a session on the same /data -----------------------------------------------------------
create_agent "$agent" "$stage/kagent" --network-alias docs-checker

running "$agent" || fail "the agent exited at startup"
uid="$(dk exec "$agent" id -u)" || fail "id -u failed in the agent"
pid1_uid="$(dk exec "$agent" sh -c "sed -n 's/^Uid:[[:space:]]*\([0-9]*\).*/\1/p' /proc/1/status")" ||
  fail "could not read the agent's process uid"
for value in "$uid" "$pid1_uid"; do
  case "$value" in
    "" | *[!0-9]*) fail "could not read the agent's uid (process: '${pid1_uid}', exec: '${uid}')" ;;
  esac
done
[ "$uid" != 0 ] && [ "$pid1_uid" != 0 ] || fail "the agent runs as uid ${pid1_uid} (exec: ${uid})"
echo "ok: the agent runs as uid ${pid1_uid} (id -u in the container: ${uid})"
cmdline="$(dk exec "$agent" sh -c "tr '\0' ' ' </proc/1/cmdline")" ||
  fail "could not read the agent's command line"
case "$cmdline" in
  *"/app/.venv/bin/docs-checker"*) ;;
  *) fail "the agent's process is '${cmdline}'" ;;
esac
echo "ok: the agent's process is ${cmdline% }"
dk exec "$agent" /app/.venv/bin/python -c \
  'import docs_checker.server, kagent.core, kagent.runtime.v1.task_store_pb2' >/dev/null 2>&1 ||
  fail "/app/.venv/bin/python cannot import docs_checker and kagent as uid ${uid}"
echo "ok: /app/.venv/bin/python imports docs_checker and kagent as uid ${uid}"

# --- the task: the sidecar waits for /readyz, sends it and checks what the controller holds
deadline=$((SECONDS + 2 * timeout + 60))
while running "$sidecar"; do
  running "$agent" || fail "the agent exited during the task"
  [ "$SECONDS" -lt "$deadline" ] || fail "the sidecar ran past $((2 * timeout + 60)) s"
  sleep 1
done
code="$(dk inspect -f '{{.State.ExitCode}}' "$sidecar")"
[ "$code" = 0 ] || fail "the sidecar's checks failed (exit ${code})"
dk logs "$sidecar" 2>&1 | grep '^ok: '

# The agent's logs, read once; a failed read is a failure, not an empty log.
agent_logs="$(dk logs "$agent" 2>&1)" || fail "docker logs of the agent failed"
# A Substrate sandbox keeps only stdout.
agent_stdout="$(dk logs "$agent" 2>/dev/null)" || fail "docker logs of the agent failed"
for said in "docs-checker front: starting" "golden boot: False" "the server is ready after" \
  "docs-checker: starting" "bootstrap config loaded in" "startup +" \
  "checkpoints and paused tasks in /data/docs-checker/checkpoints.sqlite"; do
  case "$agent_stdout" in
    *"$said"*) ;;
    *) fail "the agent's stdout lacks '${said}' (a sandbox would show nothing)" ;;
  esac
done
echo "ok: the agent logs its startup on stdout, and keeps its checkpoints on /data"
echo "ok: a session boot: the front answered /readyz at once and held the task until the server was up"
replay="$(printf '%s\n' "$agent_logs" |
  sed -n 's/.*\(model replay is active: every response comes from [^;]*\).*/\1/p')"
replay="${replay%%$'\n'*}"
[ -n "$replay" ] || fail "the agent did not log that model replay is active"
echo "ok: the agent logged: ${replay}"
# grep -c prints 0 and exits 1 on no match: only that exit is masked.
replaced="$(printf '%s\n' "$agent_logs" | grep -c 'already exists. Ignoring task replacement' || :)"
[ "$replaced" = 0 ] || fail "the agent started the task twice (${replaced} task replacement errors)"
echo "ok: the agent started the task once (no task replacement errors)"
peak="$(dk exec "$agent" cat /sys/fs/cgroup/memory.peak 2>/dev/null || :)"
case "$peak" in
  "" | *[!0-9]*) echo "note: the agent's peak memory could not be read" ;;
  *) echo "ok: the agent peaked at $((peak / 1048576)) MiB under its limits (${cpus} CPU, ${memory})" ;;
esac
echo "smoke ok"
