# Phase 6: Write the missing test

A language model gets a planted bug that no test caught, and writes a test that catches it. A program checks the answer: the test must pass on the real code and fail on the bug.

This replaces the goal in [phases.md](phases.md#phase-6-llm-layer). The reasons are at the end.

## Measured before planning (2026-12-27, dataset v2.0)

1,583 planted bugs were caught by no test:

| | click | marshmallow | more-itertools | networkx |
|---|---|---|---|---|
| Uncaught bugs | 620 | 77 | 327 | 559 |
| The line ran, no test noticed | 249 | 55 | 169 | 408 |
| The line never ran | 304 | 6 | 97 | 134 |
| Type hints only, or outside any function | 67 | 16 | 61 | 17 |
| Different functions | 125 | 25 | 66 | 168 |
| Size of the function, median, in tokens (estimate) | 292 | 174 | 206 | 687 |

- **Not every bug can be caught, and nobody knows how many.** In a random sample of 32, some change nothing a caller could see: a default value in a type-only `@overload`, or the range of random numbers in a primality test that is right either way. Others only change the wording of an error.
- **On networkx, bugs were only run against the test files that cover them,** and 134 were not run at all, because no test covers the line. Another test may catch some of the 559.
- **Free limits are tight.** Groq's free plan allows 100 requests, 200,000 tokens a day and 8,000 tokens a minute per model (its rate limit page, 2026-12-27). At about 4,000 tokens per try that is some 50 tries a day.

## Feasibility check (task 1, 2026-12-29): passed

- **Old suites run without network.** For the oldest and the newest commit with an uncaught bug in each project, the whole suite ran outside and inside the container. Seven of the eight gave the same outcomes; tests with the clock time in their names were not matched. On the newest click commit 24 pager tests failed, because the image has no `less`. Only tests written by a model run in the container, so this does not matter.
- **The container cost no time:** networkx took 75 and 92 seconds inside, 75 and 91 outside.
- **The small model is fast enough.** Three practice bugs on GitHub's machines, one try each, at most 1,500 tokens per answer:

| | Tokens in | Tokens out | Seconds per try | Cut off |
|---|---|---|---|---|
| Qwen3.5 4B | 195 to 3,940 | 824 to 1,500 | 156 to 233 | 1 of 3 |
| Qwen3.5 9B | 195 to 3,940 | 201 to 1,500 | 67 to 648 | 1 of 3 |

- At that speed 180 tries take 10 to 13 hours, split over several jobs.
- Both models think aloud in comments, which uses up the limit on the answer. The prompt has to stop that.
- The three functions used here are left out of the draw.

## Practice run (task 5, 2026-12-31)

On the 12 practice bugs only. "Good" is the program's verdict.

| | First try | Within three tries |
|---|---|---|
| Hosted model, run 1 | 9 of 12 | 10 of 12 |
| Hosted model, run 2 | 10 of 12 | 11 of 12 |
| Bug not named, run 1 and 2 | 4 and 3 of 12 | |
| Small model, run 1 and 2 | 2 and 2 of 12 | 5 and 5 of 12 |

- Between the runs only one rule in the prompt changed. The answers still differ, even at temperature 0, so a difference of one or two bugs means little.
- The bug that the hosted model missed in both runs was a mistake of the filter. It turned down every use of `inspect` in run 1 and of `__file__` in run 2, also by tests that only asked for their own line or file. Now it looks for the functions that read code or signatures, and for the `__file__` of something else. Whether those tests are good was not checked again.
- A question and its answer took about 2,000 tokens, half of what was expected.
- These numbers say nothing about the 60 bugs: there are few of them, and the rules were adjusted on them.

## Fixed before scoring (task 6, 2026-12-31)

Nothing below changes until all 60 bugs are scored. If something has to change, scoring starts again from the beginning, and the report says so.

| | Where |
|---|---|
| The 60 bugs | `docs/eval-data/gaps.json` |
| Hosted model: `openai/gpt-oss-120b` on Groq, temperature 0, medium reasoning, 3,000 tokens per answer | `MODELS` in `src/ctm/llm.py` |
| Small model: Qwen3.5 4B, 4 bits per weight, temperature 0, 1,500 tokens per answer | the same, and the file's hash in `write-tests-round.yml` |
| Prompt, what a failed try shows, three tries | `src/ctm/write_tests.py` |
| Judge and filter | `src/ctm/judge.py` |
| Main number, control, and what counts as success | [Decisions](#decisions) |

## Decisions

- **60 bugs to score, 15 from each project, plus 12 others to write the prompt on.** Drawn with a fixed seed, one per function, no function in both groups. Type-only lines and code outside functions are left out before drawing. Each drawn bug is first run against the whole suite; one that is caught after all is replaced by the next in line.
- **Main number: the share of all 60 for which the hosted model delivers a good test within three tries.** Bugs that nobody could catch stay in, so the number is lower than it could be, but it rests on no guess about which ones those are. It is an average over four projects that count the same, not the share of all uncaught bugs.
- **A test is good if a program and a person agree.**
  - The program runs it on real code, bug, real code, bug, each time in a new process. The same test must pass, fail, pass, fail. An error while loading or setting up does not count as a failure, and neither does a timeout.
  - The owner then reads it, without seeing which model wrote it, and says whether they would merge it. Tests that look at the source code or the signature instead of using the code are turned down. A filter catches the obvious ones first.
- **The model sees** the function with the bug marked, its class header and `__init__`, the imports of its file, and one existing test as an example of style. After a failed try it sees that try and the shortened pytest output, assertion message included, but no earlier tries: prompt and answer have to fit into 8,000 tokens. A function over 6,000 characters loses its docstring and, if that is not enough, the lines far from the bug.
- **Two models:** one hosted one on a free plan, which decides, and one small open one that runs on GitHub's machines without any key.
- **One control:** the hosted model writes a test for the same function without being told the bug. It gets one try and is compared with the first try of the main run. This shows what naming the bug adds.
- **No classic test generator is run.** A published study already compared one (Pynguin) with language models on this task, and the models did better.
- **It may be planned for the Action only if** the main number is clearly above one in four: the lower end of its 95% interval lies above 25%, which takes 22 of 60. Otherwise it stays a reported experiment. The Action would also have to plant bugs in a pull request and run model-written code there, and nobody has planned that yet.

## Safety

- **Code written by a model runs only on GitHub's throwaway machines,** never on the owner's computer.
- **It runs in a container without network,** with a fresh copy of the source each time and only the few environment variables it needs. Installing needs the network and happens before. A check in the workflow tries to open a connection and must fail.
- **The key and that code never meet.** One job has the key and only talks to the model; it reads the projects' files but runs none of them. Another runs the tests and has no key. Files passed between them are checked for size and shape.
- **Only code of these four public projects is sent.** For anyone else's code the feature stays off until they switch it on.
- **Keys belong to the owner,** as a repository secret, never printed or cached.

## Tasks

| # | Task | Files | Check |
|---|---|---|---|
| 1 | Feasibility: one old commit's suite in a container without network; tokens per try and speed of the small model on three practice bugs | workflow | numbers added to this file; if it fails, stop and rethink |
| 2 | Draw the bugs; run them against the whole suite, outside the container | `src/ctm/gaps.py`, `ctm gaps` | same seed, same bugs; no function in both groups; type-only lines left out |
| 3 | Judge a test: pass, fail, pass, fail | `src/ctm/judge.py`, using `run_suite` | refused: always fails, always passes, random, cannot be loaded, setup error, hangs, reads the source |
| 4 | Model adapter: hosted, small, off; cache by bug, round, model and prompt; daily budget | `src/ctm/llm.py` | fake servers: timeout, 429, broken answer; no key means no request; stops at the budget and goes on the next day |
| 5 | Prompt and rounds, tried out on the 12 only | `src/ctm/write_tests.py`, `ctm write-tests`, `ctm judge-tests`, `.github/workflows/write-tests.yml` and `write-tests-round.yml` | whole run with a fake model; an assertion message reaches the next prompt; the job that runs tests has no secret and no network |
| 6 | Commit the 60 bugs, both model names, the prompt and the rules above | `docs/eval-data/gaps.json` | committed before task 7 runs |
| 7 | One scoring run per model, plus the control | `docs/eval-data/` | all answers stored; judging them again gives the same result |
| 8 | Page for the owner to read the tests that worked | `scripts/review_page.py` | works offline, hides the model, every test has an answer |
| 9 | Results, three examples, limits, decision | `docs/eval.md`, README | tables match the data |

Tasks 1 to 6 are the first pull request, 7 to 9 the second.

## What the owner does

- Make one free key and add it as a repository secret.
- Start the workflow about once a day. In the worst case the hosted model needs 240 tries, about five days at 50 a day. A run stops at the daily limit, and the next one goes on from there.
- Read the tests that worked, up to an hour.

## Risks

- **Few may be caught.** Then the report says so.
- **The models may have seen these projects' tests.** All four are public. Results on private code may be worse.
- **60 bugs give wide intervals,** about 13 points to each side. Differences between projects will not be clear.
- **One person reads the tests.** Tests and answers are published, so that others can disagree.
- **A test can fit the planted bug and nothing else.** Reading them is the only guard.
- **Hosted models change.** Names, dates and all answers are stored. Asking again may give other answers.

## Why the first plan was dropped

- **Sorting failed CI logs needs no LLM.** Of 11 real test failures in a sample of failed jobs from ten projects, pytest's summary line finds 9 and the name of the failing step the other two. Only Phase 9 needs the sorting, and it runs the tests again anyway.
- **`flaky` cannot be read from one log.** In 90 re-runs that later passed, 12 had a failed job in the first attempt.
- **Explaining a ranking needs no LLM.** After Phase 5 the reason is always how many changed lines a test ran, and a template says that without mistakes.

The idea of tests written for uncaught bugs is known. Meta published it in 2025 ([Mutation-Guided LLM-based Test Generation](https://arxiv.org/abs/2501.12862)), and a study on Python found that trying again after a failure matters ([Straubinger et al.](https://arxiv.org/abs/2503.08182)). This phase does not claim a new method. It adds bugs from real commits, free models, and rules fixed in advance.
