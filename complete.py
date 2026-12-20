"""Inline completion: can the on-device model act as editor autocomplete?

Tasks are made from the hand-written solutions: a span of 1 or 3 lines in
code the solution added is blanked out, and the model gets the text before
and after the cursor, as an editor plugin would send it. Only spans whose
removal makes the hidden tests fail are used, so each one measures
something. The completion is cleaned up the way editor plugins do it
(fences stripped, echoes of the line before the cursor and overlap with the
code after it cut) and graded by the hidden tests.

The model has no fill-in-the-middle training and the SDK has no completion
API, so the request is a chat prompt with a <CURSOR> marker.

Each completion logs pass/fail, exact match with the original lines, time
to first token and total time. Greedy sampling, so one run is enough.

Usage:
    .venv/bin/python complete.py [--lang go] [--task ID] [--heldout]
                                 [--sizes 1,3] [--per-size 2] [--context]
                                 [--list]

--context adds the task's hand-picked context files to the prompt (oracle
context); without it the model sees only the file being edited.
--list prints the spans without calling the model. --regrade FILE applies
the current cleanup and grading to a recorded run's raw outputs.
"""

import argparse
import asyncio
import difflib
import json
import re
import statistics
import time
from collections import defaultdict
from datetime import datetime

from harness import ROOT, clean_output, grade, load_tasks, read_fixture

MAX_TOKENS = 256  # autocomplete wants short answers; also bounds latency
GEN_TIMEOUT = 60
CURSOR = "<CURSOR>"
LANG_NAMES = {"go": "Go", "python": "Python"}

INSTRUCTIONS = (
    "You are a code completion engine inside a code editor. You receive a file with a "
    f"{CURSOR} marker and reply with only the code to insert at the marker: no explanation, "
    "no markdown, and nothing that is already in the file before or after the marker."
)

# Lines that carry no logic of their own: closing brackets and comments.
TRIVIAL = re.compile(r"^\s*(?:[})\]]+[,;)]*|//.*|#.*)?\s*$")


# ---------------------------------------------------------------- spans


def solution_text(task):
    return (ROOT / "solutions" / task["lang"] / task["id"] / task["target"]).read_text()


def added_lines(task, solution):
    """Indices of solution lines that the solution added or changed."""
    base = read_fixture(task, task["target"])
    lines = solution.split("\n")
    if base is None:
        return set(range(len(lines)))
    sm = difflib.SequenceMatcher(None, base.split("\n"), lines, autojunk=False)
    return {j for op, _, _, j1, j2 in sm.get_opcodes() if op in ("insert", "replace") for j in range(j1, j2)}


def candidate_spans(lines, added, size):
    """(start, end) windows of size lines, all added, inside a body (indented),
    starting and ending on a line with logic in it."""
    out = []
    for start in range(len(lines) - size + 1):
        end = start + size
        window = lines[start:end]
        if not all(i in added for i in range(start, end)):
            continue
        if not window[0].startswith((" ", "\t")):
            continue
        if TRIVIAL.match(window[0]) or TRIVIAL.match(window[-1]):
            continue
        out.append((start, end))
    return out


def split_at(lines, start, end):
    """(prefix, expected, suffix) with the cursor after the first line's indentation."""
    indent = re.match(r"\s*", lines[start]).group(0)
    prefix = "\n".join(lines[:start] + [indent])
    expected = "\n".join([lines[start][len(indent):]] + lines[start + 1:end])
    suffix = "\n" + "\n".join(lines[end:])
    return prefix, expected, suffix


def make_spans(task, sizes, per_size):
    """Valid spans for a task: removing the span must make the hidden tests fail.
    Picks up to per_size per size, spread over the candidates, not overlapping."""
    solution = solution_text(task)
    lines = solution.split("\n")
    added = added_lines(task, solution)
    spans, used = [], set()
    for size in sizes:
        cands = candidate_spans(lines, added, size)
        if not cands:
            continue
        # Try candidates nearest to evenly spaced targets first, so picks spread over the code.
        targets = [len(cands) * (2 * k + 1) / (2 * per_size) for k in range(per_size)]
        order = sorted(range(len(cands)), key=lambda i: min(abs(i - t) for t in targets))
        picked = 0
        for i in order:
            start, end = cands[i]
            if picked == per_size or any(j in used for j in range(start, end)):
                continue
            prefix, expected, suffix = split_at(lines, start, end)
            if grade(task, prefix.rstrip(" \t") + suffix)["status"] == "pass":
                continue  # the hidden tests do not notice this span
            spans.append({"task": task, "size": size, "line": start + 1, "prefix": prefix,
                          "expected": expected, "suffix": suffix})
            used.update(range(start, end))
            picked += 1
    return spans


# ---------------------------------------------------------------- completion


def build_prompt(span, context):
    task = span["task"]
    parts = []
    if context:
        for path in task["context"]:
            text = read_fixture(task, path)
            if text is not None:
                parts.append(f"=== {path} ===\n{text.rstrip()}\n=== end {path} ===\n")
    parts.append(f"File: {task['target']} ({LANG_NAMES[task['lang']]})\n\n"
                 f"{span['prefix']}{CURSOR}{span['suffix']}\n\n"
                 f"Write the code that belongs at {CURSOR}.")
    return "\n".join(parts)


def distinctive(line):
    s = line.strip()
    return len(s) > 3 and not TRIVIAL.match(s)


def postprocess(text, prefix, suffix):
    """Cleans a completion the way editor plugins do. Returns (text, notes)."""
    text, removed = clean_output(text)
    notes = list(removed)
    # The model echoed the marker: what it meant to insert comes after it.
    if CURSOR in text:
        text = text.rsplit(CURSOR, 1)[1].lstrip(" \t")
        notes.append("cut-cursor-echo")
    lines = text.rstrip("\n").split("\n")
    before = [ln for ln in prefix.split("\n")[:-1] if ln.strip()]
    after = [ln for ln in suffix.split("\n") if ln.strip()]
    # The model echoed code before the cursor (up to the whole file): keep
    # what follows the last line before the cursor.
    if before and distinctive(before[-1]):
        hits = [i for i, ln in enumerate(lines) if ln.strip() == before[-1].strip()]
        if hits:
            lines = lines[hits[0] + 1:]
            notes.append("cut-prefix-echo")
    # The model ran on into code after the cursor: stop where it starts.
    if after:
        nxt = after[0].strip()
        for i, ln in enumerate(lines):
            if ln.strip() == nxt and (distinctive(nxt) or i > 0):
                lines = lines[:i]
                notes.append("cut-suffix-overlap")
                break
    while lines and not lines[-1].strip():
        lines.pop()
    # The cursor is already indented.
    if lines:
        lines[0] = lines[0].lstrip()
    return "\n".join(lines), notes


def normalize(code):
    return " ".join(code.split())


async def complete(model, prompt):
    """Streams one completion. Returns (text, ttft, total, error)."""
    import apple_fm_sdk as fm
    session = fm.LanguageModelSession(instructions=INSTRUCTIONS, model=model)
    options = fm.GenerationOptions(sampling=fm.SamplingMode.greedy(), maximum_response_tokens=MAX_TOKENS)
    t0 = time.perf_counter()
    ttft, text = None, ""

    async def run():
        nonlocal ttft, text
        async for snapshot in session.stream_response(prompt, options=options):
            if ttft is None and snapshot.strip():
                ttft = time.perf_counter() - t0
            text = snapshot

    try:
        await asyncio.wait_for(run(), GEN_TIMEOUT)
    except TimeoutError:
        return text, ttft, time.perf_counter() - t0, "GenerationTimeout"
    except Exception as e:  # keep the run going, record what happened
        return text, ttft, time.perf_counter() - t0, type(e).__name__
    return text, ttft, time.perf_counter() - t0, None


# ---------------------------------------------------------------- run


def regrade(path):
    """Re-cleans and regrades a recorded run's raw outputs with the current code."""
    rows = [r for r in map(json.loads, open(path)) if r["type"] == "completion"]
    header = json.loads(open(path).readline())
    tasks = {t["id"]: t for t in load_tasks() + load_tasks(heldout=True)}
    spans = {}
    for tid in dict.fromkeys(r["task"] for r in rows):
        for s in make_spans(tasks[tid], header["sizes"], header["per_size"]):
            spans[tid, s["line"], s["size"]] = s
    changed = 0
    for r in rows:
        s = spans[r["task"], r["line"], r["size"]]
        if r["status"] != "model_error":
            text, r["postprocess"] = postprocess(r["raw"], s["prefix"], s["suffix"])
            status = grade(s["task"], s["prefix"] + text + s["suffix"])["status"]
            if status != r["status"] or text != r["completion"]:
                changed += 1
                print(f"  {r['task']:34s} line {r['line']:3d} ({r['size']}) {r['status']} -> {status}")
            r.update(status=status, completion=text, exact=normalize(text) == normalize(r["expected"]))
    print(f"{changed} of {len(rows)} completions changed")
    return rows


def pct(xs, q):
    xs = sorted(x for x in xs if x is not None)
    return xs[min(len(xs) - 1, int(q * len(xs)))] if xs else float("nan")


def summarize(rows):
    groups = defaultdict(list)
    for r in rows:
        groups[r["lang"], r["size"]].append(r)
    print("\n=== Summary (greedy) ===")
    print(f"{'lang':7s} {'lines':>5s} {'pass':>9s} {'exact':>7s} {'build_fail':>10s} "
          f"{'ttft p50':>8s} {'total p50':>9s} {'total p90':>9s}")
    for (lang, size), rs in sorted(groups.items()):
        n = len(rs)
        p = sum(r["status"] == "pass" for r in rs)
        print(f"{lang:7s} {size:5d} {p:4d}/{n:<3d} {p / n:3.0%}  {sum(r['exact'] for r in rs):3d}/{n:<3d} "
              f"{sum(r['status'] == 'build_fail' for r in rs):10d} "
              f"{pct([r['ttft'] for r in rs], 0.5):7.2f}s {statistics.median(r['total'] for r in rs):8.2f}s "
              f"{pct([r['total'] for r in rs], 0.9):8.2f}s")


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lang")
    ap.add_argument("--task")
    ap.add_argument("--heldout", action="store_true")
    ap.add_argument("--sizes", default="1,3")
    ap.add_argument("--per-size", type=int, default=2)
    ap.add_argument("--context", action="store_true", help="add the task's context files to the prompt")
    ap.add_argument("--list", action="store_true", help="print the spans and stop")
    ap.add_argument("--regrade", metavar="FILE", help="regrade a recorded run with the current cleanup")
    args = ap.parse_args()
    if args.regrade:
        summarize(regrade(args.regrade))
        return
    sizes = [int(s) for s in args.sizes.split(",")]

    tasks = [t for t in load_tasks(args.lang, args.task, args.heldout) if t["tier"] != "test"]
    print(f"Finding spans in {len(tasks)} tasks...", flush=True)
    spans = [s for t in tasks for s in await asyncio.to_thread(make_spans, t, sizes, args.per_size)]
    print(f"{len(spans)} spans")
    if args.list:
        for s in spans:
            print(f"--- {s['task']['id']} line {s['line']} ({s['size']} lines)\n{s['expected']}")
        return

    import apple_fm_sdk as fm

    from run_eval import framework_version
    model = fm.SystemLanguageModel()
    available, reason = model.is_available()
    if not available:
        raise SystemExit(f"Model not available: {reason}")

    out_path = ROOT / "results" / f"complete-{datetime.now():%Y%m%d-%H%M%S}.jsonl"
    rows = []
    with open(out_path, "w") as f:
        import importlib.metadata
        import platform
        import subprocess
        sw = subprocess.run(["sw_vers"], capture_output=True, text=True, check=False).stdout
        os_info = dict(ln.split(":\t", 1) for ln in sw.strip().splitlines() if ":\t" in ln)
        f.write(json.dumps({
            "type": "run", "started": datetime.now().isoformat(), "spans": len(spans),
            "os": {k: v.strip() for k, v in os_info.items()}, "machine": platform.machine(),
            "sdk_version": importlib.metadata.version("apple-fm-sdk"), "framework_version": framework_version(),
            "context_size": model.context_size, "sampling": "greedy", "max_tokens": MAX_TOKENS,
            "context": args.context, "sizes": sizes, "per_size": args.per_size, "heldout": args.heldout,
        }) + "\n")
        print(f"Logging to {out_path.relative_to(ROOT)}")
        for s in spans:
            task = s["task"]
            prompt = build_prompt(s, args.context)
            prompt_tokens = await model.token_count(prompt)
            raw, ttft, total, error = await complete(model, prompt)
            text, notes = postprocess(raw, s["prefix"], s["suffix"])
            status = "model_error" if error and not raw else (await asyncio.to_thread(
                grade, task, s["prefix"] + text + s["suffix"]))["status"]
            row = {"type": "completion", "task": task["id"], "lang": task["lang"], "size": s["size"],
                   "line": s["line"], "status": status, "exact": normalize(text) == normalize(s["expected"]),
                   "ttft": ttft and round(ttft, 3), "total": round(total, 3), "error": error,
                   "prompt_tokens": prompt_tokens, "expected": s["expected"], "completion": text,
                   "raw": raw, "postprocess": notes}
            f.write(json.dumps(row) + "\n")
            f.flush()
            rows.append(row)
            mark = "exact" if row["exact"] else status
            ttft_s = f"{ttft:.2f}s" if ttft is not None else "-"
            print(f"  {task['id']:34s} line {s['line']:3d} ({s['size']}) {mark:10s} "
                  f"ttft {ttft_s:>6s} total {total:5.2f}s  {prompt_tokens} tok", flush=True)
    summarize(rows)


if __name__ == "__main__":
    asyncio.run(main())
