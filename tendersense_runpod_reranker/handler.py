"""TenderSense Runpod serverless CrossEncoder GPU handler (score parity first)."""
import logging
import math
import os
import threading
import time
from validation import parse_input

MODEL_NAME = "BAAI/bge-reranker-v2-m3"
MODEL_PATH = os.environ.get("MODEL_PATH", "/opt/models/bge-reranker-v2-m3")
MODEL_REVISION = os.environ.get("MODEL_REVISION", "unrecorded")
MAX_LENGTH = 1024
BATCH_SIZE = 16
DTYPE = "float32"
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("tendersense-reranker")
_model = None
_load_lock = threading.Lock()


def load_model():
    global _model
    if _model is not None:
        return _model
    with _load_lock:
        if _model is not None:
            return _model
        import torch
        from sentence_transformers import CrossEncoder
        if not torch.cuda.is_available():
            raise RuntimeError("CUDA GPU unavailable: refusing silent CPU fallback")
        # Disable NVIDIA TF32 shortcuts. No autocast, FP16 or quantization.
        torch.backends.cuda.matmul.allow_tf32 = False
        torch.backends.cudnn.allow_tf32 = False
        torch.set_float32_matmul_precision("highest")
        model = CrossEncoder(MODEL_PATH, max_length=MAX_LENGTH, device="cuda")
        model.model.float()
        model.model.eval()
        if any(p.dtype != torch.float32 for p in model.model.parameters()):
            raise RuntimeError("Model parameters are not entirely float32")
        _model = model
        logger.info("Loaded model %s revision=%s max_length=%d batch_size=%d dtype=%s",
                    MODEL_NAME, MODEL_REVISION, MAX_LENGTH, BATCH_SIZE, DTYPE)
        return model


def process_input(job_input, predictor=None):
    request_id, pairs = parse_input(job_input)
    model = predictor if predictor is not None else load_model()
    started = time.perf_counter()
    # Intentionally NO activation_fn override: matches current CrossEncoder.predict default.
    raw_scores = model.predict(pairs, batch_size=BATCH_SIZE, convert_to_numpy=True,
                               show_progress_bar=False)
    scores = [float(s) for s in raw_scores]
    if len(scores) != len(pairs) or any(not math.isfinite(s) for s in scores):
        raise RuntimeError("Invalid reranker score vector")
    return {"request_id": request_id, "scores": scores, "count": len(scores),
            "model": MODEL_NAME, "model_revision": MODEL_REVISION,
            "max_length": MAX_LENGTH, "batch_size": BATCH_SIZE, "dtype": DTYPE,
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 2)}


def handler(event):
    try:
        return process_input(event["input"])
    except (KeyError, ValueError, TypeError) as exc:
        logger.warning("Rejected reranking request: %s", exc)
        return {"error": "invalid_input", "message": str(exc)}


if __name__ == "__main__":
    import runpod
    load_model()
    runpod.serverless.start({"handler": handler})
