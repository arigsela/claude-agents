"""agents.sh spawn against a private tmux server, with AGENT_CMD=echo so no Claude starts."""
import os
import subprocess

from conftest import SCRIPTS


def spawn(t, name, *extra):
    pane = t.run("display", "-p", "-t", "t", "#{pane_id}").strip()
    env = {**t.env, "ORCH_PANE": pane, "AGENT_CMD": "echo"}
    r = subprocess.run(["bash", str(SCRIPTS / "agents.sh"), "spawn", name, "/tmp", *extra],
                       env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r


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
