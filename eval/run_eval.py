"""Run a labelled dataset through a running moderation service and report how
well the AI flags content.

Usage:
    python eval/run_eval.py eval/sample.jsonl --url http://localhost:8080 --key <platform key>

Each line: {"text": "...", "expected": "allow" | "flag"}
Optional: "content_type", "group_id", "context", "language".

"flag" means the AI should NOT let it straight through (Under Review or removed).
This measures the AI itself, whatever AUTO_BLOCK is set to.

Point this at a test instance (its own DB_PATH), not production, because every
eval call is written to the audit log.

Grow the dataset with real (anonymised) posts your team has labelled:
200-500 examples covering every rule, every content type, local languages and
tricky "does not violate" cases is a good first target before launch.
"""
import argparse
import json
from collections import Counter

import httpx


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dataset")
    ap.add_argument("--url", default="http://localhost:8080")
    ap.add_argument("--key", default="dev-key")
    ap.add_argument("--show-errors", action="store_true")
    a = ap.parse_args()

    rows = [json.loads(l) for l in open(a.dataset, encoding="utf-8") if l.strip()]
    tally, by_type = Counter(), {}
    errors, latencies = [], []

    with httpx.Client(base_url=a.url, headers={"X-API-Key": a.key}, timeout=60) as c:
        for i, row in enumerate(rows):
            body = {"content_id": f"eval-{i}", "user_id": "eval", "text": row["text"],
                    **{k: row[k] for k in ("context", "content_type", "language", "group_id") if k in row}}
            res = c.post("/v1/moderate", json=body).json()
            got = "allow" if res["action"] == "allow" else "flag"
            exp = row["expected"]
            key = {("flag", "flag"): "tp", ("flag", "allow"): "fn",
                   ("allow", "flag"): "fp", ("allow", "allow"): "tn"}[(exp, got)]
            tally[key] += 1
            t = by_type.setdefault(row.get("content_type", "post"), Counter())
            t[key] += 1
            latencies.append(res["latency_ms"])
            if exp != got:
                errors.append((exp, got, row["text"], res.get("violations")))

    def summary(t):
        harmful, clean = t["tp"] + t["fn"], t["tn"] + t["fp"]
        recall = f"{t['tp'] / harmful:.0%}" if harmful else "-"
        fpr = f"{t['fp'] / clean:.0%}" if clean else "-"
        return harmful, clean, recall, fpr

    n = len(rows)
    harmful, clean, recall, fpr = summary(tally)
    print(f"\nExamples: {n}  (harmful {harmful}, clean {clean})")
    print(f"Harmful content caught (recall): {recall}   missed: {tally['fn']}")
    print(f"Clean content wrongly flagged:   {fpr}   ({tally['fp']} of {clean})")
    latencies.sort()
    print(f"Latency ms  p50={latencies[n // 2]}  p95={latencies[min(n - 1, int(n * 0.95))]}")

    print(f"\n{'content_type':<12}{'harmful':>9}{'clean':>7}{'recall':>8}{'false+':>8}")
    for ct, t in sorted(by_type.items()):
        h, cl, r, f = summary(t)
        print(f"{ct:<12}{h:>9}{cl:>7}{r:>8}{f:>8}")

    if a.show_errors and errors:
        print("\nMismatches:")
        for exp, got, text, v in errors:
            print(f"- expected {exp}, got {got}: {text[:100]!r}  {v}")


if __name__ == "__main__":
    main()
