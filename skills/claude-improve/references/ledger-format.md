# Ledger format

One markdown file holds every recommendation claude-improve has ever made. It is the review's
memory: a new run reads it first, so nothing is re-proposed, muted items stay quiet, and done items
get checked against their baseline.

## Template (copy when creating a new ledger)

```markdown
# Claude improve ledger

> Every recommendation from the claude-improve review, the owner's answer, and how we check
> it worked. Read in full at the start of each review; one heading per item. (If this project keeps
> a PROJECT.md, its Map points here.)
> Archive, grep only: `claude-improve-ledger-archive.md` holds every closed item in full, and "Checked, no action"
> lines and Runs rows older than 7 days; grep it for a candidate's keywords before raising one as new.

Last run: YYYY-MM-DD HH:MM UTC
Main model: <model id>

## Runs

| Date | Window | Sessions | Spend | New | Verified | Not working | Muted skipped |
|---|---|---|---|---|---|---|---|

## Open items

## Checked, no action

| Checked | Source | Point | Verdict and where it is handled |
|---|---|---|---|
```

`Main model:` is the model id the hooks and rule files were last judged for (SKILL.md Step 1c), as `scan.json` names it
(`model.dominant`: the model most main sessions in the window ran on, scripted `claude -p` runs left out). The review sets it, never the owner: on the
first run without the line, to the window's `model.dominant`; after a model change, to the new model once the Step 1c
questions are answered (a "too early" run leaves it as it is). It is what the next run compares with to see a change.

"Checked, no action" holds every /insights point or suggestion and every /doctor extension verdict that needed no
item, so the next run skips it (rule "Never redo audited work"). Re-open a line only when evidence after `Last run:`
changes it; then it becomes an item. An /insights point no session after `Last run:` backs gets at most one line
("no case after <Last run>"), however its title is worded in the new report.

## One item

```markdown
### CI-012 Shell commands break on paths with an apostrophe
- Status: done | Raised: 2026-09-27 | Answered: 2026-09-27 | Done: 2026-09-27 11:46 UTC
- Signal: bash.err.heredoc_eof.per_week; commands containing a path with `'`
- Evidence: 39 EOF errors in 10 weeks, 13 of them with the apostrophe path in the command
- Fix: rule "write scripts to a file, run by path" in ~/.claude/CLAUDE.md
- Verify by: bash.err.heredoc_eof.per_week below 2 (baseline 3.9)
- Since Done: 23 sessions (9 startup), 1 heredoc_eof error, through 2026-10-09 12:01 UTC
- Owner: "fix it"
- History: 2026-09-27 raised, approved, done
```

Fields:

- **ID** `CI-<n>`, never reused. Title in plain words: what goes wrong, not the metric name.
- **Status** - one of:
  - `open` - raised, no answer yet
  - `approved` - owner said do it; not done yet (planned chunk named in Fix)
  - `done` - fix in place, waiting for the metric to confirm
  - `verified` - the metric moved as expected (write before -> after in History)
  - `not working` - done, but the metric did not move; goes back to the owner
  - `waiting on owner` - the next step is the owner's (a setting, a rename, an account)
  - `later` - owner said not now; re-raise when the metric grows or at the second run after the answer
  - `muted` - owner said never; never raise again, never list, only count
  - `benign` - the agent checked a signal and found it is not a problem (say why in `Owner:`); skip
    it unless its numbers change shape. Saves the next run from re-investigating it.
- **Signal** - the scan metric key(s) and/or the pattern this rests on. This is what new candidates
  are matched against, so a muted item stays muted even when it comes back under new wording.
- **Evidence** - counts with their window, plus the example that convinced you.
- **Fix** - the smallest change and where it lives (file, hook, rule, skill).
- **Verify by** - metric key + target + baseline. Required before an item can be `done`.
- **Done** - when the fix landed (UTC). Only traffic after it counts when judging the fix.
- **Since Done** - the running tally a fix is judged on, so no run re-scans days an earlier run scanned:
  `<N> sessions (<M> startup), <count> <what the Verify by metric counts>, through <YYYY-MM-DD HH:MM> UTC`.
  Every `done` item has one, and so does a `later` or `not working` item that still watches its fix.
  - **Start:** when Done falls inside a run's window, `scan.py --since "<Done>" --until "<window end>"` gives the
    first numbers. An item from before this line existed (2026-10-09) gets it once: from the numbers its History
    already states through `Last run:` when they name sessions and the metric's count, else one
    `scan.py --since "<Done>" --until "<window end>"` run, which already covers this window.
  - **Each later run:** add the window's own counts from `scan.json` (`sessions.count`, `sessions.startup`, the
    metric's `<key>.count`) and set "through" to the window's end, the new `Last run:`. A session active across a
    window's edge counts in both windows' `sessions`, so that sum runs a little high; `startup` counts each fresh
    start once, and event counts never repeat. `scripts/quick_ledger.py --scan-json` prints these sums; it reads the
    count from `<key>.count` when Signal or Verify by names a `<key>.per_week`, so name the key there when one fits.
    With one key and a numeric target (`<key>.per_week below 2 (baseline 5)`, or `= 0` / a leading `0`) it also
    prints a suggested verdict (`Hint:`); a second condition in Verify by ("and ...", "; ...") keeps it "needs
    reading".
  - **Not a plain count:** a share keeps its numerator and denominator ("3 of 23 outputs untouched"); a median or
    another number that cannot be summed lists each window's value with its sessions ("10-09: median 1 in 11
    sessions; 10-10: median 2 in 6"). A metric only reading can count (owner asks, a test child) names the count
    read in context. A one-time full re-scan written into `Verify by` with its date (for example "judge on
    11-05 with `--since 10-08`") is the only planned re-scan.
- **Owner** - the owner's answer, verbatim when short; for `muted`, the reason.
- **History** - dated one-liners: raised, answered, done, verified / not working.

## Archive

The ledger is read in full every full run, so it holds only what every run needs: open items and the last 7 days
of checked lines and Runs rows. Everything else lives in an archive next to it, in the same project memory, read
only when needed: `<ledger name>-archive.md` (for `claude-improve-ledger.md`: `claude-improve-ledger-archive.md`).
The archive is grep only: never read it in full; grep it for a candidate's keywords, Signal or an item ID and read
only the matching section. It uses the ledger's section names, so `quick_ledger.py` counts it (one line; a missing
archive counts 0) and counts its closed items by status. The owner, 2026-10-30: "if things are getting long, move
them to project memory ... That way you don't have to read every time. You can read only when it's needed."

- `## Closed items` - the full entry of every closed item, word for word, newest first. Nothing of a closed item
  stays in the ledger: a candidate is matched by a grep of the archive (its Signal lines), and a regression check
  greps the item's `Verify by:` line there. (Ledgers from before 2026-10-30 kept a compact entry; moving those out
  is the same word-for-word move.)
- `## Checked, no action` - lines older than 7 days, word for word, oldest first (table rows under a copy of the
  table header, bullets after them).
- `## Runs` - Runs rows older than 7 days, word for word, oldest first, under a copy of the table header.
- `## Since Done window notes` - a `Since Done:` line that grew window-by-window notes: the ledger keeps the tally in
  the standard form plus "window notes: archive § CI-<n>", and the old line moves here under the item's heading.

When: at each run's Step 6, after the statuses are written. An item that became `verified`, `muted` or `benign`
moves, its whole entry, to the top of the archive's Closed items; checked lines and Runs rows dated more than 7 days
before the run move to the end of the archive's Checked section and Runs table. A move never edits a line: every
line stays, word for word, in one of the two files.

Matching a new candidate: the ledger first (open items, checked lines), then one grep of the archive for its
keywords and Signal. A hit in either is "already in the ledger" (rule "Never redo audited work"); a muted hit stays
muted.

## Housekeeping

- Open and active items (`open`, `approved`, `done`, `not working`, `waiting on owner`, `later`)
  stay under **Open items**, newest first.
- `verified`, `muted` and `benign` items move to the archive's **Closed items**, whole (§ Archive).
- "Checked, no action" lines and Runs rows older than 7 days move to the archive (§ Archive).
- The Runs table gets one row per run, never edited afterwards (a move to the archive is not an edit).
