"""Modal GPU parity runner for the TenderSense CrossEncoder reranker."""
from __future__ import annotations

import json
import math
import time
from pathlib import Path

import modal

APP_NAME = "tendersense-reranker"
MODEL_NAME = "BAAI/bge-reranker-v2-m3"
MODEL_REVISION = "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e"
MODEL_DIR = "/models/bge-reranker-v2-m3"
MAX_LENGTH = 1024
BATCH_SIZE = 16

app = modal.App(APP_NAME)
image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("git")
    .pip_install(
        "torch==2.14.0",
        "sentence-transformers==6.1.0",
        "transformers==5.16.1",
        "tokenizers==0.23.2",
        "huggingface-hub==1.33.0",
        "numpy",
        "fastapi[standard]",
    )
)


def download_model() -> None:
    from huggingface_hub import snapshot_download

    snapshot_download(
        repo_id=MODEL_NAME,
        revision=MODEL_REVISION,
        local_dir=MODEL_DIR,
    )


image = image.run_function(download_model)


@app.cls(
    image=image,
    gpu="A10",
    cpu=8,
    memory=16384,
    timeout=600,
    startup_timeout=900,
    scaledown_window=300,
    min_containers=0,
    max_containers=1,
)
class Reranker:
    @modal.enter()
    def load(self) -> None:
        import torch
        from sentence_transformers import CrossEncoder

        if not torch.cuda.is_available():
            raise RuntimeError("CUDA GPU unavailable: refusing silent CPU fallback")
        torch.backends.cuda.matmul.allow_tf32 = False
        torch.backends.cudnn.allow_tf32 = False
        torch.set_float32_matmul_precision("highest")
        model = CrossEncoder(
            MODEL_DIR,
            max_length=MAX_LENGTH,
            device="cuda",
            local_files_only=True,
        )
        model.model.float()
        model.model.eval()
        if any(p.dtype != torch.float32 for p in model.model.parameters()):
            raise RuntimeError("Model parameters are not entirely float32")
        self.model = model

    @modal.method()
    def rerank(self, pairs: list[list[str]], request_id: str | None = None) -> dict:
        if not 1 <= len(pairs) <= 200:
            raise ValueError("pairs must contain 1..200 items")
        clean = []
        for i, item in enumerate(pairs):
            if not isinstance(item, list) or len(item) != 2:
                raise ValueError(f"pairs[{i}] must be [query, passage]")
            query, passage = item
            if not isinstance(query, str) or not isinstance(passage, str):
                raise ValueError(f"pairs[{i}] contains non-string data")
            clean.append((query, passage))
        started = time.perf_counter()
        raw = self.model.predict(
            clean,
            batch_size=BATCH_SIZE,
            convert_to_numpy=True,
            show_progress_bar=False,
        )
        scores = [float(score) for score in raw]
        if len(scores) != len(clean) or any(not math.isfinite(x) for x in scores):
            raise RuntimeError("Invalid reranker score vector")
        return {
            "request_id": request_id,
            "scores": scores,
            "count": len(scores),
            "model": MODEL_NAME,
            "model_revision": MODEL_REVISION,
            "max_length": MAX_LENGTH,
            "batch_size": BATCH_SIZE,
            "dtype": "float32",
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
        }


@app.function(
    image=image,
    gpu="A10",
    cpu=8,
    memory=16384,
    timeout=600,
    scaledown_window=300,
    max_containers=1,
)
@modal.fastapi_endpoint(method="POST", requires_proxy_auth=True)
def rerank_endpoint(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("payload must be an object")
    pairs = payload.get("pairs")
    if not isinstance(pairs, list) or not 1 <= len(pairs) <= 200:
        raise ValueError("pairs must contain 1..200 items")
    clean = []
    for i, item in enumerate(pairs):
        if not isinstance(item, list) or len(item) != 2:
            raise ValueError(f"pairs[{i}] must be [query, passage]")
        query, passage = item
        if not isinstance(query, str) or not isinstance(passage, str):
            raise ValueError(f"pairs[{i}] contains non-string data")
        clean.append((query, passage))
    model = _http_model()
    started = time.perf_counter()
    raw = model.predict(clean, batch_size=BATCH_SIZE, convert_to_numpy=True, show_progress_bar=False)
    scores = [float(score) for score in raw]
    if len(scores) != len(clean) or any(not math.isfinite(x) for x in scores):
        raise RuntimeError("Invalid reranker score vector")
    return {
        "request_id": payload.get("request_id"),
        "scores": scores,
        "count": len(scores),
        "model": MODEL_NAME,
        "model_revision": MODEL_REVISION,
        "max_length": MAX_LENGTH,
        "batch_size": BATCH_SIZE,
        "dtype": "float32",
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
    }


_HTTP_MODEL = None
_HTTP_LOCK = __import__("threading").Lock()


def _http_model():
    global _HTTP_MODEL
    if _HTTP_MODEL is not None:
        return _HTTP_MODEL
    with _HTTP_LOCK:
        if _HTTP_MODEL is not None:
            return _HTTP_MODEL
        import torch
        from sentence_transformers import CrossEncoder
        if not torch.cuda.is_available():
            raise RuntimeError("CUDA GPU unavailable: refusing silent CPU fallback")
        torch.backends.cuda.matmul.allow_tf32 = False
        torch.backends.cudnn.allow_tf32 = False
        torch.set_float32_matmul_precision("highest")
        model = CrossEncoder(MODEL_DIR, max_length=MAX_LENGTH, device="cuda", local_files_only=True)
        model.model.float()
        model.model.eval()
        _HTTP_MODEL = model
        return model


@app.local_entrypoint()
def parity_run() -> None:
    pairs_path = Path("benchmark_pairs.json")
    if not pairs_path.exists():
        raise SystemExit("benchmark_pairs.json not found")
    pairs = json.loads(pairs_path.read_text(encoding="utf-8"))
    if isinstance(pairs, dict):
        pairs = pairs["pairs"]
    result = Reranker().rerank.remote(pairs=pairs, request_id="parity-200")
    result["pairs"] = pairs
    Path("gpu_scores.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps({
        "count": result["count"],
        "elapsed_ms": result["elapsed_ms"],
        "model_revision": result["model_revision"],
        "mean_score": sum(result["scores"]) / len(result["scores"]),
    }, indent=2))
