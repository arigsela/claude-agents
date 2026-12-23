"""The compiled configuration, as kagent v1.1.0 delivers it to a BYO image.

The controller puts no configuration in the environment. It sets ``KAGENT_BOOTSTRAP_JSON``,
a small descriptor (control-plane URL, revision, digest), and keeps the bundle it describes:
the ``ADKConfig`` and the Agent Card. The golden actor fetches the bundle from the
controller's ``BootstrapService``, checks its digest and saves it at ``BUNDLE_PATH`` before
it answers /readyz. Every later start of a session finds it on its restored /data and does
not call the controller, unless the session was upgraded to another revision.

kagent-core does all of that (``materialize_from_bootstrap``); it writes the documents as
files, which are read once here and dropped. The Agent Card is not used: ``server.py``
builds a richer one.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

from docs_checker.front import A2A_PORT


def check_shape(config: Any) -> None:
    """Refuse anything but ``{runtime, agent}``. Any other top-level field is a contract
    this image does not implement (``workspace``, a repository the runtime must clone)
    or another one altogether (a bare agent config): fail at startup rather than run
    without what the field asks for."""
    if not isinstance(config, dict) or not set(config) <= {"runtime", "agent"}:
        found = sorted(config)[:6] if isinstance(config, dict) else [type(config).__name__]
        raise ValueError(
            "the bootstrap config is not a kagent v1.1.0 ADKConfig this image can run "
            f"({{runtime, agent}}); found: {', '.join(found)}"
        )


def load_adk_config() -> dict[str, Any]:
    """The ``ADKConfig`` that ``KAGENT_BOOTSTRAP_JSON`` in the process environment pins,
    its ``__KAGENT_ENV[NAME]__`` references expanded. Raises on a bundle that cannot be
    fetched, does not match its digest, or that this image cannot run."""
    from kagent.core import KAgentConfig, materialize_from_bootstrap

    with tempfile.TemporaryDirectory(prefix="docs-checker-config-") as directory:
        materialize_from_bootstrap(directory)
        path = Path(directory) / "config.json"
        config = json.loads(path.read_text(encoding="utf-8"))
        check_shape(config)
        if not config.get("runtime"):
            raise ValueError("the bootstrap config has no runtime block")
        # kagent-core's own checks: the controller URL, the agent's name and namespace
        # are there, and every value satisfies the contract's constraints.
        KAgentConfig.from_file(path)
    port = config["runtime"].get("port") or A2A_PORT
    if port != A2A_PORT:
        # docs_checker.front listens before anything has read the config.
        raise ValueError(f"runtime.port is {port}; this image serves A2A on {A2A_PORT} only")
    return config
