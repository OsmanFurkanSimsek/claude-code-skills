#!/usr/bin/env python3
"""scan.py - measure how Claude Code has been working, from its own session transcripts.

Reads ~/.claude/projects/*/*.jsonl (main sessions) and their subagent files, counts only
entries whose timestamp falls inside the window, and writes:
  --out   a markdown report the agent reads (numbers + a few examples per signal)
  --json  stable metric keys, normalised to "per 7 days", for comparing runs, plus each one's raw <key>.count
          (every installed skill gets skill.calls.<name>.count, 0 when unused, so a zero is never missing)
          Step 1c keys: model.dominant, model.sessions.<model>.count, hook.catches.<event>.<hook>.count (every hook
          in --settings, 0 too), rule.cited.<rule file>.sessions (every file in --rules-dir, 0 too)

Usage:
  python scan.py --days 7 --out scan.md --json scan.json
  python scan.py --since 2026-09-20 --out scan.md --json scan.json
  python scan.py --since "2026-10-09 10:30" --until "2026-10-09 12:00" --json since-done.json   (a Done inside the window)
  python scan.py --days 30 --still-needed --out still-needed.md --json still-needed.json   (SKILL.md Step 1c, section 6b)
Standard library only. Read-only: it never writes anywhere except --out / --json.
Test runs (eval relays, temp-folder child runs) stay out of every metric and are counted in the header;
--include-test-runs keeps them in.
"""
import argparse, collections, datetime as dt, glob, json, os, re, statistics, sys
import contextlib, importlib.util, tempfile

C = collections.Counter
HOME = os.path.expanduser("~")
CLAUDE = os.path.join(HOME, ".claude")

BASH_ERR = {
    "module_not_found": r"No module named|ModuleNotFoundError|Cannot find module",
    "heredoc_eof": r"unexpected EOF|here-document|unterminated quoted|syntax error near unexpected",
    "unicode": r"UnicodeEncodeError|UnicodeDecodeError|'charmap' codec",
    "cmd_not_found": r"command not found|is not recognized as|Python was not found",
    "no_such_file": r"No such file or directory|cannot find the path|FileNotFoundError|Cannot find path",
    "traceback": r"Traceback \(most recent call last\)",
    "timeout": r"timed out|ETIMEDOUT|Command timed out",
    "auth": r"AADSTS|401 Unauthorized|403 Forbidden|token (has )?expired|az login|re-authenticate|not logged in",
    "permission": r"Permission denied|Access is denied|EPERM|EACCES",
    "powershell_parse": r"ParserError|CommandNotFoundException|ParameterBindingException",
    "hook_block": r"hook error|blocked by|BLOCKED",
    # Ledger CI-21: a Windows twin of a shell tool answered (System32 find/sort/timeout, WSL bash).
    "windows_twin": r"FIND: Parameter format not correct|Input file specified two times|"
                    r"ERROR: Invalid value for timeout|Windows Subsystem for Linux has no installed",
}
# Project folders of test runs, not the owner's work: eval relays (skill-creator `*-workspace-*`) and child
# runs started in a temp or scratchpad folder. 2026-10-08: 379 of 444 sessions in one window were these.
TEST_RUN_DIR = re.compile(r"AppData-Local-Temp|-workspace-", re.I)
# An env var set by the command itself: `export NAME=` only at a command position (start, after ; & | ( or a
# newline, or after then/do/else). `grep -q '^export PATH='` reads a file and is no export (2026-10-09 replay: 17 of 17 PATH hits).
EXPORT_AT_COMMAND = re.compile(r"(?:(?:^|[;&|(\n])\s*|\b(?:then|do|else)\s+)export\s+([A-Za-z_][A-Za-z0-9_]*)=")
# First line of the Stop gate's block when project files changed but PROJECT.md did not (hooks/furkan-stop-gate.js).
STOP_PROJECT_MD = "PROJECT.md was NOT updated"
EDIT_ERR = {
    "not_read_first": r"has not been read|must Read|Read it first",
    "no_match": r"String to replace not found|not found in file|old_string",
    "modified_since": r"modified since|has been modified|changed since",
}
# Owner pushback in plain English. A hit is a candidate, never a finding: read it in context.
CORRECTION = re.compile(
    r"\b(why did you|why didn'?t you|I told you|I said|again\b|third time|not what I|that'?s wrong|"
    r"you forgot|you missed|don'?t (do|ask|schedule|use)|stop (doing|asking)|still not|instead of|"
    r"I already|as I said|every time|keep (doing|asking|forgetting)|"
    # 2026-11-18: a pushback worded as a misunderstanding or an excuse was missed
    r"misunderstand|misunderstood|an excuse|not my problem|"
    # 2026-11-24: "I don't want you to wait until tomorrow" (CI-77, be4dcc7a 11-23 13:33) was missed
    r"I don'?t want you to|don'?t (wait|leave)\b)", re.I)
# Owner asks about the time left while work runs (a pattern count, ledger key owner.time_asks).
TIME_ASK = re.compile(r"\b(how far are you|how long (will|does|is|do)|how much (more )?time|when will (it|you|this|that)|"
                      r"your estimate|time left|time estimate|take a long time|are you (still )?(working|active|there|running)\b|"
                      r"still running\?|is it (still )?waiting for|are you (done|finished)\b|"
                      r"is everything going well|(haven't|have not|didn't|did not) (heard|get|got) (any|an)( \w+)? update)",
                      re.I)
# A correction candidate about voice, tone or wording of a text written as the owner (owner.corrections.voice).
VOICE = re.compile(r"\b(voice|tone|sounds? like me|my style|my wording)\b", re.I)
# The tool a call named does not exist in that session (a disabled plugin or server, a wrong name).
NO_SUCH_TOOL = "No such tool available"
# Usage-limit hits (2026-12-01): the main session gets a synthetic reply "You've hit your 5-hour limit ..."; a helper cut
# off by it returns "Agent terminated early due to an API error: You've hit your ..." (11-29 92f14be5, e108c9d7).
LIMIT_HIT = re.compile(r"You.ve hit your [\w -]{0,20}limit")
# Sessions that ran on an API key through an LLM gateway instead of the subscription. Two marks, either is enough: a
# SessionStart hook line of the form "<wrapper> session (<name> gateway)", and the id a Vertex-backed gateway gives every
# reply (this one also finds sessions from before the hook line, and a session whose start is outside the window).
GATEWAY_START_LINE = re.compile(r"^[\w-]+ session \([\w .-]*gateway\)", re.I | re.M)
GATEWAY_MSG_ID = "msg_vrtx_"
API_ERR_CODE = re.compile(r"API Error:?\s*(\d{3})")
BANDS = [(100e3, "lt100k"), (200e3, "100_200k"), (300e3, "200_300k"), (500e3, "300_500k"), (float("inf"), "gt500k")]
# First line of the PROJECT.md gate's non-blocking note (hooks/furkan-project-md-gate.js NOTE_HEAD).
GATE_NOTE = "PROJECT.md lint - new since your last write"

# ---- ledger CI-43: a final reply that asks the owner to type or say "continue" while the context is under 28% ----
# (reply.continue_ask_under_28pct). A copy of the rules of the Stop check that sends such a reply back
# (hooks/furkan-review-gate.py: continue_hits and the helpers it calls); that hook's tests compare both on the same
# replies, so change them together. Counted on turn ends: the replies that reached the owner.
CONT_PCT = 28
CONT_WINDOW = 1000000           # when the status line names no window for the session
STATUS_DIR = os.path.join(os.environ.get("TEMP") or tempfile.gettempdir(), "claude-statusline")
STEPS_HEAD = re.compile(r"what you should do|what i need from you|^#+\s*(?:next )?steps\b|\*\*(?:next )?steps:?\*\*|"
                        r"ne yapman(?:ız)? gerek|yapman(?:ız)? gerekenler|ne yapmalısın", re.I | re.M)
# a quote drops only its own line (with re.S a `.*` ran on to the end of the section; CI-51 follow-up, 2026-10-18)
NOT_STEP_TEXT = re.compile(r"```.*?```|^[ \t]*>[^\n]*$|https?://\S+|`[^`\n]*[\\/.][^`\n]*`", re.S | re.M)
CONT_ASK = re.compile(
    r"\b(?:type|say|write|send|reply|enter)\b\s*:?\s*(?:(?:me|us|the word|only|just|back)\s+)?[`\"'\u201c\u2018*]*"
    r"continue\b|[`\"'\u201c\u2018]+continue[`\"'\u201d\u2019]+\s+(?:yaz|de)\w*", re.I)
NOT_ASK = re.compile(r"n['\u2019]t\b|\b(?:not|never|no need|without|instead of|rather than|stop|asks?|asked|asking)\b",
                     re.I)
ANY_QUOTE = re.compile("\"([^\"\\n]{1,400})\"|\u201c([^\u201d\\n]{1,400})\u201d")
QUESTION = re.compile(r"[^.!?\n]*\?")
GO_ON_Q = re.compile(r"\b(?:shall|should|can|may)\s+I\s+(?:continue|go on|proceed|keep going|carry on|start|begin|"
                     r"move on)\b|\bwant me to (?:continue|go on|proceed|keep going|carry on|start|begin|move on)\b", re.I)
CONT_OK = re.compile(
    r"\busage (?:limit|resets?)\b|\byour limit\b|\blimit resets?\b|\brate limit\b|"
    r"\btomorrow\b|\btonight\b|\bnext week\b|\b(?:on|until|by) (?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|"
    r"Sunday)\b|\b(?:after|until|till) (?:about |around )?\d{1,2}[:.]\d{2}\b|\bat \d{1,2}[:.]\d{2},? (?:open|type|come "
    r"back|start)\b|\bwhen (?:[\w'-]+\s){1,3}(?:answers|replies|writes back|responds)\b|"
    r"\bnew terminal\b|\btype `?claude\b(?!-)|\bopen Claude Code\b|\bother (?:session|window|terminal)\b|"
    r"\bin (?:your|that|the other) [^.\n]{1,40}? (?:window|session|terminal)\b|"
    r"\byour (?:notes?|answers?|verdict|decisions?|choice|pick|feedback|changes|comments?|go|ok|okay|approval)\b|"
    r"(?:^|[.!?:;,(]\s*|\b(?:and|then|or)\s+)(?:please\s+)?(?:paste|send|approve|decide|sign in|log ?in|authenticate|"
    r"answer|reply)\b", re.I | re.M)
# CI-51 rule 3: no count when his last message (typed, or queued while Claude worked) says he is stopping or asks when
# he can close the terminal
HIS_STOP = re.compile(
    r"\bI(?:'ll|’ll| will|'m|’m| am)?\s+(?:going to\s+)?stop(?:ping)?\s+(?:work(?:ing)?|for (?:today|the day|"
    r"tonight|now)|here|now)\b|"
    r"\b(?:(?:when|whether|if)\s+)?(?:can|may|could|should)\s+I\s+close\s+(?:the\s+|this\s+|my\s+)?(?:terminal|session|"
    r"window|claude|tab|laptop|computer|pc)\b|\b(?:tell|let)\s+me\s+(?:know\s+)?when\s+I\s+(?:can|may)\s+(?:close|stop|"
    r"leave)\b|\b(?:I'm|I’m|I am)\s+(?:done|finished)\s+for\s+(?:today|the day|tonight|now)\b|"
    r"\bdone for (?:today|the day|tonight)\b|\b(?:calling it a day|signing off|logging off)\b|"
    r"\bbugünlük\s+(?:bu\s+kadar|yeter|bitti)|\b(?:çalışmayı|işi|bugünlük)\s+bırak\w*|\bpaydos\b|"
    r"\b(?:terminal\w*|oturum\w*|pencere\w*)\s+(?:ne\s+zaman\s+)?kapat(?:abilirim|abilir\s+miyim|ayım|ıyorum|acağım)\b|"
    r"\bne\s+zaman\s+kapat(?:abilirim|ayım)\b|"
    r"\byarın\s+devam\w*", re.I)
POPUP_TOOLS = ("AskUserQuestion", "ExitPlanMode")
POPUP_NOT_ANSWERED = re.compile(r"doesn.t want to proceed|was rejected|wants to clarify|declined", re.I)


def band(ctx):
    for lim, name in BANDS:
        if ctx < lim:
            return name


def text_of(c):
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return "\n".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in c)
    return "" if c is None else str(c)


# Secrets are counted, never printed: every example line passes through redact().
SECRET = re.compile(
    # Prefixes written as [x] classes so a leak-gate grep for the literal prefixes never hits this file.
    r"(sk[-]ant[-][\w-]{10,}|gh[p]_\w{20,}|github[_]pat_\w{20,}|xo[x][baprs]-[\w-]{10,}|A[K]IA[0-9A-Z]{16}|apify_api_\w{10,}"
    r"|Bearer\s+[\w.~+/-]{16,}"
    r"|\b[\w-]*(?:token|secret|password|passwd|api[_-]?key|access[_-]?key)[\w-]*[\"']?\s*[=:]\s*[\"']?"
    r"(?![$%<{(\[])(?!(?:fake|dummy|example|placeholder)[\w-]*(?:[\s\"'&;|,]|$))"   # a made-up test value (11-24: fake-key-123)
    r"(?=[^\s\"'&;|,]*\d)[^\s\"'&;|,]{12,})", re.I)   # a literal value with a digit, not $VAR/<placeholder>


UPLOAD_URL = re.compile(r"https://api\.notion\.com/v1/mcp/file_uploads/[\w-]+/send\b")


def is_upload_header_only(cmd):
    """True when every token-shaped value in cmd is a Bearer header of a Notion MCP one-upload URL.
    That authorization comes from `notion-create-file-upload`, is tied to one upload and expires in
    minutes, so it is no secret to rotate (ledger 11-15 and 11-20). Anything else still counts."""
    if not UPLOAD_URL.search(cmd or ""):
        return False
    hits = [m.group(0) for m in SECRET.finditer(cmd)]
    return bool(hits) and all(h.lower().startswith("bearer") for h in hits)


def redact(s):
    return SECRET.sub(lambda m: m.group(0)[:m.group(0).find("=") + 1 if "=" in m.group(0) else 6] + "[REDACTED]", s or "")


def one_line(s, n):
    return redact(re.sub(r"\s+", " ", s or "").strip())[:n]


def parse_ts(s):
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception:
        return None


def hook_script(cmd):
    """Basename of the script a hook command runs (e.g. my-gate.js), else the first word."""
    m = re.findall(r"[\\/]([\w.-]+\.(?:js|sh|py|ps1|cjs|mjs))", cmd or "")
    return m[-1] if m else one_line(cmd, 30)


# ---- Step 1c "still needed?": catches per hook registered in settings.json (shapes read in real transcripts 2026-12-22) ----
# A catch is a block or a send-back: a tool result "<Event>:<Tool> hook error: [<command>]: <why>" (exit code 2), a
# "hook_blocking_error" row (a Stop send-back), or a deny / ask / block in a hook's JSON output. Newer rows name the hook
# "command hook N": the N-th hook registered for that event in settings.json, every matcher in order (plugin hooks come
# after). A context line, a sound or an input rewrite is no catch. A hook that runs async, or sits on an event that
# cannot block, is "context only" and not judged; so is one whose script only added context in the window.
NO_BLOCK_EVENTS = ("SessionStart", "SessionEnd", "Notification")
HOOK_ERROR = re.compile(r"(\w+):(\w+) hook error: \[(.*?)\]: (.*)", re.S)
HOOK_PLACEHOLDER = re.compile(r"command hook (\d+)")
# a deny or block stops the action; an "ask" with no rewrite puts it to the owner. An "ask" or "allow" that carries
# updatedInput is a rewrite (a gate asks for its rewritten command in the default permission mode).
HOOK_DENY = re.compile(r'"permissionDecision"\s*:\s*"deny"|"decision"\s*:\s*"block"')
HOOK_ASK = re.compile(r'"permissionDecision"\s*:\s*"ask"')
HOOK_REASON = re.compile(r'"(?:permissionDecisionReason|reason)"\s*:\s*"((?:[^"\\]|\\.)*)"')
Hook = collections.namedtuple("Hook", "event matcher name script command is_async")


def hook_file(cmd):
    """The script file a hook command runs (the rule of doctor_data.py), '' for an inline command."""
    m = re.findall(r"[\w.-]+\.(?:js|py|sh|ps1|mjs|cjs)", cmd or "")
    return m[-1] if m else ""


def registered_hooks(path):
    """Every hook in settings.json in its order, as [Hook]. An inline command is named '<program>-inline-<N>'; a script
    registered twice on one event gets '#<N>' (N = its place among the event's hooks)."""
    try:
        with open(path, encoding="utf-8") as fh:
            events = (json.load(fh) or {}).get("hooks") or {}
    except (OSError, ValueError, AttributeError):
        return []
    out = []
    for ev, entries in events.items():
        flat = [(str(e.get("matcher") or ""), h) for e in entries or [] if isinstance(e, dict)
                for h in e.get("hooks") or [] if isinstance(h, dict)]
        files = []
        for n, (_, h) in enumerate(flat, 1):
            cmd = str(h.get("command") or h.get("prompt") or h.get("type") or "?")
            w = (cmd.strip().split() or ["?"])[0].strip("\"'")
            files.append(hook_file(cmd) or re.sub(r"\.exe$", "", re.split(r"[\\/]", w)[-1], flags=re.I)
                         + "-inline-" + str(n))
        for n, ((matcher, h), f) in enumerate(zip(flat, files), 1):
            out.append(Hook(ev, matcher, f if files.count(f) == 1 else f + "#" + str(n), f,
                            str(h.get("command") or ""), bool(h.get("async"))))
    return out


class HookTally:
    """Catches per registered hook, the sessions they touched, input rewrites, other output and every record of the
    hook, from transcript rows inside the window. Read-only."""

    def __init__(self, hooks, examples=3):
        self.hooks, self.n_ex = hooks, examples
        self.by_ev = collections.defaultdict(list)
        for h in hooks:
            self.by_ev[h.event].append(h)
        self.catches, self.rewrites, self.output, self.records = C(), C(), C(), C()
        self.sessions = collections.defaultdict(set); self.examples = collections.defaultdict(list)
        self.unmatched = 0; self._seen = set()

    def find(self, ev, cmd, msg=""):
        """The registered hook a row names, else None (a plugin's hook, or one no longer in settings.json)."""
        lst = self.by_ev.get(ev) or []
        c = str(cmd or "").strip()
        m = HOOK_PLACEHOLDER.fullmatch(c)
        if m:
            n = int(m.group(1))
            return lst[n - 1] if 0 < n <= len(lst) else None
        hit = [h for h in lst if c and c == h.command.strip()]
        hit = hit or [h for h in lst if hook_file(c) and h.script == hook_file(c)]
        t = None if hit or hook_file(c) else re.match(r"\s*\[([\w.-]+)\]", msg or "")
        hit = hit or [h for h in lst if t and os.path.splitext(h.script)[0] == t.group(1)]   # "[my-gate] ..." rows
        return hit[0] if hit else None

    def catch(self, ev, cmd, msg, sid, ts, use_id=None):
        h = self.find(ev, cmd, msg)
        if h is None:
            self.unmatched += 1
            return
        k = (h.event, h.name)
        if use_id:                      # one action caught twice (a JSON deny and its tool result) counts once
            if (k, use_id) in self._seen:
                return
            self._seen.add((k, use_id))
        self.catches[k] += 1; self.sessions[k].add(sid)
        if len(self.examples[k]) < self.n_ex:
            self.examples[k].append(f"[{sid[:8]} {ts:%m-%d %H:%M}] " + one_line(msg, 140))

    def attachment(self, at, sid, ts):
        """One hook_* row: a blocking error is a catch; a success with output is a deny / ask / block (catch), an input
        rewrite or other output (context). A row with no command (hook_additional_context) names no hook."""
        typ = str(at.get("type") or "")
        ev = str(at.get("hookEvent") or str(at.get("hookName") or "").split(":")[0])
        if typ == "hook_blocking_error":
            be = at.get("blockingError")
            msg = str(be.get("blockingError") if isinstance(be, dict) else (be or ""))
            self.catch(ev, (be.get("command") if isinstance(be, dict) else None) or at.get("command"), msg, sid, ts,
                       at.get("toolUseID"))
            return
        h = self.find(ev, at.get("command")) if at.get("command") else None
        if h is None:
            return
        k = (h.event, h.name)
        self.records[k] += 1
        out = str(at.get("stdout") or "").strip() if typ == "hook_success" else ""
        if not out:
            return
        deny = HOOK_DENY.search(out)
        if not deny and '"updatedInput"' in out:
            self.rewrites[k] += 1
        elif deny or HOOK_ASK.search(out):
            why = HOOK_REASON.search(out)
            self.catch(ev, at.get("command"), why.group(1) if why else out, sid, ts, at.get("toolUseID"))
        else:
            self.output[k] += 1

    def tool_error(self, txt, use_id, sid, ts):
        """A tool result with is_error: '<Event>:<Tool> hook error: [<command>]: <why>' is a block."""
        m = HOOK_ERROR.match(txt or "")
        if m:
            self.catch(m.group(1), m.group(3), m.group(4), sid, ts, use_id)

    def report(self, P, keys, settings):
        """Lines of the scan.md section and the scan.json keys hook.catches.<event>.<hook>.<count|sessions|rewrites|
        judged|records>; every registered hook is written, a zero too."""
        caught = {h.script for h in self.hooks if self.catches[(h.event, h.name)]}
        said = {h.script for h in self.hooks if self.output[(h.event, h.name)]}
        judged, ctx = [], []
        for h in self.hooks:
            k = (h.event, h.name)
            why = ("runs async, cannot block" if h.is_async else h.event + " cannot block" if h.event in NO_BLOCK_EVENTS
                   else "its script only added context in this window" if h.script in said and h.script not in caught
                   else None)
            seen = self.catches[k] + self.records[k]
            b = "hook.catches." + h.event + "." + h.name
            keys.update({b + ".count": self.catches[k], b + ".sessions": len(self.sessions[k]),
                         b + ".rewrites": self.rewrites[k], b + ".judged": 0 if why else 1, b + ".records": seen})
            label = f"{h.event} [{h.matcher or '*'}] {h.name}"
            if why:
                ctx.append(f"{label} ({why}" + (f"; output {self.output[k]})" if self.output[k] else ")"))
            else:
                judged.append((-self.catches[k], label, k, seen))
        keys["hook.catches.unmatched.count"] = self.unmatched
        P(f"- Hooks in {settings}: {len(self.hooks)} ({len(judged)} judged, {len(ctx)} context only). A catch = the "
          "hook blocked the action or sent it back (a tool blocked, denied or put to the owner; a Stop send-back); an "
          "input rewrite is shown apart, not as a catch.")
        P("- Judged (event [matcher] hook: catches, sessions touched, input rewrites):" + ("" if judged else " none"))
        for neg, label, k, seen in sorted(judged):
            P(f"  - {label}: {-neg} catches in {len(self.sessions[k])} sessions, {self.rewrites[k]} rewrites"
              + ("" if seen or self.rewrites[k] or self.output[k] else
                 " - no record of this hook in the window (its event leaves none in transcripts, or it never ran): "
                 "this zero proves nothing"))
            for e in self.examples[k]:
                P(f"    - {e}")
        P("- Context only, not judged: " + ("; ".join(ctx) or "none"))
        P(f"- Catches naming no hook in settings.json (a plugin's hook, or one removed since): {self.unmatched}")


def private_sections(folder, ctx):
    """Optional local add-ons, never shipped publicly: every <folder>/*.private.py except test_*.

    Interface: the add-on defines section(ctx) and may set TITLE (default: its file name). ctx holds
    projects_dir, since, now (aware UTC datetimes), days and examples. section() returns a list of
    markdown lines, or (lines, metrics); metric keys join this scan's metrics as "<file stem>.<key>".
    Each add-on gets its own "## <TITLE>" section before the metrics. One that fails to import or
    raises gives one line instead and the scan goes on; metrics that JSON cannot hold are dropped with one line.
    Loading writes no bytecode. No add-on: report and metrics are unchanged.
    """
    lines, metrics = [], {}
    for path in sorted(glob.glob(os.path.join(folder, "*.private.py"))):
        name = os.path.basename(path)
        if name.startswith("test_"):
            continue
        stem = name[:-len(".private.py")]
        modname = "scan_addon_" + re.sub(r"\W", "_", stem)
        keep_flag = sys.dont_write_bytecode
        sys.dont_write_bytecode = True                      # loading never writes a __pycache__ next to the add-on
        try:
            with contextlib.redirect_stdout(sys.stderr):    # an add-on's prints never reach the report
                spec = importlib.util.spec_from_file_location(modname, path)
                mod = importlib.util.module_from_spec(spec)
                sys.modules[modname] = mod                  # dataclasses and typing look the module up by name
                spec.loader.exec_module(mod)
                out = mod.section(dict(ctx))
            body, extra = out if isinstance(out, tuple) else (out, {})
            sec = ["", "## " + one_line(str(getattr(mod, "TITLE", stem)), 120)] + [str(x) for x in body]
            add = {stem + "." + str(k): v for k, v in (extra or {}).items()}
            try:
                json.dumps(add, sort_keys=True)
            except (TypeError, ValueError):
                sec, add = sec + [f"- Add-on {name}: metrics dropped (not JSON-serialisable)"], {}
        except (Exception, SystemExit) as e:
            sec, add = ["", f"- Add-on {name} not run: {type(e).__name__}: {one_line(str(e), 150)}"], {}
        finally:
            sys.dont_write_bytecode = keep_flag
            sys.modules.pop(modname, None)
        lines += sec
        metrics.update(add)
    return lines, metrics


# ---- ledger CI-43 helpers (copies of hooks/furkan-review-gate.py; keep in step, see the constants above) ----
def _texts(c):
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return "\n".join(b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text")
    return ""


def _is_tool_result(c):
    return isinstance(c, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c)


def slim_row(o):
    """The parts of a transcript row the CI-43 count reads (kept per file, so a big transcript stays small)."""
    t = o.get("type")
    r = {"type": t, "timestamp": o.get("timestamp"), "isSidechain": o.get("isSidechain"), "isMeta": o.get("isMeta"),
         "subtype": o.get("subtype"), "origin": o.get("origin"), "isCompactSummary": o.get("isCompactSummary")}
    at = o.get("attachment")
    if t == "attachment" and isinstance(at, dict):        # a message he typed while Claude worked (CI-51 rule 3)
        r["attachment"] = {k: at.get(k) for k in ("type", "commandMode", "origin")}
        r["attachment"]["prompt"] = _texts(at.get("prompt"))[:4000]
    m = o.get("message") or {}
    c = m.get("content")
    if isinstance(c, list):
        keep = []
        for b in c:
            if not isinstance(b, dict):
                continue
            bt = b.get("type")
            if bt == "text":
                keep.append({"type": "text", "text": b.get("text", "")})
            elif bt == "tool_use":
                keep.append({"type": "tool_use", "id": b.get("id"), "name": b.get("name")})
            elif bt == "tool_result":
                keep.append({"type": "tool_result", "tool_use_id": b.get("tool_use_id"), "is_error": b.get("is_error"),
                             "content": _texts(b.get("content"))[:600]})
        c = keep
    r["message"] = {"content": c, "usage": m.get("usage") if t == "assistant" else None}
    return r


def turn_parts(rows):
    """Claude's text blocks of the current turn (since the last user line that is not a tool result, or a turn end)."""
    parts = []
    for o in reversed(rows):
        if o.get("isSidechain"):
            continue
        t, c = o.get("type"), (o.get("message") or {}).get("content")
        if t == "system" and o.get("subtype") == "turn_duration":
            break
        if t == "assistant" and isinstance(c, list):
            parts.extend(reversed([b["text"] for b in c if isinstance(b, dict) and b.get("type") == "text"
                                   and b.get("text", "").strip()]))
        elif t == "user" and o.get("timestamp") and not _is_tool_result(c):
            break
    return parts[::-1]


def steps_section(parts):
    """The text after the last steps heading (inside the message that holds it), else the last paragraph."""
    parts = [p for p in (parts or []) if p and p.strip()]
    for p in reversed(parts):
        hs = list(STEPS_HEAD.finditer(p))
        if hs:
            return p[hs[-1].end():]
    paras = [x for x in re.split(r"\n\s*\n", parts[-1].strip()) if x.strip()] if parts else []
    return paras[-1][-600:] if paras else ""


def continue_asks(sec):
    """The "type continue" asks in a last section (code and links out); [] for a quote of his words, a negation, a
    reason of his own to wait (CONT_OK) or a real question to him."""
    sec = ANY_QUOTE.sub(lambda m: m.group(0) if re.fullmatch(r"\W*continue\W*", m.group(1) or m.group(2) or "", re.I)
                        else " ", sec)
    out = []
    for m in CONT_ASK.finditer(sec):
        start = max(sec.rfind(c, 0, m.start()) for c in ".!?\n") + 1
        if not NOT_ASK.search(sec[start:m.start()]):
            a = start if m.start() - start <= 40 else sec.find(" ", m.start() - 40, m.start()) + 1 or m.start()
            b = m.end() + 30 if m.end() + 30 < len(sec) else len(sec)
            b = max(sec.rfind(" ", m.end(), b), m.end()) if b < len(sec) else b
            out.append(" ".join(sec[a:b].split()).strip("*_ "))
    if not out or CONT_OK.search(sec):
        return []
    for q in QUESTION.finditer(sec):
        if q.group(0).strip(" ?*_`\t") and not (GO_ON_Q.search(q.group(0)) and not re.search(r"\bor\b", q.group(0), re.I)):
            return []
    return out


def popup_open(rows):
    """True when the current turn holds an AskUserQuestion / ExitPlanMode call he has not answered."""
    results = {}
    for o in reversed(rows):
        if o.get("isSidechain"):
            continue
        t, c = o.get("type"), (o.get("message") or {}).get("content")
        if t == "system" and o.get("subtype") == "turn_duration":
            return False
        if t == "user" and isinstance(c, list):
            for b in c:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    results[b.get("tool_use_id")] = (bool(b.get("is_error")), _texts(b.get("content")))
        if t == "assistant" and isinstance(c, list):
            for b in c:
                if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") in POPUP_TOOLS:
                    err, txt = results.get(b.get("id"), (True, ""))
                    if err or POPUP_NOT_ANSWERED.search(txt[:600]):
                        return True
        if t == "user" and not o.get("isMeta") and o.get("timestamp") and not _is_tool_result(c):
            return False
    return False


def context_used(rows, sid):
    """(tokens, window): the newest main-thread usage, and the window the status line wrote for the session."""
    tokens = 0
    for o in reversed(rows):
        if o.get("type") != "assistant" or o.get("isSidechain"):
            continue
        u = (o.get("message") or {}).get("usage") or {}
        tokens = sum(u.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
        if tokens:
            break
    window = 0
    try:
        with open(os.path.join(STATUS_DIR, re.sub(r"[^A-Za-z0-9_-]", "_", sid or "") + ".txt"), encoding="utf-8") as fh:
            m = re.search(r"^window=(\d+)\s*$", fh.read(), re.M)
            window = int(m.group(1)) if m else 0
    except (OSError, ValueError):
        pass
    return tokens, window or CONT_WINDOW


def _his_text(raw):
    """What he typed (slash-command args only, pastes unwrapped), None when nothing (taste_metrics his_text)."""
    raw = raw or ""
    if raw.lstrip().startswith(("<local-command", "<task-notification", "<system-reminder")) or \
            "[Request interrupted" in raw:
        return None
    if "<command-name>" in raw[:400] or raw.lstrip().startswith("<command-message>"):
        m = re.search(r"<command-args>(.*?)</command-args>", raw, re.S)
        raw = m.group(1) if m else ""
    return re.sub(r"</?pasted_content[^>]*>", "", raw).strip() or None


def his_last_message(rows):
    """The text of the last message he typed in `rows` (a queued one too), "" when none."""
    for o in reversed(rows or []):
        if o.get("isSidechain"):
            continue
        at = o.get("attachment") if o.get("type") == "attachment" else None
        if isinstance(at, dict):
            og = at.get("origin") if isinstance(at.get("origin"), dict) else {}
            if at.get("type") == "queued_command" and at.get("commandMode") in (None, "prompt") and \
                    og.get("kind") in (None, "human"):
                ht = _his_text(_texts(at.get("prompt")))
                if ht:
                    return ht
            continue
        c = (o.get("message") or {}).get("content")
        og = o.get("origin") if isinstance(o.get("origin"), dict) else {}
        if o.get("type") != "user" or o.get("isMeta") or o.get("isCompactSummary") or _is_tool_result(c) or \
                og.get("kind") not in (None, "human"):
            continue
        ht = _his_text(_texts(c))
        if ht:
            return ht
    return ""


def continue_hit(parts, rows, sid, handover=None):
    """(tokens, phrase) when the last section asks for "continue" under CONT_PCT % with no open pop-up, no hand-over
    (`handover(text)`, when the private counter is there) and no stop of his own (his last message); None otherwise."""
    if not parts:
        return None
    asks = continue_asks(NOT_STEP_TEXT.sub(" ", steps_section(parts)))
    if not asks or HIS_STOP.search(his_last_message(rows)):
        return None
    if popup_open(rows) or (handover and handover("\n".join(parts)) is not None):
        return None
    tokens, window = context_used(rows, sid)
    if not tokens or tokens * 100 >= CONT_PCT * window:
        return None
    return tokens, asks[0]


def continue_stops(rows, sid, since, end, handover=None):
    """[(ts, tokens, phrase)] for each turn end in [since, end) whose final reply asks for "continue" (continue_hit)."""
    out = []
    for i, o in enumerate(rows):
        if not (o.get("type") == "system" and o.get("subtype") == "turn_duration"):
            continue
        ts = parse_ts(o.get("timestamp") or "")
        if ts is None or ts < since or ts >= end:
            continue
        j = i
        while j > 0 and rows[j - 1].get("type") != "assistant":
            j -= 1                     # rows the stop wrote itself (hook feedback) come before the turn end
        cut = rows[:j]
        hit = continue_hit(turn_parts(cut), cut, sid, handover)
        if hit:
            out.append((ts, hit[0], hit[1]))
    return out


def load_handover(folder):
    """is_handover() of the private counter (taste_metrics.private.py) when it is there, else None."""
    path = os.path.join(folder, "taste_metrics.private.py")
    if not os.path.isfile(path):
        return None
    keep_flag = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec = importlib.util.spec_from_file_location("scan_taste_metrics", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return getattr(mod, "is_handover", None)
    except Exception:
        return None
    finally:
        sys.dont_write_bytecode = keep_flag


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=float, default=7)
    ap.add_argument("--since", help="YYYY-MM-DD or 'YYYY-MM-DD HH:MM' in UTC (overrides --days); "
                    "use a fix's Done time to judge it only on traffic after the fix")
    ap.add_argument("--from-ledger", help="ledger file: scan from its 'Last run:' date/time to now, however "
                    "long or short that is (no Last run: every transcript on disk). Overrides --since/--days")
    ap.add_argument("--until", help="'YYYY-MM-DD HH:MM' UTC, exclusive (default: now); a Done time inside this "
                    "run's window is scanned --since Done --until the window's end, so its tally stops where the window does")
    ap.add_argument("--projects-dir", default=os.path.join(CLAUDE, "projects"))
    ap.add_argument("--out", help="markdown report path (default: stdout)")
    ap.add_argument("--json", help="metrics JSON path")
    ap.add_argument("--examples", type=int, default=3, help="examples kept per signal")
    ap.add_argument("--private-dir", default=os.path.dirname(os.path.abspath(__file__)),
                    help="folder whose *.private.py add-ons add their own sections (default: this script's folder)")
    ap.add_argument("--include-test-runs", action="store_true",
                    help="count eval and temp-folder test runs too (default: left out, named in the header)")
    ap.add_argument("--settings", default=os.path.join(CLAUDE, "settings.json"),
                    help="settings.json whose hooks get a catch count (section 6b, Step 1c)")
    ap.add_argument("--rules-dir", default=os.path.join(CLAUDE, "rules"),
                    help="folder of always-loaded rule files whose citing sessions are counted (section 6b)")
    ap.add_argument("--still-needed", action="store_true",
                    help="write section 6b in full (Step 1c); without it one line, and --json holds its keys either way")
    a = ap.parse_args()

    now = dt.datetime.now(dt.timezone.utc)
    since = (dt.datetime.fromisoformat(a.since).replace(tzinfo=dt.timezone.utc) if a.since
             else now - dt.timedelta(days=a.days))
    open_start = False
    if a.from_ledger:
        # From the previous run to now, never time-bound: 5 days, a month or 3 months are all covered.
        with open(a.from_ledger, encoding="utf-8") as fh:
            m = re.search(r"^Last run:\s*(\d{4}-\d{2}-\d{2})(?:[ T](\d{2}:\d{2}))?", fh.read(), re.M)
        if not m:
            since = dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc); open_start = True
        else:
            last = dt.datetime.fromisoformat(m.group(1) + " " + (m.group(2) or "00:00"))
            since = last.replace(tzinfo=dt.timezone.utc)
    end = dt.datetime.fromisoformat(a.until).replace(tzinfo=dt.timezone.utc) if a.until else now
    days = max((end - since).total_seconds() / 86400, 1e-9)
    per_week = lambda n: round(n * 7 / days, 2)
    since_ms = since.timestamp()

    main_files = glob.glob(os.path.join(a.projects_dir, "*", "*.jsonl"))
    sub_files = glob.glob(os.path.join(a.projects_dir, "*", "*", "subagents", "*.jsonl"))

    # ---- test runs: left out of every metric, but counted (with their spend) so nothing is hidden ----
    is_test = lambda f: TEST_RUN_DIR.search(os.path.relpath(f, a.projects_dir).replace("\\", "/").split("/")[0])
    test_n = 0; test_cost = 0.0
    if not a.include_test_runs:
        test_files = [f for f in main_files if is_test(f)]
        main_files = [f for f in main_files if not is_test(f)]
        sub_files = [f for f in sub_files if not is_test(f)]
        for f in test_files:
            try:
                if os.path.getmtime(f) < since_ms:
                    continue
            except OSError:
                continue
            test_n += 1; cost = None
            with open(f, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if '"cost-state"' in line:
                        with contextlib.suppress(Exception):
                            cost = json.loads(line).get("totalCostUSD")
            test_cost += cost or 0

    # ---- accumulators ----
    sessions = {}                      # sid -> dict
    tool_calls = C(); tool_err = C(); bash_err = C(); bash_ex = collections.defaultdict(list)
    edit_err = C(); edit_ex = collections.defaultdict(list); bash_first = C(); exports = C()
    out_chars = C(); out_n = C(); big_out = []; reads_rep = []; mcp_calls = C(); mcp_err = C()
    out_max = C(); out_big = C()       # per tool: largest result, results over 25K (cost per source)
    hook_att = C(); hook_msgs = C(); pre_blocks = C(); pre_ex = collections.defaultdict(list); gate_notes = C()
    skills_win = C(); cmds_win = C(); agents = C(); agent_model_arg = C()
    band_tok = C(); band_turns = C(); compacts = C(); api_err = C(); interrupts = 0
    limit_main = 0; limit_helper = 0; limit_where = set()
    corrections = []; toolsearch = []; turn_ms = []; ss_sizes = []; cwd_seen = C()
    model_tok = C(); heredoc_used = 0; secrets_in_cmds = 0; secret_where = set(); upload_headers = 0; empty_sessions = 0
    twin_fork = 0; stop_blocks = 0; stop_followed = 0; stop_unfollowed = []
    time_asks = 0; voice_corr = 0; no_such_tool = 0
    cont_asks = []                     # ledger CI-43: (project, sid, ts, tokens, phrase)
    handover = load_handover(a.private_dir)
    hooks_t = HookTally(registered_hooks(a.settings), a.examples)          # section 6b: catches per hook
    rule_files = sorted(os.path.basename(p) for p in glob.glob(os.path.join(a.rules_dir, "*.md")))
    # a rule file named in an assistant row (Claude's text, thinking or a tool input); never in user or hook rows, so
    # the injected instructions and the owner's own words do not count
    # (read in the raw JSON line, where a line break before the name is the two characters \n)
    rule_re = re.compile(r"(?:(?<![\w.-])|(?<=\\[ntr]))(" + "|".join(
        re.escape(n[:-3]) for n in sorted(rule_files, key=len, reverse=True)) + r")\.md(?![\w-])") if rule_files else None
    rule_sess = collections.defaultdict(set); rule_words = collections.defaultdict(set)
    names_rule = lambda ln: ".md" in ln and any(n in ln for n in rule_files)   # a fast pre-check (3.5 s -> 0.6 s / 30 days)

    def cite_rules(line, msg, sid):
        """A rule file named in an assistant row counts for the session; named in Claude's text or thinking, it also
        counts as "in its own words" (a tool input alone is often a path list in a helper's brief)."""
        for rm in rule_re.finditer(line):
            rule_sess[rm.group(1)].add(sid)
        for b in (msg or {}).get("content") or []:
            if isinstance(b, dict) and b.get("type") in ("text", "thinking"):
                for rm in rule_re.finditer(b.get("text") or b.get("thinking") or ""):
                    rule_words[rm.group(1)].add(sid)

    for f in main_files:
        try:
            if os.path.getmtime(f) < since_ms:
                continue
        except OSError:
            continue
        sid = os.path.basename(f)[:-6]
        s = None
        id2 = {}; seen_msg = set(); reads = C(); ts_n = 0; cost = None; cost_models = {}
        stop_pm = []; pm_edits = []        # Stop blocks "PROJECT.md was NOT updated"; Edit/Write of a PROJECT.md
        conv = []; print_mode = False      # slim rows for the CI-43 count (a turn may start before the window)
        with open(f, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    o = json.loads(line)
                except Exception:
                    continue
                t = o.get("type")
                if t in ("assistant", "user") or (t == "system" and o.get("subtype") == "turn_duration") or (
                        t == "attachment" and (o.get("attachment") or {}).get("type") == "queued_command"):
                    conv.append(slim_row(o))
                    print_mode = print_mode or o.get("entrypoint") == "sdk-cli"   # `claude -p`: the hook passes it
                if t == "cost-state":           # cumulative; keep the latest in the file
                    cost = o.get("totalCostUSD"); cost_models = o.get("modelUsage") or {}
                    continue
                ts = parse_ts(o.get("timestamp") or "")
                if ts is None or ts < since or ts >= end:
                    continue
                if s is None:
                    s = sessions[sid] = {"project": "?", "first": ts, "last": ts, "max_ctx": 0, "turns": 0}
                s["last"] = ts
                if o.get("cwd"):
                    s["project"] = os.path.basename(o["cwd"].rstrip("\\/")) or o["cwd"]
                    s["cwd"] = o["cwd"]
                if t == "system":
                    st = o.get("subtype")
                    if st == "compact_boundary":
                        compacts[(o.get("compactMetadata") or {}).get("trigger", "?")] += 1
                    elif st == "turn_duration":
                        turn_ms.append(o.get("durationMs") or 0)
                    elif st and "error" in st.lower():
                        api_err[st] += 1
                elif t == "attachment":
                    at = (o.get("attachment") or {})
                    typ = str(at.get("type", ""))
                    # A message he typed while Claude worked arrives only as this attachment (no user row).
                    if typ == "queued_command" and at.get("commandMode") == "prompt" and \
                            (at.get("origin") or {}).get("kind") == "human" and isinstance(at.get("prompt"), str):
                        c = at["prompt"]
                        if not c.startswith("<") and len(c) < 2000:
                            time_asks += bool(TIME_ASK.search(c))
                            item = (s["project"] + " " + sid[:8], ts.strftime("%m-%d %H:%M"), one_line(c, 260))
                            if CORRECTION.search(c) and item not in corrections:
                                corrections.append(item)
                                voice_corr += bool(VOICE.search(c))
                    if typ.startswith("hook"):
                        ev = str(at.get("hookName", "?")).split(":")[0]
                        hook_att[(typ, ev)] += 1
                        hooks_t.attachment(at, sid, ts)
                        # How the session started (startup, resume, clear, compact, fork): a /clear or
                        # /compact session keeps the process, MCP servers and settings env it came from.
                        if ev == "SessionStart" and "source" not in s:
                            s["source"] = str(at.get("hookName", "")).partition(":")[2] or "?"
                        if typ in ("hook_blocking_error", "hook_error", "hook_non_blocking_error"):
                            be = at.get("blockingError")
                            msg = str(be.get("blockingError") if isinstance(be, dict) else (be or at.get("stderr") or ""))
                            # The message often starts with '[<hook command>]: '; name the script from it.
                            pm = re.match(r"\[(.*?)\]: (.*)", msg, re.S)
                            script = hook_script(at.get("command") or (pm.group(1) if pm else "")) or (ev.lower() + "-hook")
                            first = (pm.group(2) if pm else msg).strip().split("\n")[0]
                            hook_msgs[(ev, script, one_line(first, 110))] += 1
                            if ev == "Stop" and typ == "hook_blocking_error" and STOP_PROJECT_MD in msg:
                                stop_pm.append(ts)   # ledger CI-3: is each block followed by a reconcile?
                        if ev == "SessionStart" and at.get("content"):
                            ss_sizes.append(len(text_of(at.get("content"))))
                            if GATEWAY_START_LINE.search(text_of(at.get("content"))):
                                s["gw"] = True
                        # Non-blocking lint notes after a write (since 2026-09-28 the PROJECT.md gate no
                        # longer blocks), so ledger CI-3 counts them next to the blocks.
                        if typ == "hook_additional_context" and text_of(at.get("content")).startswith(GATE_NOTE):
                            gate_notes[(ev, "furkan-project-md-gate.js")] += 1
                elif t == "assistant":
                    m = o.get("message") or {}
                    mid = m.get("id")
                    if o.get("isApiErrorMessage"):      # kept per session, so the gateway line can name its own
                        code = API_ERR_CODE.search(text_of(m.get("content")))
                        s.setdefault("api_errs", C())[code.group(1) if code else str(o.get("apiError") or o.get("error") or "?")] += 1
                    if rule_re and names_rule(line):    # section 6b: a rule file Claude names
                        cite_rules(line, m, sid)
                    if mid and mid not in seen_msg:     # one entry per content block; count usage once
                        seen_msg.add(mid)
                        mdl = m.get("model")            # the main model per session (synthetic replies left out)
                        if mdl and not str(mdl).startswith("<"):
                            s.setdefault("mdl", C())[str(mdl)] += 1
                        if str(mid).startswith(GATEWAY_MSG_ID):
                            s["gw"] = True; s["gw_turns"] = s.get("gw_turns", 0) + 1
                        u = m.get("usage") or {}
                        ctx = sum(u.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
                        if ctx:
                            band_tok[band(ctx)] += ctx; band_turns[band(ctx)] += 1
                            s["max_ctx"] = max(s["max_ctx"], ctx); s["turns"] += 1
                            model_tok[m.get("model", "?")] += ctx
                    for b in m.get("content") or []:
                        if isinstance(b, dict) and b.get("type") == "text" and \
                                LIMIT_HIT.match((b.get("text") or "").strip()):
                            limit_main += 1
                            limit_where.add(s["project"] + " " + sid[:8] + " " + ts.strftime("%m-%d %H:%M"))
                        if not isinstance(b, dict) or b.get("type") != "tool_use":
                            continue
                        nm = b.get("name", "?"); inp = b.get("input") or {}
                        id2[b.get("id")] = (nm, inp)
                        tool_calls[nm] += 1
                        if nm.startswith("mcp__"):
                            mcp_calls[nm.split("__")[1]] += 1
                        if nm == "Read":
                            reads[inp.get("file_path", "")] += 1
                        elif nm == "ToolSearch":
                            ts_n += 1
                        elif nm == "Skill":
                            skills_win[inp.get("skill", "?")] += 1
                        elif nm in ("Agent", "Task"):
                            agents[inp.get("subagent_type") or "(default)"] += 1
                            agent_model_arg[inp.get("model") or "(inherits parent)"] += 1
                        elif nm == "Bash":
                            cmd = inp.get("command") or ""
                            w = cmd.strip().split()
                            if w:
                                bash_first[w[0][:25]] += 1
                            if "<<" in cmd:
                                heredoc_used += 1
                            if SECRET.search(cmd) and is_upload_header_only(cmd):
                                upload_headers += 1
                            elif SECRET.search(cmd):
                                secrets_in_cmds += 1
                                secret_where.add(s["project"] + " " + sid[:8] + " " + ts.strftime("%m-%d"))
                            for var in EXPORT_AT_COMMAND.findall(cmd):
                                exports[var] += 1
                        if nm in ("Edit", "Write", "MultiEdit") and \
                                re.split(r"[\\/]", str(inp.get("file_path") or ""))[-1].upper() == "PROJECT.MD":
                            pm_edits.append(ts)
                        elif nm in ("Bash", "PowerShell") and "PROJECT.md" in (inp.get("command") or "") and \
                                re.search(r"sed -i|\.write|write_text|Set-Content|>\s*\"?\S*PROJECT\.md",
                                          inp.get("command") or ""):
                            pm_edits.append(ts)    # a shell-side reconcile (python heredoc, sed -i) counts too
                elif t == "user":
                    m = o.get("message") or {}
                    c = m.get("content")
                    if isinstance(c, str) or any(isinstance(b, dict) and b.get("type") == "text" and
                                                 "<task-notification" in (b.get("text") or "") for b in c or []):
                        # a background helper cut off by the limit reports through a task notification
                        cn = c if isinstance(c, str) else " ".join(
                            b.get("text") or "" for b in c if isinstance(b, dict) and b.get("type") == "text")
                        if cn.lstrip().startswith("<task-notification") and LIMIT_HIT.search(cn):
                            limit_helper += 1
                            limit_where.add(s["project"] + " " + sid[:8] + " " + ts.strftime("%m-%d %H:%M"))
                    if isinstance(c, str):
                        if "[Request interrupted" in c:
                            interrupts += 1
                        cm = re.findall(r"<command-name>/?([^<\s]+)</command-name>", c)
                        if cm:
                            cmds_win[cm[0]] += 1
                        # a dictated message arrives wrapped in <pasted_content> and can run to thousands of chars:
                        # unwrap it; a long one is read on its opening 600 chars only, where the pushback sits
                        elif (cu := re.sub(r"</?pasted_content[^>]*>", "", c).strip()) and \
                                not cu.startswith("<") and not o.get("isMeta"):
                            short = len(cu) < 2000
                            time_asks += short and bool(TIME_ASK.search(cu))
                            item = (s["project"] + " " + sid[:8], ts.strftime("%m-%d %H:%M"), one_line(cu, 260))
                            if CORRECTION.search(cu if short else cu[:600]) and item not in corrections:
                                corrections.append(item)
                                voice_corr += bool(VOICE.search(cu))
                        continue
                    for b in c or []:
                        if not isinstance(b, dict):
                            continue
                        if b.get("type") == "text" and "[Request interrupted" in b.get("text", ""):
                            interrupts += 1
                        if b.get("type") != "tool_result":
                            continue
                        nm, inp = id2.get(b.get("tool_use_id"), ("?", {}))
                        txt = text_of(b.get("content"))
                        if nm in ("Agent", "Task") and LIMIT_HIT.search(txt):
                            limit_helper += 1
                            limit_where.add(s["project"] + " " + sid[:8] + " " + ts.strftime("%m-%d %H:%M"))
                        out_chars[nm] += len(txt); out_n[nm] += 1; out_max[nm] = max(out_max[nm], len(txt))
                        if len(txt) > 25000:
                            out_big[nm] += 1
                            fp = inp.get("file_path") if isinstance(inp, dict) else None
                            big_out.append((len(txt), nm, s["project"], (
                                os.path.basename(str(fp).replace("\\", "/")) + (" (offset/limit)" if inp.get("offset")
                                or inp.get("limit") else "") + f" [{sid[:8]} {ts:%m-%d %H:%M}]") if fp
                                else one_line(json.dumps(inp)[:200], 110)))
                        if not b.get("is_error"):
                            continue
                        tool_err[nm] += 1
                        no_such_tool += NO_SUCH_TOOL in txt
                        hooks_t.tool_error(txt, b.get("tool_use_id"), sid, ts)
                        if nm.startswith("mcp__"):
                            mcp_err[nm.split("__")[1]] += 1
                        pm = re.match(r"PreToolUse:(\w+) hook error: \[(.*?)\]: (.*)", txt, re.S)
                        if pm:
                            key = (pm.group(1), hook_script(pm.group(2)))
                            pre_blocks[key] += 1
                            if len(pre_ex[key]) < a.examples:
                                pre_ex[key].append(f"[{sid[:8]} {ts:%m-%d %H:%M}] " + one_line(pm.group(3), 200))
                            continue
                        if nm in ("Bash", "PowerShell"):
                            hit = False
                            for k, p in BASH_ERR.items():
                                if re.search(p, txt):
                                    bash_err[k] += 1; hit = True
                                    if k == "windows_twin" and s.get("source") == "fork":
                                        twin_fork += 1   # owner 2026-10-09: forks are watched, not hooked
                                    if len(bash_ex[k]) < a.examples:
                                        bash_ex[k].append((f"[{sid[:8]} {ts:%m-%d %H:%M}] " + one_line(inp.get("command", ""), 120), one_line(txt, 160)))
                            if not hit:
                                bash_err["other"] += 1
                                if len(bash_ex["other"]) < a.examples + 3:
                                    bash_ex["other"].append((f"[{sid[:8]} {ts:%m-%d %H:%M}] " + one_line(inp.get("command", ""), 120), one_line(txt, 160)))
                        elif nm in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
                            k = next((k for k, p in EDIT_ERR.items() if re.search(p, txt)), "other")
                            edit_err[k] += 1
                            if len(edit_ex[k]) < a.examples:
                                edit_ex[k].append(f"[{sid[:8]} {ts:%m-%d %H:%M}] " + one_line(txt, 160))
        if s is not None and s["turns"] == 0:       # a failed probe (e.g. claude -p with a dead key)
            del sessions[sid]; empty_sessions += 1
            s = None
        if s is not None:
            s["cost"] = cost; s["models"] = cost_models; s["toolsearch"] = ts_n; s["pm"] = print_mode
            for ts, tok, phrase in ([] if print_mode else continue_stops(conv, sid, since, end, handover)):
                cont_asks.append((s["project"], sid, ts, tok, phrase))
            for bt in stop_pm:
                stop_blocks += 1
                if any(e > bt for e in pm_edits):
                    stop_followed += 1
                elif len(stop_unfollowed) < a.examples + 3:
                    stop_unfollowed.append(f"{s['project']} {sid[:8]} {bt:%m-%d %H:%M}")
            for fp, n in reads.items():
                if n >= 3:
                    reads_rep.append((n, s["project"], os.path.basename(fp)))
            cwd_seen[s.get("cwd", "")] += 1
            toolsearch.append(ts_n)

    # ---- subagent files: which model and effort actually ran, minutes and output tokens per run ----
    sub_models = C(); sub_n = 0; sub_effort = C(); sub_type_effort = C()
    sub_min = collections.defaultdict(list); sub_out = collections.defaultdict(list)
    for f in sub_files:
        try:
            if os.path.getmtime(f) < since_ms:
                continue
        except OSError:
            continue
        mdl = eff = t0 = t1 = None; out_tok = {}
        psid = os.path.basename(os.path.dirname(os.path.dirname(f)))   # <project>/<session>/subagents/<run>.jsonl
        with open(f, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if '"type":"assistant"' not in line:
                    continue
                try:
                    o = json.loads(line)
                except Exception:
                    continue
                ts = parse_ts(o.get("timestamp") or "")
                if not ts or ts < since or ts >= end:
                    continue
                if rule_re and psid in sessions and names_rule(line):   # a helper naming a rule counts for its session
                    cite_rules(line, o.get("message"), psid)
                msg = o.get("message") or {}
                mdl = mdl or msg.get("model"); eff = eff or o.get("effort")
                t0 = t0 or ts; t1 = ts
                out_tok[msg.get("id")] = (msg.get("usage") or {}).get("output_tokens") or 0   # repeated per block
        if not mdl:
            continue
        sub_models[mdl] += 1; sub_n += 1; eff = eff or "(none)"
        try:
            with open(f[:-len(".jsonl")] + ".meta.json", encoding="utf-8") as fh:
                typ = json.load(fh).get("agentType") or "?"
        except Exception:
            typ = "?"
        sub_effort[eff] += 1; sub_type_effort[(typ, eff)] += 1
        sub_min[eff].append((t1 - t0).total_seconds() / 60); sub_out[eff].append(sum(out_tok.values()))

    # ---- all-time skill use (fast path: only lines that can hold a skill call) ----
    skills_all = C(); skills_last = {}
    for f in main_files:
        try:
            fh = open(f, encoding="utf-8", errors="replace")
        except OSError:                # removed after the listing (an /insights run's own transcript)
            continue
        with fh:
            for line in fh:
                if '"name":"Skill"' not in line and "<command-name>" not in line:
                    continue
                try:
                    o = json.loads(line)
                except Exception:
                    continue
                day = (o.get("timestamp") or "")[:10]
                names = []
                m = o.get("message") or {}
                c = m.get("content")
                if isinstance(c, str):
                    names += re.findall(r"<command-name>/?([^<\s]+)</command-name>", c)
                elif isinstance(c, list):
                    for b in c:
                        if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") == "Skill":
                            names.append((b.get("input") or {}).get("skill", "?"))
                for n in names:
                    n = n.split(":")[-1]
                    skills_all[n] += 1
                    skills_last[n] = max(skills_last.get(n, ""), day)
    installed = sorted(d for d in os.listdir(os.path.join(CLAUDE, "skills"))
                       if os.path.isfile(os.path.join(CLAUDE, "skills", d, "SKILL.md"))) \
        if os.path.isdir(os.path.join(CLAUDE, "skills")) else []

    # ---- always-loaded context (paid on every message) ----
    def size(p):
        try:
            return os.path.getsize(p)
        except OSError:
            return None
    always = [("~/.claude/CLAUDE.md", size(os.path.join(CLAUDE, "CLAUDE.md")))]
    for r in sorted(glob.glob(os.path.join(CLAUDE, "rules", "*.md"))):
        always.append(("~/.claude/rules/" + os.path.basename(r), size(r)))
    proj_md = []
    for cwd, n in cwd_seen.most_common():
        if cwd:
            # CLAUDE.local.md loads every message too (a shared repo keeps the owner's own bootstrap there)
            b = (size(os.path.join(cwd, "CLAUDE.md")) or 0) + (size(os.path.join(cwd, "CLAUDE.local.md")) or 0)
            if b:
                proj_md.append((os.path.basename(cwd.rstrip("\\/")), b, n))

    # ---- optional /insights facets ----
    facets = []
    fdir = os.path.join(CLAUDE, "usage-data", "facets")
    for fp in glob.glob(os.path.join(fdir, "*.json")):
        try:
            j = json.load(open(fp, encoding="utf-8"))
        except Exception:
            continue
        if j.get("session_id") in sessions:
            facets.append(j)

    # ---- derived numbers ----
    S = list(sessions.values())
    if open_start and S:            # first run over every transcript: the window starts at the oldest one
        since = min(x["first"] for x in S)
        days = max((end - since).total_seconds() / 86400, 1e-9)   # per_week() reads this at call time
    tot_tok = sum(band_tok.values()) or 1
    share = lambda keys: round(100 * sum(band_tok[k] for k in keys) / tot_tok, 1)
    spend = sum(x["cost"] or 0 for x in S)
    over300 = [x for x in S if x["max_ctx"] > 300e3]
    over200 = [x for x in S if x["max_ctx"] > 200e3]
    bash_calls = tool_calls["Bash"] + tool_calls["PowerShell"]
    starts = C(x.get("source", "?") for x in S)
    gw = [x for x in S if x.get("gw")]          # sessions through an LLM gateway
    gw_err = C()
    for x in gw:
        gw_err.update(x.get("api_errs") or {})
    counts = C()                       # raw count behind every .per_week key, for the ledger's Since Done: tallies
    # Step 1c: each session's main model (most replies in the window), and the model most sessions ran on
    # `claude -p` runs name their own model, so they do not count (12-26: 49 scripted runs on 5.5 hid his 12 on 5.6)
    mdl_sessions = C(max(sorted(x["mdl"]), key=x["mdl"].get) for x in S if x.get("mdl") and not x.get("pm"))
    scripted = sum(1 for x in S if x.get("pm"))
    dominant = max(sorted(mdl_sessions), key=mdl_sessions.get) if mdl_sessions else ""
    still = {"model.dominant": dominant, "model.dominant.sessions": mdl_sessions[dominant] if dominant else 0}
    still.update({"model.sessions." + k + ".count": v for k, v in mdl_sessions.items()})
    rule_cited = {n: sorted((x for x in rule_sess.get(n[:-3], ()) if x in sessions),
                            key=lambda x: sessions[x]["first"], reverse=True) for n in rule_files}
    still.update({"rule.cited." + n[:-3] + ".sessions": len(v) for n, v in rule_cited.items()})
    rule_said = {n: len([x for x in rule_words.get(n[:-3], ()) if x in sessions]) for n in rule_files}
    still.update({"rule.cited." + n[:-3] + ".sessions_in_words": v for n, v in rule_said.items()})

    def rate(key, n):
        """Set a .per_week metric (summed when the key repeats) and keep its raw count as <key>.count."""
        metrics[key] = round(metrics[key] + per_week(n), 2) if key in metrics else per_week(n)
        counts[key[:-len(".per_week")] + ".count"] += n

    metrics = {
        "window.days": round(days, 1), "window.since": since.strftime("%Y-%m-%d"),
        "window.start": since.strftime("%Y-%m-%d %H:%M"), "window.end": end.strftime("%Y-%m-%d %H:%M"),
        "sessions": len(S), "sessions.startup": starts["startup"],
        "sessions.gateway": len(gw), "sessions.gateway.api_errors": sum(gw_err.values()),
        "spend.usd": round(spend, 2), "spend.usd.per_week": per_week(spend),
        "spend.over300k_sessions.pct": round(100 * sum(x["cost"] or 0 for x in over300) / spend, 1) if spend else 0,
        "ctx.tokens.m": round(tot_tok / 1e6, 1),
        "ctx.share_above_200k.pct": share(["200_300k", "300_500k", "gt500k"]),
        "ctx.share_above_300k.pct": share(["300_500k", "gt500k"]),
        "sessions.empty_skipped": empty_sessions,
        "sessions.test_runs_left_out": test_n,
        "hook.stop.project_md.blocks": stop_blocks, "hook.stop.project_md.reconciled": stop_followed,
    }
    for key, n in (("sessions.per_week", len(S)),
                   ("ctx.sessions_over_300k.per_week", len(over300)), ("ctx.sessions_over_200k.per_week", len(over200)),
                   ("bash.heredoc_used.per_week", heredoc_used), ("bash.err.windows_twin.fork.per_week", twin_fork),
                   ("secrets.in_commands.per_week", secrets_in_cmds),
                   ("compactions.per_week", sum(compacts.values())), ("bash.calls.per_week", bash_calls),
                   ("bash.errors.per_week", tool_err["Bash"] + tool_err["PowerShell"]), ("interrupts.per_week", interrupts),
                   ("limits.usage_hits.per_week", limit_main + limit_helper),
                   ("subagents.per_week", sub_n), ("toolsearch.per_week", sum(toolsearch)),
                   ("big_outputs_25k.per_week", len(big_out)), ("repeated_reads.per_week", len(reads_rep)),
                   ("owner.time_asks.per_week", time_asks), ("owner.corrections.per_week", len(corrections)),
                   ("owner.corrections.voice.per_week", voice_corr), ("tool.err.no_such_tool.per_week", no_such_tool),
                   ("reply.continue_ask_under_28pct.per_week", len(cont_asks))):
        rate(key, n)
    for k, v in bash_err.items():
        rate("bash.err." + k + ".per_week", v)
    for k, v in edit_err.items():
        rate("edit.err." + k + ".per_week", v)
    for (ev, script, _), v in hook_msgs.items():
        rate("hook.block." + ev + "." + script + ".per_week", v)
    for (tool, script), v in pre_blocks.items():
        rate("hook.block.PreToolUse." + script + ".per_week", v)
    for (ev, script), v in gate_notes.items():
        rate("hook.context." + ev + "." + script + ".per_week", v)
    for k, v in exports.items():
        rate("bash.export." + k + ".per_week", v)
    for k, v in skills_win.items():                  # plugin:name and name count as one skill
        rate("skill.calls." + k.split(":")[-1] + ".per_week", v)
    for k, v in sub_effort.items():                  # helper effort tiers (ledger CI-23)
        rate("subagents.effort." + k + ".per_week", v)
        metrics["subagents.median_minutes." + k] = round(statistics.median(sub_min[k]), 1)
        metrics["subagents.median_output_tokens." + k] = int(statistics.median(sub_out[k]))
    all_min = [x for v in sub_min.values() for x in v]; all_out = [x for v in sub_out.values() for x in v]
    metrics["subagents.median_minutes"] = round(statistics.median(all_min), 1) if all_min else 0
    metrics["subagents.median_output_tokens"] = int(statistics.median(all_out)) if all_out else 0
    src_chars = C(); src_n = C(); src_max = C(); src_big = C()   # cost per source: each MCP server, Bash, Read
    for nm, v in out_chars.items():
        if nm.startswith("mcp__") or nm in ("Bash", "Read"):
            src = nm.split("__")[1] if nm.startswith("mcp__") else nm
            src_chars[src] += v; src_n[src] += out_n[nm]; src_big[src] += out_big[nm]
            src_max[src] = max(src_max[src], out_max[nm])
    for src, v in src_chars.items():
        rate("tool.out." + src + ".calls.per_week", src_n[src])
        rate("tool.out." + src + ".chars.per_week", v)
        metrics["tool.out." + src + ".avg"] = v // max(1, src_n[src])
        metrics["tool.out." + src + ".max"] = src_max[src]
        rate("tool.out." + src + ".over_25k.per_week", src_big[src])

    # ---- local add-ons (scripts/*.private.py, see private_sections) ----
    addon_lines, addon_metrics = private_sections(a.private_dir, {
        "projects_dir": a.projects_dir, "since": since, "now": end, "days": days, "examples": a.examples})
    metrics.update(addon_metrics)

    # ---- report ----
    L = []
    P = L.append
    P("# Claude Code usage scan")
    P("")
    P(f"Window: {since:%Y-%m-%d %H:%M} to {end:%Y-%m-%d %H:%M} UTC ({days:.1f} days). Sessions: {len(S)} "
      f"(+{empty_sessions} with no assistant turn skipped); subagent runs: {sub_n}. "
      + (f"Left out: {test_n} test-run session files (${test_cost:,.2f}; eval and temp-folder runs, "
         "`--include-test-runs` keeps them). " if test_n else "") +
      "Assistant usage counted once per message id (transcripts repeat it per content block). "
      "Secrets in examples are redacted.")
    if secrets_in_cmds:
        P("")
        P(f"**SECRETS: {secrets_in_cmds} command(s) carried a token-shaped value in plain text** "
          f"(where: {'; '.join(sorted(secret_where)[:6])}). Count only; never print or copy the value. "
          "The fix is rotation by the owner, raised first in the report.")
    if upload_headers:
        P("")
        P(f"Short-lived upload headers (not counted as secrets): {upload_headers} command(s) sent the one-upload "
          "authorization the Notion MCP returns for a file upload (it expires in minutes; ledger 11-15, 11-20).")
    P("")
    P("## 1. Spend and context")
    no_cost = sum(1 for x in S if x["cost"] is None)
    P(f"- Spend: ${spend:,.2f} (sum of per-session cost; a session that started before the window counts whole)"
      + (f"; {no_cost} session(s) have no cost record in the transcript yet (shown as $0), so this is a lower "
         "bound" if no_cost else ""))
    if gw:
        gw_proj = C(x["project"] for x in gw)
        P(f"- Gateway sessions (API key through an LLM gateway): {len(gw)} of {len(S)} ("
          + ", ".join(f"{k} {v}" for k, v in gw_proj.most_common(6)) + f"); replies through the gateway: "
          f"{sum(x.get('gw_turns', 0) for x in gw)}; spend ${sum(x['cost'] or 0 for x in gw):,.2f} at list price, inside "
          "the total above (the gateway's own bill can differ); API errors in them: "
          + (", ".join(f"{k} x{v}" for k, v in sorted(gw_err.items())) or "0")
          + " (401 / 403 = key or model refused, 429 = budget or rate limit)")
    else:
        P(f"- Gateway sessions (API key through an LLM gateway): 0 of {len(S)}")
    P(f"- Context tokens processed: {tot_tok/1e6:,.1f} M; share processed on turns above 200K: "
      f"{metrics['ctx.share_above_200k.pct']}%, above 300K: {metrics['ctx.share_above_300k.pct']}%")
    P("- By band (share of tokens, turns): " + ", ".join(
        f"{n} {round(100*band_tok[n]/tot_tok,1)}% ({band_turns[n]})" for _, n in BANDS))
    P(f"- Sessions past 300K: {len(over300)} (spend ${sum(x['cost'] or 0 for x in over300):,.2f}); past 200K: {len(over200)}")
    P(f"- Compactions: {dict(compacts) or 0}")
    if turn_ms:
        tm = sorted(turn_ms)
        P(f"- Turn duration: median {tm[len(tm)//2]/1000:.0f}s, p90 {tm[int(len(tm)*.9)]/1000:.0f}s ({len(tm)} turns)")
    P("- Top sessions by spend: " + "; ".join(
        f"{x['project']} {x['first']:%m-%d} ${x['cost'] or 0:,.0f} max {x['max_ctx']//1000}K"
        for x in sorted(S, key=lambda x: -(x["cost"] or 0))[:6]))
    P("- Main-session tokens by model: " + ", ".join(f"{k} {v/1e6:,.0f}M" for k, v in model_tok.most_common(5)))
    P("- Main model per session (the model of most of its replies in the window; synthetic replies left out): "
      + (", ".join(f"{k} {v}" for k, v in sorted(mdl_sessions.items(), key=lambda kv: (-kv[1], kv[0]))) or "none")
      + (f"; dominant: {dominant} ({mdl_sessions[dominant]} of {len(S) - scripted} sessions)" if dominant else "")
      + (f"; {scripted} scripted `claude -p` sessions left out" if scripted else ""))
    P("")
    P("## 2. Tool failures")
    P(f"- Tool calls: {sum(tool_calls.values())}; errors by tool: " + ", ".join(f"{k} {v}" for k, v in tool_err.most_common(10)))
    P(f"- Bash/PowerShell: {bash_calls} calls, {tool_err['Bash'] + tool_err['PowerShell']} errors. Classes:")
    for k, v in bash_err.most_common():
        P(f"  - {k}: {v}")
        for cmd, err in bash_ex[k]:
            P(f"    - `{cmd}` -> {err}")
    P(f"- Sessions by start source: " + ", ".join(f"{k} {v}" for k, v in starts.most_common())
      + (" (? = no SessionStart record inside the window: the session started before it)" if starts.get("?") else "")
      + f"; Windows-twin failures in forked sessions: {twin_fork}")
    if edit_err:
        P("- Edit/Write errors: " + ", ".join(f"{k} {v}" for k, v in edit_err.most_common()))
        for k, ex in edit_ex.items():
            for e in ex:
                P(f"  - {k}: {e}")
    if mcp_calls:
        P("- MCP calls (errors) by server: " + ", ".join(f"{k} {v} ({mcp_err[k]})" for k, v in mcp_calls.most_common(10)))
    P(f"- Bash commands using a heredoc (`<<`): {heredoc_used} of {bash_calls} (a quoting-rule behaviour signal "
      "even when none failed)")
    if exports:
        P("- Env vars re-exported inside commands (a profile/setup gap if frequent): "
          + ", ".join(f"{k} x{v}" for k, v in exports.most_common(8)))
    P("")
    P("## 3. Hooks")
    P("- Hook events: " + ", ".join(f"{t}/{e} {v}" for (t, e), v in hook_att.most_common(12)))
    if pre_blocks:
        P("- PreToolUse blocks (tool, script, count):")
        for (tool, script), v in pre_blocks.most_common(10):
            P(f"  - {tool} / {script}: {v}")
            for e in pre_ex[(tool, script)]:
                P(f"    - {e}")
    if hook_msgs:
        P("- Blocking errors after tools / at Stop (event, script, first line, count):")
        for (ev, script, msg), v in hook_msgs.most_common(12):
            P(f"  - {ev} / {script}: {v} x \"{msg}\"")
    if gate_notes:
        P("- Non-blocking lint notes after writes (event, script, count): "
          + ", ".join(f"{ev} / {script}: {v}" for (ev, script), v in gate_notes.most_common()))
    P(f"- Stop blocks \"{STOP_PROJECT_MD}\": {stop_blocks}, followed by an Edit/Write (or a shell write) of a PROJECT.md later in the "
      f"same session: {stop_followed}" + (" (not followed: " + "; ".join(stop_unfollowed) + ")" if stop_unfollowed else ""))
    if ss_sizes:
        P(f"- SessionStart hook output: {len(ss_sizes)} injections, max {max(ss_sizes)} chars, avg {sum(ss_sizes)//len(ss_sizes)}")
    P("")
    P("## 4. Skills and agents")
    P("- Skill calls this window (Skill tool): " + (", ".join(f"{k} {v}" for k, v in skills_win.most_common()) or "none"))
    P("- Slash commands this window: " + (", ".join(f"/{k} {v}" for k, v in cmds_win.most_common(15)) or "none"))
    never = [n for n in installed if skills_all[n] == 0]
    P(f"- Personal skills installed: {len(installed)}. Never invoked in any transcript: {', '.join(never) or 'none'}")
    P("- Last invocation per installed skill: " + ", ".join(f"{n} {skills_last.get(n, 'never')}" for n in installed))
    P("- Agent calls by type: " + (", ".join(f"{k} {v}" for k, v in agents.most_common(8)) or "none")
      + "; model argument: " + (", ".join(f"{k} {v}" for k, v in agent_model_arg.most_common()) or "none"))
    P("- Subagent runs by model actually used: " + (", ".join(f"{k} {v}" for k, v in sub_models.most_common()) or "none"))
    P("- Subagent runs by effort (runs, median minutes, median output tokens per run): " + (", ".join(
        f"{k} {v} ({statistics.median(sub_min[k]):.1f} min, {int(statistics.median(sub_out[k])):,} tok)"
        for k, v in sub_effort.most_common()) or "none"))
    P("- Subagent runs by type/effort: " + (", ".join(f"{t}/{e} {v}" for (t, e), v in sub_type_effort.most_common(10)) or "none"))
    P(f"- ToolSearch calls: {sum(toolsearch)} (max {max(toolsearch) if toolsearch else 0} in one session)")
    P("")
    P("## 5. Context weight")
    P("- Loaded on every message: " + ", ".join(f"{n} {b/1024:.1f} KB" for n, b in always if b))
    if proj_md:
        P("- Project CLAUDE.md files (size, sessions this window): " + ", ".join(f"{n} {b/1024:.1f} KB x{s}" for n, b, s in proj_md[:10]))
    P("- Tool output volume (chars total / calls / avg): " + "; ".join(
        f"{k} {v//1000}K/{out_n[k]}/{v//max(1,out_n[k])}" for k, v in out_chars.most_common(8)))
    P(f"- Tool results over 25K chars: {len(big_out)}")
    for n, nm, proj, inp in sorted(big_out, reverse=True)[:8]:
        P(f"  - {n//1000}K {nm} ({proj}): {inp}")
    P("- Cost per source, main session only (helper output is not counted): calls / chars total / avg / largest / over 25K")
    for src, v in src_chars.most_common():
        P(f"  - {src}: {src_n[src]} / {v//1000}K / {v//max(1, src_n[src])} / {src_max[src]//1000}K / {src_big[src]}")
    P(f"- Same file Read 3+ times in one session: {len(reads_rep)}"
      + (" - top: " + ", ".join(f"{f} x{n} ({p})" for n, p, f in sorted(reads_rep, reverse=True)[:6]) if reads_rep else ""))
    P("")
    P("## 6. Owner friction")
    P(f"- Interrupts: {interrupts}. API/system errors: {dict(api_err) or 0}. Owner asks about the time left: "
      f"{time_asks}. Calls to a tool that does not exist: {no_such_tool}")
    P(f"- Usage-limit hits (\"You've hit your ... limit\"): main-session replies {limit_main}, helper runs cut off "
      f"{limit_helper}" + (" - " + "; ".join(sorted(limit_where)[:6]) if limit_where else ""))
    P(f"- Final replies that asked the owner to type \"continue\" while the context was under {CONT_PCT}% (ledger "
      f"CI-43): {len(cont_asks)}" + (" - " + "; ".join(
          f"[{proj} {sid[:8]} {ts:%m-%d %H:%M}] {tok // 1000}K \"{one_line(phrase, 90)}\""
          for proj, sid, ts, tok, phrase in sorted(cont_asks, key=lambda x: x[2])[:3]) if cont_asks else ""))
    P(f"- Owner messages that read like a correction ({len(corrections)} candidates; read in context before counting any):")
    for proj, day, txt in corrections[:40]:
        P(f"  - [{proj} {day}] {txt}")
    if facets:
        fr = C()
        for j in facets:
            fr.update(j.get("friction_counts") or {})
        P(f"- /insights facets for {len(facets)} sessions, friction: {dict(fr.most_common(10))}")
        for j in facets:
            if j.get("friction_detail"):
                P(f"  - {one_line(j['friction_detail'], 220)}")
    P("")
    P("## 6b. Still needed? (hook catches and rule citations, for Step 1c after a model change)")
    hooks_t.report(P if a.still_needed else (lambda _line: None), still, a.settings)   # the keys are written either way
    if not a.still_needed:                         # about 6 KB that only Step 1c reads: kept out of the regular report
        P("- Written in full only with `--still-needed` (SKILL.md Step 1c); the `--json` file holds its keys "
          "(hook.catches.*, rule.cited.*) either way.")
    else:
        P(f"- Rule files in {a.rules_dir}: {len(rule_files)}. Sessions (of {len(S)}) in which Claude's own text, thinking "
          "or a tool input names the file, helpers counting for their session. This is a proxy for \"the rule was "
          "used\", not proof: the injected instructions and the owner's own messages do not count, and a rule can work "
          "without being named. \"In own words\" = named in Claude's text or thinking, not only in a tool input such "
          "as a helper's brief:" + ("" if rule_files else " none"))
        for n, sids in sorted(rule_cited.items(), key=lambda kv: (-len(kv[1]), kv[0])):
            P(f"  - {n}: {len(sids)}" + (f", in own words {rule_said[n]} (latest: " + ", ".join(x[:8] for x in sids[:3])
                                         + ")" if sids else ""))
    L.extend(addon_lines)
    P("")
    P("## 7. Metrics (per 7 days unless named otherwise)")
    P("Raw counts: the `--json` file also holds `<key>.count` for every `.per_week` key below (the window's own "
      "count, for the ledger's `Since Done:` tallies).")
    P("```json")
    P(json.dumps(metrics, indent=1, sort_keys=True))
    P("```")

    report = "\n".join(L) + "\n"
    for p in (a.out, a.json):            # a fresh session's scratchpad folder may not exist yet
        if p and os.path.dirname(p):
            os.makedirs(os.path.dirname(p), exist_ok=True)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(report)
    else:
        sys.stdout.write(report)
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            unused = {}                  # an installed skill with no call this window: its 0 is written, not missing
            for n in installed:
                if "skill.calls." + n + ".count" not in counts:
                    unused["skill.calls." + n + ".count"] = unused["skill.calls." + n + ".per_week"] = 0
            json.dump({**metrics, **counts, **unused, **still}, fh, indent=1, sort_keys=True)
    print(f"scan: {len(S)} sessions, {days:.1f} days, report {len(report)//1024} KB"
          + (f" -> {a.out}" if a.out else ""), file=sys.stderr)


if __name__ == "__main__":
    main()
