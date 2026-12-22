---
name: local-handoff
description: Use when the user types /local-handoff, wants a locally run or small-context model to continue or finish a project, asks for per-job or per-session prompts for another AI, says a local model keeps running out of context, or comes back to have work done by a local model checked.
---

# Local handoff

Hand the rest of a project to a weaker, small-context coding model as a queue of small jobs, one fresh session per job, as many sessions at once as the user's setup allows, and later check what they did.

**Core principle:** the local model's context is the scarce resource. Everything it must read to do one job (shared rules + its brief + the code it touches + test output) has to fit with room to spare. You do the thinking that needs the whole project; it does edits that need one corner of it.

Two modes. Pick from what the user asked:
- **Make** (default): work out what is left and write the job queue.
- **Check** (`/local-handoff check`, "review what the local model did", or a `DONE.md` with notes exists and the user asks for a review).

Do the work in the main session. No subagents unless the user asks for them in that message.

## Make

### 0. Ask which setup will do the work, and plan for exactly that
The setup is three things: **how many agents at once, which model, how much context each agent gets**. For example "3x bonsai 75k", "2x qwen4 35b a3b 200k" or "1x qwen4 35b a3b 500k". Job size, stages, times and wording all follow from it, so settle it before cutting any job.

1. **If the message that started this handoff names the setup, use it. Otherwise always ask**, even when an earlier queue or your memory suggests one: the user switches between setups. Run `python "<this skill's folder>/scripts/plan_setup.py" --list` for the setups on this machine, then ask one question, "Which setup will run this queue?", with up to four likely ones as options (the setup in the existing `local-jobs/job.json` first, if there is one). Any other combination typed by the user is fine.
2. **Run `plan_setup.py "<the answer>"`.** It prints the limits per job, the highest safe thinking level, minutes per job at every number of agents, the stage width, and warnings. Use these numbers in steps 4, 4b and 4c instead of the examples there. If it says a part is missing, ask only for that part.
   - Pass `--fixed` with the tool's measured fixed prompt when you know it, `--speed` when it has none or the user gives one, `--output` for another tool's output limit, `--servers` and `--tool` for other folders.
3. **Act on every line starting with `!` before cutting jobs:**
   - *ASK which one:* two versions match (plain and heretic). Ask, unless the user already said.
   - *NO SERVER SETUP*, or *set to 1 at once, not 2:* the combination has never been started on this machine. Say so, name the nearest one that exists, and ask whether to plan for that or for the one they named (they may be about to make it, or run it elsewhere). Never present an untested setup as working. Making or changing server files is a separate task: only on their yes.
   - *Prompt caches NOT proven:* offer the test in 4b. Without a pass, tell the user to run one at a time until it is tested; the queue itself does not change.
   - *TOO SMALL:* say what would fix it, and do not write a queue that cannot fit.
   - *The tool's context does not match:* give the exact numbers to set.
4. **Several setups named** ("bonsai x3 by day, qwen4 200k at night"): run the script for each, take the smallest limits and the widest stages, and give the times for each.
5. **Record it:** put `"agents": N` and `"setup": "<the answer>"` in `job.json`, and name the setup in `SCHEDULE.md` and the report. If the user later changes to a setup with less context per agent, the jobs not yet run must be cut again; with more context or fewer agents, nothing changes.
6. After measuring something real (speed per agent, a cache test), write it into `setups.json` beside this file, so the next plan uses it instead of a guess.

The same queue must also run with FEWER agents than planned. Then settle:
- **Whether thinking effort can be set** for that model in that tool. Check what you know from this session or the tool's config; if you cannot tell, say so and give the recommendation anyway with the on/off fallback below. Never claim a model supports graded effort without evidence.
- **How far to trust it.** A model that has reported success with nothing written gets smaller jobs and a "confirm with `git log -1`" step in every brief.

Also settle, from the tool's config and session records where you can read them, not by asking:
- **The shell the tool runs commands in** (PowerShell, bash). Every command in `RULES.md` must be written for that shell and tested in it by you. Bash commands given to a PowerShell tool cost turns while the model works out replacements.
- **The fixed prompt**: what the tool sends before the job says anything (its instructions, tool list, skill list). Read it off the first turn of an earlier session. If the tool has a leaner agent or profile, say which one to pick and give both numbers. This is paid on every turn, so it matters more than anything in the briefs.
- **Whether the model server keeps the conversation in memory between turns** (prompt cache), and whether it does so for as many sessions at once as the setup has. See 4b.

Recommend a thinking effort for every job and write it as a `**Thinking:**` line under the job's title (one of `off`, `low`, `medium`, `high`, `xhigh`, `max`, then a dash and a short reason). The splitter copies it into `PROMPTS.md` above the prompt, because the user sets it in the tool before pasting. Thinking spends the same context the job needs, so use the lowest level that is safe:

| Effort | Use for |
|---|---|
| `off` | Mechanical work with a per-batch check: labels, table rows, renames, adding a button, transcribing a written spec |
| `low` | One small change with its test cases listed; a short script; a document update |
| `medium` | The default: a bounded fix or feature across two or three files, several small independent fixes, wiring with a clear check |
| `high` | Matching logic with must-not-match cases, a new module whose output is validated in code, a rule about what is trusted |
| `xhigh` | Security or accuracy rules where one missed case does real harm, a new module with many failure paths, changes where old tests must keep passing untouched |
| `max` | Rarely, and only for a job far below the size limits: a small, self-contained piece of hard reasoning. Never for a job that reads much code, because the thinking will crowd it out of the window |

If the tool lacks a level, use the nearest lower one it has. If it only has thinking on or off: `off` is off, everything else is on. If the model has no thinking mode, leave the line out and split `high` and above smaller instead. A job that is `high` or above and near the size limits should be split, since thinking and reading compete for the same window.

#### Which model for each job
A server runs one model at a time, so jobs that run at once share a model. **The setup from step 0 names the model for the whole queue:** leave the `**Model:**` lines out and write every brief for that model's weak points (below; for a model not listed there, say its weak points are unknown and write as for the weaker of the two). Only when the user runs one job at a time AND says they will switch models between jobs, recommend one for every job and write it as a `**Model:**` line directly under the job's title, above `**Thinking:**`: a model name, or `either (about the same)`, then a dash and a short reason. Say `either` whenever the evidence below shows no real difference for that kind of job; do not invent one. If a job mixes kinds, the harder kind decides, and a job that would need Qwen4 only for one part is better split. The splitter copies the line into `PROMPTS.md` above the thinking effort.

Evidence: one benchmark run each (a private app project, 2026-12-20; task: fix a planted time-zone bug from the user's symptoms, then a reminders feature across migration, setting, API, scheduler, phone buttons, `app.js` and docs; same tool, `local` agent, medium thinking). One run proves little, so treat this as a lean, not a law, and correct it after every **Check**.

| | Qwen4 35B A3B | Bonsai 2.5 27B |
|---|---|---|
| Score (100) | 85 | 80 |
| Bug, found from symptoms and fixed at the cause | yes, with a regression test | yes, with a regression test (same one-line fix) |
| Hidden feature tests | 15/16 | 15/16 by the spec (13/16 literally) |
| Spec items done | all but the README line, and it said so | missed the page's due-time field the prompt asked for, and the README |
| Follows existing patterns | yes (cancelled reminders the way the calendar alerts do) | deviated (deleted rows where 10 places in the code blank them) |
| Edits outside the job | none | broke an unrelated error message ("That notes are too long"), misaligned code |
| Own tests | 17, every layer (database check, settings page, routes, tick, page) | 19, task logic only (no routes, setting, scheduler or database check) |
| Judgement calls | made one, poorly reasoned (reused the app-health alert kind to break quiet hours) | made one, reasoned by analogy |
| Shared miss | wall-clock minus minutes across a clock change | same |
| Minutes / turns | 74 / 199 | 50 / 173 |
| Fresh input tokens | 859,000 | 336,000 |
| Long sessions | context compacted twice; the final report lost the part-1 explanation | no compaction |

| Kind of job | Model | Why |
|---|---|---|
| Bug fix in a named or findable spot, with a regression test | either (about the same) | Identical fix and test; Bonsai is faster |
| Mechanical: labels, table rows, renames, copying a written spec | either (about the same) — Bonsai is faster | Not benchmarked directly; nothing above separates them on this |
| New pure module with its own test file | either (about the same) | Both wrote sound logic and tests at this size |
| Feature that wires several layers (migration, setting, scheduler, alerts, routes) | Qwen4 | Did every item and copied the existing patterns; Bonsai skipped items and deviated |
| Page work in `app.js` (forms, fields, escaping) | Qwen4 | Bonsai left out a required field |
| "Do it the way X already does it" | Qwen4 | Bonsai invented its own way |
| Tests that must cover several layers | Qwen4 | Bonsai's tests stayed in one module |
| Date, time and time-zone arithmetic | either (about the same) | Both failed the same trap: state the rule verbatim in the brief and test it yourself at **Check** |
| A job near the size limits, or a long one | Bonsai, or split it | Qwen4 used 2.5 times the fresh input and lost its report to compaction |

Whichever model runs a job: for Bonsai, list every required item in **Do** as its own numbered step and name the existing function to copy; for Qwen4, write any judgement call (alert kind, quiet hours) into the brief as a decision, not a choice.

Known models:
- **Bonsai 2.5 27B, three at once (`bonsai2.5-27b-75k-x3`), on ninfer:** the user's setup for 3 tasks: 75,000 tokens of context for EACH task. Measured 2026-12-21: three conversations at once each kept their own prompt cache (99% of the prompt from cache on every later turn), and generation was about 66 tokens a second each with 3 running (198 together), 92 each with 2, 99 with 1. First reads are slow when three start together (7,000 to 10,000 tokens took 20 to 87 seconds). The same setup serves 2 tasks, still at 75,000 each; no setup tuned for 2 with a larger window exists. Kilo summarises a conversation at about its context minus its output limit, so with an output limit of 32,768 it came near 42,000 tokens; the user lowered that limit to 16,000 on 2026-12-21, so expect about 59,000 (inferred, not measured). Its server file is marked `fixed-concurrency`: the start script's "parallel tasks" question does not change it. For 2 agents leave the server alone and set Kilo Runner to "Use my number" = 2.
- **Bonsai 2.5 27B (`bonsai2.5-27b-262k`), in Kilo:** about 262,000 tokens of context. Benchmark above: the faster and cheaper of the two, with sound logic, but it drops explicit spec items, edits outside its job and drifts from existing patterns. Read every diff in full at **Check**.
- **Qwen4 35B A3B (heretic, 4-bit), on ninfer:** about 200,000 tokens of context shared with a second slot. Benchmark above: the stronger of the two on features that cross layers. Speed was about 20 tokens a second in one measured session (a virus scan was running); the user plans on 40, so ask which to use. Thinking can be turned off (`reasoning_effort: "none"`); whether the levels between are distinct in the user's tool is unverified, so give the on/off fallback. As a coding agent it completed small single-edit jobs and stalled, while reporting success, on long output and long context: keep lists to 30 items per job in batches of 5, and always require the commit check. Measured in Kilo (2026-12-17, four jobs): alone, a job took 7 and 18 minutes with 60,000 to 75,000 tokens read fresh; two sessions at once took over two hours each with 4.3 to 4.7 million tokens read fresh, because the sessions pushed each other's conversation out of the server's memory. One session at a time with THAT setup; it has not been retested since.
- **Kilo (desktop app):** the shell is PowerShell. The `code` agent's fixed prompt was about 44,600 tokens and the user's own `local` agent about 8,900: tell the user to pick `local`. Session records are in `~/.local/share/kilo/kilo.db` (SQLite; open read-only; tables `session` and `message`, where each assistant message's `data` JSON has `tokens.input`, `tokens.output`, `tokens.reasoning`, `tokens.cache.read`, `agent`). Never read the account or credential tables.

### 1. Establish the true state (verify, do not trust notes)
- `git status --short`, current branch, `git log --oneline` since the base branch.
- Run the full test suite yourself. Record the count and result.
- Read the project's own plan sources: `PROJECT.md`, `PATHWAY.md`, `NEXT-STEPS.md`, `HANDOFF.md`, `docs/**/plans`, `docs/**/specs`, ledgers under `.superpowers/`, TODO lists. Read an existing `local-jobs/DONE.md` if there is one.
- Find processes the earlier work left running and uncommitted files. Say what you found.
- Note the private files and hard rules of the project (secrets, never-do actions). They go in the rules file.

### 2. List what is left
One line per remaining piece of work, in dependency order, each marked: **ready** (requirements known), **needs a decision** (ask the user now, one batch of questions), or **yours** (see step 3). Include known defects from reviews, not only unbuilt features.

### 3. Decide what the local model should NOT do
Keep for yourself or the user, and say so in the report: anything needing a browser or a GUI, anything needing private data or credentials, pushes and releases, live actions on real sites, open-ended security review, and the final whole-branch review. A job that cannot be checked by a command the model can run is not a local-model job.

### 4. Cut the rest into jobs
Every job must pass all of these. If it does not, split it. **Use the limits `plan_setup.py` printed for the user's setup**; the table shows two of them as examples. More context than 200,000 does not make jobs bigger: weak models get worse in long conversations, so the extra is spare room.

| Limit | 75,000 tokens each (3 at once) | 200,000 tokens |
|---|---|---|
| Files edited | 1 to 3, named in the brief; at most one large one | 1 to 3, named in the brief |
| Changed lines, tests included | about 200 or fewer | about 300 or fewer |
| Reading needed (code and spec; measure: bytes / 4) | under about 8,000 tokens | under about 25,000 tokens |
| Thinking level | split an `xhigh` job unless it is far below the other limits | near the limits, split `high` and above |
| Check | one test module or one command with a known expected output | same |
| Dependencies | only jobs whose code it really uses, all named under **Needs** | same |
| Long lists (labels, fixtures, table rows) | 30 items per job, written 5 to 20 at a time with a check after each batch | same |

Sizing habits that work:
- A new pure module with its own test file first; a second job wires it in.
- Give each job its own files. Three jobs that each add a new file can run together; three jobs that all add to one store class cannot. Where a job would only append to a shared file, let it create a new one beside it instead (`TaskLists.kt` next to `TaskStore.kt`, its own query file, its own test file).
- Never ask for a whole large file to be read. Give function names and approximate line numbers and say "read about 80 lines around it". Name files that must never be opened whole.
- When a plan or spec already has the detail, point at exact line ranges ("read lines 380 to 388 only"), do not paste it.
- Put safety-critical constants and messages in the brief verbatim.
- Anything you could not verify in the code is written as "find it with this search; if you cannot, write what you found and stop".
- Remove exploration, because every search the model makes to learn something you knew is a turn that re-sends the whole conversation:
  - Name the existing tests the change will break and say what each should become. Find them by grepping the tests for the behaviour being changed.
  - Give the concrete values the tests need (defaults, addresses, limits), copied from the code, so the model never searches for them.
  - Say where new code and new tests go ("add after `test_name`").
  - Prefer a search string over a line number when an earlier job in the queue edits the same file, since line numbers will have moved.

### 4b. Plan for the setup's number of agents, and say it also works with fewer
**N is the number of agents from step 0. The same queue must run unchanged with fewer, down to 1.** Nothing in a brief may say how many are running. With N = 1 keep true needs and separate files anyway, so that the queue still works if the user moves to more agents; the stages are then a plain ordered list, and the cache test does not apply.

First check that the server can do it. Each session must keep its own prompt cache: run N short conversations of four turns together and compare the cached prompt tokens per turn. The Bonsai x3 setup passed (see Known models). Without separate caches, sessions make each other re-read everything on most turns, which measured about 15 times slower. If it fails, or cannot be tested, still write the queue this way, and tell the user to run it one at a time until it is tested.

**Separate copies.** Agents never share a working folder. One agent's half-written file or failing new test breaks the build for the others, and in compiled projects one bad file stops everything. `scripts/job.py` gives each job its own git worktree, tests it there, and merges it into `local-development` one at a time after a full check. See 5b.

**Find the real order.** Go through the jobs and ask of each earlier one: does this job call its code or use its table? Only then is it a need. Number order, "phase" order and "it feels later" are not needs. Then:
- Jobs that edit a common file (test files included) cannot overlap. Give them different files where that makes sense; otherwise let one need the other.
- Lay the jobs out in stages of up to N that need nothing from each other. Number them so that number order follows the stages. When N is more than 1, a stage of 1 is lost speed: look again for a false need or a shared file.
- Do the longest chain first. The queue can never finish faster than its longest chain, whatever the number of agents.

**When a job runs alone:** it measures speed or needs the model server to itself; it reads behaviour that open jobs change (a proof run); it writes the final docs; or it changes something every job builds on (build files, shared rules).

Write a `**Parallel:**` line in each brief, in one of these exact forms, because the user's Kilo Runner (https://github.com/lpliger/Kilo-Runner) reads them:
- `may run beside any job it does not need and that edits none of its files` (the normal case)
- `may run at the same time as one of these jobs: NN, NN. Never with any other job.` (only for a restriction that Needs and the files do not already show; it must be listed on both sides)
- `run alone — reason` (the reason must not mention the server, the cache or "one session at a time": the runner takes those as speed advice and overrides them)

Other things the runner relies on: `**Needs:** jobs 01 and 02 merged.` with the numbers straight after the word "jobs"; every edited file in backticks under **Where**; a unique **Commit message**; and a stop for a Check written on ONE line of `SCHEDULE.md` as `jobs 01 to 13 ... then stop and ask Claude for a Check`.

**`SCHEDULE.md`** (a `=== FILE: SCHEDULE.md ===` section; the splitter puts it at the top of `PROMPTS.md`):
1. The setup it was planned for, then a table of stages for N at once: stage, jobs, about how long.
2. **Running fewer than N** (when N is more than 1; for N = 3 a paragraph "Running 2 instead of 3" with the order in pairs): how to run fewer with THIS setup (from the script's warnings), the order, and the time. It is the same queue with the same prompts; start the next job whose needs are merged as soon as either agent stops. Say what changes: each agent is faster, the whole queue is slower, the context per agent stays what the setup gives.
3. The rule for starting early: a job may start as soon as every job under its **Needs** is merged (its note in `DONE.md` has a commit), even if its stage has not begun.
4. The Check stop, on one line.

### 4c. Estimate the time for each job
Write a `**Time:** about N minutes` line under each job's `**Parallel:**` line. The splitter copies it into `PROMPTS.md` and prints the total at the top. It is the model's running time for a job that passes first try, at the speed EACH agent gets with N running. `plan_setup.py` prints the minutes per thinking level for the setup; use those and adjust as below. Never present it as measured.

Time for a job = generated tokens ÷ speed + waiting. Generated tokens include thinking. Starting figures:

| Thinking line | Generated tokens (answer + thinking) | Waiting (reading new text, tool calls, test runs) | At 40 tokens a second |
|---|---|---|---|
| `off` | 3,000 | 3 min | about 5 min |
| `low` | 5,000 to 8,000 | 4 min | 5 to 10 min |
| `medium` | 8,000 to 15,000 | 5 min | 10 to 15 min |
| `high` | 20,000 to 30,000 | 6 min | 15 to 20 min |
| `xhigh` | 30,000 to 40,000 | 8 min | 20 to 25 min |

The table is fitted to two measured jobs (a `medium` one: 7 minutes, 7,200 generated tokens, 27 turns; an `xhigh` one: 18 minutes, 29,500 generated tokens, 37 turns). It holds only while the server's prompt cache works, which for several agents needs the separate caches of 4b. When the cache is lost, time is fresh input tokens ÷ about 500 a second, and the same jobs took over two hours.

- Scale only the generation part for another speed. With the Bonsai x3 setup (about 66 tokens a second each) that gives about 5, 10, 10, 15 and 20 minutes for `off` to `xhigh`; the last job in a line of three also waits for the others' builds.
- Waiting grows with the project's full test run: count three runs for `medium`, four or more for `high` and above, using the run time you measured in step 1.
- Adjust per job inside its level: more for several independent fixes, long lists, or code that must be found first; more for a job that calls the model server itself.
- Round to 5 minutes. The total time is not the sum of the jobs. Give one figure for N and one for each smaller number: add up the longest job of each stage at that width, with the script's minutes for that number. More agents share the model's speed, so 3 at once is about twice as fast as 1, not three times (measured 198 against 99 tokens a second).
- After a **Check**, compare with the commit times in `git log` and correct the table for the next queue.

### 5. Write the files
Write one source file (in the scratchpad) with a `=== FILE: name ===` line before each file's content, then split it:

`python "<this skill's folder>/scripts/split_jobs.py" SOURCE "<project>/local-jobs" "<project path as the model will see it>"`

Include a `=== FILE: job.json ===` section with the settings for `job.py` (its first lines explain them): `branch`, `copies` (a short folder name beside the project, such as `../<project>-jobs`, that the tool is allowed to edit), `agents` and `setup` (step 0; they set the wording of `PROMPTS.md`), `bring` (untracked files a build needs, never secrets), `allowed`, `test`, `all`, `show`, `failures`. The splitter then copies `job.py` into `local-jobs/` and the prompts tell each agent to work in its own copy.

It writes each file, `PROMPTS.md` (the schedule, then one paste-ready prompt per job with its thinking effort, estimated time and parallel line, and the total time) and an empty `DONE.md` (an existing one is kept). Copy the source into the folder as `_source.txt` so the queue can be edited and split again. Then keep these out of git: append `local-jobs/` and `NOTE.md` to `.git/info/exclude`.

### 5b. Create the `local-development` branch
The local model works on its own branch, so its commits are easy to tell apart, review and discard.
- The working tree must be clean first. If it is not, stop and ask the user what to do with the uncommitted changes.
- Record the starting point: `git rev-parse --abbrev-ref HEAD` (the base branch) and `git rev-parse --short HEAD`.
- `git switch -c local-development`. If the branch already exists: switch to it when it contains the base branch's tip (`git merge-base --is-ancestor <base> local-development`); otherwise ask the user before touching it. Never delete or reset it.
- Keep it checked out in the project folder, with nothing uncommitted: finished jobs are merged there. Jobs never edit the project folder. `job.py start NN` makes a copy on branch `job-NN`, and `finish NN` merges and deletes it.
- Try `job.py` for real before handing over, in a throwaway clone of the project so that the branch is untouched: start N jobs (at least two), change one file in each, finish them all at the same moment, and check that every commit and note arrives. Time `test` and `all` in a fresh copy. If the tool cuts commands off after a time limit, put the needed timeout in `RULES.md`.
- Name the branch `local-development`, the base branch and the base commit in `RULES.md`, with the rule "finished jobs reach `local-development` only through `job.py finish`; never commit, switch branch or push yourself".
- Do not push the branch. Tell the user to open the project folder itself on `local-development` in their tool, and to decline any offer of a new branch or worktree per session: `job.py` makes the copies.

In **Check**, the work to review is exactly `git log <base>..local-development`. Merging it into the base branch is the user's decision after the review; do not merge unless they say so.

**`RULES.md`** (first file; at most about 70 lines; the only shared reading):
1. One paragraph: what the project is, folder, branch, "one job per session".
2. Keep your context small: say that the whole conversation is re-sent every turn, then the rules. Send independent searches and reads together in one message; read about 60 lines around a match; never re-read what is already in the conversation; no web; no todo list (the brief's steps are the list).
3. Never do these: the project's hard rules and private files.
4. Commands, written for the tool's shell and run by you first: the `job.py` commands `start`, `test`, `finish` and `stop` with the job number, the timeout to give them, and what their output means. `test` and `finish` must print only the result, compile errors and what failed (set `show` and `failures`), never a whole test run. Any lint goes into `all`. If briefs show searches in another syntax, one line here says to use the search tool.
5. Working beside other agents: other jobs may be running. Read and edit only inside your own copy (give its full path), touch only the files the brief lists, and leave the project folder, other copies and `DONE.md` alone. A message about waiting for another job's build is normal.
5b. How to work: write all the job's tests first and see them fail once; run the module when a test should now pass, not after every edit (a small job needs under about eight runs); then write `NOTE.md` in the copy and run `finish` once, which commits, brings in the other jobs' work, runs the full suite and merges. If it stops, fix what it names and run it again; if that cannot be done, run `stop`. No git commands.
6. The project's one quality rule in two sentences (what the worst outcome is, and what to do when unsure).
7. The note format for `NOTE.md` (`finish` adds the heading and the commit and puts it in `DONE.md`), and: if unclear, do the clear parts and write the question; do not guess on security or correctness.

**Each job file `NN-short-name.md`** (20 to 40 lines):
```
# Job NN: plain title
**Model:** Qwen4 | Bonsai | either (about the same) — short reason   (only when there is a choice of model)
**Thinking:** off | low | medium | high | xhigh | max — short reason
**Parallel:** may run beside any job it does not need and that edits none of its files   (other forms: 4b)
**Time:** about N minutes
**Needs:** jobs MM and KK merged.       (only if it has a dependency)
**Goal:** one or two sentences: what and why.
**Where:** every file it edits or creates, in backticks; function names, approximate lines; files to create.
**Read:** exact line ranges of a plan/spec, if any.
**Do:** numbered steps, tests first, with the concrete test cases and exact values.
**Done when:** the commands that must pass.
**Commit message:** `...`
```
Write for a capable engineer who has seen none of the conversation: full sentences, real names, no shorthand from your own work.

### 6. Verify the briefs against the code
Before reporting: grep that every function, file, line range and command named in the briefs exists and says what the brief claims. Fix the briefs. Say which later jobs were written from a design without checking the code.

Check the schedule too, with a few lines of script: every need has a lower number, no two jobs in one stage share a file or need each other, no stage is wider than N, and the order also works with fewer agents. If the user has Kilo Runner, load the queue with its `queue_file.load` and use `may_overlap` and `check_point`, so that you test what will really run.

### 7. Report to the user
- Where the files are, how many jobs, and the measured size of rules + one job.
- How to run it: one NEW session per prompt in `PROMPTS.md`, up to N at once following the stages; close a session when it stops. Say plainly that fewer at once works with the same files, and exactly how to start the server and set Kilo Runner for each number.
- Which jobs are the risky ones (accuracy, security, anything irreversible) and which work stays with you or the user.
- The setup the queue was sized for, and any warning about it that is still open, the thinking effort per job (a count per level and which jobs are high or above), and the tool's context limit set to the model's real limit.
- The estimated time per job, and in total for N and each smaller number at once, the speed it assumes, and that it is an estimate (step 4c).
- That they should come back for **Check** after a phase, not only at the end, and that the briefs for later phases should be regenerated then (the code will have moved).
- An estimate of the tokens saved against running the same jobs on the cloud model the user names (ask which model and effort if they have not said; do not assume one). See 7b.

### 7b. Estimate the tokens saved
An agent re-sends its whole context on every turn, so a job costs far more than the text it reads. Estimate per job, then add up. State it as an estimate with a range of about half to double, and never turn it into money unless you have looked up the current price.

| Job size (by its thinking line) | Turns | Average context | Processed input | New input | Output |
|---|---|---|---|---|---|
| `off` / `low` | 12 | 22,000 | 260,000 | 25,000 | 4,000 |
| `medium` | 20 | 30,000 | 600,000 | 40,000 | 10,000 |
| `high` and above | 30 | 38,000 | 1,100,000 | 55,000 | 18,000 |

- **Processed input** is turns × average context: every token the model reads, most of it re-read from cache. **New input** is what is read for the first time (the tool's system prompt of about 15,000 tokens, the rules, the brief, the code, test output). Report both, because cached re-reads are billed far lower than new tokens and the user's plan limits may count them differently.
- Adjust the table when you know better: measure the rules and briefs (bytes / 4), and use the real system prompt size of the cloud tool if known.
- Then subtract what the handoff itself costs on the cloud model: making the queue (this session's work on it) and each **Check** pass, about 300,000 to 500,000 processed tokens per pass. Report the net figure, and say that a job the local model fails and you redo yourself saves nothing.
- After a **Check**, replace the estimate with what happened: jobs accepted without changes count as saved; jobs you fixed or redid do not.

## Check

1. Read `local-jobs/DONE.md` and `git log --oneline` since the handoff commit. Match each note to a commit. A note without a commit, or "done" without a diff, is not done. Then run `git worktree list`: a copy that is still there belongs to a job that stopped or was abandoned. Read its `NOTE.md` and diff before deciding what to do with it; never delete one with unmerged work without asking.
2. Run the full suite and the project's lint yourself. Report the real result.
2b. Measure the sessions from the tool's own records when you can read them: per job, the number of turns, the first turn's size (the fixed prompt), fresh input tokens against cached ones, generated tokens, minutes, and which tool calls were most frequent. A job whose fresh input is many times another's lost the prompt cache (sessions pushing each other out, or the tool rewriting the start of the prompt). Trust these numbers over the model's own account of where its tokens went: it cannot see the server and it guesses. Then change the rules, the schedule and the time table to match what you measured.
3. For each job, read the diff (`git show --stat`, then the diff of the files): does it meet the brief's **Done when**, did it touch files it should not, did it weaken or delete tests, did it break a rule in `RULES.md` (private files, banned calls, new dependencies)?
4. Give the risky jobs a real review: try to break them with inputs the brief did not list.
5. Report per job: accepted, needs a fix (say exactly what), or redo. Findings ranked by severity. Do not fix things silently.
6. Rewrite the queue: new small jobs for the fixes, and refreshed briefs for jobs whose code has moved. Re-run step 6 of Make.

## Common mistakes

| Mistake | Instead |
|---|---|
| One big handoff document the model reads every session | Rules file plus one brief; everything else stays unread |
| Jobs named after phases ("finish the settings window") | Jobs sized by the table above |
| "Read the plan" | Exact line ranges, or the facts copied into the brief |
| Trusting "done, all tests pass" | Check the commit, the diff and the suite yourself |
| Giving it browser checks, live sites, or pushes | Keep those; say so |
| Briefs written from memory | Grep every name and line number first |
| Letting a session continue to the next job | New session per job |
| Assuming the setup from last time, or planning for a setup that has never started | Ask, run `plan_setup.py`, and pass its warnings on |
| Planning several sessions because the server has several slots | Test that each session keeps its own prompt cache; use the per-agent context, not the model's maximum |
| Several agents in one folder | One copy per job through `job.py` |
| A chain of needs copied from the number order | Needs only where the code is used; own files per job; stages as wide as the setup |
| A queue that only works at the planned number | Same queue with fewer agents; say so in `SCHEDULE.md` and the report |
| Commands written for bash when the tool runs PowerShell | Find the tool's shell first; run every command in it yourself |
| "Run the tests after each piece" | Tests first, then run when a test should pass; one job made 50 test runs under the old rule |
| Tuning briefs while the tool's fixed prompt is 45,000 tokens | Measure the first turn; pick the leanest agent the tool has |
