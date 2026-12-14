# Claude Code skills

Fifteen skills I built for [Claude Code](https://claude.com/claude-code) and use every day.
Most are workflow skills: they change *how* the agent works on a problem, not what domain it
works in. Five (`presentation-design`, `notion-router`, `feature-triage`, `tracking-docs`,
`life-analysis`) are domain skills instead, built around a specific kind of deliverable or tool -
four of those ship as fill-in **templates**, because their value is a map only you can draw.
Nothing here is tied to a particular language, framework, or company.

Install what you like, ignore the rest. Each skill is a self-contained folder.

---

## The skills

| Skill | Trigger | What it does |
|---|---|---|
| **e2e** | `/e2e` | Runs a full end-to-end, production-quality build as a phased pipeline: discovery, requirement lock, research, plan, execute, review, human feedback, testing. Phase 3 carries Musk's five-step algorithm (question every requirement, delete, simplify, accelerate, automate) and a System2 requirement lock (zero open questions, pre-mortem, read-back gate) in its own references. Works for software *and* for non-code deliverables (analysis, report, BI dashboard, deck). Resumable - it stores its own state in the project's `CLAUDE.md`. |
| **grill-me** | `/grill-me` | The light front door for small problems: before solving an issue, a fix or a half-formed idea, it asks you questions, each with its recommended answer, until it is about 95% sure what you want and what a good solution looks like. Then it reads its understanding back in 3-6 lines, and once you confirm, it solves. One question at a time, with independent questions batched together; a checkpoint file in `brainstorms/` only once a grilling gets long. Built on Matt Pocock's `grill-me` / `grilling` and Nate Herk's version. |
| **live-document** | `/live-document` | Sets up project memory that survives across sessions: a thin auto-loading `CLAUDE.md`, a living `PROJECT.md` read once per session (the map, state, decisions and key lessons) and a `project-memory/` folder holding every detail on demand, all maintained by *reconciling*, not appending, with hooks that keep the three layers consistent. This is the fix for "I keep losing context between sessions". |
| **project-partner** | `/project-partner` | The combined front door: scoping (the five-step algorithm and the System2 interview) plus cross-session memory (`live-document`) in one skill, for when you are starting something substantial and do not want to pick. Also the version built for the Claude desktop app. |
| **session-handoff** | `/session-handoff` | Produces a fixed-structure end-of-session summary (decisions, shipped changes, key files, running background jobs, verification steps, deferrals, open questions) so a fresh agent can pick up from the summary alone. Chat-only, writes no files. |
| **answer-format** | `/answer-format` | Fixes the shape of every substantial reply: **Summary** (what happened, plain words), then **Why** (reasoning, numbers, trade-offs), then **What you should do** last. Putting the actions at the bottom means you never hunt for your next step, and you can scroll up for the reasoning only when you want it. Includes paste-ready text for Claude desktop's personal-preferences box, where an always-loaded rule beats skill triggering. |
| **big-project** | `/big-project` | A thin personal working-style layer: answer format, one-action-per-line steps, no unilateral decisions, versioned code with full QA, validate-in-a-playground first. It delegates the real machinery to the three skills above rather than re-implementing it. Fork this one and put *your* preferences in `references/preferences.md`. |
| **claude-improve** | `/claude-improve` | A weekly review of how Claude Code is actually working for you, measured from its own session transcripts: spend, context size, failed commands, hook blocks, unused skills, repeated corrections. A ledger remembers every past recommendation and your answer (do it / later / never), so fixes get checked against their baseline the next week and a "never" is never raised again. No quota: some weeks the honest answer is "nothing new". Ships a read-only `scripts/scan.py` (Python, standard library). |

### How they fit together

```
   grill-me         small problem: ask until 95% sure, read back, solve
      ┆
      ┆  big work goes to e2e instead
      ▼
     e2e            lock the requirements, cut the scope, build it phase by phase
      │
      ▼
live-document       keep the state across sessions
      │
      ▼
session-handoff     hand off cleanly before /clear
      ┆
      ┆  once a week
      ▼
claude-improve      measure the sessions, fix what keeps going wrong
```

`project-partner` bundles e2e's scoping stage with `live-document`. `big-project` sits over all of it as a working-style layer,
and `answer-format` governs the shape of every reply along the way - it is the one skill here that is not
tied to a phase of work. `claude-improve` closes the loop from the outside: it reads what actually
happened across all the other sessions and turns it into fixes to the setup itself.

---

## Domain skills

Not part of the pipeline above - each is a standalone skill for a specific kind of work.

| Skill | Trigger | What it does |
|---|---|---|
| **presentation-design** | (auto) | Design principles for every deck, talk, or pitch: one idea per slide, real hard-won lessons on logos/SVGs/video embedding, typography that scales to the room, live-demo pacing, and a feedback loop that folds every correction back into the skill. Ready to use as-is. |
| **notion-router** | (auto) | Routes incoming notes, tasks, and ideas into the right place in *your* Notion workspace, and retrieves context from it. This one is a **template**, not a ready skill - it ships with a placeholder routing table and workspace map; fork it and fill in `references/notion-map-template.md` with your own pages and databases before it does anything useful. See its own `README.md` for the adaptation steps. |
| **feature-triage** | (auto) | Triages a planning cycle's feature requests (hundreds per quarter) for relevance to your specialty using a fleet of classifier subagents: a canary gate before any fleet spend, tiered two-pass triage, an arbitration ladder for contested rows, verification gates that distrust the subagents, and a retro loop that learns from your corrections every cycle. A **template** - fill in `references/classification-template.md` with your own relevance rules first. |
| **tracking-docs** | (auto) | Documents analytics-tracking events for an app portfolio with a gatekeeper workflow: resolve the app from a registry, interview for the *why*, ground every parameter against what is already documented, propose the full page, write only after an explicit yes, and hard-stop after every write. A **template** - fill in `references/app-registry-template.md` with your own apps and conventions first. |
| **life-analysis** | (auto) | Turns your personal life-tracking data in Notion into one self-contained interactive HTML report: trends, a correlation matrix, distilled journal synthesis (patterns, never chronology), and a closing "So What / Then What" mentor section with the beliefs your own data refutes. Read-only by rule. A **template** - fill in `references/data-sources-template.md` with your own databases first. |

---

## Install

**All of them:**

```powershell
git clone https://github.com/OsmanFurkanSimsek/claude-code-skills.git
cd claude-code-skills
pwsh ./install.ps1
```

**Just a few:**

```powershell
pwsh ./install.ps1 e2e live-document
```

**By hand** (any OS) - copy the folders you want into your skills directory:

```
Windows   %USERPROFILE%\.claude\skills\
macOS     ~/.claude/skills/
Linux     ~/.claude/skills/
```

Restart Claude Code afterwards, then type `/e2e` to check it loaded.

`install.ps1` overwrites a skill folder of the same name, so move your own version aside first if
you have edited one.

### Claude desktop app

`project-partner.skill` and `answer-format.skill` are those two skills packaged as desktop-app
bundles. Upload them in the desktop app's skill settings rather than copying the folders.
`answer-format` is the one most worth having there - see its `references/desktop-setup.md` for
the paste-ready preferences text that makes the format apply to every reply, not just the ones
where the skill happens to trigger.

---

## Optional extras

**`settings.example.json`** - the parts of my `~/.claude/settings.json` that are worth copying: a
`permissions.deny` list that blocks disk-wiping commands, `curl | sh` pipes, accidental
`npm publish`, and reads of `.env` / `~/.ssh` / `~/.aws` / cloud credential directories.

> **Read this before copying.** My real settings also run
> `"defaultMode": "bypassPermissions"` with `"skipDangerousModePermissionPrompt": true`, which
> means the agent stops asking before it acts. That is a deliberate trade I make on my own
> machine, and it is **not** in this example on purpose. Do not turn it on unless you have
> thought about what an agent can reach from your account. The deny list is a seatbelt, not a
> substitute for that decision.

**`CLAUDE.md.example`** - the global instruction file I load in every session. Its one real idea:
answer in the order *Summary → Why → What you should do*, with the actions last, because the
next thing you need is at the bottom of the message where your eyes already are.

**`statusline.ps1`** - a PowerShell status line showing model, a context-usage bar, session cost,
lines added/removed, elapsed time, and the current project. Wire it up via the `statusLine` block
in `settings.example.json`.

**`backup-setup.ps1`** - snapshots your `~/.claude` essentials (skills, hooks, agents, settings,
per-project memory) into a **private** git repo, so a dead machine costs you a clone instead of a
rebuild. It deliberately excludes `config.json` (your API key lives there) and credential files -
read the header comment before first use, and keep that repo private forever.

---

## Notes

- **Windows-first.** I work on Windows, so the helper scripts are PowerShell and some paths use
  `%USERPROFILE%`. The skills themselves are plain Markdown and work anywhere; only `install.ps1`,
  `sync-skills.ps1`, `backup-setup.ps1`, and `statusline.ps1` are Windows-specific.
- **Some skills reference each other.** `big-project` delegates to `live-document`,
  `session-handoff`, and `e2e`; `project-partner` subsumes `e2e`'s scoping stage and
  `live-document`. They degrade gracefully if a partner skill is missing, but they are better
  together.
- **`e2e`, `live-document`, `project-partner`, `session-handoff`, and `claude-improve` ship `evals/` suites.** If you
  modify one, run its suite before and after and require the score to hold. That discipline is the
  only reason these stayed reliable through a year of edits.

## Acknowledgements

Two phases of `e2e` are adapted from [gstack](https://github.com/garrytan/gstack) (MIT): its
Office Hours phase became `/e2e` Phase 1, and its CEO Review phase became Phase 2, both
substantially reduced in scope. The adaptations are credited inline in
`skills/e2e/references/office-hours-protocol.md` and `ceo-review-protocol.md`.

Everything else here is my own.

## Contributing

Issues and pull requests are welcome, especially bug reports of the form "skill X triggered when
it should not have" or "did not trigger when it should have" - trigger accuracy is the hardest
part of a skill to get right, and real misfires are the most useful thing you can send me.

## License

MIT - see [LICENSE](LICENSE). Use them, fork them, change them.
