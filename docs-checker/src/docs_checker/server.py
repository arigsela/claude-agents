"""The kagent 1.1 BYO runtime contract, served for a LangGraph graph.

What the controller (v1.1.0) and Agent Substrate expect of a BYO image:

1. A2A v1 over gRPC (service ``lf.a2a.v1.A2AService``) on the ADKConfig's
   ``runtime.port``, 80. The gateway dials the actor through the Atenet router.
2. ``GET /readyz`` answering 200 on 8081, a separate listener (Substrate's
   wake-up probe). Substrate may snapshot the actor as soon as it succeeds, so
   the A2A port binds first. Each probe also marks a session's wake-up: a session
   that then gets no work asks to be suspended (``ReportIdle``).
3. The private TaskStore at ``runtime.control_plane_url`` (gRPC
   ``kagent.runtime.v1.TaskStoreService``): tasks are created, versioned and
   settled there, for the session named in /run/kagent/identity/name. Calls carry a
   placeholder bearer token, which Substrate's egress gateway replaces with the
   actor's JWT. An in-memory store is not enough in-cluster.
4. SIGTERM (a worker going away) drains: new sends are refused, the turn in flight
   finishes, and the process serves until it is suspended.

kagent-core implements all four (``A2AServer``, ``KAgentTaskStore``,
``KAgentRequestHandler``); this module puts the docs-checker executor behind them.
kagent-langgraph's ``KAgentApp`` is the same assembly around its own executor, which has
no cost ledger, no per-call gate and no report parts, so it is not used.

``main`` serves the docs-checker graph (``graph.build_graph``) on the
``AsyncSqliteSaver`` at ``settings.checkpoint_db``, under the data dir that Substrate
snapshots (/data), with paused tasks' ledgers and memos in the same db and the
production fix gate. The db opens with the first request (``DeferredExecutor``) and
stays open for the server's lifetime.

The wake-up probe gives a golden actor 30 s to answer /readyz, and the sandbox
shows only what the process writes to stdout. So ``main`` logs every startup
phase to stdout, and a checkpoint db that cannot be opened in
``CHECKPOINT_OPEN_TIMEOUT_S`` (an unwritable data dir, or SQLite blocking on the
sandbox's file system) leaves checkpoints and paused tasks in memory, with a
warning, instead of failing the request.
"""

from __future__ import annotations

import asyncio
import logging
import sys
import time
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import Any, Self

from a2a.server.agent_execution import AgentExecutor
from a2a.server.request_handlers import DefaultRequestHandlerV2
from a2a.server.tasks import InMemoryTaskStore
from a2a.types import a2a_pb2

from docs_checker import prompts
from docs_checker.config import Settings, load_settings
from docs_checker.executor import DocsCheckerExecutor
from docs_checker.findings_sink import build_findings_sink
from docs_checker.gate import AllowGate, FixGate, build_fix_gate
from docs_checker.graph import build_graph, checkpoint_serde, open_checkpointer
from docs_checker.llm import request_id_hook
from docs_checker.models import AnthropicModels, BedrockModels
from docs_checker.paused import PausedTasks

logger = logging.getLogger(__name__)

# Well inside the gateway's wait for a first answer.
CHECKPOINT_OPEN_TIMEOUT_S = 10.0


SKILL_DESCRIPTION = (
    "Read-only audit of the arigsela/kubernetes docs that list their sources: finds stale "
    "lines (doc lines that no longer match the manifests they cite) and missing sources, "
    "with a corrected line where the evidence shows one. It never writes. Ask "
    '"check all" or "check <path>[, <path>...]" (optionally "at <ref>": a branch or '
    'commit), or send a data part {"scope": "all" | [paths], "ref", "mode": '
    '"interactive" | "scheduled", "memory"}. The task returns the report as text and the '
    "findings, memory snapshot, Slack digest and report as data parts."
)


def build_agent_card(
    settings: Settings, *, url: str | None = None, binding: str = "GRPC"
) -> a2a_pb2.AgentCard:
    """The card both runtimes serve. kagent's gateway dials gRPC on the runtime port (the
    defaults); AgentCore passes its runtime URL and ``JSONRPC``."""
    card = a2a_pb2.AgentCard(
        name=settings.agent_name.replace("-", "_"),
        description=prompts.AGENT_DESCRIPTION,
        version="0.1.0",
        default_input_modes=["text"],
        default_output_modes=["text"],
        supported_interfaces=[
            a2a_pb2.AgentInterface(
                url=url or f"http://127.0.0.1:{settings.a2a_port}",
                protocol_binding=binding,
                protocol_version="1.0",
            )
        ],
        skills=[
            a2a_pb2.AgentSkill(
                id="docs-check",
                name="Docs drift check",
                description=SKILL_DESCRIPTION,
                tags=["gitops", "docs", "read-only"],
                examples=[
                    "check all",
                    "check base-apps/vault/docs.md",
                    "check base-apps/vault/docs.md, docs/runbook.md at main",
                ],
            )
        ],
    )
    card.capabilities.streaming = True
    try:
        from kagent.core.a2a import attach_hitl_agent_extension

        attach_hitl_agent_extension(card)
    except ImportError:
        pass
    return card


def build_request_handler(
    settings: Settings,
    executor: Any,
    card: a2a_pb2.AgentCard,
    identity_path: Path | None = None,
):
    """kagent's TaskStore and settling handler in-cluster; in-memory locally.

    ``identity_path`` defaults to /run/kagent/identity/name, which Substrate
    projects (and rebinds on restore); tests point it at a temp directory.
    """
    if settings.under_kagent:
        from kagent.core import AsyncControllerClient
        from kagent.core.a2a import KAgentRequestContextBuilder
        from kagent.core.a2a._task_store import KAgentRequestHandler, KAgentTaskStore

        client = AsyncControllerClient(settings.kagent_api_url)
        store = (
            KAgentTaskStore(client, identity_path=identity_path)
            if identity_path
            else KAgentTaskStore(client)
        )
        handler = KAgentRequestHandler(
            agent_executor=executor,
            task_store=store,
            agent_card=card,
            request_context_builder=KAgentRequestContextBuilder(task_store=store),
        )
        return handler, client
    return (
        DefaultRequestHandlerV2(
            agent_executor=executor, task_store=InMemoryTaskStore(), agent_card=card
        ),
        None,
    )


def build_server(handler: Any, settings: Settings, *resources: Any) -> Any:
    """kagent-core's ``A2AServer`` around ``handler``: A2A gRPC with health, then /readyz,
    idle reports and the SIGTERM drain. ``resources`` (async context managers) stay open
    while it serves. It binds the readiness port on every interface, whatever the port."""
    from kagent.core import RuntimeConfig
    from kagent.core.a2a import A2AServer, _runtime

    # A2AServer has no parameter for it, and docs_checker.front holds the real probe port.
    _runtime._READINESS_PORT = settings.ready_port
    return A2AServer(
        handler,
        RuntimeConfig(port=settings.a2a_port, max_content_length=settings.max_content_length),
        *resources,
        address=settings.listen_a2a or None,
    )


async def load_mcp_tools(settings: Settings) -> dict[str, list[Any]]:
    """Discover tools per server, so each keeps the identity of its server."""
    if not settings.mcp_servers:
        return {}
    from langchain_mcp_adapters.client import MultiServerMCPClient

    connections: dict[str, dict[str, Any]] = {
        server.name: {
            "transport": "streamable_http",
            "url": server.url,
            "headers": server.headers,
        }
        for server in settings.mcp_servers
    }
    if settings.runtime == "agentcore":
        # AgentCore Gateway's AWS_IAM authorizer: sign as the runtime's execution role.
        from docs_checker.aws_auth import SigV4Auth
        from docs_checker.gateway_tools import load_gateway_tools

        auth = SigV4Auth(service="bedrock-agentcore", region=settings.aws_region)
        for connection in connections.values():
            connection["auth"] = auth
        return {name: await load_gateway_tools(name, conn) for name, conn in connections.items()}
    client = MultiServerMCPClient(
        connections,
        # An MCP error result (isError) raises instead of coming back as content,
        # so it can never be mistaken for a successful read.
        handle_tool_errors=False,
    )
    return {
        server.name: await client.get_tools(server_name=server.name)
        for server in settings.mcp_servers
    }


def build_models(settings: Settings) -> AnthropicModels:
    """The models production serves: Anthropic through the SDK's own transport, or
    Bedrock when ``settings.model_provider`` says so (the AgentCore runtime).

    ``settings.replay_dir`` (``DOCS_CHECKER_REPLAY_DIR``, unset in production) is a
    test seam: every response then comes from the cassettes there, in ``replay`` mode
    over a transport that refuses to send, so nothing is recorded, nothing reaches the
    API, and a request with no recording fails its call. The image smoke test runs a
    real task on it without a key (``scripts/smoke.sh``)."""
    transport = None
    if settings.replay_dir:
        from docs_checker.evals.replay import replay_only

        transport = replay_only(settings.replay_dir)
        logger.warning(
            "model replay is active: every response comes from %s; nothing is recorded "
            "and nothing reaches the API (DOCS_CHECKER_REPLAY_DIR)",
            settings.replay_dir,
        )
    if settings.model_provider == "bedrock":
        return BedrockModels(
            settings.node_models,
            settings.levers,
            model_ids=settings.bedrock_model_ids,
            aws_region=settings.aws_region,
            http_timeout_s=settings.http_timeout_s,
            on_response=request_id_hook,
            transport=transport,
            send_effort=settings.bedrock_effort,
        )
    return AnthropicModels(
        settings.node_models,
        settings.levers,
        http_timeout_s=settings.http_timeout_s,
        on_response=request_id_hook,
        transport=transport,
    )


def build_executor(
    settings: Settings,
    *,
    graph: Any,
    models=None,
    tools=None,
    gate=None,
    fix_gate: FixGate | None = None,
    paused: PausedTasks | None = None,
) -> DocsCheckerExecutor:
    """The executor production serves; tests inject fakes. Every proposed fix goes
    through ``fix_gate``, which defaults to the one production runs (C#10). Paused
    tasks wait in memory unless ``paused`` keeps them in a db (``open_executor``)."""
    cached: dict[str, list[Any]] | None = None

    async def default_tools() -> dict[str, list[Any]]:
        # Discovered on first use, not at startup: the golden snapshot is taken
        # right after /readyz, and sessions start from it.
        nonlocal cached
        if cached is None:
            cached = await load_mcp_tools(settings)
        return cached

    return DocsCheckerExecutor(
        graph=graph,
        settings=settings,
        models=models or build_models(settings),
        tools=tools or default_tools,
        gate=gate or AllowGate(),
        fix_gate=build_fix_gate(settings) if fix_gate is None else fix_gate,
        paused=paused,
        findings=build_findings_sink(settings),
    )


@asynccontextmanager
async def open_executor(settings: Settings, **overrides: Any) -> AsyncIterator[DocsCheckerExecutor]:
    """The production executor, open until the context ends: the docs-checker
    graph on the ``AsyncSqliteSaver`` at ``settings.checkpoint_db`` (ruling A1), and
    paused tasks' ledgers and memos in the same db, written under the checkpointer's
    lock. A new process on the same db resumes what an earlier one paused.
    ``overrides`` go to ``build_executor`` (tests inject models and tools)."""
    async with AsyncExitStack() as stack:
        checkpointer, paused = await _open_checkpoints(stack, settings)
        graph = build_graph(checkpointer=checkpointer)
        yield build_executor(settings, graph=graph, paused=paused, **overrides)


async def _open_checkpoints(stack: AsyncExitStack, settings: Settings) -> tuple[Any, Any]:
    """The SQLite checkpointer and paused-task store at ``settings.checkpoint_db``,
    or, when that db cannot be opened within ``CHECKPOINT_OPEN_TIMEOUT_S``, an
    in-memory checkpointer and no paused-task db: the agent still serves, but a
    pause does not outlive this process (the executor's lost-pause path answers a
    resume that finds nothing)."""

    async def durable() -> tuple[Any, PausedTasks]:
        checkpointer = await stack.enter_async_context(
            open_checkpointer(settings.checkpoint_db, nolock=settings.sqlite_nolock)
        )
        await checkpointer.setup()
        paused = PausedTasks(checkpointer.conn, lock=checkpointer.lock)
        await paused.setup()
        return checkpointer, paused

    try:
        opened = await asyncio.wait_for(durable(), timeout=CHECKPOINT_OPEN_TIMEOUT_S)
    except Exception as exc:  # noqa: BLE001 - unwritable /data, a blocked fs, a timeout
        from langgraph.checkpoint.memory import InMemorySaver

        logger.warning(
            "checkpoints stay in memory for this process: cannot open %s (%s: %s)",
            settings.checkpoint_db,
            type(exc).__name__,
            exc,
        )
        return InMemorySaver(serde=checkpoint_serde()), None
    logger.info("checkpoints and paused tasks in %s", settings.checkpoint_db)
    return opened


class DeferredExecutor(AgentExecutor):
    """``open_executor``, entered with the first request and closed with the server.

    A new session restores the golden actor's memory onto a /data of its own. A SQLite
    connection opened before that snapshot would point at the golden actor's file: writes
    fail (``SQLITE_READONLY_DBMOVED``) or miss the session's snapshot, and a pause is lost.
    So nothing is open on /data when /readyz first answers (kagent's own runtimes close
    their connections for the same reason)."""

    def __init__(self, settings: Settings, **overrides: Any):
        self._settings = settings
        self._overrides = overrides
        self._stack = AsyncExitStack()
        self._lock = asyncio.Lock()
        self._opened: DocsCheckerExecutor | None = None

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self._stack.aclose()

    async def opened(self) -> DocsCheckerExecutor:
        async with self._lock:
            if self._opened is None:
                self._opened = await self._stack.enter_async_context(
                    open_executor(self._settings, **self._overrides)
                )
        return self._opened

    async def execute(self, context: Any, event_queue: Any) -> None:
        await (await self.opened()).execute(context, event_queue)

    async def cancel(self, context: Any, event_queue: Any) -> None:
        await (await self.opened()).cancel(context, event_queue)


def serve(settings: Settings | None = None) -> None:
    started = time.monotonic()

    def phase(what: str, *args: Any) -> None:
        logger.info("startup +%.1fs: " + what, time.monotonic() - started, *args)

    settings = settings or load_settings()
    phase(
        "settings loaded (under kagent: %s, data dir %s)", settings.under_kagent, settings.data_dir
    )
    # Imported now, so the golden snapshot holds it and no first request waits for it.
    import langgraph.checkpoint.sqlite.aio  # noqa: F401

    # The models are built now: a bad model setting fails the boot, not the first request.
    executor = DeferredExecutor(settings, models=build_models(settings))
    handler, controller = build_request_handler(settings, executor, build_agent_card(settings))
    server = build_server(handler, settings, controller, executor)
    phase("starting the A2A server (the checkpoint db opens on the first request)")
    server.run()


def main() -> None:
    """Serve until SIGTERM. Logs go to stdout, the stream the sandbox keeps; a
    startup error is logged with its traceback before the process exits 1."""
    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stdout,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        force=True,
    )
    try:
        serve()
    except Exception:
        logger.exception("docs-checker stopped on an error")
        sys.stdout.flush()
        raise SystemExit(1) from None
