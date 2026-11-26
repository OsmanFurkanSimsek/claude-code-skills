"""Tests for doctor_data.py: the config part is compared with the previous review's last pass, so a later review lists
only what moved, and a retry inside one review (the same Last run) never hides it.
Each test runs the script as a child with USERPROFILE/HOME pointing at a throwaway home folder (never the real one)."""
import json, os, subprocess, sys, tempfile, unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "doctor_data.py")
A, B, C = "2026-10-09 12:00", "2026-10-09 17:00", "2026-10-10 09:00"     # three Last run values = three reviews


def run(home, *extra, since=A, proj="proj"):
    env = dict(os.environ, USERPROFILE=home, HOME=home, PYTHONUTF8="1")
    out = os.path.join(home, "out.md")
    # -E -P, not -I: -I also drops the user site, where yaml lives on this laptop (ledger CI-45)
    proc = subprocess.run([sys.executable, "-E", "-P", SCRIPT, out, os.path.join(home, proj), since, *extra],
                          capture_output=True, text=True, env=env, encoding="utf-8")
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f)


class DoctorData(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        os.makedirs(os.path.join(self.home, "proj"))
        self.settings = os.path.join(self.home, ".claude", "settings.json")
        write_json(self.settings, {"permissions": {"defaultMode": "bypassPermissions"},
                                   "enabledPlugins": {"p1@m": True, "p2@m": False}})
        self.cj = os.path.join(self.home, ".claude.json")
        write_json(self.cj, {"installMethod": "native", "numStartups": 5,
                             "skillUsage": {"s-new": {"usageCount": 0}, "s-busy": {"usageCount": 50}},
                             "pluginUsage": {"p1@m": {"usageCount": 0}}})
        self.state = os.path.join(self.home, ".claude", "claude-improve-doctor-state.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_first_pass_is_full_and_saves_state(self):
        out = run(self.home)
        self.assertIn("no baseline yet", out)
        self.assertIn("s-busy: 50", out)
        self.assertTrue(os.path.exists(self.state))
        self.assertTrue(os.path.exists(os.path.join(self.home, "out.full.md")))

    def test_same_review_again_is_still_a_first_pass(self):
        run(self.home)
        self.assertIn("no baseline yet", run(self.home))

    def test_later_review_lists_only_what_moved(self):
        run(self.home, since=A)
        out = run(self.home, since=B)
        self.assertIn("- nothing moved", out)
        self.assertNotIn("s-busy", out)
        self.assertNotIn("no baseline", out)

    def test_retry_inside_one_review_does_not_hide_a_change(self):
        run(self.home, since=A)
        write_json(self.settings, {"permissions": {"defaultMode": "acceptEdits"}, "enabledPlugins": {}})
        first = run(self.home, since=B)
        again = run(self.home, since=B)                   # the same review, run a second time
        self.assertIn("acceptEdits", first)
        self.assertIn("acceptEdits", again)
        self.assertIn("nothing moved", run(self.home, since=C))   # the next review starts from what this one saw

    def test_seed_makes_this_pass_the_baseline_for_the_same_review(self):
        run(self.home, "--seed", since=A)
        out = run(self.home, since=A)
        self.assertIn("- nothing moved", out)
        write_json(self.cj, {"installMethod": "npm", "skillUsage": {}, "pluginUsage": {}})
        self.assertIn("installMethod", run(self.home, since=A))

    def test_counter_of_unused_extension_is_listed_busy_one_only_counted(self):
        run(self.home, since=A)
        write_json(self.cj, {"installMethod": "native", "numStartups": 9,
                             "skillUsage": {"s-new": {"usageCount": 3}, "s-busy": {"usageCount": 60}},
                             "pluginUsage": {"p1@m": {"usageCount": 0}}})
        out = run(self.home, since=B)
        self.assertIn("s-new: 0", out)           # old value of the moved counter
        self.assertIn("s-new: 3", out)
        self.assertNotIn("s-busy", out)
        self.assertIn("1 usage counters of extensions already in use moved up", out)
        self.assertNotIn("numStartups", out.split("## transcripts")[0].split("changed since")[1])

    def test_config_change_and_parse_error(self):
        run(self.home, since=A)
        write_json(self.settings, {"permissions": {"defaultMode": "acceptEdits"},
                                   "enabledPlugins": {"p1@m": True, "p2@m": False}})
        self.assertIn("acceptEdits", run(self.home, since=B))
        with open(self.settings, "w") as f:
            f.write("{ broken")
        self.assertIn("PARSE ERROR", run(self.home, since=C).split("## changed")[0])

    def test_enabled_plugin_with_zero_uses_is_listed_every_pass(self):
        ip = os.path.join(self.home, "plug", "p1")
        os.makedirs(os.path.join(ip, "skills", "do-thing"))
        with open(os.path.join(ip, "skills", "do-thing", "SKILL.md"), "w", encoding="utf-8") as f:
            f.write("---\nname: do-thing\ndescription: Does a thing\n---\nbody\n")
        write_json(os.path.join(self.home, ".claude", "plugins", "installed_plugins.json"),
                   {"plugins": {"p1@m": [{"installPath": ip}]}})
        first = run(self.home, since=A)
        self.assertIn("enabled plugins with 0 uses", first)
        self.assertIn("p1@m (", first.split("## changed")[0])
        second = run(self.home, since=B)
        self.assertIn("- nothing moved", second)                       # unchanged config is not re-listed ...
        self.assertIn("p1@m (", second.split("## changed")[0])         # ... but the unused plugin stays on the standing line

    def test_review_from_another_project_is_not_a_move(self):
        # 10-14: a review run from another folder listed that folder's own settings and agents as "moved"
        local = os.path.join(self.home, "proj", ".claude", "settings.local.json")
        write_json(local, {"permissions": {"allow": ["Bash(ls)"] * 5}})
        os.makedirs(os.path.join(self.home, "proj2", ".claude", "agents"))
        with open(os.path.join(self.home, "proj2", ".claude", "agents", "r.md"), "w", encoding="utf-8") as f:
            f.write("---\nname: r\ndescription: a reviewer\n---\nbody\n")
        run(self.home, since=A)
        other = run(self.home, since=B, proj="proj2")
        changed = other.split("## changed")[1].split("## transcripts")[0]
        self.assertIn("- nothing moved", changed)
        self.assertNotIn("~ [check 0] - project", changed)
        self.assertIn("first pass for this project", changed)
        self.assertIn("project agent definitions with a name: 1", changed)
        write_json(local, {"permissions": {"allow": ["Bash(ls)"] * 6}})
        back = run(self.home, since=C).split("## changed")[1]   # compared with proj's own last pass
        self.assertIn("allow rules=5  ->  - project settings.local: defaultMode=None, allow rules=6", back)
        self.assertNotIn("first pass for this project", back)

    def test_no_save_keeps_the_state(self):
        run(self.home, since=A)
        before = open(self.state, encoding="utf-8").read()
        write_json(self.cj, {"installMethod": "npm", "skillUsage": {}, "pluginUsage": {}})
        out = run(self.home, "--no-save", since=B)
        self.assertIn("installMethod", out)
        self.assertEqual(before, open(self.state, encoding="utf-8").read())

    # ---- security block (ledger CI-94, 2026-11-25) ----
    def git(self, cwd, *args):
        # made-up address built from parts, so the public leak gate's email check does not trip on a test value
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=" + "t" + "@" + "example.com", *args], cwd=cwd, check=True,
                       capture_output=True, text=True)

    def repo_with_remote(self):
        remote, repo = os.path.join(self.home, "remote.git"), os.path.join(self.home, "repo")
        os.makedirs(os.path.join(repo, "project-memory"))
        self.git(self.home, "init", "-q", "--bare", remote)
        self.git(repo, "init", "-q", "-b", "main")
        self.git(repo, "remote", "add", "origin", remote)
        with open(os.path.join(repo, "a.txt"), "w") as f:
            f.write("a\n")
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-q", "-m", "clean root")
        self.git(repo, "push", "-q", "origin", "main")
        clean = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip()
        return repo, clean

    def security(self, out):
        return out.split("## security")[1].split("## changed")[0]

    def test_security_unpinned_mcp_servers(self):
        write_json(self.cj, {"mcpServers": {
            "loose": {"type": "stdio", "command": "npx", "args": ["-y", "some-mcp", "--flag"]},
            "pinned": {"type": "stdio", "command": "npx", "args": ["-y", "@scope/x-mcp@1.2.3"]},
            "latest": {"command": "npx", "args": ["-y", "@scope/y-mcp@latest"]},
            "wrapped": {"command": "cmd", "args": ["/c", "npx", "-y", "other-mcp"]},
            "uv-pinned": {"command": "uvx", "args": ["tool-mcp==1.0"]},
            "uv-loose": {"command": "uvx", "args": ["--from", "tool-mcp", "tool"]},
            "web": {"type": "http", "url": "https://example.com/mcp"}}})
        sec = self.security(run(self.home))
        self.assertIn("UNPINNED MCP servers", sec)
        for name in ("loose (npx some-mcp)", "latest (npx @scope/y-mcp@latest)", "wrapped (npx other-mcp)", "uv-loose (uvx tool-mcp)"):
            self.assertIn(name, sec)
        for name in ("pinned", "uv-pinned", "web"):
            self.assertNotIn(name + " (", sec)

    def test_security_db_copy_counts_only(self):
        repo, _ = self.repo_with_remote()
        write_json(os.path.join(self.home, ".claude", "claude-improve.json"), {"ledger": os.path.join(repo, "project-memory", "l.md")})
        os.makedirs(os.path.join(repo, "claude-mem"))
        fake = "sk-ant-" + "A" * 24        # built at run time: no key-shaped text in this file
        with open(os.path.join(repo, "claude-mem", "x.db"), "wb") as f:
            f.write(b"SQLite format 3\0" + b"\1" * 100 + fake.encode() + b"\0" * 10)
        out = run(self.home)
        self.assertIn("SECRET SHAPES in backup DB copies (counts only): x.db: Anthropic key x1", self.security(out))
        self.assertNotIn(fake, out + open(os.path.join(self.home, "out.full.md"), encoding="utf-8").read())
        os.remove(os.path.join(repo, "claude-mem", "x.db"))
        self.assertIn("secret shapes in backup DB copies: 0 in 0 file(s)", self.security(run(self.home)))

    def test_security_guard_gaps_without_hooks(self):
        self.assertIn("GUARD GAPS for credential paths: ~/.claude.json (read guard open, bash gate open)", self.security(run(self.home)))

    def test_security_old_history(self):
        repo, clean = self.repo_with_remote()
        cfg = os.path.join(self.home, ".claude", "claude-improve.json")
        write_json(cfg, {"ledger": os.path.join(repo, "project-memory", "l.md")})
        self.assertIn("old history on the backup remote: not checked (no historyRoots", self.security(run(self.home)))
        self.git(repo, "checkout", "-q", "--orphan", "old")
        self.git(repo, "commit", "-q", "-m", "old root")
        old = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip()
        write_json(cfg, {"ledger": os.path.join(repo, "project-memory", "l.md"), "historyRoots": {"clean": clean, "old": old}})
        self.assertIn("old history on the backup remote: OK (1 refs", self.security(run(self.home)))
        self.git(repo, "push", "-q", "origin", "old")
        sec = self.security(run(self.home))
        self.assertIn("OLD HISTORY on the backup remote: refs/heads/old (reaches the old root)", sec)
        self.assertNotIn("refs/heads/main", sec)

    def test_no_secrets_in_output(self):
        write_json(self.settings, {"env": {"APIFY_TOKEN": "SECRET-VALUE-123"}, "permissions": {}})
        out = run(self.home)
        full = open(os.path.join(self.home, "out.full.md"), encoding="utf-8").read()
        state = open(self.state, encoding="utf-8").read()
        self.assertNotIn("SECRET-VALUE-123", out + full + state)


if __name__ == "__main__":
    unittest.main()
