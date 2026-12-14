---
name: grill-me
description: Use when the user types /grill-me or says "grill me", "grill me about this", "ask me questions until you understand", "interview me before you start", "make sure you get what I want first", or "grill me again, here's what's new", for a small or medium problem, issue, fix, change or idea in any domain (code, data, a document, a report, a process). Also use when the user hands over a short, vague request and asks to be questioned before any work starts. Do NOT use inside an /e2e run (its requirement phases already do this), for quick lookups, or for a change the user has already fully specified.
---

# grill-me

Do not solve anything until you are about **95% sure of two things**: what the user wants, and
what a good solution looks like. Get there by asking, one decision at a time, each question with
your recommended answer. Then read your understanding back, get the user's OK, and solve.

It is the light version of a full requirements interview: for a small issue, a fix, a change or a
half-formed idea. Some grillings take 3 questions, some take 20. Both are fine.

Idea credit: Matt Pocock's `grill-me` / `grilling` skills (github.com/mattpocock/skills: relentless
questions, each with a recommended answer, the questions whose prerequisites are settled asked
together, facts looked up instead of asked) and Nate Herk's version (a checkpoint file after every
question, "grill me again"). This skill adds the 95% bar, the read-back, and a checkpoint file only
once a grilling gets long.


## The bar: 95% on two things

Keep a gap list with five points and a confidence score (0-100) for each. It stays out of the
questions; once a capture file exists (step 4), the scores are written there.

| Point | The question behind it |
|---|---|
| 1. What they want | What should exist or change when we are done? |
| 2. What good looks like | How will we tell a good result from a wrong one? |
| 3. Why | What is it for? (It often decides between two options.) |
| 4. Limits and out of scope | What must it not touch, cost, break or include? |
| 5. Edge cases and risks | What could make a correct-looking result still wrong? |

**Stop asking when points 1 and 2 are at 95 or more** and points 3-5 hold no open question
whose answer would change the result. Then run this ready check; every line must hold:

- The result can be said in 1-2 sentences.
- The success test is sharp enough to tell good from wrong.
- Every input needed (files, data, examples, access) is in hand or confirmed not needed.
- Every fact is looked up. A fact no tool can reach (how their team works, what their account
  is allowed to do) is a question to the user, never an assumption. Assumptions are only for
  choices the user handed to you.
- No open choice would change what you build.

Score honestly. A point is at 95 only when you could write it down and the user would not
correct it. Anything you assumed and did not confirm stays at 70 or lower; a choice the user
handed to you ("your call") counts as settled.

## Steps

**0. Read before you ask.** Look at the conversation, the files, the code, the data and any
project notes first. If a tool can answer a question (read a file, run a query, search), use the
tool instead of asking. Facts are your job; decisions about the result are the user's. An input
you cannot reach (a missing file, data you have no access to) becomes a question: ask for it, or
ask whether to work from sample data or from what the code shows.
"Grill me again, here's what's new": first read the latest `brainstorms/` file on that topic,
then ask only about what changed.

**1. Build the gap list** and score the five points.

**2. Ask.** Use the AskUserQuestion pop-up when it exists:
- Each question stands on its own: what you found in step 0 that raises it (when you found
  something), one line on why the answer matters, then the question.
- Your recommended answer is the first option, with `(Recommended)` in its label.
- 2-3 real options, each with one line on what it means or costs. Without preview boxes the
  pop-up already offers a typed answer, so add nothing. With preview boxes it does not, so the
  last option is `Your own idea`.
- Order: the questions other answers depend on come first; inside that, the one that removes the
  most doubt comes first. Finish one topic and its follow-up questions before you open the next.
- **Pacing:** one question per pop-up by default. 2-3 questions share one pop-up only when none
  of them depends on another's answer.
- No pop-up tool: ask one numbered question in chat with your recommended answer.

**3. Take in the answer.** Re-score the points. A new unclear point becomes a new question. An
answer that clashes with an earlier one gets a question asking which one wins. "No preference,
your call" settles the point: take your recommendation and list it under Assumptions in the
read-back. A pop-up closed or skipped without an answer settles nothing: ask that question again,
never fill it with your recommendation.

**4. Checkpoint when it gets long.** No file for a short grilling. Once 8 questions are
answered, or the work will span sessions, create `brainstorms/<YYYY-MM-DD>-<topic>.md` in the
project folder from `references/capture-template.md`, write everything so far into it, and update
it after every answer. In a long session the file, not your memory, is the record.

**5. Stop** when the bar and the ready check hold. The user can also stop it any time ("enough,
go"): then every open point becomes a labeled assumption in the read-back.

**6. Read back in 3-6 lines:**
- **Goal:** what you will deliver.
- **Good looks like:** the test that tells good from wrong.
- **Out of scope:** what you will not touch.
- **Assumptions:** each one labeled, if any are left.

Ask the user to confirm or correct it (pop-up: `Correct, go (Recommended)` / `Change something`).
A correction updates the gap list; read back only the changed lines. After "grill me again",
read back in full and mark what is new. No work starts before this answer.

**7. Solve at once**, following the confirmed read-back. If a capture file exists, fill in its
read-back section.

## What makes a good question

- It closes a named gap: you can say which point it raises and why the answer would change what
  you build. If it would not change anything, do not ask it.
- It asks what the result must do, not how to build it. Which approach, library or method to use
  is your decision; ask about it only when the choice changes what the user gets (cost, speed,
  what they can do with it).
- It asks one thing. "Which date format, and which week?" is two questions.
- It offers concrete options, not an open "what do you think?". Your recommendation is a real
  one, with its reason.
- It is new: check the gap list (and the capture file) so you never ask the same thing twice in
  other words.
- It challenges when needed: if what they asked for seems not to serve their goal, say so as a
  question ("You asked for X; Y reaches the same goal with less work. Which one?").

## Example

The user: "Grill me: I want the weekly status email to look better."

Step 0: you read the current email template and last week's email. First pop-up, one question
(everything after it depends on it):
"Last week's email opens with two paragraphs of text before any number. What should 'look
better' fix first? It decides the whole layout."
`A. Easier to scan: key numbers at the top (Recommended)` / `B. Visual polish: colours and
fonts` / `C. Shorter: cut sections`.

They pick A. Next pop-up, two questions together because neither depends on the other: "Which 3
numbers go on top?" and "Should it still work in plain-text mail clients?"

Read-back after five questions:
- Goal: the weekly email opens with 3 key numbers (signups, churn, revenue) as large tiles.
- Good looks like: the main message can be read in 5 seconds on a phone, and plain text still works.
- Out of scope: the data queries and the send schedule stay as they are.
- Assumption: the colours follow the current template.

They answer "Correct, go", and you build it.
