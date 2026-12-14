"""What a conversation has scheduled: sleeping commands from the processes, the rest from the transcript."""
import json
import time
from datetime import datetime

from board.schedule import (Proc, ScheduleCache, cron_next, parse_ps, sleep_seconds, waiting_commands)

NOW = 1_800_000_000.0
CMD = "t=$(date +%s); sleep $((t-n)); bash run.sh 'a b'"
WRAP = "/bin/zsh -c source snap.sh && eval '" + CMD.replace("'", "'\\''") + "' < /dev/null"


def stamp(epoch: float) -> str:
    return datetime.fromtimestamp(epoch).astimezone().isoformat()


def assistant(at: float, *uses) -> str:
    content = [{"type": "tool_use", "id": i, "name": n, "input": inp} for i, n, inp in uses]
    return json.dumps({"type": "assistant", "timestamp": stamp(at), "message": {"content": content}})


def result(at: float, use_id: str, text: str) -> str:
    content = [{"type": "tool_result", "tool_use_id": use_id, "content": text}]
    return json.dumps({"type": "user", "timestamp": stamp(at), "message": {"content": content}})


def cache(procs, now=NOW) -> ScheduleCache:
    return ScheduleCache(procs=lambda: procs, clock=lambda: 0.0, wall=lambda: now)


def test_parse_ps_and_sleep_lengths():
    text = ("  100     1 03-02:10:05 claude -n orch\n"
            "  200   100       07:24 /bin/zsh -c eval 'sleep 9'\n"
            "  201   200       00:09 sleep 689\n"
            "garbage line\n"
            "  300     1          ?? broken etime\n")
    assert parse_ps(text) == [Proc(100, 1, 3 * 86400 + 2 * 3600 + 605, "claude -n orch"),
                              Proc(200, 100, 444, "/bin/zsh -c eval 'sleep 9'"), Proc(201, 200, 9, "sleep 689")]
    assert sleep_seconds("sleep 689") == 689 and sleep_seconds("/bin/sleep 5m") == 300
    assert sleep_seconds("sleep 1h 30m") == 5400 and sleep_seconds("sleep 0.5") == 0.5
    for other in ("sleep", "sleeper 60", "bash -c sleep 60", "sleep infinity", "sleep 60 &"):
        assert sleep_seconds(other) is None, other


def test_waiting_commands_are_sleeps_under_the_conversation_only():
    procs = [Proc(100, 1, 9000, "claude"),
             Proc(200, 100, 500, WRAP), Proc(201, 200, 100, "sleep 700"),            # due in 600 s
             Proc(210, 100, 50, "zsh -c eval 'x'"), Proc(211, 210, 50, "bash x.sh"),
             Proc(212, 211, 10, "sleep 3600"),                                       # two levels down
             Proc(220, 100, 50, "zsh -c eval 'loop'"), Proc(221, 220, 5, "sleep 30"),  # a polling loop
             Proc(230, 100, 900, "zsh -c eval 'old'"), Proc(231, 230, 800, "sleep 700"),  # already over
             Proc(240, 100, 10, "sleep 500"),                                        # no command around it
             Proc(300, 1, 9000, "claude"), Proc(301, 300, 10, "zsh -c eval 'y'"), Proc(302, 301, 10, "sleep 900")]
    assert waiting_commands(procs, 100, NOW) == [(int(NOW) + 600, WRAP), (int(NOW) + 3590, "zsh -c eval 'x'")]
    assert waiting_commands(procs, 300, NOW) == [(int(NOW) + 890, "zsh -c eval 'y'")]
    assert waiting_commands(procs, 999, NOW) == []


def test_cron_next_reads_five_fields_in_local_time():
    base = datetime(2026, 12, 14, 9, 30, 20).timestamp()  # a Monday
    at = lambda *a: int(datetime(*a).timestamp())          # noqa: E731
    assert cron_next("*/5 * * * *", base) == at(2026, 12, 14, 9, 35)
    assert cron_next("30 9 * * *", base) == at(2026, 12, 15, 9, 30)        # this minute has begun: tomorrow
    assert cron_next("57 23 15 12 *", base) == at(2026, 12, 15, 23, 57)
    assert cron_next("0 9 * * 1-5", base) == at(2026, 12, 15, 9, 0)
    assert cron_next("0 9 * * 0", base) == cron_next("0 9 * * 7", base) == at(2026, 12, 20, 9, 0)
    assert cron_next("0 9 16 * 5", base) == at(2026, 12, 16, 9, 0)         # day of month or weekday, as cron does
    assert cron_next("7,37 10-11 * * *", base) == at(2026, 12, 14, 10, 7)
    assert cron_next("0 0 1 6 *", base) is None                            # past the horizon
    for bad in ("* * * *", "60 * * * *", "*/0 * * * *", "a b c d e", "5-1 * * * *", ""):
        assert cron_next(bad, base) is None, bad


def test_timers_name_a_waiting_command_from_the_transcript(tmp_path):
    path = tmp_path / "t.jsonl"
    path.write_text("\n".join([
        '{"type":"api-request-blob","message":{"content":[{"type":"tool_use","name":"Bash","input":'
        '{"run_in_background":true,"command":"sleep 5","description":"from a request copy"}}]}}',
        assistant(NOW - 500, ("u1", "Bash", {"command": CMD, "run_in_background": True,
                                              "description": "At 14:47Z  dispatch the\nlog check " + "x" * 200})),
        assistant(NOW - 400, ("u2", "Bash", {"command": "sleep 900; echo hi", "description": "not in background"})),
        "not json run_in_background",
    ]) + "\n")
    procs = [Proc(100, 1, 9000, "claude"), Proc(200, 100, 500, WRAP), Proc(201, 200, 100, "sleep 700"),
             Proc(210, 100, 50, "/bin/zsh -c eval 'sleep 300; other'"), Proc(211, 210, 50, "sleep 300"),
             Proc(220, 100, 50, "npm exec some-server"), Proc(221, 220, 50, "sleep 300")]
    c = cache(procs)
    got = c.timers(100, path)
    assert [(t["due"], t["kind"], t["repeats"]) for t in got] == [(int(NOW) + 250, "command", False),
                                                                   (int(NOW) + 600, "command", False)]
    assert got[0]["label"] == "Background command"       # a command the transcript does not name
    assert got[1]["label"].startswith("At 14:47Z dispatch the log check xxx") and len(got[1]["label"]) == 120
    assert got[1]["label"].endswith("…")
    assert c.timers(999, path) == [] and c.timers(100, None)[0]["label"] == "Background command"
    assert c.timers(100, tmp_path / "none.jsonl")[0]["label"] == "Background command"


def test_wakeups_and_cron_jobs_last_as_long_as_the_process_that_set_them(tmp_path):
    path = tmp_path / "t.jsonl"
    lines = [
        assistant(NOW - 5000, ("w0", "ScheduleWakeup", {"delaySeconds": 99999, "reason": "from an earlier run"})),
        assistant(NOW - 5000, ("c0", "CronCreate", {"cron": "* * * * *", "prompt": "from an earlier run"})),
        assistant(NOW - 300, ("w1", "ScheduleWakeup", {"delaySeconds": 1200, "reason": "watching the CI run",
                                                        "prompt": "/loop check"})),
        assistant(NOW - 200, ("c1", "CronCreate", {"cron": "*/5 * * * *", "prompt": "check the deploy\nand say"}),
                  ("c2", "CronCreate", {"cron": "*/7 * * * *", "prompt": "deleted later", "recurring": True}),
                  ("c3", "CronCreate", {"cron": "bad", "prompt": "malformed"})),
        result(NOW - 199, "c2", "Scheduled recurring task ab12cd34 (*/7 * * * *). Next run: soon."),
    ]
    path.write_text("\n".join(lines) + "\n")
    procs = [Proc(100, 1, 1000, "claude")]  # started 1000 s ago: the two records from 5000 s ago are not its own
    c = cache(procs)
    got = c.timers(100, path)
    assert [(t["kind"], t["label"], t["repeats"]) for t in got] == [
        ("cron", "check the deploy and say", True), ("cron", "deleted later", True),
        ("wakeup", "watching the CI run", False)]
    assert got[2]["due"] == int(NOW - 300 + 1200) and all(t["due"] > NOW for t in got)
    with open(path, "a") as f:  # only what was appended is read
        f.write(assistant(NOW - 50, ("d1", "CronDelete", {"id": "ab12cd34"})) + "\n")
        f.write(assistant(NOW - 40, ("w2", "ScheduleWakeup", {"stop": True})) + "\n")
        f.write(assistant(NOW - 30, ("c4", "CronCreate", {"cron": "0 0 1 1 *", "prompt": "one-shot, far off",
                                                           "recurring": False})))  # no newline yet: not read
    assert [(t["kind"], t["label"]) for t in c.timers(100, path)] == [("cron", "check the deploy and say")]
    assert cache([Proc(100, 1, 10, "claude")]).timers(100, path) == []  # a resumed session: a new process


def test_one_shot_cron_shows_until_it_has_run(tmp_path):
    path = tmp_path / "t.jsonl"
    made = datetime(2026, 12, 14, 9, 0, 0).timestamp()
    path.write_text(assistant(made, ("c1", "CronCreate", {"cron": "30 9 14 12 *", "prompt": "remind me",
                                                           "recurring": False})) + "\n")
    procs = [Proc(100, 1, 86400, "claude")]
    due = int(datetime(2026, 12, 14, 9, 30).timestamp())
    assert cache(procs, now=made + 600).timers(100, path) == [
        {"due": due, "label": "remind me", "kind": "cron", "repeats": False}]
    assert cache(procs, now=due + 61).timers(100, path) == []  # it ran: it is not due again next year


def test_process_list_is_reused_within_a_poll():
    calls, clock = [], [0.0]

    def procs():
        calls.append(1)
        return [Proc(100, 1, 100, "claude")]
    c = ScheduleCache(procs=procs, clock=lambda: clock[0], wall=time.time)
    c.timers(100, None), c.timers(100, None)
    assert len(calls) == 1
    clock[0] = 6.0
    c.timers(100, None)
    assert len(calls) == 2
