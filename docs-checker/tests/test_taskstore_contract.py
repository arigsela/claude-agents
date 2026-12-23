"""The third part of the BYO contract: tasks persist through the controller's TaskStore.

A fake ``kagent.runtime.v1.TaskStoreService`` (v1.1.0's proto, from kagent-proto at
52af2d35; ``tests/fake_controller.py``) stands in for the controller. The runtime finds
it through the ADKConfig's ``runtime.control_plane_url``, reads its session from the
projected actor name, as Substrate provides it at /run/kagent/identity/name, and must
create the task, version every update, and settle the final boundary so the gateway can
publish it and the lifecycle worker can suspend the actor. A session that was woken and
got no work, and one whose worker is going away, must ask to be suspended.
"""

import asyncio
import logging
import socket
import uuid

import grpc
import pytest
from a2a.types import a2a_pb2, a2a_pb2_grpc

from docs_checker.gate import RecordingGate
from docs_checker.server import (
    build_agent_card,
    build_executor,
    build_request_handler,
)
from tests.fake_controller import PLACEHOLDER, TASK_STORE_SERVICE, start_controller
from tests.fake_graph import build_test_graph
from tests.fakes import (
    FakeModels,
    ScriptedModel,
    fake_settings,
    fake_tools_by_server,
    reply,
    running_server,
)


@pytest.fixture
async def controller():
    server, store, port = await start_controller("127.0.0.1:0")
    yield store, f"http://127.0.0.1:{port}"
    await server.stop(grace=0)


@pytest.fixture
def identity(tmp_path):
    session = str(uuid.uuid4())
    (tmp_path / "name").write_text(f"session-{session}\n")
    return tmp_path / "name", session


async def _tools():
    return fake_tools_by_server()


def models():
    return FakeModels(worker=ScriptedModel([reply("done")]))


QUESTION = "Who owns vault?"
# a2a logs (and drops) a second initial Task for a task that already exists at ERROR here.
ACTIVE_TASK_LOGGER = "a2a.server.agent_execution.active_task"


async def _send(handler, settings, client=None) -> a2a_pb2.Task:
    """One SendMessage over real gRPC to a server serving ``handler``."""
    async with (
        running_server(handler, settings, client) as server,
        grpc.aio.insecure_channel(f"127.0.0.1:{server.a2a_port}") as channel,
    ):
        response = await a2a_pb2_grpc.A2AServiceStub(channel).SendMessage(message())
    return response.task


def message() -> a2a_pb2.SendMessageRequest:
    return a2a_pb2.SendMessageRequest(
        message=a2a_pb2.Message(
            message_id=str(uuid.uuid4()),
            role=a2a_pb2.Role.ROLE_USER,
            parts=[a2a_pb2.Part(text=QUESTION)],
        )
    )


def _active_task_errors(caplog) -> list[str]:
    return [
        r.getMessage()
        for r in caplog.records
        if r.name == ACTIVE_TASK_LOGGER and r.levelno >= logging.ERROR
    ]


async def test_a_task_is_created_versioned_and_settled_through_the_controller(controller, identity):
    store, api_url = controller
    identity_path, session = identity
    settings = fake_settings(runtime={"control_plane_url": api_url, "name": "docs-checker"})
    executor = build_executor(
        settings, graph=build_test_graph(), models=models(), tools=_tools, gate=RecordingGate()
    )
    handler, client = build_request_handler(
        settings, executor, build_agent_card(settings), identity_path=identity_path
    )
    assert client is not None  # in-cluster mode: the kagent TaskStore, not memory
    task = await _send(handler, settings, client)
    assert task.status.state == a2a_pb2.TaskState.TASK_STATE_COMPLETED

    # Persisted at the controller: created first, then versioned updates, ending completed.
    assert store.log[0][0] == "create"
    assert [entry[2] for entry in store.log] == list(range(1, len(store.log) + 1))
    assert store.log[-1][1] == "TASK_STATE_COMPLETED"
    stored, version = store.tasks[task.id]
    assert stored.status.state == a2a_pb2.TaskState.TASK_STATE_COMPLETED

    # The boundary was settled at the final version.
    assert store.settled == [(task.id, version)]

    # On the wire, v1.1.0's service: the controller routes by full method name.
    assert set(store.wire.methods) >= {
        f"/{TASK_STORE_SERVICE}/{method}" for method in ("CreateTask", "UpdateTask", "SettleTask")
    }
    assert all(method.startswith(f"/{TASK_STORE_SERVICE}/") for method in store.wire.methods)

    # Every call was scoped to the actor's session, with the credential Substrate replaces.
    assert store.sessions == {session}
    assert store.credentials == {PLACEHOLDER}


async def test_under_kagent_the_task_starts_once(controller, identity, caplog):
    # kagent-core's settling executor enqueues and persists the initial Task before it
    # calls ours; a second one from our executor would be logged at ERROR and dropped.
    store, api_url = controller
    identity_path, _ = identity
    settings = fake_settings(runtime={"control_plane_url": api_url, "name": "docs-checker"})
    executor = build_executor(
        settings, graph=build_test_graph(), models=models(), tools=_tools, gate=RecordingGate()
    )
    handler, client = build_request_handler(
        settings, executor, build_agent_card(settings), identity_path=identity_path
    )
    with caplog.at_level(logging.WARNING, logger=ACTIVE_TASK_LOGGER):
        task = await _send(handler, settings, client)
    assert task.status.state == a2a_pb2.TaskState.TASK_STATE_COMPLETED
    assert _active_task_errors(caplog) == []
    stored, _ = store.tasks[task.id]
    assert stored.history[0].parts[0].text == QUESTION  # the one initial Task, kagent's


async def test_off_kagent_the_executor_starts_the_task(caplog):
    # No controller (local mode, DefaultRequestHandlerV2): our executor creates the task.
    settings = fake_settings()
    executor = build_executor(
        settings, graph=build_test_graph(), models=models(), tools=_tools, gate=RecordingGate()
    )
    handler, client = build_request_handler(settings, executor, build_agent_card(settings))
    assert client is None
    with caplog.at_level(logging.WARNING, logger=ACTIVE_TASK_LOGGER):
        task = await _send(handler, settings)
    assert task.status.state == a2a_pb2.TaskState.TASK_STATE_COMPLETED
    assert task.history[0].parts[0].text == QUESTION
    assert _active_task_errors(caplog) == []


def _probe(port: int) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=5) as conn:
        conn.sendall(b"GET /readyz HTTP/1.1\r\n\r\n")
        return conn.recv(64)


async def _until(condition) -> None:
    async with asyncio.timeout(10):
        while not condition():
            await asyncio.sleep(0.02)


def _under(controller_url: str, identity_path):
    settings = fake_settings(runtime={"control_plane_url": controller_url, "name": "docs-checker"})
    executor = build_executor(
        settings, graph=build_test_graph(), models=models(), tools=_tools, gate=RecordingGate()
    )
    handler, client = build_request_handler(
        settings, executor, build_agent_card(settings), identity_path=identity_path
    )
    return settings, handler, client


async def test_a_session_woken_without_work_asks_to_be_suspended(controller, identity, monkeypatch):
    store, api_url = controller
    identity_path, session = identity
    monkeypatch.setenv("KAGENT_IDLE_TIMEOUT", "0.2s")  # the controller sets it (default 300s)
    settings, handler, client = _under(api_url, identity_path)
    async with running_server(handler, settings, client) as server:
        assert (await asyncio.to_thread(_probe, server.ready_port)).startswith(b"HTTP/1.1 200")
        await _until(lambda: store.idle)
    assert store.idle == [session] and store.credentials == {PLACEHOLDER}


async def test_the_golden_actor_never_reports_idle(controller, tmp_path, monkeypatch):
    store, api_url = controller
    name = tmp_path / "name"
    name.write_text("docs-checker-abc123-golden\n")
    monkeypatch.setenv("KAGENT_IDLE_TIMEOUT", "0.05s")
    settings, handler, client = _under(api_url, name)
    async with running_server(handler, settings, client) as server:
        assert (await asyncio.to_thread(_probe, server.ready_port)).startswith(b"HTTP/1.1 200")
        await asyncio.sleep(0.3)
    assert store.idle == []


async def test_sigterm_drains_a_session_until_it_is_suspended(controller, identity):
    # What A2AServer.run does on SIGTERM: refuse new sends, ask to be suspended, and keep
    # serving. A second SIGTERM ends it.
    store, api_url = controller
    identity_path, session = identity
    settings, handler, client = _under(api_url, identity_path)
    async with running_server(handler, settings, client) as server:
        again = asyncio.Event()
        drain = asyncio.create_task(server.server._drain(again))
        await _until(lambda: store.idle == [session])
        async with grpc.aio.insecure_channel(f"127.0.0.1:{server.a2a_port}") as channel:
            with pytest.raises(grpc.aio.AioRpcError) as refused:
                await a2a_pb2_grpc.A2AServiceStub(channel).SendMessage(message())
        assert "KAGENT_RUNTIME_DRAINING" in refused.value.details()
        assert store.tasks == {} and not drain.done()
        again.set()
        await asyncio.wait_for(drain, 5)
