# Results

Every run writes one JSONL file here. The first line is a `run` header
(OS and SDK version, sampling, config); after it come one `attempt` record
per model call (prompt size, raw output, status, log tail) and, for
`run_eval.py`, one `task` record per task and run. The numbers in the
top-level README and the dated findings in CLAUDE.md cite these files by
name. `*-console.txt` files are the console output of the runs they name
on their first lines.

`history.jsonl` is the per-build history kept by `track.py`; read it with
`.venv/bin/python track.py compare`.

## Main results (18 tasks x 3 runs, first attempts)

| File | What | Result |
|---|---|---|
| `20261005-192026` | Go baseline: whole file, no skill | 10/54 |
| `20261005-194056` | Go, full_merge + hand-written API sheet | 16/54 |
| `20261005-203213` | Go, full_merge + generated API sheet + conventions. Regraded with repair + wire, this is the best Go config, and the fallback for recipes and the 27.0.1 baseline in history | 16/54 as run, 23/54 regraded |
| `20261005-212410` | Python baseline | 16/54 |
| `20261005-214103` | Python + API sheet. Regraded as full_merge with repair + wire, this is the best Python config | 17/54 as run, 27/54 regraded |

Console output: `full-run-console.txt` (Go), `python-run-console.txt`.

## OS and SDK updates (2026-12-19, best configs, repair + wire live)

| File | Build | Sampling | Result |
|---|---|---|---|
| `20261219-151025` / `-153114` | macOS 27.3, SDK 0.2.1 | default, 3 runs | Go 25/54, Python 26/54 |
| `20261219-154427` / `-155121` | macOS 27.3, SDK 0.2.1 | greedy | Go 7/18, Python 9/18 |
| `20261219-160316` / `-161012` | macOS 27.3, SDK 0.2.1 | greedy, repeat | byte-identical to the run above |
| `20261219-161456` / `-164242` | macOS 27.3, SDK 0.2.3 | default, 3 runs | Go 21/54, Python 26/54 |
| `20261219-163549` / `-165553` | macOS 27.3, SDK 0.2.3 | greedy | byte-identical to SDK 0.2.1 |

## Edit recipes and held-out tasks (Go, 2026-10-21)

| File | What | Result |
|---|---|---|
| `recipes-20261021-204820` | First recipe run, no checks: misroutes | 18/45 |
| `recipes-20261021-205033` | Plus the yes/no self-check | 25/45 |
| `recipes-20261021-205330` | Plus deterministic checks against the request (final) | 33/45 |
| `20261021-211445` | Best full-file config on the 9 held-out tasks | 8/27 |
| `recipes-20261021-212458` | Recipes on the held-out tasks, unchanged, falling back to the run above | 16/27 |

## Retries (`retry_ab.py`)

| File | What |
|---|---|
| `retry-ab-20261005-145249` | full vs annotated vs fresh on 16 raw failures: 0/48 rescued (`retry-ab-console.txt`) |
| `retry-ab-20261010-083647` | 2-seed trial of the diagnostic style |
| `retry-ab-20261010-083951` | fresh vs diagnostic on the 58 seeds still failing after the harness: 7 vs 6 rescued (`retry-diag-console.txt`) |
| `retry-ab-20261010-101125` | 3-seed trial of the patch style |
| `retry-ab-20261010-101716` | fresh vs patch on the same 58 seeds: 6 vs 1 rescued (`retry-patch-console.txt`) |

## Inline completion (`complete.py`, 2026-12-20, greedy)

Apple's on-device model first, then a fill-in-the-middle code model for reference.

| File | What | Result |
|---|---|---|
| `complete-20261220-173731` | 86 spans, the file being edited only | 5/86 |
| `complete-20261220-174113` | Same spans plus the context files | 10/86 |
| `complete-20261220-222955` | Qwen2.5-Coder 1.5B base in Ollama, the file being edited only | 58/86 |
| `complete-20261220-223248` | Same, plus the context files | 67/86 |

## Other experiments

| File | What | Result |
|---|---|---|
| `focused-20261016-093459` | Minimal hand-picked prompts on the 5 logic-failure tasks | 2/15 |
| `bestofn-20261022-070331` | Best-of-5 on the 11 tasks recipes do not cover | 22/33 picked |
| `agent-20261022-093104` | Tool-calling agent, one session | 6/45 |
| `agent-20261023-074430` | Same agent, up to 3 sessions with a handoff | 9/45 |

## Early development (5 Go tasks or fewer, 2026-10-05 and -06)

| File | What |
|---|---|
| `20261005-135143`, `-140506`, `-141003`, `-145229` | First runner runs (checkpoint 3) and the seeds for the first retry comparison |
| `20261005-153954`, `-155015` | Hand-written skill A/B, 5 tasks x 4: 4/20 both, hallucinated-API failures 14 to 0 (`skill-ab-console.txt`) |
| `20261005-162531` to `-163142` | Symbol edit format with and without skill and duplicate guard, one task each (`symbol-ab-console.txt`) |
| `20261005-173333` | full_merge additive + hand skill, 5 tasks x 4: 8/20 (`fullmerge-console.txt`) |
| `20261005-175204` | Same with the generated skill: 6/20 (`autoskill-console.txt`) |
| `20261005-211715`, `-211752`, `20261006-072439` | Single-task checks of repair and wiring |
