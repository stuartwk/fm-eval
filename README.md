# fm-eval

[![CI](https://github.com/stuartwk/fm-eval/actions/workflows/ci.yml/badge.svg)](https://github.com/stuartwk/fm-eval/actions/workflows/ci.yml)

Can Apple's on-device Foundation Model power a coding agent like Claude Code?

This repo measures how well the on-device model (through Apple's Python SDK,
`apple-fm-sdk`) completes small, realistic coding tasks in an existing
codebase when it is handed ideal ("oracle") context. It was built as a
validation gate before investing in an on-device coding agent harness, so
the numbers and the failure analysis are the point, not the tooling.

## Setup

- 2 small fixture repos (Go and Python), same design: an in-memory shop
  with users, orders, products, reviews, shared JSON helpers, HTTP
  handlers and table-driven tests. Each file is 60 to 150 lines so a target
  plus its context fits in the model's 8192-token window.
- 18 tasks per language (36 total), one TOML file each, across three tiers:
  - easy: mirror an existing handler for a new resource
  - medium: validation, query params, pagination, error cases
  - test-writing: the model writes tests, graded by passing against the
    real code and failing (on an assertion, not a compile error) against
    deliberately broken mutants
- A mix of `new_file` and `modify` tasks. Every task is a single-file edit.
- Grading uses hidden tests the model never sees, and runs the whole
  package's tests, so breaking neighboring code counts as a failure.
- `verify_tasks.py` checks that every hand-written solution passes and every
  untouched fixture fails.

## Results

pass@1 is first attempts only, 18 tasks x 3 runs per language. Ranges are
95% Wilson intervals.

| Config | Go | Python |
|---|---|---|
| Baseline (model writes the whole file) | 10/54 (19%, 10 to 31%) | 16/54 (30%, 19 to 43%) |
| Plus API cheat sheet ("skill") | 16/54 (30%, 19 to 43%) | 17/54 (31%, 21 to 45%) |
| Best harness (merge + skill + repair + wiring) | **23/54 (43%, 30 to 56%)** | **27/54 (50%, 37 to 63%)** |
| Best harness plus up to 2 fresh retries | ~27/54 (50%) | ~30/54 (56%) |
| Edit recipes, falling back to the best harness | **33/54 (61%, 48 to 73%)** | not ported |

With 54 samples the intervals are wide, and they are a little optimistic:
the 54 are 18 tasks run 3 times, not 54 independent tasks. Differences
between configs on the same samples are better judged pairwise, as for
recipes below.

### Edit recipes: the model fills in a form, the harness writes the code

For common kinds of edit (a store method that filters by a field, a query
filter on a list endpoint, normalizing a request field) the harness keeps a
code template. The model only answers two guided-generation questions:
which recipe fits the request, and what its slots are (which field, which
allowed values, which error code). Every slot that names code is an enum
built from the codebase. The harness checks the slots against the request
text, renders the template, and falls back to the best full-file config
for anything no recipe covers.

| Go, non-test tasks, 3 runs each | Best harness | Recipes |
|---|---|---|
| Original 15 tasks | 23/45 (51%, 37 to 65%) | **33/45 (73%, 59 to 84%)** |
| 9 held-out tasks, written after the recipes were frozen | 8/27 (30%, 16 to 48%) | **16/27 (59%, 41 to 75%)** |

The intervals overlap, but the comparison is paired: recipes fall back to
the same recorded outputs, so each sample either keeps its result or
changes. Recipes turned 10 failures into passes and no pass into a failure
on the original tasks (sign test p = 0.002), and 8 to 0 on the held-out
tasks (p = 0.008).

- **The model is good at filling slots.** The 4 original tasks it never
  solved by writing code went from 1/12 to 11/12, and applied recipes
  passed 24 of 27 times across both sets.
- **It is bad at picking a recipe and at checking its own answer.**
  Without checks it routed lookalike tasks into the wrong recipe and scored
  worse than the baseline (18/45). Asked yes or no whether a plain-English
  description of the edit matched the request, it approved almost
  everything, including an inverted true/false condition.
- **Deterministic checks fixed routing:** slot values must appear in the
  request, error codes are narrowed to those it names, a signature the
  request spells out must match, and a request that names a new route is
  never treated as a change to an existing endpoint. On the held-out set,
  none of the 3 lookalike tasks got a recipe, and no task scored below
  its fallback.
- The gain is limited to edit kinds with a recipe. Test-writing and new
  files still score 0.

### Inline completion: Apple's model no, a free 1 GB code model yes

Could the model fill in code at the cursor, like autocomplete in Zed or VS
Code? `complete.py` blanks out 1 or 3 lines of code in the hand-written
solutions (86 spans whose removal fails the hidden tests), sends the text
before and after the cursor, and grades the filled-in file with the hidden
tests. Greedy, one run. For comparison, the same spans go to
Qwen2.5-Coder 1.5B (base, 4-bit, a 1 GB download) running locally in
Ollama, a small open model trained for fill-in-the-middle.

| Model and prompt | 1 line | 3 lines | All | Latency (median, 90th pct) |
|---|---|---|---|---|
| Apple on-device, the file being edited only | 5/58 (9%) | 0/28 | 5/86 (6%) | 0.8s, 1.8s |
| Apple on-device, plus context files | 8/58 (14%) | 2/28 (7%) | 10/86 (12%) | 1.8s, 3.3s |
| Qwen2.5-Coder 1.5B, the file being edited only | 46/58 (79%) | 12/28 (43%) | **58/86 (67%)** | 0.3s, 1.1s |
| Qwen2.5-Coder 1.5B, plus context files | 50/58 (86%) | 17/28 (61%) | **67/86 (78%)** | 0.4s, 1.3s |

Apple's model is fast enough but wrong: it invents APIs (`http.Error`,
`r.ParseForm()`, `s.totalUsers()`), ignores variables defined just above
the cursor, gets simple logic wrong, and often skips the line at the
cursor and writes the one after it. It has no fill-in-the-middle training
and the SDK has no completion API, so its request is a chat prompt with a
`<CURSOR>` marker. Qwen gets the real prefix and suffix and is both more
accurate and faster. Its misses are near ones: a wrong error message, a
field name from habit (`o.User` for `o.UserID`), or a 3-line completion
that stops a line early, which the hidden tests count as a failure but an
editor would finish on the next suggestion.

For local, free autocomplete today, use a fill-in-the-middle code model
(Ollama with `qwen2.5-coder:1.5b-base`; Zed supports Ollama for edit
predictions), not Apple's built-in model.

### Best-of-n and a tool-calling agent: neither beats the plain config

Two attempts to let the model check its own work, on the Go non-test
tasks, 3 runs each:

| Approach | Result |
|---|---|
| Best-of-5 on the 11 tasks recipes do not cover, picked by compile, existing tests and model-written HTTP checks | 22/33 picked vs 20.6/33 for one random candidate; 23/33 if the best of 5 were always picked |
| Tool-calling agent (`lookup`, `write_code`, `try_request`), one session | 6/45 |
| Same agent, restarting with a handoff summary when a session overflows or ends unfinished (up to 3 sessions) | 9/45, all 9 from the first session; 0 of 28 failing attempts rescued |
| Best full-file config, for comparison | 23/45 |

- **Best-of-n:** the small gain came entirely from discarding candidates
  that do not compile or that break the existing tests. The model's checks
  never ranked two compiling candidates differently, and the correct
  solution passed only 42 of 72 of them. Sampling more does not find new
  answers either: each task's candidates tend to be all right or all wrong.
- **Tool-calling agent:** the SDK's tool calling works, and the model
  probes sensibly (36 of 45 test requests found a real mismatch), but it
  does not turn a mismatch into the right fix. Code it writes as a tool
  argument is worse than code in a plain reply (it re-declares existing
  types and copies helpers into the target), 80 of 133 writes did not
  compile, and it often resubmits the same broken code. Fresh sessions with
  a summary of what failed repeat the same errors, so the 8K context
  window is not the bottleneck.
- SDK note: `LanguageModelSession` does not keep references to its tools.
  If Python garbage-collects them, the process segfaults on the next tool
  call, so keep them in a variable.

What the model gets wrong (hand-tagged failures on the 9 tasks that fail
in both languages):

- **Wrong use of an API that is right there in context** (21 of 54):
  ignoring Go `(T, bool)` / `(T, error)` returns, attribute names from
  training priors, invented helpers.
- **New code never wired in** (11): a handler is written but its route is
  never registered, or a parallel function is added instead of editing the
  existing one.
- **Misread spec** (9), wrong expected values in tests (3), and dropping
  existing code.
- **New files: 0/18** in every Go config. **Test-writing: 0/27** in Go.
- Adding one line to an existing function (one more route in a list of
  routes) almost never works: the model either drops the old lines or
  writes only the new one.

What helped, and what did not:

- Helped: merging the model's file into the original so dropped
  declarations survive (`full_merge`), a short API reference (removed
  every hallucinated-API failure), mechanical repair (brace balancing,
  imports, unused variables), and restoring routes for handlers nothing
  references (`--wire`).
- Did not help: rich diagnostic feedback on retries, patch-style retries
  (showing the previous attempt anchors the model; 40 of 115 replies were
  near-copies of the broken code), a did-you-mean rename repair (wrong names
  reflect a wrong model of the code, not typos), guided generation of
  whole files (runs away until the context window overflows), and short
  focused prompts holding only the relevant declarations (2/15 vs 0/15 on
  the logic failures: with all the needed information in view, the model
  still misreads what to compute), model-written checks for picking among
  candidates, and agent loops with compiler and HTTP feedback, with or
  without restarts.

**Conclusion:** with oracle context and a lot of harness support, the
model completes roughly half of small single-file edits when it writes the
code. It cannot create new files or write correct tests, and neither
retries nor agent loops converge: each rewrite introduces new errors, and
the model does not act correctly on feedback even when the feedback is
right. Its
remaining failures are mostly misreadings of what to compute, which
neither better context nor constrained identifier choices would fix.

Where it is strong is reading a small request and answering narrow, typed
questions about it. Used that way, with the harness owning the code
(templates) and the checking (deterministic checks against the request),
it handles the edit kinds the harness knows with few errors, and the result
held on tasks written after the design was frozen. A coding agent built on
this model would be a library of edit recipes with the model as the layer
that reads the request, not a model that writes code.

`CLAUDE.md` holds the full, dated research log with every finding and the
reasoning behind each harness change. The project was built with Claude
Code, and that file doubled as its working instructions.

## Requirements

- macOS 27 on Apple silicon with Apple Intelligence enabled
- Python 3.11+ with `apple-fm-sdk` 0.2.3 (results before 2026-12-19 used 0.2.1)
- Go 1.25 (for the Go fixture and the `tools/` helpers, which the harness
  builds on first use)
- Optional, for `complete.py --backend ollama`: [Ollama](https://ollama.com)
  with `ollama pull qwen2.5-coder:1.5b-base`

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python verify_tasks.py      # sanity check the task set
.venv/bin/python -m unittest discover -s tests -t .   # harness unit tests, no model needed
```

## Running

```sh
# baseline, all Go tasks, 3 runs each
.venv/bin/python run_eval.py --lang go --runs 3 --attempts 1

# best Go config
.venv/bin/python run_eval.py --lang go --runs 3 --attempts 1 \
  --edit-format full_merge --skill auto --skill skills/go-shop-conventions.md \
  --repair --wire

# best Python config
.venv/bin/python run_eval.py --lang python --runs 3 --attempts 1 \
  --edit-format full_merge --skill skills/py-shop-api.md --repair --wire
```

```sh
# edit recipes on the 15 non-test Go tasks (falls back to the recorded best config)
.venv/bin/python recipes.py --runs 3

# best-of-n on the tasks recipes do not cover
.venv/bin/python best_of_n.py --n 5 --runs 3

# tool-calling agent; --sessions 3 restarts with a handoff summary
.venv/bin/python tool_agent.py --runs 3
.venv/bin/python tool_agent.py --runs 3 --sessions 3

# held-out tasks: best config first, then recipes with it as the fallback
.venv/bin/python run_eval.py --heldout --lang go --runs 3 --attempts 1 \
  --edit-format full_merge --skill auto --skill skills/go-shop-conventions.md \
  --repair --wire
.venv/bin/python recipes.py --heldout --runs 3 --fallback results/<that run>.jsonl
```

### Tracking OS updates

The model ships with macOS, so an OS update can change the results with no
change to this repo. `track.py` keeps one line per tracked run in
`results/history.jsonl` (OS version and build, SDK version, context size,
config, sampling, pass/fail per task and run) and compares each build with
the one before it.

```sh
# after an update: run the best Go and Python configs, greedy and default
.venv/bin/python track.py run
# score per build with a 95% interval, plus every task whose pass rate changed
.venv/bin/python track.py compare
# add an older result file, applying the current harness to its outputs
.venv/bin/python track.py record results/<file>.jsonl --config go-best --regrade
```

A build is the OS build, the FoundationModels framework version, and the
SDK version. The model and the framework ship with the OS; the SDK is a thin
Python wrapper around the framework.

Greedy runs are the ones to compare across builds. Greedy output is
byte-identical from run to run (checked on all 36 tasks), so any change
means the model or framework changed. With 54 samples, default sampling
alone moves the score by several points between identical builds.

| Build | Go | Python |
|---|---|---|
| macOS 27.0.1, SDK 0.2.1 | 23/54 (30 to 56%) | 27/54 (37 to 63%) |
| macOS 27.3, SDK 0.2.1 | 25/54 (34 to 59%) | 26/54 (35 to 61%) |
| macOS 27.3, SDK 0.2.3 | 21/54 (27 to 52%) | 26/54 (35 to 61%) |

None of these differences is real: the 95% intervals overlap, and on
27.3 greedy output was byte-identical across SDK 0.2.1 and 0.2.3.

Each run writes a timestamped JSONL file to `results/` with every prompt
size, output, status and log tail. The recorded runs behind the numbers
above are committed there; [`results/README.md`](results/README.md) maps each file to
the finding it supports.

| Script | Purpose |
|---|---|
| `run_eval.py` | The runner. `--help` lists all options. |
| `harness.py` | Task loading, grading, merge, repair, wiring, diagnosis. |
| `verify_tasks.py` | Checks solutions pass and fixtures fail. |
| `regrade.py` | Regrades recorded outputs after a harness change. |
| `track.py` | Records runs per OS and SDK build and compares each build with the last. |
| `complete.py` | Inline completion at a cursor, graded by the hidden tests, with latency; Apple's model or one served by Ollama. |
| `retry_ab.py` | Compares retry styles on the same failed first attempts. |
| `tag_failures.py` | Heuristic failure tags per config and tier. |
| `recipes.py` | Edit recipes: the model routes and fills slots, the harness writes the code. |
| `focused_ab.py` | Logic-failure tasks with a minimal prompt instead of whole files. |
| `best_of_n.py` | n candidates, picked by compile, existing tests and model-written HTTP checks. |
| `tool_agent.py` | Tool-calling agent; each session runs in its own subprocess. |
| `tools/goapi` | Generates a compact API reference from a Go package. |
| `tools/gomerge` | Merges a snippet of Go declarations into a file. |

## Layout

```
fixtures/<lang>/    small repo per language (builds, tests pass)
tasks/<lang>/       one TOML per task
tasks/go-heldout/   held-out tasks (--heldout), excluded from the main numbers
hidden/<lang>/      grading tests and mutants, never shown to the model
solutions/<lang>/   hand-written correct target per task
skills/             API cheat sheets prepended with --skill
results/            recorded runs
```

## Not done

TypeScript, Swift and Rust fixtures were planned but not built, as were
slicing strategies for files larger than the context window and a
calibration run against a larger model. Apple's larger Private Cloud
Compute model (32K context, adjustable reasoning) uses the same
`LanguageModelSession` API but is available only from Swift, in an App
Store, TestFlight or ad hoc build with a managed entitlement, so that
calibration needs a small Swift app.
