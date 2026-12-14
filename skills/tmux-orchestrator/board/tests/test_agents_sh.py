"""agents.sh spawn against a private tmux server, with AGENT_CMD=echo so no Claude starts."""
import json
import os
import subprocess

from conftest import SCRIPTS


def agents(t, *args, env=None, ok=True):
    """Run agents.sh as the orchestrator in session t. env replaces AGENT_CMD=echo (a value of None removes a key)."""
    pane = t.run("display", "-p", "-t", "t", "#{pane_id}").strip()
    full = {**t.env, "ORCH_PANE": pane, **({"AGENT_CMD": "echo"} if env is None else env)}
    full = {k: v for k, v in full.items() if v is not None}
    r = subprocess.run(["bash", str(SCRIPTS / "agents.sh"), *args], env=full, capture_output=True, text=True)
    assert (r.returncode == 0) is ok, r.stdout + r.stderr
    return r


def spawn(t, name, *extra, env=None):
    return agents(t, "spawn", name, "/tmp", *extra, env=env)


def pane_field(t, name, fmt):
    for line in t.run("list-panes", "-s", "-t", "t", "-F", "#{@agent}\t" + fmt).splitlines():
        agent, _, value = line.partition("\t")
        if agent == name:
            return value
    raise AssertionError(f"no pane for {name}")


def started(t, name):
    """The command tmux started the pane with (tmux prints it in double quotes)."""
    return pane_field(t, name, "#{pane_start_command}").strip('"')


def profile_env(tmp_path, entry):
    """Environment of an orchestrator started from another profile, listed in profiles.json as entry."""
    home = tmp_path / "other-profile"
    home.mkdir()
    (tmp_path / "profiles.json").write_text(json.dumps([{"name": "other", "home": str(home), **entry}]))
    return {"CLAUDE_CONFIG_DIR": str(home), "BOARD_STATE_DIR": str(tmp_path), "AGENT_CMD": None, "AGENT_MODEL": None}


def prompt_of(t, name):
    for line in t.run("list-panes", "-s", "-t", "t", "-F", "#{@agent}\t#{@prompt}").splitlines():
        agent, _, prompt = line.partition("\t")
        if agent == name:
            return prompt
    raise AssertionError(f"no pane for {name}")


def test_spawn_prompt_is_prefixed(isolated_tmux):
    spawn(isolated_tmux, "a1")
    assert prompt_of(isolated_tmux, "a1").startswith("Orchestrator: Read HANDOVER.md")


def test_custom_prompt_gets_prefix(isolated_tmux):
    spawn(isolated_tmux, "a3", "--prompt", "do X")
    assert prompt_of(isolated_tmux, "a3") == "Orchestrator: do X"


def test_custom_prompt_prefixed_once(isolated_tmux):
    spawn(isolated_tmux, "a2", "--prompt", "Orchestrator: do X")
    assert prompt_of(isolated_tmux, "a2") == "Orchestrator: do X"


def test_agents_default_to_opus_and_model_flag_picks_another(isolated_tmux):
    out = spawn(isolated_tmux, "m1").stdout
    assert "model opus" in out
    assert pane_field(isolated_tmux, "m1", "#{@model}") == "opus"
    assert started(isolated_tmux, "m1").startswith("echo --model opus -n t-m1 ")
    spawn(isolated_tmux, "m2", "--model", "sonnet")
    assert pane_field(isolated_tmux, "m2", "#{@model}") == "sonnet"
    assert " --model sonnet -n t-m2 " in started(isolated_tmux, "m2")
    spawn(isolated_tmux, "m3", env={"AGENT_CMD": "echo", "AGENT_MODEL": "fable"})
    assert pane_field(isolated_tmux, "m3", "#{@model}") == "fable"
    status = agents(isolated_tmux, "status").stdout
    assert "MODEL" in status.splitlines()[0]
    assert {ln.split()[0]: ln.split()[4] for ln in status.splitlines()[1:]} == {
        "m1": "opus", "m2": "sonnet", "m3": "fable"}
    for bad in ("--prompt", "two words", "x;rm"):
        r = agents(isolated_tmux, "spawn", "m4", "/tmp", "--model", bad, ok=False)
        assert "not a model name" in r.stderr
    assert agents(isolated_tmux, "spawn", "m4", "/tmp", "--model", ok=False).stderr.count("--model needs a name") == 1


def test_agents_of_another_profile_use_its_command_and_model(isolated_tmux, tmp_path):
    env = profile_env(tmp_path, {"claude_cmd": "/bin/echo", "agent_model": "sonnet"})
    assert "agents start with: /bin/echo --model sonnet" in agents(isolated_tmux, "doctor", env=env).stdout
    spawn(isolated_tmux, "p1", env=env)
    assert pane_field(isolated_tmux, "p1", "#{@cmd}") == "/bin/echo"   # the same account as its orchestrator
    assert pane_field(isolated_tmux, "p1", "#{@model}") == "sonnet"
    spawn(isolated_tmux, "p2", "--model", "opus", env=env)     # the flag still wins
    assert started(isolated_tmux, "p2").startswith("/bin/echo --model opus -n t-p2 ")


def test_profile_without_agent_model_or_entry_keeps_the_account(isolated_tmux, tmp_path):
    env = profile_env(tmp_path, {"claude_cmd": "/bin/echo"})
    assert "agents start with: /bin/echo --model opus" in agents(isolated_tmux, "doctor", env=env).stdout
    env["CLAUDE_CONFIG_DIR"] = str(tmp_path / "unlisted")   # a profile the file does not name
    line = next(ln for ln in agents(isolated_tmux, "doctor", env=env).stdout.splitlines() if "agents start" in ln)
    assert f"env CLAUDE_CONFIG_DIR={tmp_path / 'unlisted'} claude --model opus" in line
    env["CLAUDE_CONFIG_DIR"] = None                          # the default profile
    assert "agents start with: claude --model opus" in agents(isolated_tmux, "doctor", env=env).stdout


def test_restart_keeps_the_model(isolated_tmux):
    spawn(isolated_tmux, "r1", "--model", "sonnet")   # echo exits at once: the pane is dead, as after a crash
    agents(isolated_tmux, "restart", "r1")
    assert started(isolated_tmux, "r1") == "echo --model sonnet --continue"
    agents(isolated_tmux, "restart", "r1", "--fresh")
    assert started(isolated_tmux, "r1").startswith("echo --model sonnet -n t-r1 ")
    isolated_tmux.run("set", "-pu", "-t", pane_field(isolated_tmux, "r1", "#{pane_id}"), "@model")
    agents(isolated_tmux, "restart", "r1")            # a pane from before spawn recorded a model: no flag, as it began
    assert started(isolated_tmux, "r1") == "echo --continue"
