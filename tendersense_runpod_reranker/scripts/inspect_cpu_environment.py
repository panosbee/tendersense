"""Run INSIDE existing tendersense-ai environment. Does not change production."""
import importlib.metadata
import json
from pathlib import Path

MODEL_NAME = "BAAI/bge-reranker-v2-m3"

def version(name):
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None

manifest = {"model": MODEL_NAME, "max_length": 1024, "batch_size": 16,
            "dtype": "float32", "versions": {name: version(name) for name in (
                "sentence-transformers", "transformers", "tokenizers", "torch", "huggingface-hub")},
            "cached_revisions": []}
try:
    from huggingface_hub import scan_cache_dir
    for repo in scan_cache_dir().repos:
        if repo.repo_id == MODEL_NAME and repo.repo_type == "model":
            for rev in repo.revisions:
                manifest["cached_revisions"].append(
                    {"sha": rev.commit_hash, "snapshot_path": str(rev.snapshot_path)})
except Exception as exc:
    manifest["cache_scan_error"] = type(exc).__name__
Path("cpu_environment.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
print(json.dumps(manifest, indent=2, ensure_ascii=False))
print("Saved: cpu_environment.json")
