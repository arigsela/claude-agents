import json

import protovalidate
import pytest
from google.protobuf.json_format import MessageToDict, ParseDict
from kagent.config.v1.adk_pb2 import ADKConfig

from docs_checker.config import load_settings
from tests.fakes import fake_settings

# translator.RuntimeConfig, as the v1.1.0 controller compiles it for a BYO agent. The
# name, namespace and port differ from the code defaults, so the assertions prove the parse.
RUNTIME = {
    "control_plane_url": "http://kagent-controller.kagent.svc.cluster.local:8083",
    "gateway_url": "http://kagent-controller.kagent.svc.cluster.local:8083",
    "name": "docs-checker-canary",
    "namespace": "agents",
    "log_level": "info",
    "port": 8080,
}

# adkconfig.Builder.compileAgent: an Anthropic ModelConfig and two MCP bindings, one with
# a Secret-backed header (only the __KAGENT_ENV[...]__ reference is compiled in).
AGENT = {
    "model": {
        "model": "claude-sonnet-5-5",
        "anthropic": {"prompt_caching": True, "cache_ttl": "1h"},
    },
    "description": "docs-checker",
    "http_tools": [
        {
            "params": {"url": "http://agent-docs-mcp.kagent:3000/mcp"},
            "tools": ["search_code", "get_file_contents"],
        },
        {
            "params": {
                "url": "http://backstage.backstage.svc.cluster.local/api/mcp-actions/v1/catalog",
                "headers": {"Authorization": "__KAGENT_ENV[KAGENT_CREDENTIAL_ABC123]__"},
            },
            "tools": ["get-catalog-entity"],
            "require_approval": True,
        },
    ],
    "stream": True,
    "session_db_url": "sqlite+aiosqlite:////data/sessions.db",
}


def adk_config(runtime: dict, agent: dict) -> dict:
    """The bundle's config as compiler.go writes it: an ``ADKConfig`` in ProtoJSON with
    proto field names. Parsing through kagent-proto's generated message rejects any field
    the v1.1.0 contract does not have, so these fixtures cannot drift from it."""
    message = ParseDict({"runtime": runtime, "agent": agent}, ADKConfig())
    protovalidate.validate(message)
    return MessageToDict(message, preserving_proto_field_name=True)


def test_the_adk_config_is_parsed():
    env = {"KAGENT_CREDENTIAL_ABC123": "kagent-credential-injected"}
    settings = load_settings(env, adk_config=adk_config(RUNTIME, AGENT))
    assert (settings.agent_name, settings.namespace) == ("docs-checker-canary", "agents")
    assert (settings.a2a_port, settings.ready_port) == (8080, 8081)
    assert settings.under_kagent
    assert settings.kagent_api_url == "http://kagent-controller.kagent.svc.cluster.local:8083"
    assert settings.template_model == "claude-sonnet-5-5"
    assert (settings.prompt_caching, settings.cache_ttl) == (True, "1h")

    docs, catalog = settings.mcp_servers
    assert (docs.name, docs.url) == ("agent-docs-mcp", "http://agent-docs-mcp.kagent:3000/mcp")
    assert docs.tools == ("get_file_contents", "search_code")  # sorted
    assert docs.headers == {}
    assert catalog.name == "backstage"
    assert catalog.tools == ("get-catalog-entity",)
    # Secret-backed headers carry only the placeholder; the egress gateway injects the value.
    assert catalog.headers == {"Authorization": "kagent-credential-injected"}


def test_an_absent_port_selects_the_listener_default():
    runtime = {key: value for key, value in RUNTIME.items() if key != "port"}
    settings = load_settings({}, adk_config=adk_config(runtime, AGENT))
    assert (settings.a2a_port, settings.ready_port) == (80, 8081)


def test_protojson_omits_a_disabled_prompt_cache():
    # ProtoJSON drops zero values: a compiled Anthropic provider without
    # prompt_caching has it off, and an empty cache_ttl is the 5-minute default.
    agent = {**AGENT, "model": {"model": "claude-haiku-5-5", "anthropic": {"max_tokens": 1024}}}
    config = adk_config(RUNTIME, agent)
    assert "prompt_caching" not in config["agent"]["model"]["anthropic"]
    settings = load_settings({}, adk_config=config)
    assert (settings.prompt_caching, settings.cache_ttl) == (False, "5m")


def test_the_request_limit_keeps_its_presence():
    # An int64 is a string in ProtoJSON; absent is kagent-core's default, zero no limit.
    for value, expected in ((None, None), (0, 0), (5 << 20, 5 << 20)):
        runtime = RUNTIME if value is None else {**RUNTIME, "max_content_length": value}
        settings = load_settings({}, adk_config=adk_config(runtime, AGENT))
        assert settings.max_content_length == expected


def test_a_controller_before_v1_1_fails_at_startup():
    # It sends the config in the environment and authenticates runtimes another way, so
    # the image must refuse to start, not run toolless with an in-memory store.
    env = {"KAGENT_CONFIG_JSON": json.dumps(adk_config(RUNTIME, AGENT))}
    with pytest.raises(ValueError, match="predates kagent v1.1.0"):
        load_settings(env)


def test_a_bare_agent_config_fails_at_startup():
    with pytest.raises(ValueError, match="v1.1.0 ADKConfig"):
        load_settings({}, adk_config={"model": {"model": "claude-sonnet-5-5"}, "http_tools": []})


def test_a_binding_that_needs_the_callers_token_fails_at_startup():
    tool = {**AGENT["http_tools"][0], "token_passthrough": True}
    config = adk_config(RUNTIME, {**AGENT, "http_tools": [tool]})
    with pytest.raises(ValueError, match="token passthrough"):
        load_settings({}, adk_config=config)


def test_local_defaults():
    settings = load_settings({})
    assert not settings.under_kagent
    assert (settings.agent_name, settings.namespace) == ("docs-checker", "kagent")
    assert settings.a2a_port == 80
    assert settings.recursion_limit == 80  # never LangGraph's 10007 default
    assert settings.node_models["intake"].model == "claude-haiku-5-5"
    assert settings.node_models["judge_escalate"].model == "claude-sonnet-5-5"
    assert settings.data_dir == "/data/docs-checker"
    assert settings.checkpoint_db == "/data/docs-checker/checkpoints.sqlite"


def test_node_models_are_overridable_by_literal_env():
    settings = load_settings(
        {"DOCS_CHECKER_JUDGE_MODEL": "claude-sonnet-5-5", "DOCS_CHECKER_JUDGE_EFFORT": "high"}
    )
    assert (settings.node_models["judge"].model, settings.node_models["judge"].effort) == (
        "claude-sonnet-5-5",
        "high",
    )


def test_an_unknown_rate_card_fails_at_startup_instead_of_pricing_silently():
    with pytest.raises(ValueError, match="unknown DOCS_CHECKER_RATE_CARD"):
        load_settings({"DOCS_CHECKER_RATE_CARD": "anthropic-1999-01-01"})


def test_the_repository_setting_must_be_owner_slash_name():
    assert load_settings({"DOCS_CHECKER_REPO": "arigsela/kubernetes"}).repo == "arigsela/kubernetes"
    with pytest.raises(ValueError, match="owner/name"):
        load_settings({"DOCS_CHECKER_REPO": "kubernetes"})


def test_a_model_outside_the_allowed_set_fails_at_startup():
    with pytest.raises(ValueError, match="DOCS_CHECKER_JUDGE_MODEL.*claude-opus-5-5"):
        load_settings({"DOCS_CHECKER_JUDGE_MODEL": "claude-opus-5-5"})


def test_search_is_off_unless_asked_for():
    assert fake_settings().search_enabled is False
    assert fake_settings({"DOCS_CHECKER_SEARCH": "true"}).search_enabled is True
    assert fake_settings({"DOCS_CHECKER_SEARCH": "0"}).search_enabled is False


def test_model_replay_is_off_by_default():
    assert load_settings({}).replay_dir == ""
    assert fake_settings().replay_dir == ""


def test_the_replay_dir_must_be_an_existing_directory(tmp_path):
    assert load_settings({"DOCS_CHECKER_REPLAY_DIR": str(tmp_path)}).replay_dir == str(tmp_path)
    with pytest.raises(ValueError, match="DOCS_CHECKER_REPLAY_DIR .* is not a directory"):
        load_settings({"DOCS_CHECKER_REPLAY_DIR": str(tmp_path / "absent")})


BEDROCK_ENV = {
    "DOCS_CHECKER_MODEL_PROVIDER": "bedrock",
    "AWS_REGION": "us-west-2",
    "DOCS_CHECKER_RATE_CARD": "bedrock-global-2026-10-19",
}


def test_bedrock_models_need_a_full_id_map():
    env = dict(
        BEDROCK_ENV,
        DOCS_CHECKER_BEDROCK_MODEL_IDS=json.dumps({"claude-haiku-5-5": "arn:haiku"}),
    )
    with pytest.raises(ValueError, match="claude-sonnet-5-5"):
        load_settings(env)


def test_bedrock_settings_parsed():
    ids = {"claude-haiku-5-5": "arn:haiku", "claude-sonnet-5-5": "arn:sonnet"}
    settings = load_settings(
        dict(
            BEDROCK_ENV,
            DOCS_CHECKER_BEDROCK_MODEL_IDS=json.dumps(ids),
            DOCS_CHECKER_BEDROCK_EFFORT="true",
        )
    )
    assert settings.model_provider == "bedrock"
    assert settings.bedrock_model_ids == ids
    assert settings.aws_region == "us-west-2"
    assert settings.bedrock_effort is True
    assert load_settings({}).model_provider == "anthropic"


def test_unknown_model_provider_is_refused():
    with pytest.raises(ValueError, match="DOCS_CHECKER_MODEL_PROVIDER"):
        load_settings({"DOCS_CHECKER_MODEL_PROVIDER": "openai"})


AGENTCORE_ENV = {
    "DOCS_CHECKER_RUNTIME": "agentcore",
    "DOCS_CHECKER_MCP_URL": "https://gw.example/mcp",
    "AWS_REGION": "us-west-2",
}


def test_agentcore_runtime_defaults():
    settings = load_settings(AGENTCORE_ENV)
    assert settings.runtime == "agentcore"
    assert settings.a2a_port == 9000
    assert settings.data_dir == "/mnt/workspace/docs-checker"
    assert settings.checkpoint_db == "/mnt/workspace/docs-checker/checkpoints.sqlite"
    assert settings.sqlite_nolock is True
    assert settings.under_kagent is False
    [server] = settings.mcp_servers
    assert (server.name, server.url, server.headers) == ("github", "https://gw.example/mcp", {})
    assert set(server.tools) == {"get_file_contents", "search_code", "list_commits", "get_commit"}


def test_agentcore_ignores_kagent_config():
    env = dict(AGENTCORE_ENV, KAGENT_BOOTSTRAP_JSON="{}")
    settings = load_settings(env)
    assert settings.a2a_port == 9000
    assert [s.name for s in settings.mcp_servers] == ["github"]


def test_agentcore_requires_mcp_url_and_region():
    with pytest.raises(ValueError, match="DOCS_CHECKER_MCP_URL"):
        load_settings({"DOCS_CHECKER_RUNTIME": "agentcore", "AWS_REGION": "us-west-2"})
    with pytest.raises(ValueError, match="AWS_REGION"):
        load_settings({k: v for k, v in AGENTCORE_ENV.items() if k != "AWS_REGION"})


def test_runtime_default_follows_kagent_config():
    assert load_settings({}).runtime == "local"
    assert load_settings({}).sqlite_nolock is False
    with pytest.raises(ValueError, match="DOCS_CHECKER_RUNTIME"):
        load_settings({"DOCS_CHECKER_RUNTIME": "lambda"})
