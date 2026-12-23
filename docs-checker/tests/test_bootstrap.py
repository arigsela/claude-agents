"""How v1.1.0 delivers the compiled config: fetched once from the controller's
BootstrapService, checked against the descriptor's digest, kept on /data and read from
there afterwards (``docs_checker.bootstrap``, through kagent-core)."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys

import pytest
from kagent.core import _config_materialize as materialize

from docs_checker import bootstrap
from docs_checker.config import load_settings
from tests.fake_controller import bootstrap_descriptor, start_controller
from tests.test_config import AGENT, RUNTIME, adk_config


@pytest.fixture
def bundle_dir(tmp_path, monkeypatch):
    """kagent-core's /data/kagent/bootstrap, in a temp directory."""
    directory = tmp_path / "data" / "kagent" / "bootstrap"
    load = materialize.load_bundle
    monkeypatch.setattr(materialize, "load_bundle", lambda raw: load(raw, directory))
    return directory


@pytest.fixture
async def controller():
    server, store, port = await start_controller("127.0.0.1:0")
    yield store.bootstrap, f"http://127.0.0.1:{port}"
    await server.stop(grace=0)


def config_with(runtime: dict | None = None, agent: dict | None = None) -> dict:
    return adk_config({**RUNTIME, "port": 80, **(runtime or {})}, {**AGENT, **(agent or {})})


async def load(monkeypatch, config: dict, url: str):
    monkeypatch.setenv("KAGENT_BOOTSTRAP_JSON", bootstrap_descriptor(config, url))
    monkeypatch.setenv("KAGENT_CREDENTIAL_ABC123", "kagent-credential-injected")
    return await asyncio.to_thread(load_settings)  # the fetch blocks, as at startup


async def test_the_config_is_fetched_once_and_read_from_disk_afterwards(
    controller, bundle_dir, monkeypatch
):
    served, url = controller
    served.config = config = config_with()
    first = await load(monkeypatch, config, url)
    assert first.runtime == "kagent" and first.under_kagent
    assert first.agent_name == "docs-checker-canary"
    assert first.mcp_servers[1].headers == {"Authorization": "kagent-credential-injected"}
    assert (bundle_dir / "bundle.pb").is_file()

    served.config = None  # the controller would refuse a second fetch
    assert await load(monkeypatch, config, url) == first
    assert served.calls == 1


async def test_an_upgraded_session_fetches_its_new_revision(controller, bundle_dir, monkeypatch):
    served, url = controller
    served.config = config_with()
    await load(monkeypatch, served.config, url)
    served.config = config_with({"name": "docs-checker-next"})
    assert (await load(monkeypatch, served.config, url)).agent_name == "docs-checker-next"
    assert served.calls == 2


async def test_a_bundle_that_is_not_the_descriptors_fails_at_startup(
    controller, bundle_dir, monkeypatch
):
    served, url = controller
    served.config = config_with({"name": "another"})
    with pytest.raises(ValueError, match="mismatch"):
        await load(monkeypatch, config_with(), url)
    assert not (bundle_dir / "bundle.pb").exists()


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"workspace": {"url": "https://example.test/r", "ref": "main"}}, "found: agent, runtime"),
        ({"runtime": None}, "no runtime block"),
        ({"runtime": {**RUNTIME, "port": 8080}}, "runtime.port is 8080"),
        ({"runtime": {**RUNTIME, "port": 80, "control_plane_url": ""}}, "control_plane_url"),
    ],
)
async def test_a_config_this_image_cannot_run_fails_at_startup(
    controller, bundle_dir, monkeypatch, change, message
):
    served, url = controller
    served.config = {**config_with(), **change}
    with pytest.raises(ValueError, match=message):
        await load(monkeypatch, served.config, url)


async def test_the_entry_point_reports_an_unusable_descriptor_on_stdout():
    # A real process: the sandbox keeps stdout only.
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "docs_checker.entry",
        env={**os.environ, "KAGENT_BOOTSTRAP_JSON": json.dumps({"format_version": 99})},
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    out, _ = await process.communicate()
    assert process.returncode == 1
    assert b"loading the bootstrap config failed" in out
    assert b"invalid bootstrap descriptor" in out


def test_no_config_is_written_outside_the_bundle(tmp_path, monkeypatch):
    # The materialized files are temporary; only kagent-core's bundle stays on disk.
    seen = {}

    def write(directory):
        seen["directory"] = directory
        with open(os.path.join(directory, "config.json"), "w") as file:
            json.dump(config_with(), file)

    monkeypatch.setattr("kagent.core.materialize_from_bootstrap", write)
    assert bootstrap.load_adk_config()["runtime"]["name"] == "docs-checker-canary"
    assert not os.path.exists(seen["directory"])
