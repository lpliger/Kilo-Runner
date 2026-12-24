---
name: local-handoff-long-range
description: Use when the user types /local-handoff-long-range, or wants a local model to work through a project unattended for a day or more, such as while they are away, over a weekend or a week.
---

# Local handoff, long range

A `/local-handoff` queue that runs for days with nobody there. **Read `../local-handoff/SKILL.md` first (the skill folder beside this one) and follow it.** Everything in it holds, scripts and file formats included, except what this file changes.

**Core principle:** nobody can answer, correct or notice. In a normal queue a wrong turn costs one job until the next Check. Here it costs every job after it. So all decisions are made before the start, the code's joints are fixed before the start, and one failed job must cost as few others as possible.

**Second principle:** spend as little cloud usage as that allows. You decide and give examples; the local models write the tests and look for bugs first. In a 44-job queue measured on 2026-12-23, where Claude wrote the tests and a wide contract, it used 299,000 output tokens: tests and contract were about 80% of the text, briefs about 8%. **The saving from this leaner way is not measured yet** (guess: half or more), and weaker tests may cost it back at Check.

Modes: **Make** (default) and **Check** (`/local-handoff-long-range check`, after the rehearsal or on the user's return).
**Full** (`/local-handoff-long-range full`) is the costlier, safer way, only when the user asks: see "Full mode" below.

## What the runner does with the queue
The queue runs in Kilo Runner with **Long-range jobs** on. If the user's copy has no such button, say so: without it, one problem stops the queue.
- A job gets up to 3 fresh chats of 2 hours at most, all in the same private copy, then it is set aside. Jobs that need it never run; all others do.
- An agent that asks a question loses that try. So does one without activity for 30 minutes, or with one command running for over an hour.
- It starts any job that is ready as soon as an agent is free, in number order. When nothing is left it goes to the user's **Next queues**, then stops. It never invents work.

## Make: what changes

### 0. Three more things to settle
Ask with the setup question, in one batch, only what the user has not said:
1. **When it starts, for how long, and whether a rehearsal day is possible before that** (step 8). Without a rehearsal, say plainly that the first mistake in the foundation will be found on their return.
2. **What matters most**, if it cannot all be done, so that it gets the low numbers.
3. **Which models may touch it.** A failed job may be retried by a second local model, or by a cloud model if the user allows that for this project. Then write every brief for the weakest of them and the smallest context, and if a cloud model may see it, nothing private may be in a brief, `RULES.md` or the project files it names.

If this session runs on a costlier model than Sonnet, also say that Make can run on Sonnet (`/model`) and would use less of the weekly limit, and let the user choose.

### 1. Ask every open question now
Go through all the work that is left, down to the last job, and list every decision someone would have to make on the way: names, formats, limits, wording, look, what happens on bad input. Settle small ones yourself and list them. Ask the user the ones that change the result, in one batch. Record them all in `docs/decisions.md` (committed), and copy what a job needs into its brief.

Work that hangs on a decision nobody can make yet stays out of the queue. Name it in the report.

### 2. Fix the joints first: the contract
Later jobs are written against code that does not exist yet, and nobody can correct their briefs. So you write the parts that jobs share, and commit them on `local-development` before the queue starts. **Write only the joints:**
- Stubs only for what more than one job uses. Each is a signature, one line of meaning, and a body that fails with the words `not implemented` (`raise NotImplementedError("not implemented")`, `throw std::logic_error("not implemented")`). What only one job uses, that job creates in its own files.
- The project still builds and `all` passes with the stubs.
- Do not read back files you have just written, and keep command output short.

Put the contract files and the acceptance folder in `"fixed"` in `job.json`: `finish` refuses a job that changes them.

Every name in a brief must then exist in the committed code, so step 6 of the base skill ("verify the briefs against the code") holds for the last job as much as for the first. A job whose brief you cannot verify this way is not ready: extend the contract, or leave the job out.

If a part is too uncertain for a contract, it is not work for an unattended run. Say so instead of guessing.

### 2b. Examples instead of tests
For each feature write 3 to 6 **examples** in `docs/decisions.md`: exact input, exact expected result, at least one bad input. Write no test files. Exception: rules where a wrong result does real harm (security, money, deleting the user's data) still get your own tests, written against the contract, each seen to fail first.

Acceptance tests live in their own folder or tag, outside the `all` command, because they fail until the feature exists. A brief names those its job must satisfy: ``**Accept:** `TestName`, `OtherTest` ``. `job.py finish` merges only when they pass.

### 3. Cut wide, not deep
- **Tracks:** split the work into parts that touch only through the contract. A track that breaks must leave the others running.
- **Needs only where a stub will not do.** A job that calls a contract function can be written and tested with a fake; one integration job per track, which needs the others, then runs the real pieces together. Its `**Accept:**` line repeats the acceptance tests of its whole track, so that work broken by a later job is found.
- **A test job before each feature.** One job per feature (or per track, if it stays under 45 minutes) turns the examples into the acceptance tests. Its brief has, besides the usual lines:
  ```
  **Where:** `tests/accept/test_parser.py`
  **Writes tests:** `tests/accept/test_parser.py`
  **Must fail:** `test_parser`
  **Do:** one test for each example below, with exactly these values: ...
  ```
  - Put the whole acceptance folder in `job.json` `"fixed"`, commit a placeholder file in it so that it exists, and put it in `allowed` too. `finish` lets this job write only the files under **Writes tests**, and merges only if each **Must fail** test runs, fails and prints `not implemented`. A test that reaches no stub cannot pass this, so the contract needs a stub it calls.
  - The jobs that build the feature **Need** the test job and name its tests under **Accept**. They cannot change them.
  - A test job others need gets an **If stuck** line: fewer examples, never weaker values, and the missing ones named in the note.
  - `RULES.md`: "If an acceptance test contradicts its brief's examples, say which and how under Unsure, and run `stop`."
  - The same weak model writes the test and the code, so your examples are the only guard. Choose them where a mistake is likely: limits, empty input, the second time, time and date edges.
- **A review job ends each track.** End each track with a job that needs all its others: read the track's diff and `docs/decisions.md`, try inputs the examples leave out, fix nothing, and write `docs/review/<track>.md` (put `docs/review/` in `allowed`): file, line, input, expected, actual, or "nothing found" with what was tried. Its commit message is its own.
- **Repetitive work: one brief, many jobs.** Where many jobs differ only in data (items, species, screens, checks), write one complete brief and one data-driven test, then generate the other briefs and prompts in the source file with a short script. Put such work first when the user asks what to queue: this is where cloud usage per job falls furthest.
- **Order by risk and value:** the jobs most others need come first, so that the rehearsal covers them; then what matters most to the user; optional work last.
- **At most 45 planned minutes per job.** With `all` over about 5 minutes, make that command faster first: it runs at least once per job, one job at a time.
- **No job may "run alone"** when there are 2 or more agents: the runner keeps starting others around it. Make it an integration job with needs, or do it yourself before or after.
- **One queue per project, up to 999 jobs.** Needs do not reach into another queue: if a job is set aside in the first, a second one would build on code that is not there. Further queues are for other projects, through **Next queues**.
- **No stop for a Check.** Never write "jobs 01 to NN ... stop ... Check" on a line of `SCHEDULE.md`: the runner would not tick the later jobs.

### 4. Every brief: one more line
```
**If stuck:** the smallest version that the jobs after this one can live with, and what to write in the note.
```
Required for every job that others need. Example: "Leave out the diagonal case: return an empty list for it, keep the signature, and write 'diagonal case missing' under Unsure." It must be honest: it says what is missing in the note and never fakes a result or weakens a test. If no smaller version would be useful, write "**If stuck:** run `stop`; nothing smaller is useful."

If the smaller version cannot pass the job's acceptance tests, name them under **Accept** of the integration job, not here.

### 5. `RULES.md`: add
- **Nobody is there.** Never ask a question and never wait for an answer: a question ends your session. When the brief leaves something open, look in `docs/decisions.md`, else take the simplest choice that fits the contract, and write it in the note as `Decided: ...`.
- **"This job was started before"** means an earlier agent did not finish. Read its `NOTE.md` and run the job's tests. If its work is sound, go on from it and rewrite the note. If it does not build or makes no sense after a few looks, run `python local-jobs/job.py fresh NN`: it saves that work as a patch and gives you a clean copy. Never do this to your own work; after a summary of the conversation, the changes there are yours.
- **When you are stuck:** after the same error has come back three times, do what **If stuck** says.
- The files listed as fixed are the agreement between all jobs. If one looks wrong, do not change it: write what is wrong in the note and do what still can be done.
- If an acceptance test contradicts its brief's examples, say which and how under `Unsure`, and run `stop`.
- Never start a program that does not end by itself (a server, a watcher, a game).
- The note gets the line `Decided: <or "nothing">`.

### 6. Check the queue
After the base skill's step 6, run
`python "<this skill's folder>/scripts/check_long.py" "<project>/local-jobs/PROMPTS.md" --agents N --days D --runner "<Kilo Runner's folder>"`
(the runner is this repository). Fix every line starting with `!`. Then use the rest:
- **How long it lasts.** Jobs are short: 30 measured ones took 16 minutes on average, so 2 agents finish about 150 a day. A queue that fills a whole week would need about a thousand. Report the real figure and do not pad it: no invented features, no needless polish. If the time is not filled, offer the user real choices: another project as the next queue, more bug sweeps, or an idle PC.
- **Which jobs hold up the most others.** If one failure would stop more than about a third of the queue, write that job yourself now, or split the track.

Use `--pace` with the real figure once the rehearsal has one.

### 7. Try the machinery
As in 5b of the base skill, in a throwaway clone, and also: `finish` refuses a job whose acceptance test fails, refuses a change to a fixed file, and `fresh` gives a clean copy.

### 8. Rehearse, check, then leave
1. The user runs the queue in long-range mode for a full day while they are around. The first jobs are the ones most others need, so this tests the foundation.
2. Then do a **Check** of what was merged, with a real review of the contract as built. Correct the briefs, the times and the rules from what you saw; every `Decided:` note may touch later briefs. Run `check_long.py` again.
3. Do not change the queue's files while it runs. Stop the runner first; it finds the finished jobs again.

### 9. Report: also say
- How many days the queue really fills, and what happens after.
- That the local models write the tests, so your examples are the only guard, and that the saving is not measured yet. For the first queue done this way, suggest about 20 jobs.
- The decisions you took for the user, so that they can object before it starts.
- Which jobs hold up the most others, and what stays out of the queue and why.
- **Before leaving:** Kilo and the model server open, LM Studio closed, PC unlocked, sleep off; **Windows Update paused** for the whole time (a restart ends the run); room on the disk for the copies of jobs set aside; in the runner Long-range jobs on, backup folder set, test message arrived on the phone, Next queues in order; the project on `local-development` with nothing uncommitted.

## Check: what changes
There may be a hundred commits, so do not read them in number order.
1. **What happened:** the runner's `state/long-range.log`, the jobs set aside (their notes, copies and `local-jobs/old/` patches), the review files, and every `Decided:` and `Unsure` line in `DONE.md`. Verify each finding before fixing it.
2. **The whole:** build it, run `all`, run ALL acceptance tests, and use the product the way the user would. Confirm that the fixed files changed only in test-job commits: `git log <start>..local-development -- <fixed paths>`.
3. **The tests:** read them against the examples. A missing or softened case is the likeliest fault.
4. **The code:** read the diffs of the jobs most others need and of the risky ones only. Say which commits you did not read.
5. For each job set aside, find the cause (brief, examples, contract, or model) before writing it again. The same brief a fourth time is not a plan.
6. Update the measured figures in this file and in `setups.json`: minutes per job, pace, share of jobs set aside, Claude's token use for Make and for Check (session transcript) and the bugs found.

## Full mode
Make and Check as above, except:
- You write the acceptance tests yourself, against the contract, before the queue starts, and see each fail for the right reason. No test jobs and no `**Writes tests:**` lines.
- The contract has every public type, signature, table and file format that more than one job uses, and the tests may need.
- At Check, after the rehearsal or the run, give the contract as built a real review, and review every job most others need and every risky one in full; for the rest, the diff against the brief.

## Common mistakes

| Mistake | Instead |
|---|---|
| Late briefs written "from the design" | Commit the contract first; every name in every brief exists |
| Acceptance tests the building jobs may edit, or that never failed | Their folder in `fixed`; **Must fail** on the test job |
| One long chain | Tracks that meet only in the contract; fakes instead of needs |
| Promising a week of work | Report what `check_long.py` says |
| "If unclear, write the question and stop" | A decision rule and an **If stuck** line |
| A second queue for the same project | One queue; needs do not cross queues |
| Leaving right after the queue is written | A full day of rehearsal and a Check first |
| A test job with no examples in its brief | 3 to 6 exact examples, chosen by you |
