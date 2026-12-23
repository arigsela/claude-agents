# docs-checker

A read-only LangGraph agent that finds lines in the `arigsela/kubernetes` docs that no longer
match the manifests they describe, and proposes the corrected line. It is built as a
**kagent 1.1 BYO runtime**, with a per-run cost ledger.

Status: the runtime and the audit graph are wired and tested offline (scripted models, a
local git fake of the agent-docs server), and so is the eval harness (record and replay,
the $20 spend guard, scoring; `evals/README.md`), and the image builds and completes a real
A2A task in its smoke test (Container). The eval set is labelled (pending Ari's review), and
the evals are preregistered and dry-run (Results); the paid evals come next.
Design:
`docs/superpowers/specs/2026-10-18-docs-checker-design.md`; plan:
`docs/superpowers/plans/2026-10-18-docs-checker-plan.md`.

## What it proves

kagent's BYO contract (v1.1.0) can be met by a LangGraph app with published libraries. The
assembly is that of `kagent-langgraph`'s `KAgentApp`, around our own executor, which adds the
cost ledger, the per-call gate and the report parts:

| Contract | Where | Test |
|---|---|---|
| Config from the controller's `BootstrapService`, kept on `/data` | `bootstrap.py`, `config.py`, kagent-core | `tests/test_bootstrap.py`, `tests/test_config.py` |
| A2A v1 over gRPC (`lf.a2a.v1.A2AService`) on `runtime.port` (80) | `front.py`, `server.py` (`build_server`), kagent-core | `tests/test_server.py` |
| `GET /readyz` → 200 on 8081, bound after A2A; each probe starts the idle timer | `front.py`, kagent-core | `tests/test_front.py`, `tests/test_taskstore_contract.py` |
| Tasks created, versioned and settled through the controller TaskStore (`kagent.runtime.v1`) | `server.py` (`build_request_handler`), kagent-core | `tests/test_taskstore_contract.py` |
| `ReportIdle` after an idle wake-up, and the SIGTERM drain | kagent-core's `A2AServer` | `tests/test_taskstore_contract.py` |
| HITL `input-required` with a kagent `tool_approval_request`, resumed on the same task | `executor.py`, `tools.py` | `tests/test_hitl.py` |

Not proven here: a real controller, Atenet routing, the actor JWT, the golden snapshot and
gVisor suspend/resume.

## Runtime contract (v1.1.0)

The image targets kagent v1.1.0 (commit `52af2d35`) and refuses to start under an older
controller; an alpha14 image cannot start under v1.1.0 either. Both move together. What
changed from alpha14:

- **Config delivery:** `KAGENT_CONFIG_JSON` and `KAGENT_AGENT_CARD_JSON` are gone. The
  environment holds `KAGENT_BOOTSTRAP_JSON`, a descriptor (controller URL, revision, digest).
  The golden actor fetches the bundle, checks it and saves it at
  `/data/kagent/bootstrap/bundle.pb`; sessions read it from there, and an upgraded session
  fetches its new revision's. kagent-core does this (`materialize_from_bootstrap`).
  `entry.py` runs it before the heavy imports, and the front never answers a golden probe
  without the bundle. `/data` must be writable: if it is not, the boot fails.
- **Config shape:** still `{"runtime": {...}, "agent": {...}}` in ProtoJSON. `ADKConfig` gained
  a top-level `workspace`, which this image does not implement, so it fails at startup like any
  other unknown top-level field. So do a `runtime.port` other than 80, a missing controller URL,
  and an MCP binding with `token_passthrough`.
- **Identity:** only `/run/kagent/identity/name` is projected (`session-<uuid>` for a session);
  `atespace` and `uid` are gone. The front tells a golden boot by that name. TaskStore calls
  send `authorization: Bearer placeholder`, which Substrate's egress replaces with the actor's
  JWT; the `x-kagent-insecure-runtime-identity` header is gone.
- **Idle and drain:** `KAGENT_IDLE_TIMEOUT` (default 300s) and `KAGENT_DRAIN_TIMEOUT` come from
  the controller, and a Harness may not set them. A session woken without work reports itself
  idle. On SIGTERM a session refuses new sends, finishes its turn and serves until suspended.
- **Snapshots:** still only `/data`. A new session restores the golden actor's memory onto its
  own `/data`, so the checkpoint db opens on the first request, never before the snapshot.
- **User:** the container runs as the image's user (65532), where alpha14 ran it as root.
- **Limits:** an actor always has CPU and memory limits, 1 CPU and 1 GiB unless the Harness sets
  `spec.resources`.
- **Egress:** the sandbox resolves only the full names in its egress policy, so MCP, model and
  controller URLs must be full names (`….svc.cluster.local`).
- **Workload command:** unchanged; a BYO Harness must set
  `workload.command: ["/app/.venv/bin/docs-checker"]` and a `workload.image` pinned by digest.

## Plumbing

The executor (`executor.py`) runs the audit graph (`graph.py`): one A2A task is one graph run
and one cost ledger (`ledger.py`). A request is the message's data part
`{"scope", "ref", "mode", "memory"}` or its text (`check all`, `check <path>[, <path>...]`,
optionally `at <ref>`); the run budget follows the scope, and a turn longer than
`run_timeout_s` fails as `timeout`. Before that, at three quarters of `run_timeout_s`, the
graph starts no more docs or model calls, so a long run completes with the docs it checked
and the rest `skipped-budget` with a time reason; it also starts no doc the remaining budget
cannot pay a first call for. A completed task carries the report as text and the
findings, the full memory snapshot, the Slack digest, the `Report`, one
`function_call`/`function_response` pair per tool call (at most 200 pairs, in doc order,
plus a `docs-checker/tool-events` count) and the ledger as data parts. The
executor keeps a paused task's ledger and replay memo (`paused.py`) in the checkpoint db under
`/data`, so a resume, even after a restart, reports its whole cost and does not pay for a model
reply or run a tool twice; a resume that lost them says its cost is a lower bound.
It turns parallel pauses into one HITL request, cancels a running task, and redacts what it
logs and publishes (`redact.py`). Every tool call goes through the tool belt (`tools.py`):
the read-only allowlist, per-server bindings, per-node scoping, repository scoping, then the
drift gate (`gate.py`); a paused call runs only when the reply approves that call's id with a
boolean `True`. Results come back whole and typed (`ok`, `absent`, `denied`, `transient`,
`error`, read from the server's captured shapes in `tests/fixtures/mcp/`), `model_text` caps
what a model sees, and searches are capped and paced per run. The repository is read at one
commit per run (`repo.py`): `resolve_commit` turns the ref into a sha at intake and every read
names that sha; `evals/localrepo.py` serves the same tools, in the server's shapes, from a local
clone for evals. Model calls go through the one retry owner (`llm.py`).

Findings: a `stale` finding carries the corrected line when the fix gate allows it (a withheld
fix still reports the finding, ruling F1). A `missing` finding (a front-matter source absent at
the run's commit) is reported on the source's own line with a hint, "repoint or remove it",
not a proposed replacement: a v1 deviation from the design's §4, which asks for a proposed fix
(repoint or remove), because the gate has no rule yet for a fix that deletes a line.

The A2A input and output tests (`tests/test_executor.py`, `tests/test_restart.py`) drive the
audit graph; the pure-plumbing tests run against `tests/fake_graph.py`, a minimal graph with a
memoized model step, tool calls through the belt, and two parallel `Send` branches.

## Configuration

kagent supplies the bootstrap config (the runtime settings, and the AgentTemplate compiled:
model, MCP bindings and their tool filters) and the egress trust bundle variables. Secrets
never enter the container: `ANTHROPIC_API_KEY` and Secret-backed MCP headers hold the
placeholder `kagent-credential-injected`, and the Substrate egress gateway injects the real
values. A Harness may add literal values only, and an actor carries at most 32 variables in
all, so the knobs below are optional:

| Variable | Default | Purpose |
|---|---|---|
| `DOCS_CHECKER_<NODE>_MODEL` | see `config.py` | Model per node |
| `DOCS_CHECKER_<NODE>_EFFORT` | see `config.py` | `output_config.effort` per node |
| `DOCS_CHECKER_RECURSION_LIMIT` | `80` | Graph circuit breaker (LangGraph's own default is 10007) |
| `DOCS_CHECKER_RATE_CARD` | `anthropic-2026-10-18` | Rate card the ledger prices with |
| `DOCS_CHECKER_REPO` | `arigsela/kubernetes` | The one repository the tools may read |
| `DOCS_CHECKER_REPLAY_DIR` | unset | Test seam: every model response from the cassettes in this directory (replay only: nothing recorded or sent, a request with no recording fails its call; logged at startup). The smoke test uses it; never set it in a Harness |

## Local development

    uv lock
    uv sync --extra dev
    .venv/bin/pytest -q
    .venv/bin/black --check src tests && .venv/bin/ruff check src tests

The `dev` extra includes the `kagent` extra, so the TaskStore contract tests always run. The
tests use scripted fake models and fake tools; they make no Anthropic calls and need no key
(`tests/conftest.py` points the SDK at an unroutable address and a placeholder key).

The `kagent` extra pins `kagent-core==1.1.0` (the controller version this image targets)
and installs `kagent-proto` from the kagent repo at that tag's commit, because it is not on
PyPI. `grpcio-health-checking` stays below 1.75 because kagent-proto needs protobuf < 7.

## Container

    docker build --platform linux/amd64 -t docs-checker:dev docs-checker
    bash docs-checker/scripts/smoke.sh      # DOCKER_CONTEXT=<context> to pick a docker context

`Dockerfile` follows kagent's own BYO samples and runtime image: a bookworm
base and a uv-managed Python 3.13, because gVisor checkpoint/restore crashed processes on
trixie's glibc and on the system CPython. Two stages: the build stage (uv, and git for
`kagent-proto`) runs `uv sync --locked --no-dev --extra kagent --no-editable`; the final
stage holds only the interpreter (`/python`) and the venv (`/app/.venv`), runs as uid 65532
(kagent's runtime uid) with `/data` owned by it, and has
`ENTRYPOINT ["/app/.venv/bin/docs-checker"]`. Both bases are pinned by digest. The
`.dockerignore` is an allowlist (`pyproject.toml`, `uv.lock`, `README.md`, `src/`), so `.env`
files, the venv, tests, eval cassettes and the spend ledger never reach the build.
`tests/test_dockerfile.py` pins these invariants. The Harness must set
`workload.command: ["/app/.venv/bin/docs-checker"]` and the image by digest.

`scripts/smoke.sh` builds the image (or tests `SMOKE_IMAGE`, e.g. the pushed digest) and runs
one real task through it with no key and no cluster: a sidecar built from the image's build
stage serves the fake controller (`tests/fake_controller.py`) and a fake agent-docs
MCP server over a fixture repository (`tests/fixtures/smoke-repo`). The image boots twice on
one `/data` volume under the default actor limits: a golden boot, which must save the config
bundle and open no db, then a session, which must read the config from `/data`. The sidecar
sends that session `check base-apps/kagent/docs.md` over A2A gRPC and checks that the
controller holds the task COMPLETED and settled, with the report and the ledger. The model
calls replay
`tests/fixtures/cassettes-smoke` through `DOCS_CHECKER_REPLAY_DIR`. It also checks the
image's user, entrypoint and interpreter, prints each check, and ends with `smoke ok`. It runs
in the docker context `DOCKER_CONTEXT` names (the CLI's own variable), never switches
contexts, pushes or prunes, and removes its containers and network on exit.
`tests/test_smoke_stack.py` runs the same task in process in every test run; when a change
alters a model request it fails there, and `.venv/bin/python -m tests.smoke_stack record`
rewrites the cassettes from hand-written answers (no API, no key).

## Memory

The agent has no database. The weekly trigger holds a JSON memory snapshot, sends it with each run and gets back the full updated snapshot. Trust model: the trigger is the only caller that sends memory, and it is the one that receives the report. Memory is honoured only in `scheduled` mode; any other mode starts with an empty store. A snapshot that is oversize, garbled or the wrong version is ignored with a warning. The graph marks findings carried from memory as `carried: true` in the report.

Size: the snapshot is capped at 960 KiB (`memory.MAX_INPUT_BYTES`) on both sides, under the trigger's ConfigMap budget of 1 MiB − 16 KiB. On the way out, decisions unused for four runs go first, then the oldest decisions down to the 512 KiB soft target, then whole doc entries (largest first) until it fits; a dropped doc is re-checked next run. A doc entry's `run` (the run that last checked it) also orders the next run: docs with no entry go first, then the longest unchecked, so a budget that runs out reaches every doc eventually.

## Results

Dry run only. No priced eval has run yet (the eval key was not set), so there are no
measured numbers and no `evals/results.md`.

`evals/plan.md` preregisters the evals: the bars, the arms in priority order, the canary
and the stop rules. It also holds the dry run: what a priced run of each arm would cost,
from the harness's per-doc defaults ($0.05 a doc with every lever on, $0.60 for any other
mix). The dry run made no call.

| Tier | Arms | Docs per arm | Estimate |
|---|---|---:|---:|
| 1 pilot | every lever on, the `lever` set | 3 | $0.15 |
| 2 baseline | every lever off, the `lever` set | 3 | $1.80 |
| 3 quality | every lever on, the dev set | 7 | $0.35 |
| 4 holdout | every lever on, run once | 4 | $0.20 |
| 5 each lever alone | the seven levers on the `lever` set (see notes) | 3 | $12.60 |
| 6 leave-one-out | `right_size` and `shrink_results` | 3 | $3.60 |
| **total** | | | **$18.70 of the $20 cap** |

- Tier 5 runs `short_circuit` twice, cold then warm.
- Its `retry_limits` row replays the baseline under synthetic 529s, so it costs nothing.
- No arm's estimate is over the $4 single-arm stop.
- The bar: holdout precision ≥ 0.85 with ≥ 3 TP, with recall reported. It is provisional
  until Ari reviews the labels.
- Ari runs them with the commands in `evals/README.md`, "Running the paid evals (Ari)".
