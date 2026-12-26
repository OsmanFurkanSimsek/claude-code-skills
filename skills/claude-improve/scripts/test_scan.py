"""Tests for scan.py's export count, Stop-block count, --until, raw counts and the "still needed?" counts
(main model per session, catches per registered hook, sessions naming each rule file).
Run: python -m pytest --import-mode=importlib -p no:cacheprovider test_scan.py"""
import importlib.util, json, os, subprocess, sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("scan_under_test", os.path.join(HERE, "scan.py"))
scan = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scan)


@pytest.mark.parametrize("cmd,names", [
    ("export FOO=1", ["FOO"]),
    ("cd x && export FOO=1 && run", ["FOO"]),
    ("a; export FOO=1; b", ["FOO"]),
    ("a || export FOO=1", ["FOO"]),
    ("a | export FOO=1", ["FOO"]),
    ("(export FOO=1; run)", ["FOO"]),
    ("a\n  export FOO=1\nb", ["FOO"]),
    ("if t; then export FOO=1; fi", ["FOO"]),
    ("for i in 1; do export FOO=$i; done", ["FOO"]),
    ("if t; then :; else export FOO=1; fi", ["FOO"]),
    ("grep -q '^export PATH=' f", []),               # reads a file: no export (2026-10-09 false positives)
    ('grep -c "^export PATH=" f', []),
    ("grep -m1 -o \"^export PATH=.*\" f", []),
    ("echo export FOO=1", []),                       # an argument, not a command
    ("export FOO", []),                              # no value set
])
def test_export_only_at_a_command_position(cmd, names):
    assert scan.EXPORT_AT_COMMAND.findall(cmd) == names


FAKE = "Be" + "arer " + "a1b2c3d4e5" * 4                 # built here so no token shape sits in the file
UP = "https://api.notion.com/v1/mcp/file_uploads/" + "-".join(["a" * 8, "b" * 4, "c" * 4, "d" * 4, "e" * 12]) + "/send"


@pytest.mark.parametrize("cmd,upload_only", [
    (f'curl -s -X POST "{UP}" -H "authorization: {FAKE}" -F "file=@a.png"', True),   # the 11-15 / 11-20 shape
    (f'curl -s -X POST "https://api.example.com/x" -H "authorization: {FAKE}"', False),  # another host still counts
    (f'curl "{UP}" -H "authorization: {FAKE}"; export api_key=' + "z9" * 8, False),     # a second secret still counts
    ("curl " + UP, False),                                                           # no secret at all
])
def test_notion_one_upload_header_is_not_a_secret(cmd, upload_only):
    assert bool(scan.SECRET.search(cmd)) or not upload_only
    assert scan.is_upload_header_only(cmd) == upload_only


@pytest.mark.parametrize("cmd,hit", [
    ('curl -H "api' + '-key: fake-key-123" https://x', False),     # 11-24: a made-up probe key
    ("export api_key=dummy_value_42", False),
    ('curl -H "api' + '-key: ' + "q7" * 8 + '" https://x', True),  # a real-looking value still counts
    ("export api_key=fake" + "q7" * 8 + "x;", False),               # starts with fake, ends at a separator
    ("export api_key=" + "q7" * 6 + "fake1", True),                 # "fake" inside, not at the start
])
def test_made_up_test_values_are_not_secrets(cmd, hit):
    assert bool(scan.SECRET.search(cmd)) == hit


def line(**o):
    return json.dumps(o)


def tool(ts, mid, name, inp):
    return line(type="assistant", timestamp=ts, cwd="/work/proj",
                message={"id": mid, "model": "m", "usage": {"input_tokens": 1000},
                         "content": [{"type": "tool_use", "id": "t" + mid, "name": name, "input": inp}]})


def stop_block(ts):
    return line(type="attachment", timestamp=ts, cwd="/work/proj",
                attachment={"type": "hook_blocking_error", "hookName": "Stop", "hookEvent": "Stop",
                            "blockingError": {"blockingError": "PROJECT.md was NOT updated after these project "
                                                               "edits:\n - notes/a.md"}})


@pytest.fixture
def projects(tmp_path):
    d = tmp_path / "projects" / "-work-proj"
    d.mkdir(parents=True)
    rows = [
        line(type="attachment", timestamp="2026-10-09T10:00:00Z", cwd="/work/proj",
             attachment={"type": "hook_success", "hookName": "SessionStart:startup", "content": "hi"}),
        tool("2026-10-09T10:00:05Z", "1", "Bash", {"command": "grep -q '^export PATH=' f && export FOO=1"}),
        stop_block("2026-10-09T10:01:00Z"),
        tool("2026-10-09T10:02:00Z", "2", "Edit", {"file_path": "C:\\work\\proj\\PROJECT.md"}),
        stop_block("2026-10-09T10:03:00Z"),
        tool("2026-10-09T12:00:00Z", "3", "Write", {"file_path": "/work/proj/PROJECT.md"}),
    ]
    (d / "s1.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")
    (tmp_path / "addons").mkdir()
    return tmp_path


def run_scan(tmp, *extra):
    out, js = tmp / "scan.md", tmp / "scan.json"
    # settings and rules from the test folder (none unless a test writes them), never the real ones
    subprocess.run([sys.executable, os.path.join(HERE, "scan.py"), "--since", "2026-10-09 09:00",
                    "--projects-dir", str(tmp / "projects"), "--private-dir", str(tmp / "addons"),
                    "--settings", str(tmp / "settings.json"), "--rules-dir", str(tmp / "rules"),
                    "--out", str(out), "--json", str(js), *extra], check=True, capture_output=True)
    return out.read_text(encoding="utf-8"), json.loads(js.read_text(encoding="utf-8"))


def test_stop_blocks_and_reconciles(projects):
    md, m = run_scan(projects)
    assert m["hook.stop.project_md.blocks"] == 2 and m["hook.stop.project_md.reconciled"] == 2
    assert 'Stop blocks "PROJECT.md was NOT updated": 2, followed by an Edit/Write (or a shell write) of a PROJECT.md' in md
    assert m["bash.export.FOO.count"] == 1 and "bash.export.PATH.per_week" not in m
    assert m["sessions.startup"] == 1 and m["sessions.count"] == 1


def test_gateway_sessions_are_shown_apart(projects):
    # s1 is a plain session. s2 carries the start line of the hook; s3 only the gateway's reply ids
    # (its start is before the window) plus two API errors; a transcript that only TALKS about msg_vrtx_ is not one.
    d = projects / "projects" / "-work-proj"
    gw_start = line(type="attachment", timestamp="2026-10-09T10:00:00Z", cwd="/work/gwproj",
                    attachment={"type": "hook_additional_context", "hookName": "SessionStart:startup",
                                "content": "my-wrapper session (ACME gateway): an API key, not the subscription."})

    def reply(ts, mid, text="ok", **extra):
        return line(type="assistant", timestamp=ts, cwd="/work/gwproj",
                    message={"id": mid, "model": "claude-opus-5-5", "usage": {"input_tokens": 1000},
                             "content": [{"type": "text", "text": text}]}, **extra)

    (d / "s2.jsonl").write_text("\n".join([gw_start, reply("2026-10-09T10:00:05Z", "msg_01plain")]) + "\n", encoding="utf-8")
    (d / "s3.jsonl").write_text("\n".join([
        line(type="attachment", timestamp="2026-10-08T10:00:00Z", cwd="/work/gwproj",
             attachment={"type": "hook_additional_context", "hookName": "SessionStart:startup", "content": "hi"}),
        reply("2026-10-09T11:00:00Z", "msg_vrtx_01a"), reply("2026-10-09T11:00:00Z", "msg_vrtx_01a"),
        reply("2026-10-09T11:01:00Z", "msg_vrtx_01b"),
        reply("2026-10-09T11:02:00Z", "e1", "API Error: 429 cost_quota_exceeded", isApiErrorMessage=True, error="rate_limit"),
        reply("2026-10-09T11:03:00Z", "e2", "API Error: 429 cost_quota_exceeded", isApiErrorMessage=True, error="rate_limit"),
        reply("2026-10-09T11:04:00Z", "e3", "API Error: 403 forbidden", isApiErrorMessage=True),
    ]) + "\n", encoding="utf-8")
    (d / "s4.jsonl").write_text(reply("2026-10-09T12:00:00Z", "msg_01talk", 'the probe printed "id":"msg_vrtx_011C"') + "\n",
                                encoding="utf-8")
    md, m = run_scan(projects)
    assert m["sessions"] == 4 and m["sessions.gateway"] == 2 and m["sessions.gateway.api_errors"] == 3
    assert "- Gateway sessions (API key through an LLM gateway): 2 of 4 (gwproj 2); replies through the gateway: 2;" in md
    assert "API errors in them: 403 x1, 429 x2" in md


def test_no_gateway_session_says_zero(projects):
    md, m = run_scan(projects)
    assert m["sessions.gateway"] == 0 and "- Gateway sessions (API key through an LLM gateway): 0 of 1" in md


def test_usage_limit_hits_main_and_helper(tmp_path):
    # 2026-12-01: the scan said "no usage-limit hit" while 11-29 92f14be5 and e108c9d7 lost helpers to the 5-hour limit
    d = tmp_path / "projects" / "-work-proj"
    d.mkdir(parents=True)
    (tmp_path / "addons").mkdir()
    limit = "You've hit your 5-hour limit · resets 2pm (Europe/Copenhagen)"
    rows = [
        tool("2026-10-09T10:00:00Z", "1", "Agent", {"subagent_type": "helper-xhigh", "prompt": "x"}),
        line(type="user", timestamp="2026-10-09T10:05:00Z", cwd="/work/proj",
             message={"content": [{"type": "tool_result", "tool_use_id": "t1", "is_error": True,
                                   "content": "Agent terminated early due to an API error: " + limit}]}),
        tool("2026-10-09T10:06:00Z", "2", "Read", {"file_path": "/work/proj/notes.md"}),
        line(type="user", timestamp="2026-10-09T10:06:05Z", cwd="/work/proj",   # a file that only quotes it
             message={"content": [{"type": "tool_result", "tool_use_id": "t2", "content": "log: " + limit}]}),
        line(type="assistant", timestamp="2026-10-09T10:07:00Z", cwd="/work/proj",
             message={"id": "3", "model": "<synthetic>", "content": [{"type": "text", "text": limit}]}),
        line(type="assistant", timestamp="2026-10-09T10:08:00Z", cwd="/work/proj",   # Claude talking about it
             message={"id": "4", "model": "m", "content": [{"type": "text", "text": "Earlier: " + limit}]}),
        line(type="user", timestamp="2026-10-09T10:09:00Z", cwd="/work/proj",   # a background helper's notification
             message={"content": "<task-notification><status>failed</status><summary>failed: Agent terminated "
                                 "early due to an API error: " + limit + "</summary></task-notification>"}),
        line(type="user", timestamp="2026-10-09T10:10:00Z", cwd="/work/proj",   # the same, as a text block
             message={"content": [{"type": "text", "text": "<task-notification>failed: " + limit + "</task-notification>"}]}),
        line(type="user", timestamp="2026-10-09T10:11:00Z", cwd="/work/proj",   # the owner quoting it is no hit
             message={"content": "Why did it say " + limit + "?"}),
    ]
    (d / "s1.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")
    md, m = run_scan(tmp_path)
    assert m["limits.usage_hits.count"] == 4
    assert "main-session replies 1, helper runs cut off 3" in md


def test_until_stops_the_window_and_counts_stay_raw(projects):
    md, m = run_scan(projects, "--until", "2026-10-09 11:00")
    assert m["window.start"] == "2026-10-09 09:00" and m["window.end"] == "2026-10-09 11:00"
    assert "to 2026-10-09 11:00 UTC" in md
    # the second block's reconcile (12:00) lies after --until, so it is listed as not followed
    assert m["hook.stop.project_md.blocks"] == 2 and m["hook.stop.project_md.reconciled"] == 1
    assert "not followed:" in md
    assert m["bash.calls.count"] == 1 and m["bash.calls.per_week"] == round(1 * 7 / (2 / 24), 2)
    assert "bash.calls.count" not in md               # raw counts live in the --json file only


def test_a_transcript_removed_during_the_scan_is_skipped(projects, monkeypatch):
    # 2026-10-18: an /insights run removed its own transcript after the listing, and the all-time skill count crashed
    real, gone = scan.glob.glob, str(projects / "projects" / "-work-proj" / "gone.jsonl")
    listing = os.path.join(str(projects / "projects"), "*", "*.jsonl")
    monkeypatch.setattr(scan.glob, "glob", lambda p, *a, **k: real(p, *a, **k) + ([gone] if p == listing else []))
    js = projects / "scan.json"
    monkeypatch.setattr(sys, "argv", ["scan.py", "--since", "2026-10-09 09:00", "--projects-dir", str(projects / "projects"),
                                      "--private-dir", str(projects / "addons"), "--out", str(projects / "scan.md"),
                                      "--json", str(js)])
    scan.main()
    assert json.loads(js.read_text(encoding="utf-8"))["sessions.count"] == 1


def user(ts, text):
    return line(type="user", timestamp=ts, cwd="/work/proj", message={"role": "user", "content": text})


def test_owner_time_asks_voice_corrections_and_missing_tools_are_counted(projects):
    d = projects / "projects" / "-work-proj"
    rows = [
        user("2026-10-09T10:10:00Z", "How far are you? How long will it take?"),     # one message, one ask
        user("2026-10-09T10:11:00Z", "are you still working on it"),
        user("2026-10-09T10:12:00Z", "That's wrong, it does not sound like me"),        # correction about voice
        user("2026-10-09T10:13:00Z", "you forgot the second table"),                     # correction, not voice
        user("2026-10-09T10:14:00Z", "<command-name>/clear</command-name> how far are you"),   # a command: no ask
        user("2026-10-09T10:14:30Z", "Are you still active, or is it waiting for something?"),  # missed until 10-20
        tool("2026-10-09T10:15:00Z", "9", "Gone", {}),
        line(type="user", timestamp="2026-10-09T10:15:01Z", cwd="/work/proj",
             message={"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t9", "is_error": True,
                      "content": "<tool_use_error>Error: No such tool available: Gone</tool_use_error>"}]}),
    ]
    with open(d / "s1.jsonl", "a", encoding="utf-8") as fh:
        fh.write("\n".join(rows) + "\n")
    md, m = run_scan(projects)
    assert m["owner.time_asks.count"] == 3
    assert m["owner.corrections.count"] == 2 and m["owner.corrections.voice.count"] == 1
    assert m["tool.err.no_such_tool.count"] == 1
    assert "Owner asks about the time left: 3. Calls to a tool that does not exist: 1" in md


def test_new_owner_keys_are_zero_when_nothing_matches(projects):
    _, m = run_scan(projects)
    for k in ("owner.time_asks", "owner.corrections", "owner.corrections.voice", "tool.err.no_such_tool",
              "reply.continue_ask_under_28pct"):
        assert m[k + ".count"] == 0 and m[k + ".per_week"] == 0


def test_unused_installed_skills_are_zero_in_json_only(projects):
    md, m = run_scan(projects)
    sk = os.path.join(scan.CLAUDE, "skills")
    names = [d for d in os.listdir(sk) if os.path.isfile(os.path.join(sk, d, "SKILL.md"))] if os.path.isdir(sk) else []
    for n in names:                       # the fixture calls no skill: each installed one is written as 0
        assert m["skill.calls." + n + ".count"] == 0 and m["skill.calls." + n + ".per_week"] == 0
        assert '"skill.calls.' + n + '.per_week"' not in md          # scan.md's metrics block stays as it was


def test_known_quirks_are_explained_in_place(projects):
    md, _ = run_scan(projects)                      # the fixture has no cost-state line: its cost is unknown
    assert "1 session(s) have no cost record in the transcript yet (shown as $0), so this is a lower bound" in md
    assert "(? = no SessionStart" not in md         # its SessionStart (10:00) is inside the window
    md2, _ = run_scan(projects, "--since", "2026-10-09 10:01")
    assert "Sessions by start source: ? 1 (? = no SessionStart record inside the window: the session started " \
           "before it)" in md2


def test_big_read_names_its_file(projects):
    d = projects / "projects" / "-work-proj"
    rows = [tool("2026-10-09T10:20:00Z", "8", "Read", {"file_path": "C:\\work\\proj\\notes\\big-file.md"}),
            line(type="user", timestamp="2026-10-09T10:20:01Z", cwd="/work/proj",
                 message={"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t8",
                                                       "content": "x" * 30000}]})]
    with open(d / "s1.jsonl", "a", encoding="utf-8") as fh:
        fh.write("\n".join(rows) + "\n")
    md, _ = run_scan(projects)
    assert "  - 30K Read (" in md and "): big-file.md [s1 10-09 10:20]" in md


def test_time_left_and_time_estimate_count_as_time_asks(projects):
    d = projects / "projects" / "-work-proj"
    rows = [user("2026-10-09T10:30:00Z", "how long time left?"),               # missed before 2026-10-09
            user("2026-10-09T10:31:00Z", "What is your final time estimate?"),
            user("2026-10-09T10:32:00Z", "the time table is fine"),               # no ask
            user("2026-10-09T10:33:00Z", "are you done working?"),               # missed until 10-21
            user("2026-10-09T10:34:00Z", "are you finished?"),
            user("2026-10-09T10:35:00Z", "are you doneness-checking it"),        # no ask
            user("2026-10-09T10:36:00Z", "are you working?"),                    # missed until 10-22
            user("2026-10-09T10:37:00Z", "are you workingmen")]                  # no ask
    with open(d / "s1.jsonl", "a", encoding="utf-8") as fh:
        fh.write("\n".join(rows) + "\n")
    _, m = run_scan(projects)
    assert m["owner.time_asks.count"] == 5


def test_a_message_typed_while_claude_works_counts_as_a_time_ask(projects):
    # Missed until 2026-10-23: a mid-turn message is only a queued_command attachment (07241fec).
    d = projects / "projects" / "-work-proj"
    def queued(ts, text, kind="human"):
        return line(type="attachment", timestamp=ts, cwd="/work/proj", attachment={
            "type": "queued_command", "prompt": text, "commandMode": "prompt", "origin": {"kind": kind}})
    rows = [queued("2026-10-09T10:40:00Z", "How is it going?  \nI didn't get any update from you for a long time."),
            queued("2026-10-09T10:41:00Z", "are you working?", kind="task-notification")]   # not his
    with open(d / "s1.jsonl", "a", encoding="utf-8") as fh:
        fh.write("\n".join(rows) + "\n")
    _, m = run_scan(projects)
    assert m["owner.time_asks.count"] == 1


# ---- ledger CI-43: final replies that ask for "continue" under 28% (rules shared with the review-gate hook) ----
def say(ts, mid, text, tokens, entry="cli"):
    return line(type="assistant", timestamp=ts, cwd="/work/proj", entrypoint=entry,
                message={"id": mid, "model": "m", "content": [{"type": "text", "text": text}],
                         "usage": {"input_tokens": 5, "cache_read_input_tokens": tokens - 5}})


def end_turn(ts):
    return line(type="system", subtype="turn_duration", timestamp=ts, cwd="/work/proj", durationMs=1000)


def steps_reply(last):
    return "## Summary\nB1 is built.\n\n## What you should do\n\n" + last + "\n"


ASK = steps_reply("Nothing to do now. Next, when you type `continue`, I start B2 (tickets and reviews).")


def test_continue_asks_under_28pct_are_counted_on_final_replies(projects):
    d = projects / "projects" / "-work-proj"
    rows = [user("2026-10-09T10:40:00Z", "go"), say("2026-10-09T10:41:00Z", "c1", ASK, 150000),
            end_turn("2026-10-09T10:41:01Z"),                                                   # counted
            user("2026-10-09T10:50:00Z", "go"), say("2026-10-09T10:51:00Z", "c2", ASK, 300000),
            end_turn("2026-10-09T10:51:01Z"),                                                   # 30%: the handoff
            user("2026-10-09T11:00:00Z", "go"),
            say("2026-10-09T11:01:00Z", "c3", steps_reply("Nothing else. Your feedback \"don't ask me to say "
                                                          "continue\" is saved."), 150000),
            end_turn("2026-10-09T11:01:01Z"),                                                   # his words quoted
            user("2026-10-09T11:10:00Z", "go"),
            line(type="assistant", timestamp="2026-10-09T11:10:30Z", cwd="/work/proj",
                 message={"id": "c4", "model": "m", "usage": {"input_tokens": 1000},
                          "content": [{"type": "tool_use", "id": "q1", "name": "AskUserQuestion", "input": {}}]}),
            line(type="user", timestamp="2026-10-09T11:10:40Z", cwd="/work/proj",
                 message={"role": "user", "content": [{"type": "tool_result", "tool_use_id": "q1", "is_error": True,
                                                       "content": "The user doesn't want to proceed with this tool use."}]}),
            say("2026-10-09T11:11:00Z", "c5", ASK, 150000), end_turn("2026-10-09T11:11:01Z"),     # pop-up still open
            user("2026-10-09T11:20:00Z", "go"),
            say("2026-10-09T11:21:00Z", "c6", steps_reply("1. When your usage limit resets, type `continue`."), 150000),
            end_turn("2026-10-09T11:21:01Z"),                                                   # a reason of his own
            user("2026-10-09T11:30:00Z", "go"), say("2026-10-09T11:31:00Z", "c7", ASK, 150000)]   # no turn end yet
    (d / "ci43a-scan-test.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")
    sdk = [user("2026-10-09T10:40:00Z", "go"), say("2026-10-09T10:41:00Z", "p1", ASK, 150000, entry="sdk-cli"),
           end_turn("2026-10-09T10:41:01Z")]                                                   # `claude -p`
    (d / "ci43b-scan-test.jsonl").write_text("\n".join(sdk) + "\n", encoding="utf-8")
    md, m = run_scan(projects)
    assert m["reply.continue_ask_under_28pct.count"] == 1
    assert m["reply.continue_ask_under_28pct.per_week"] > 0
    assert ('asked the owner to type "continue" while the context was under 28% (ledger CI-43): 1 - '
            '[proj ci43a-sc 10-09 10:41] 150K "Next, when you type `continue`, I start B2 (tickets and"') in md
    assert "reply.continue_ask_under_28pct.count" not in md            # raw counts live in the --json file only


def test_continue_rules_read_the_turn_like_the_hook():
    rows = [json.loads(say("2026-10-09T10:41:00Z", "c1", "Working on it.", 150000)),
            json.loads(user("2026-10-09T10:42:00Z", "go")), json.loads(say("2026-10-09T10:43:00Z", "c2", ASK, 150000))]
    slim = [scan.slim_row(r) for r in rows]
    assert scan.turn_parts(slim) == [ASK]                              # the turn starts at his message
    assert scan.context_used(slim, "ci43-no-such-session") == (150000, scan.CONT_WINDOW)
    assert scan.continue_hit(scan.turn_parts(slim), slim, "ci43-no-such-session") == (
        150000, "Next, when you type `continue`, I start B2 (tickets and")


# ---- CI-51 follow-up (2026-10-18): the count agrees with the hook's rule 3 and reads past a quoted line ----
STOPPING = "Save everything to the project.md. Tell me when I can close the terminal because I will stop working."


def queued(ts, text):
    return line(type="attachment", timestamp=ts, cwd="/work/proj",
                attachment={"type": "queued_command", "prompt": text, "commandMode": "prompt", "origin": {"kind": "human"}})


def test_continue_after_he_says_he_is_stopping_is_not_counted(projects):
    d = projects / "projects" / "-work-proj"
    rows = [user("2026-10-09T10:40:00Z", "go"), say("2026-10-09T10:41:00Z", "c1", ASK, 150000),
            end_turn("2026-10-09T10:41:01Z"),                                                   # counted
            user("2026-10-09T10:50:00Z", STOPPING), say("2026-10-09T10:51:00Z", "c2", ASK, 150000),
            end_turn("2026-10-09T10:51:01Z"),                                                   # he is stopping
            user("2026-10-09T11:00:00Z", "Build the page."), tool("2026-10-09T11:00:30Z", "c3", "Bash", {"command": "x"}),
            queued("2026-10-09T11:00:40Z", "Bugünlük bu kadar, her şeyi kaydet."),
            say("2026-10-09T11:01:00Z", "c4", ASK, 150000), end_turn("2026-10-09T11:01:01Z"),     # queued while working
            user("2026-10-09T11:10:00Z", "Stop asking me questions and keep going."),
            say("2026-10-09T11:11:00Z", "c5", ASK, 150000), end_turn("2026-10-09T11:11:01Z")]     # no stop: counted
    (d / "ci51b-scan-test.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")
    _, m = run_scan(projects)
    assert m["reply.continue_ask_under_28pct.count"] == 2


def test_his_last_message_reads_typed_and_queued_messages_like_the_hook():
    rows = [json.loads(user("2026-10-09T10:40:00Z", STOPPING)), json.loads(say("2026-10-09T10:41:00Z", "c1", "ok", 9))]
    assert scan.his_last_message([scan.slim_row(r) for r in rows]) == STOPPING
    rows += [json.loads(queued("2026-10-09T10:42:00Z", "<command-name>/btw</command-name><command-args>go on with B4"
                                                        "</command-args>"))]
    assert scan.his_last_message([scan.slim_row(r) for r in rows]) == "go on with B4"
    note = json.loads(user("2026-10-09T10:43:00Z", "<task-notification><task-id>a</task-id></task-notification>"))
    assert scan.his_last_message([scan.slim_row(r) for r in rows + [note]]) == "go on with B4"


def test_a_continue_ask_after_a_quoted_line_is_counted():
    quote = steps_reply("1. Read Alex's note:\n> The numbers look right.\n2. Then type `continue` and I write the mail.")
    slim = [scan.slim_row(json.loads(r)) for r in (user("2026-10-09T10:42:00Z", "go"),
                                                    say("2026-10-09T10:43:00Z", "c2", quote, 150000))]
    assert scan.continue_hit(scan.turn_parts(slim), slim, "ci43-no-such-session") == (
        150000, "Then type `continue` and I write the mail.")
    assert scan.NOT_STEP_TEXT.sub("", "> quoted\nx\n```\n> in code\ny\n```\nz") == "\nx\n\nz"


# ---- Step 1c "still needed?": main model per session, catches per registered hook, sessions naming a rule file ----
def reply_m(ts, mid, model, text="ok"):
    return line(type="assistant", timestamp=ts, cwd="/work/proj",
                message={"id": mid, "model": model, "usage": {"input_tokens": 1000},
                         "content": [{"type": "text", "text": text}]})


def new_projects(tmp_path, files, folder="-work-proj"):
    d = tmp_path / "projects" / folder
    d.mkdir(parents=True)
    (tmp_path / "addons").mkdir(exist_ok=True)
    for name, rows in files.items():
        (d / (name + ".jsonl")).write_text("\n".join(rows) + "\n", encoding="utf-8")
    return d


def test_scripted_runs_do_not_decide_the_main_model(tmp_path):
    def scripted(ts, mid):                  # `claude -p` writes entrypoint sdk-cli on its rows
        return json.dumps(dict(json.loads(reply_m(ts, mid, "claude-old")), entrypoint="sdk-cli"))
    new_projects(tmp_path, {
        "sa": [reply_m("2026-10-09T10:00:00Z", "a1", "claude-new")],
        "p1": [scripted("2026-10-09T10:00:00Z", "p1")], "p2": [scripted("2026-10-09T10:00:00Z", "p2")]})
    md, m = run_scan(tmp_path)
    assert m["model.dominant"] == "claude-new" and "model.sessions.claude-old.count" not in m
    assert "dominant: claude-new (1 of 1 sessions); 2 scripted `claude -p` sessions left out" in md


def test_main_model_per_session_and_the_dominant_model(tmp_path):
    new_projects(tmp_path, {
        "sa": [reply_m("2026-10-09T10:00:00Z", "a1", "claude-x"), reply_m("2026-10-09T10:01:00Z", "a2", "claude-x"),
               reply_m("2026-10-09T10:02:00Z", "a3", "<synthetic>"), reply_m("2026-10-09T10:03:00Z", "a4", "<synthetic>"),
               reply_m("2026-10-09T10:04:00Z", "a5", "<synthetic>")],           # synthetic replies never count
        "sb": [reply_m("2026-10-09T10:00:00Z", "b1", "claude-x"), reply_m("2026-10-09T10:01:00Z", "b2", "claude-y"),
               reply_m("2026-10-09T10:02:00Z", "b3", "claude-y"), reply_m("2026-10-09T10:03:00Z", "b4", "")],
        "sc": [reply_m("2026-10-09T08:00:00Z", "c0", "claude-y"), reply_m("2026-10-09T08:01:00Z", "c00", "claude-y"),
               reply_m("2026-10-09T10:00:00Z", "c1", "claude-x"),                  # the two above are before the window
               reply_m("2026-10-09T10:00:00Z", "c1", "claude-x")],                 # one reply, written per block
    })
    md, m = run_scan(tmp_path)
    assert m["model.dominant"] == "claude-x" and m["model.dominant.sessions"] == 2
    assert m["model.sessions.claude-x.count"] == 2 and m["model.sessions.claude-y.count"] == 1
    assert not [k for k in m if k.startswith("model.sessions.<") or k == "model.sessions..count"]
    assert ("- Main model per session (the model of most of its replies in the window; synthetic replies left out): "
            "claude-x 2, claude-y 1; dominant: claude-x (2 of 3 sessions)") in md


HOOK_SETTINGS = {"hooks": {
    "PreToolUse": [
        {"matcher": "AskUserQuestion", "hooks": [{"type": "command", "command": 'powershell -NoProfile -Command "beep"',
                                                  "async": True}]},
        {"matcher": "Bash", "hooks": [{"type": "command", "command": '"node" "/h/bash-gate.js"'}]},
        {"matcher": "Write|Edit", "hooks": [{"type": "command", "command": '"node" "/h/edit-gate.js"'}]},
        {"matcher": "Read", "hooks": [{"type": "command", "command": '"node" "/h/never-fires.js"'}]}],
    "PostToolUse": [{"matcher": "", "hooks": [{"type": "command", "command": '"node" "/h/clock.js"'}]}],
    "Stop": [{"hooks": [{"type": "command", "command": '"node" "/h/stop-sound.js"', "async": True},
                        {"type": "command", "command": '"node" "/h/stop-gate.js"'},
                        {"type": "command", "command": '"python3" "/h/review-gate.py"'}]}],
    "SessionStart": [{"matcher": "startup", "hooks": [{"type": "command", "command": '"node" "/h/ctx.js"'}]}],
    "PreCompact": [{"hooks": [{"type": "command", "command": '"node" "/h/precompact.js"'}]}]}}


def att(ts, **a):
    return line(type="attachment", timestamp=ts, cwd="/work/proj", attachment=a)


def result(ts, use_id, text, is_error=True):
    return line(type="user", timestamp=ts, cwd="/work/proj", message={"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": use_id, "is_error": is_error, "content": text}]})


def send_back(ts, cmd, msg, use_id):
    return att(ts, type="hook_blocking_error", hookName="Stop", hookEvent="Stop", toolUseID=use_id,
               blockingError={"blockingError": msg, "command": cmd})


def test_catches_per_registered_hook(tmp_path):
    # The shapes of real transcripts (2026-12-22): a PreToolUse block is a tool result "<Event>:<Tool> hook error:
    # [<command>]: <why>"; newer rows name the hook "command hook N" (the N-th hook of the event in settings.json);
    # a Stop send-back is a hook_blocking_error row; a deny can also come as the hook's JSON output.
    rows = [
        reply_m("2026-10-09T10:00:00Z", "h0", "claude-x"),
        tool("2026-10-09T10:01:00Z", "1", "Bash", {"command": "x"}),
        result("2026-10-09T10:01:01Z", "t1", 'PreToolUse:Bash hook error: ["node" "/h/bash-gate.js"]: BASH GATE BLOCKED'),
        tool("2026-10-09T10:02:00Z", "2", "Bash", {"command": "y"}),
        result("2026-10-09T10:02:01Z", "t2", "PreToolUse:Bash hook error: [command hook 2]: BASH GATE BLOCKED (twin)"),
        att("2026-10-09T10:03:00Z", type="hook_success", hookName="PreToolUse:Bash", hookEvent="PreToolUse",
            toolUseID="t3", command="command hook 2",            # an "ask" that carries a rewrite is a rewrite
            stdout='{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"ask",'
                   '"updatedInput":{"command":"/usr/bin/find ."}}}'),
        att("2026-10-09T10:03:30Z", type="hook_success", hookName="PreToolUse:Edit", hookEvent="PreToolUse",
            toolUseID="t7", command="command hook 3",            # an "ask" alone puts the action to the owner: a catch
            stdout='{"hookSpecificOutput":{"permissionDecision":"ask","permissionDecisionReason":"[edit-gate] sure?"}}'),
        tool("2026-10-09T10:04:00Z", "4", "Edit", {"file_path": "a.py"}),
        att("2026-10-09T10:04:00Z", type="hook_success", hookName="PreToolUse:Edit", hookEvent="PreToolUse",
            toolUseID="t4", command='"node" "/h/edit-gate.js"',
            stdout='{"hookSpecificOutput":{"permissionDecision":"deny","permissionDecisionReason":"BLOCKED: long dash"}}'),
        result("2026-10-09T10:04:01Z", "t4", "PreToolUse:Edit hook error: [command hook 3]: BLOCKED: long dash"),  # same
        tool("2026-10-09T10:05:00Z", "5", "Write", {"file_path": "b.py"}),
        result("2026-10-09T10:05:01Z", "t5", "PreToolUse:Write hook error: [command hook 3]: BLOCKED: read PROJECT.md"),
        result("2026-10-09T10:05:30Z", "t6", "PreToolUse:Bash hook error: [command hook 2]: a log line", is_error=False),
        att("2026-10-09T10:06:00Z", type="hook_success", hookName="PostToolUse:Bash", hookEvent="PostToolUse",
            toolUseID="t5", command='"node" "/h/clock.js"',
            stdout='{"hookSpecificOutput":{"hookEventName":"PostToolUse","additionalContext":"It is 10:06"}}'),
        att("2026-10-09T10:06:00Z", type="hook_additional_context", hookName="PostToolUse:Bash", hookEvent="PostToolUse",
            toolUseID="t5", content=["It is 10:06"]),                               # names no hook: not counted
        att("2026-10-09T10:07:00Z", type="hook_success", hookName="SessionStart:startup", hookEvent="SessionStart",
            command='"node" "/h/ctx.js"', stdout="PROJECT.md is 3 KB"),
        send_back("2026-10-09T10:10:00Z", "command hook 3", "[review-gate] The last section makes him wait", "u1"),
        send_back("2026-10-09T10:11:00Z", '"node" "/h/stop-gate.js"', "PROJECT.md was NOT updated after edits", "u2"),
        att("2026-10-09T10:12:00Z", type="hook_blocking_error", hookName="Stop", hookEvent="Stop", toolUseID="u5",
            blockingError="[review-gate] an older row that names no command"),     # found by its [tag]
        user("2026-10-09T10:12:01Z", "Stop hook feedback:\n[review-gate] The last section makes him wait"),  # a copy
        send_back("2026-10-09T10:13:00Z", "${CLAUDE_PLUGIN_ROOT}/hooks/run-hook.cmd stop", "a plugin's own", "u3"),
        send_back("2026-10-09T10:14:00Z", "command hook 9", "no ninth Stop hook", "u4"),
    ]
    new_projects(tmp_path, {"hooks-s1": rows,
                            "hooks-s2": [reply_m("2026-10-09T11:00:00Z", "h9", "claude-x"),
                                         send_back("2026-10-09T11:01:00Z", "command hook 3", "[review-gate] again", "u6")]})
    new_projects(tmp_path, {"test-run": [reply_m("2026-10-09T11:00:00Z", "z1", "claude-x"),       # a test run: out
                                         send_back("2026-10-09T11:01:00Z", "command hook 3", "[review-gate] t", "z2")]},
                 folder="C--Users-me-AppData-Local-Temp-run1")
    (tmp_path / "settings.json").write_text(json.dumps(HOOK_SETTINGS), encoding="utf-8")
    md0, m0 = run_scan(tmp_path)                       # without the flag: the keys, and one line in scan.md
    assert "- Written in full only with `--still-needed`" in md0 and "review-gate.py" not in md0
    md, m = run_scan(tmp_path, "--still-needed")
    assert {x: v for x, v in m0.items() if x.startswith("hook.")} == {x: v for x, v in m.items() if x.startswith("hook.")}
    k = lambda ev, name, part: m["hook.catches." + ev + "." + name + "." + part]
    assert (k("PreToolUse", "bash-gate.js", "count"), k("PreToolUse", "bash-gate.js", "rewrites")) == (2, 1)
    assert k("PreToolUse", "edit-gate.js", "count") == 3                # the deny and its result once, the ask, a block
    assert (k("Stop", "review-gate.py", "count"), k("Stop", "review-gate.py", "sessions")) == (3, 2)
    assert k("Stop", "stop-gate.js", "count") == 1
    for ev, name in (("PreToolUse", "never-fires.js"), ("PreCompact", "precompact.js")):    # a zero is never missing
        assert (k(ev, name, "count"), k(ev, name, "judged"), k(ev, name, "records")) == (0, 1, 0)
    for ev, name in (("PreToolUse", "powershell-inline-1"), ("Stop", "stop-sound.js"), ("PostToolUse", "clock.js"),
                     ("SessionStart", "ctx.js")):
        assert (k(ev, name, "count"), k(ev, name, "judged")) == (0, 0)
    assert m["hook.catches.unmatched.count"] == 2
    assert "(6 judged, 4 context only)" in md
    assert "  - Stop [*] review-gate.py: 3 catches in 2 sessions, 0 rewrites\n" \
           "    - [hooks-s1 10-09 10:10] [review-gate] The last section makes him wait" in md
    assert "  - PreToolUse [Bash] bash-gate.js: 2 catches in 1 sessions, 1 rewrites\n" in md
    assert "  - PreCompact [*] precompact.js: 0 catches in 0 sessions, 0 rewrites - no record of this hook in the " \
           "window (its event leaves none in transcripts, or it never ran): this zero proves nothing" in md
    assert "PostToolUse [*] clock.js (its script only added context in this window; output 1)" in md
    assert "Stop [*] stop-sound.js (runs async, cannot block);" in md
    assert "SessionStart [startup] ctx.js (SessionStart cannot block; output 1)" in md
    assert "Catches naming no hook in settings.json (a plugin's hook, or one removed since): 2" in md


def test_no_settings_file_means_no_hooks_and_no_crash(projects):
    md, m = run_scan(projects, "--still-needed")   # the fixture's Stop blocks name no command and no [tag]
    assert "- Hooks in " in md and ": 0 (0 judged, 0 context only)." in md
    assert m["hook.catches.unmatched.count"] == 2 and not [x for x in m if x.startswith("rule.cited.")]


def test_sessions_naming_a_rule_file(tmp_path):
    d = new_projects(tmp_path, {
        "rules-s1": [reply_m("2026-10-09T10:00:00Z", "r1", "claude-x", "Per decision-protocol.md I ask first."),
                     tool("2026-10-09T10:01:00Z", "r2", "Read",
                          {"file_path": "C:\\Users\\me\\.claude\\rules\\never-mask.md"})],      # a tool input counts
        "rules-s2": [user("2026-10-09T10:00:00Z", "see decision-protocol.md and never-mask.md"),  # the owner: no count
                     line(type="user", timestamp="2026-10-09T10:00:01Z", cwd="/work/proj", isMeta=True,
                          message={"role": "user", "content": "<system-reminder>Contents of ~/.claude/rules/"
                                                              "never-mask.md</system-reminder>"}),  # injected: no count
                     att("2026-10-09T10:00:02Z", type="hook_additional_context", hookName="SessionStart",
                         content=["read never-mask.md"]),                                         # a hook: no count
                     line(type="assistant", timestamp="2026-10-09T10:01:00Z", cwd="/work/proj",
                          message={"id": "r3", "model": "claude-x", "usage": {"input_tokens": 9}, "content": [
                              {"type": "thinking", "thinking": "Rule:\ndecision-protocol.md says pop-ups."},
                              {"type": "text", "text": "ok"}]})],                                 # thinking counts
        "rules-s3": [reply_m("2026-10-09T10:00:00Z", "r4", "claude-x",
                             "my-decision-protocol.md and decision-protocol.mdx are other files")],
    })
    sub = d / "rules-s3" / "subagents"                 # a helper of rules-s3 names a rule: counts for rules-s3
    sub.mkdir(parents=True)
    (sub / "agent-a.jsonl").write_text(json.dumps(
        {"type": "assistant", "timestamp": "2026-10-09T10:02:00Z",
         "message": {"id": "h1", "model": "claude-x", "content": [{"type": "text", "text": "never-mask.md says keep"}]}},
        separators=(",", ":")) + "\n", encoding="utf-8")
    rules = tmp_path / "rules"
    rules.mkdir()
    for n in ("decision-protocol.md", "never-mask.md", "unused-rule.md"):
        (rules / n).write_text("x", encoding="utf-8")
    md, m = run_scan(tmp_path, "--still-needed")
    assert m["rule.cited.decision-protocol.sessions"] == 2        # rules-s1 text, rules-s2 thinking
    assert m["rule.cited.decision-protocol.sessions_in_words"] == 2
    assert m["rule.cited.never-mask.sessions"] == 2               # rules-s1 Read input, rules-s3 helper
    assert m["rule.cited.never-mask.sessions_in_words"] == 1      # the Read input alone is not Claude's own words
    assert m["rule.cited.unused-rule.sessions"] == 0 and m["rule.cited.unused-rule.sessions_in_words"] == 0
    assert 'This is a proxy for "the rule was used", not proof' in md
    assert "  - decision-protocol.md: 2, in own words 2 (latest: " in md and "  - unused-rule.md: 0\n" in md
