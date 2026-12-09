#!/usr/bin/env python3
"""Run RCAEval's reference root-cause methods on every telemetry arm of every run.

The main analysis (analyze.py) uses one BARO-style ranker. This script asks whether the arm
comparison changes with the ranker: each method gets the same column subset per arm, the data up
to the end of the fault window, and the fault start time. A method ranks metric columns; a
service's rank is the position of its first column in that list.

Methods (RCAEval 1.12.3, https://github.com/phamquiluan/RCAEval):
  baro          robust z (median/IQR) of each column, max over the fault window
  nsigma        the same with mean/std
  e_diagnosis   two-sample test per column (epsilon-Diagnosis)
  circa         PC graph + regression-based hypothesis testing
  rcd           PC with a fault node on discretised data (RCD)
  pc_pagerank   PC graph + PageRank

Columns are shuffled with a seed fixed per run before each call, so methods that tie (for
example, many zero scores) do not favour services whose names sort first. For the PC-based methods
(CIRCA, PC-PageRank), constant and exactly collinear columns are dropped first: PC's Fisher-z
test fails on a singular correlation matrix. A call that raises or exceeds the timeout is recorded
as failed; RCAEval would otherwise fall back silently to the
input column order.

Needs RCAEval with its core extras (Python 3.10-3.12):
  pip install "RCAEval[core]==1.12.3"
RCD needs causal-learn 0.1.2.3 with the patched files RCAEval ships in lib/causallearn/
(see RCAEval's docs/SETUP.md), so run it from a separate environment with --methods rcd.

Usage: python3 baselines.py <results dir> [--methods baro,nsigma,...] [--jobs N] [--timeout S]
Writes <results dir>/baselines.csv (one row per run, arm and method).

--aws reads a multi-node AWS block (results-aws*; plan in results-aws/PREREG.md) through aws.py's
loader at --window seconds (default 1, the raw rows, as that plan fixes), with its extended arms K+ and
E+ available.
"""
import argparse
import contextlib
import io
import os
import signal
import sys
import time
import zlib
from multiprocessing import Pool

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from analyze import ARMS, load_runs  # noqa: E402

METHODS = ["baro", "nsigma", "e_diagnosis", "circa", "rcd", "pc_pagerank"]
# RCAEval's CIRCA head splits column names on '_' into (service, metric), so columns are named
# service_metric with the underscores removed from the metric. Service names use '-' only.
SEP = "_"


class Timeout(Exception):
    pass


def _alarm(signum, frame):
    raise Timeout()


def to_rcaeval(wide, metrics, end, seed):
    """Flatten one run to RCAEval's layout: a 'time' column plus one column per series."""
    cols = [c for c in wide.columns if c[1] in metrics]
    if not cols:
        return None
    df = wide[cols].copy()
    df.columns = [f"{s}{SEP}{m.replace('_', '')}" for s, m in cols]
    df = df[df.index.to_numpy(dtype=float) <= end]
    # A series missing at a tick (a pod restart, a poll that timed out) is carried forward,
    # then back-filled at the start; PC-based methods cannot take NaN.
    df = df.ffill().bfill().fillna(0.0)
    order = np.random.default_rng(seed).permutation(len(df.columns))
    df = df.iloc[:, order]
    df.insert(0, "time", df.index.to_numpy(dtype=float))
    return df.reset_index(drop=True)


GRAPH_METHODS = {"circa", "pc_pagerank"}


def drop_collinear(df, tol=1e-6):
    """Drop constant columns and columns that are a linear combination of earlier ones.

    PC's Fisher-z test needs a non-singular correlation matrix; exact duplicates (for example
    ss mean and max RTT when a pod has one socket) make it singular. Columns are tested in their
    shuffled order, keeping a column only if it raises the rank of the kept set."""
    x = df.drop(columns=["time"])
    x = x.loc[:, x.std() > 0]
    z = ((x - x.mean()) / x.std()).to_numpy()
    keep, rank = [], 0
    for j in range(z.shape[1]):
        r = np.linalg.matrix_rank(z[:, keep + [j]], tol=tol * np.sqrt(len(z)))
        if r > rank:
            keep.append(j)
            rank = r
    out = x.iloc[:, keep]
    out.insert(0, "time", df["time"])
    return out


def service_rank(ranks, truth, services):
    seen = []
    for col in ranks:
        svc = col.split(SEP)[0]
        if svc in services and svc not in seen:
            seen.append(svc)
    if truth in seen:
        return seen.index(truth) + 1
    # The faulty service is not in the ranking (all its columns were constant, or the method
    # ranked only some nodes): it gets its expected rank if the unranked services were ordered
    # at random after the ranked ones.
    return len(seen) + (len(services) - len(seen) + 1) / 2


def run_one(task):
    method, name, label, wide, arm, metrics, timeout = task
    import RCAEval.e2e as e2e  # imported in the worker; slow and not needed by the parent

    seed = zlib.crc32(name.encode())
    df = to_rcaeval(wide, metrics, label["end_time"], seed)
    row = {"run": name, "fault": label["fault"], "level": str(label["level"]), "arm": arm,
           "method": method, "rank": None, "status": "ok", "seconds": 0.0}
    if df is None:
        row["status"] = "no columns"
        return row
    if method in GRAPH_METHODS:
        df = drop_collinear(df)
    services = {c.split(SEP)[0] for c in df.columns if c != "time"}
    func = getattr(e2e, method)
    err = io.StringIO()
    signal.signal(signal.SIGALRM, _alarm)
    signal.alarm(timeout)
    t0 = time.time()
    try:
        np.random.seed(seed)
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            kwargs = {"seed": seed} if method == "rcd" else {}
            out = func(df, inject_time=label["inject_time"], dataset="ob", **kwargs)
        failed = [ln for ln in err.getvalue().splitlines() if " failed (" in ln]
        if failed:
            row["status"] = "error: " + failed[-1].split(" failed (", 1)[1].split(";")[0][:100]
        else:
            # An empty or partial ranking (epsilon-Diagnosis lists only columns that pass its test)
            # leaves the unranked services in random order; see service_rank.
            row["rank"] = service_rank(out["ranks"], label["service"], services)
            row["ranked_services"] = len({c.split(SEP)[0] for c in out["ranks"]} & services)
    except Timeout:
        row["status"] = "timeout"
    except Exception as exc:  # a method bug should not stop the whole sweep
        row["status"] = f"error: {type(exc).__name__}: {str(exc)[:100]}"
    finally:
        signal.alarm(0)
    row["seconds"] = round(time.time() - t0, 2)
    row["n_services"] = len(services)
    return row


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("--methods", default=",".join(METHODS))
    ap.add_argument("--arms", default="", help="comma-separated arm names or short names (K, A0+K+S+S1); default all")
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    ap.add_argument("--timeout", type=int, default=300, help="seconds per method call")
    ap.add_argument("--aws", action="store_true", help="multi-node AWS block layout (see above)")
    ap.add_argument("--window", type=float, default=1.0, help="with --aws: window in seconds")
    args = ap.parse_args()

    if args.aws:
        import aws  # noqa: E402  (also extends the arm table with K+ and E+)
        ARMS.update(aws.ARMS)
        import activepoll  # noqa: E402  (polling arms of Blocks P and Q; pick them with --arms)
        import fastpoll  # noqa: E402
        ARMS.update(fastpoll.FAST_ARMS)
        ARMS.update(activepoll.ACTIVE_ARMS)
        runs = []
        for name in sorted(os.listdir(args.root)):
            d = os.path.join(args.root, name)
            if not os.path.exists(os.path.join(d, "label.json")) or not os.path.exists(aws.metrics_path(d)):
                continue
            label, wide, _ = aws.windowed(d, args.window)
            if label.get("valid", True):
                runs.append((name, label, wide))
    else:
        runs = load_runs(args.root)
    sel = args.arms.split(",") if args.arms else []
    arms = [a for a in ARMS if not sel or a in sel or a.split(" ")[0] in sel]  # full or short name
    methods = args.methods.split(",")
    out_path = os.path.join(args.root, "baselines.csv")
    done = set()
    old = None
    if os.path.exists(out_path):  # resumable: keep finished rows, redo failures
        old = pd.read_csv(out_path, dtype={"level": str})
        old = old[(old["status"] == "ok") | ~old["method"].isin(methods)]
        done = set(zip(old["run"], old["arm"], old["method"]))
    # The metric list travels with the task: workers may be spawned, without --aws's extra arms.
    tasks = [(m, n, l, w, a, ARMS[a], args.timeout) for m in methods for n, l, w in runs for a in arms
             if (n, a, m) not in done]
    print(f"{len(tasks)} calls ({len(done)} already done), {args.jobs} workers", flush=True)
    rows = []
    with Pool(args.jobs) as pool:
        for i, row in enumerate(pool.imap_unordered(run_one, tasks, chunksize=1), 1):
            rows.append(row)
            if i % 100 == 0 or i == len(tasks):
                print(f"  {i}/{len(tasks)}", flush=True)
                pd.concat([old, pd.DataFrame(rows)] if old is not None else [pd.DataFrame(rows)]
                          ).to_csv(out_path, index=False)
    if not os.path.exists(out_path):
        print("Nothing to do.")
        return
    res = pd.read_csv(out_path, dtype={"level": str})
    bad = res[res["status"] != "ok"]
    if len(bad):
        print("\nFailed calls by method and status:")
        print(bad.groupby(["method", "status"]).size().to_string())
    ok = res[res["status"] == "ok"].copy()
    ok["ac1"] = (ok["rank"] <= 1).astype(float)
    table = ok.pivot_table(index=["fault", "level", "arm"], columns="method", values="ac1").round(2)
    print("\nAC@1 by method\n")
    print(table.to_string())


if __name__ == "__main__":
    main()
