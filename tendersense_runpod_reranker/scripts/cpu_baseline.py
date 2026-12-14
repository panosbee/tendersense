"""Run under ORIGINAL tendersense-ai Python to get 200 real Greek pair scores."""
import argparse
import json
import time
from sentence_transformers import CrossEncoder

MODEL = "BAAI/bge-reranker-v2-m3"

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pairs", required=True)
    parser.add_argument("--out", default="cpu_baseline.json")
    args = parser.parse_args()
    with open(args.pairs, encoding="utf-8") as f:
        data = json.load(f)
    pairs = [[x["query"], x["passage"]] if isinstance(x, dict) else x for x in data]
    if not 1 <= len(pairs) <= 200:
        raise SystemExit("Supply 1..200 representative Greek pairs")
    model = CrossEncoder(MODEL, max_length=1024, device="cpu")
    started = time.perf_counter()
    scores = model.predict(pairs, batch_size=16, convert_to_numpy=True, show_progress_bar=False)
    result = {"model": MODEL, "max_length": 1024, "batch_size": 16, "dtype": "float32",
              "pairs": pairs, "scores": [float(x) for x in scores],
              "elapsed_sec": round(time.perf_counter() - started, 3)}
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print("Saved CPU baseline:", args.out, "pairs:", len(pairs))
    print("CAUTION: never publish this JSON if texts include confidential customer information")

if __name__ == "__main__":
    main()
