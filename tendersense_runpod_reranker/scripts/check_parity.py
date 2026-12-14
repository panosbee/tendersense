"""Compare raw CrossEncoder CPU vs GPU scores; report drift and ranking flips."""
import argparse
import json
from collections import defaultdict


def compare(cpu, gpu, tolerance=0.001):
    if cpu.get("model") != gpu.get("model"):
        raise ValueError("Model mismatch")
    for key in ("max_length", "batch_size", "dtype"):
        if cpu.get(key) != gpu.get(key):
            raise ValueError("Mismatch: " + key)
    a, b = cpu["scores"], gpu["scores"]
    if not a or len(a) != len(b):
        raise ValueError("Invalid score vector lengths")
    errors = [abs(x - y) for x, y in zip(a, b)]
    groups = defaultdict(list)
    for i, pair in enumerate(cpu["pairs"]):
        groups[pair[0]].append(i)
    inversions = comparisons = top1_changed = 0
    for ids in groups.values():
        if len(ids) < 2:
            continue
        top1_changed += (max(ids, key=lambda i: a[i]) != max(ids, key=lambda i: b[i]))
        for x in range(len(ids)):
            for y in range(x + 1, len(ids)):
                i, j = ids[x], ids[y]
                cpu_gap, gpu_gap = a[i] - a[j], b[i] - b[j]
                if abs(cpu_gap) <= tolerance:
                    continue  # Treat close CPU ties as unstable.
                comparisons += 1
                inversions += cpu_gap * gpu_gap < 0
    failures = sum(d > tolerance for d in errors)
    return {"count": len(a), "max_absolute_delta": max(errors),
            "mean_absolute_delta": sum(errors) / len(errors),
            "pairs_over_tolerance": failures, "tolerance": tolerance,
            "meaningful_rank_inversions": inversions,
            "meaningful_rank_comparisons": comparisons,
            "top1_changed_query_groups": top1_changed,
            "pass": failures == 0 and inversions == 0}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--cpu", required=True)
    p.add_argument("--gpu", required=True)
    p.add_argument("--tolerance", type=float, default=0.001)
    args = p.parse_args()
    with open(args.cpu, encoding="utf-8") as f:
        cpu = json.load(f)
    with open(args.gpu, encoding="utf-8") as f:
        gpu = json.load(f)
    result = compare(cpu, gpu, args.tolerance)
    print(json.dumps(result, indent=2))
    if not result["pass"]:
        raise SystemExit(2)

if __name__ == "__main__":
    main()
