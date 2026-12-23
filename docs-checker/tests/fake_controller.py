"""A fake kagent controller: v1.1.0's ``kagent.runtime.v1`` TaskStoreService and
BootstrapService.

Optimistic versions per task, a call log, the credentials and session each call carried,
and the full method path of every call. The TaskStore contract test runs it in
process; the image smoke test (``tests/smoke_stack.py``) runs it as the controller
sidecar the container reaches at ``runtime.control_plane_url``. It imports neither
pytest nor any other test helper, so the sidecar needs only the runtime's packages.
"""

from __future__ import annotations

import hashlib
import json

import grpc
from a2a.types import a2a_pb2
from kagent.core._bootstrap import FORMAT_VERSION, _digest
from kagent.runtime.v1 import (
    bootstrap_pb2,
    bootstrap_pb2_grpc,
    task_store_pb2,
    task_store_pb2_grpc,
)

# What a runtime sends: Substrate's egress gateway replaces it with the actor's JWT.
PLACEHOLDER = "Bearer placeholder"
TASK_STORE_SERVICE = "kagent.runtime.v1.TaskStoreService"
BOOTSTRAP_METHOD = "/kagent.runtime.v1.BootstrapService/GetBootstrapConfig"


class MethodLog(grpc.aio.ServerInterceptor):
    """The full method path of every call the controller received."""

    def __init__(self):
        self.methods: list[str] = []

    async def intercept_service(self, continuation, handler_call_details):
        self.methods.append(handler_call_details.method)
        return await continuation(handler_call_details)


def bootstrap_bundle(config: dict) -> bootstrap_pb2.BootstrapBundle:
    """The bundle v1.1.0 publishes for a revision whose compiled config is ``config``."""
    raw = json.dumps(config, separators=(",", ":")).encode()
    bundle = bootstrap_pb2.BootstrapBundle(
        format_version=FORMAT_VERSION,
        revision=hashlib.sha256(raw).hexdigest(),
        config_json=raw,
        agent_card_json=b'{"name":"docs_checker"}',
    )
    bundle.sha256 = _digest(bundle)
    return bundle


def bootstrap_descriptor(config: dict, controller_url: str) -> str:
    """``KAGENT_BOOTSTRAP_JSON`` for that bundle."""
    bundle = bootstrap_bundle(config)
    return json.dumps(
        {
            "format_version": bundle.format_version,
            "control_plane_url": controller_url,
            "revision": bundle.revision,
            "sha256": bundle.sha256,
        }
    )


class FakeBootstrap(bootstrap_pb2_grpc.BootstrapServiceServicer):
    """Serves ``config``'s bundle to a caller with the placeholder credential."""

    def __init__(self):
        self.config: dict | None = None
        self.calls = 0

    async def GetBootstrapConfig(self, request, context):
        self.calls += 1
        if dict(context.invocation_metadata()).get("authorization") != PLACEHOLDER:
            await context.abort(grpc.StatusCode.UNAUTHENTICATED, "no actor credential")
        if self.config is None:
            await context.abort(grpc.StatusCode.UNAVAILABLE, "the template is not bound yet")
        return bootstrap_pb2.BootstrapServiceGetBootstrapConfigResponse(
            bundle=bootstrap_bundle(self.config)
        )


class FakeTaskStore(task_store_pb2_grpc.TaskStoreServiceServicer):
    """Optimistic versions per task, a call log, and the credentials each call carried."""

    def __init__(self):
        self.tasks: dict[str, tuple[a2a_pb2.Task, int]] = {}
        self.log: list[tuple[str, str, int]] = []
        self.credentials: set[str] = set()
        self.sessions: set[str] = set()
        self.settled: list[tuple[str, int]] = []
        self.idle: list[str] = []
        self.wire = MethodLog()
        self.bootstrap = FakeBootstrap()

    def _seen(self, context, request):
        metadata = dict(context.invocation_metadata())
        self.credentials.add(metadata.get("authorization", ""))
        self.sessions.add(request.session_id)

    async def CreateTask(self, request, context):
        self._seen(context, request)
        self.tasks[request.task.id] = (request.task, 1)
        self.log.append(("create", a2a_pb2.TaskState.Name(request.task.status.state), 1))
        return task_store_pb2.TaskStoreServiceCreateTaskResponse(version=1)

    async def UpdateTask(self, request, context):
        self._seen(context, request)
        _, version = self.tasks[request.task.id]
        if request.expected_version != version:
            await context.abort(grpc.StatusCode.ABORTED, "version conflict")
        self.tasks[request.task.id] = (request.task, version + 1)
        self.log.append(("update", a2a_pb2.TaskState.Name(request.task.status.state), version + 1))
        return task_store_pb2.TaskStoreServiceUpdateTaskResponse(version=version + 1)

    async def GetTask(self, request, context):
        self._seen(context, request)
        if request.task_id not in self.tasks:
            await context.abort(grpc.StatusCode.NOT_FOUND, "no such task")
        task, version = self.tasks[request.task_id]
        return task_store_pb2.TaskStoreServiceGetTaskResponse(
            stored=task_store_pb2.StoredTask(task=task, version=version)
        )

    async def ListTasks(self, request, context):
        self._seen(context, request)
        return task_store_pb2.TaskStoreServiceListTasksResponse(result=a2a_pb2.ListTasksResponse())

    async def SettleTask(self, request, context):
        self._seen(context, request)
        self.settled.append((request.task_id, request.version))
        return task_store_pb2.TaskStoreServiceSettleTaskResponse()

    async def ReportIdle(self, request, context):
        self._seen(context, request)
        self.idle.append(request.session_id)
        return task_store_pb2.TaskStoreServiceReportIdleResponse()


async def start_controller(address: str) -> tuple[grpc.aio.Server, FakeTaskStore, int]:
    """Serve a fresh ``FakeTaskStore`` on ``address`` (``host:port``; port 0 picks one)."""
    store = FakeTaskStore()
    server = grpc.aio.server(interceptors=[store.wire])
    task_store_pb2_grpc.add_TaskStoreServiceServicer_to_server(store, server)
    bootstrap_pb2_grpc.add_BootstrapServiceServicer_to_server(store.bootstrap, server)
    port = server.add_insecure_port(address)
    if port == 0:
        raise RuntimeError(f"the fake controller could not bind {address}")
    await server.start()
    return server, store, port
