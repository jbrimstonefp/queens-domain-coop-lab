"""Run a suite on up to three pairs of copies side by side (QD_PAIR 0..n-1: A/B, C/D, E/F) and merge the results.

  py -3 -I runner/parallel.py <n> --suite all [--only a,b,...] [--rerun results/<time>.json]

Each pair's output goes to results/parallel/<time>_p<i>.log; the merged results to results/<time>_all.json."""
import json
import os
import subprocess
import sys
import time

LAB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main(argv):
    if len(argv) < 3 or not argv[0].isdigit():
        sys.exit(__doc__)
    n = max(1, min(3, int(argv[0])))   # at most six copies at once (the owner's PC)
    rest = argv[1:]
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out_dir = os.path.join(LAB, "results", "parallel")
    os.makedirs(out_dir, exist_ok=True)
    procs = []
    for i in range(n):
        env = dict(os.environ, QD_PAIR=str(i))
        log = open(os.path.join(out_dir, f"{stamp}_p{i}.log"), "w", encoding="utf-8")
        cmd = [sys.executable, "-I", "-u", os.path.join(LAB, "runner", "scenarios.py"), *rest, "--part", f"{i}/{n}"]
        procs.append((i, subprocess.Popen(cmd, cwd=LAB, env=env, stdout=log, stderr=subprocess.STDOUT), log))
        time.sleep(20)   # stagger the boots: n pairs loading the world at once starve each other
    t0 = time.time()
    merged = {}
    for i, p, log in procs:
        p.wait()
        log.close()
        text = open(log.name, encoding="utf-8", errors="replace").read()
        for line in text.splitlines():
            if line.startswith("saved "):
                try:
                    merged.update(json.load(open(line[6:].strip(), encoding="utf-8")))
                except Exception as e:
                    print(f"pair {i}: could not read its results ({e})")
        print(f"pair {i} finished (exit {p.returncode})", flush=True)
    path = os.path.join(LAB, "results", f"{stamp}_all.json")
    json.dump(merged, open(path, "w", encoding="utf-8"), indent=1)
    for name, r in merged.items():
        print(f"{name:24s} {r.get('result')}")
    counts = {}
    for r in merged.values():
        counts[r.get("result")] = counts.get(r.get("result"), 0) + 1
    print("SUMMARY", json.dumps(counts), f"{(time.time() - t0) / 60:.1f} min after the last start")
    print("saved", path)


if __name__ == "__main__":
    main(sys.argv[1:])
