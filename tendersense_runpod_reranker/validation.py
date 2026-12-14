"""Pure input validation; independent of torch and Runpod."""
import json

MAX_PAIRS_PER_JOB = 200
MAX_INPUT_BYTES = 8 * 1024 * 1024
MAX_TEXT_CHARS = 100_000


def parse_input(job_input):
    if not isinstance(job_input, dict):
        raise ValueError("input must be a JSON object")
    if set(job_input) - {"pairs", "request_id"}:
        raise ValueError("Only 'pairs' and optional 'request_id' are permitted")
    pairs = job_input.get("pairs")
    if not isinstance(pairs, list) or not 1 <= len(pairs) <= MAX_PAIRS_PER_JOB:
        raise ValueError(f"pairs must contain 1..{MAX_PAIRS_PER_JOB} items")
    request_id = job_input.get("request_id")
    if request_id is not None and (not isinstance(request_id, str) or not 1 <= len(request_id) <= 128):
        raise ValueError("request_id must be a string of length 1..128")
    clean = []
    for i, item in enumerate(pairs):
        if not isinstance(item, list) or len(item) != 2:
            raise ValueError(f"pairs[{i}] must be [query, passage]")
        query, passage = item
        if not isinstance(query, str) or not isinstance(passage, str):
            raise ValueError(f"pairs[{i}] contains non-string data")
        if len(query) > MAX_TEXT_CHARS or len(passage) > MAX_TEXT_CHARS:
            raise ValueError(f"pairs[{i}] text length exceeds {MAX_TEXT_CHARS} characters")
        clean.append((query, passage))
    payload_size = len(json.dumps(job_input, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    if payload_size > MAX_INPUT_BYTES:
        raise ValueError(f"input exceeds {MAX_INPUT_BYTES} bytes; split into smaller jobs")
    return request_id, clean
