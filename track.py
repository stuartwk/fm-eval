"""Tracks how the on-device model performs across OS and SDK updates.

The model ships with the OS, so an update can change results without any
change here. Each tracked run becomes one line in results/history.jsonl
with the build it ran on (OS version and build, SDK version, context size),
its config and sampling, and pass@1 per (task, run).

compare puts each config's latest build next to the build before it: the
score with a 95% Wilson interval, and every task whose pass count changed.
Use greedy runs to tell builds apart, since greedy output does not vary
between runs (check this on each build: two greedy runs should match).
Default-sampling runs are kept because the 27.0.1 baselines used them.

Usage:
    .venv/bin/python track.py run [--config NAME] [--sampling default|greedy]
    .venv/bin/python track.py record results/X.jsonl --config NAME [--regrade [--edit-format F]]
    .venv/bin/python track.py compare [--config NAME]

run runs the suite through run_eval.py and records each result file.
record adds an existing result file. --regrade applies the current harness
(merge, repair, wiring) to the recorded first attempts instead of trusting
the recorded status, for runs made before those levers existed.
"""

import argparse
import asyncio
import json
import math
import re
import subprocess
import sys
from collections import defaultdict
from datetime import datetime

from harness import ROOT

HISTORY = ROOT / "results" / "history.jsonl"

# Configs tracked on every update. Arguments are passed to run_eval.py.
SUITE = {
    "go-best": ["--lang", "go", "--attempts", "1", "--edit-format", "full_merge", "--skill", "auto",
                "--skill", "skills/go-shop-conventions.md", "--repair", "--wire"],
    "py-best": ["--lang", "python", "--attempts", "1", "--edit-format", "full_merge",
                "--skill", "skills/py-shop-api.md", "--repair", "--wire"],
}
RUNS = {"default": 3, "greedy": 1}


# ---------------------------------------------------------------- scoring


def wilson(k, n, z=1.96):
    """95% Wilson score interval for k successes in n trials."""
    if n == 0:
        return 0.0, 1.0
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(0.0, centre - half), min(1.0, centre + half)


def score(results):
    """results: task -> list of bools, one per run. Returns (passed, total)."""
    flat = [p for runs in results.values() for p in runs]
    return sum(flat), len(flat)


def rate(runs):
    return f"{sum(runs)}/{len(runs)}" if runs else "-"


def task_changes(old, new):
    """Tasks whose pass rate differs, as (task, old 'k/n', new 'k/n').
    A task missing on one side counts as changed."""
    rows = []
    for task in sorted(set(old) | set(new)):
        a, b = old.get(task, []), new.get(task, [])
        if not a or not b or sum(a) / len(a) != sum(b) / len(b):
            rows.append((task, rate(a), rate(b)))
    return rows


def build_key(entry):
    """What a build is: the OS build, the FoundationModels framework version
    (None for entries recorded before it was logged), and the SDK version."""
    return entry["os_build"], entry.get("framework_version"), entry["sdk_version"]


def build_label(entry):
    return f"{entry['os_build']}/fw {entry.get('framework_version') or '?'}/SDK {entry['sdk_version']}"


# ---------------------------------------------------------------- recording


def read_results(path):
    """Header and task -> [passed per run] from run_eval's recorded status."""
    header, by_task = None, defaultdict(dict)
    for line in open(path):
        r = json.loads(line)
        if r["type"] == "run":
            header = r
        elif r["type"] == "task":
            by_task[r["task"]][r["run"]] = r["passed_at"] == 1
    return header, {t: [runs[k] for k in sorted(runs)] for t, runs in by_task.items()}


async def regrade_results(path, edit_format):
    """task -> [passed per run] after applying the current harness to first attempts."""
    import apple_fm_sdk as fm

    from harness import grade, load_tasks, repair
    from run_eval import clean_output, wire

    model = fm.SystemLanguageModel()
    tasks = {t["id"]: t for t in load_tasks() + load_tasks(heldout=True)}
    header, by_task = None, defaultdict(dict)
    for line in open(path):
        r = json.loads(line)
        if r["type"] == "run":
            header = r
            continue
        if r["type"] != "attempt" or r["attempt"] != 1:
            continue
        task, passed = tasks[r["task"]], False
        if r.get("output"):
            ef = edit_format or header.get("edit_format", "full")
            content, _ = await asyncio.to_thread(repair, task, clean_output(r["output"])[0], ef,
                                                 header.get("merge", "additive"))
            if content is not None:
                content, _ = await wire(model, task, content)
                passed = (await asyncio.to_thread(grade, task, content))["status"] == "pass"
        by_task[r["task"]][r["run"]] = passed
        print(f"  run {r['run']} {r['task']:30s} {'pass' if passed else 'fail'}", flush=True)
    return {t: [runs[k] for k in sorted(runs)] for t, runs in by_task.items()}


def record(path, config, regrade=False, edit_format=None):
    header, results = read_results(path)
    if header is None:
        sys.exit(f"{path}: no run header")
    if regrade:
        results = asyncio.run(regrade_results(path, edit_format))
    entry = {
        "recorded": datetime.now().isoformat(timespec="seconds"),
        "started": header["started"],
        "source": str(path),
        "config": config,
        "sampling": header.get("sampling", "default"),
        "os_version": header["os"]["ProductVersion"],
        "os_build": header["os"]["BuildVersion"],
        "framework_version": header.get("framework_version"),
        "sdk_version": header["sdk_version"],
        "context_size": header["context_size"],
        "regraded": regrade,
        "results": results,
    }
    with open(HISTORY, "a") as f:
        f.write(json.dumps(entry) + "\n")
    k, n = score(results)
    print(f"recorded {config} ({entry['sampling']}) on macOS {entry['os_version']} ({entry['os_build']}), "
          f"framework {entry['framework_version'] or '?'}, SDK {entry['sdk_version']}: {k}/{n}")


def run_suite(configs, samplings):
    for name in configs:
        for sampling in samplings:
            cmd = [sys.executable, "run_eval.py", *SUITE[name], "--runs", str(RUNS[sampling])]
            if sampling == "greedy":
                cmd.append("--greedy")
            print(f"=== {name} ({sampling})", flush=True)
            proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=False)
            print(proc.stdout[-2000:])
            m = re.search(r"^Logging to (\S+)", proc.stdout, re.M)
            if proc.returncode != 0 or not m:
                sys.exit(f"run_eval failed for {name} ({sampling}):\n{proc.stderr[-2000:]}")
            record(ROOT / m.group(1), name)


# ---------------------------------------------------------------- comparing


def load_history():
    if not HISTORY.exists():
        return []
    return [json.loads(line) for line in open(HISTORY)]


def compare(entries, only=None):
    groups = defaultdict(list)
    for e in entries:
        if only is None or e["config"] == only:
            groups[e["config"], e["sampling"]].append(e)
    if not groups:
        print("No history yet. Record a run first.")
    for (config, sampling), es in sorted(groups.items()):
        es.sort(key=lambda e: e["started"])
        builds = list(dict.fromkeys(build_key(e) for e in es))
        print(f"\n=== {config} ({sampling})")
        for b in builds:
            e = [e for e in es if build_key(e) == b][-1]
            k, n = score(e["results"])
            lo, hi = wilson(k, n)
            note = "  (regraded)" if e["regraded"] else ""
            print(f"  macOS {e['os_version']:8s} {e['os_build']:8s} fw {e.get('framework_version') or '?':10s} "
                  f"SDK {e['sdk_version']:6s} "
                  f"ctx {e['context_size']}  {k}/{n} ({k / n:.0%}, 95% CI {lo:.0%} to {hi:.0%}){note}")
        if len(builds) < 2:
            continue
        old = [e for e in es if build_key(e) == builds[-2]][-1]
        new = [e for e in es if build_key(e) == builds[-1]][-1]
        rows = task_changes(old["results"], new["results"])
        print(f"  changed tasks, {build_label(old)} -> {build_label(new)}: {len(rows) or 'none'}")
        for task, a, b in rows:
            print(f"    {task:34s} {a:>5s} -> {b}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--config", choices=SUITE)
    r.add_argument("--sampling", choices=RUNS)
    rec = sub.add_parser("record")
    rec.add_argument("file")
    rec.add_argument("--config", required=True)
    rec.add_argument("--regrade", action="store_true")
    rec.add_argument("--edit-format")
    c = sub.add_parser("compare")
    c.add_argument("--config")
    args = ap.parse_args()

    if args.cmd == "run":
        run_suite([args.config] if args.config else list(SUITE), [args.sampling] if args.sampling else list(RUNS))
    elif args.cmd == "record":
        record(args.file, args.config, args.regrade, args.edit_format)
    else:
        compare(load_history(), args.config)


if __name__ == "__main__":
    main()
