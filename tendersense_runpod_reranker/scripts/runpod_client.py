"""Sample client for TenderSense durable job queue; stores job ID before polling.

Do not blindly retry POST after a network error: the worker may be queued and
charged twice. Production must persist the job ID in MongoDB upon receipt.
"""
import argparse
import json
import os
import time
import uuid
from pathlib import Path
import requests


class RunpodRerankClient:
    def __init__(self, endpoint_id, api_key):
        if not endpoint_id or not api_key:
            raise ValueError("RUNPOD_ENDPOINT_ID and RUNPOD_API_KEY required")
        self.url = f"https://api.runpod.ai/v2/{endpoint_id}"
        self.session = requests.Session()
        self.session.headers.update({"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"})

    def submit(self, pairs, request_id):
        if not 1 <= len(pairs) <= 200:
            raise ValueError("Split workloads into 1..200 pair jobs")
        try:
            resp = self.session.post(self.url + "/run",
                                     json={"input": {"pairs": pairs, "request_id": request_id}}, timeout=30)
            resp.raise_for_status()
        except requests.RequestException as exc:
            raise RuntimeError("Submission status UNKNOWN. Inspect Runpod before retrying; "
                               "another POST may duplicate a billable job.") from exc
        data = resp.json()
        if not data.get("id"):
            raise RuntimeError("Runpod did not return a job ID")
        return str(data["id"])

    def get_status(self, job_id):
        resp = self.session.get(self.url + f"/status/{job_id}", timeout=30)
        resp.raise_for_status()
        return resp.json()

    def wait_result(self, job_id, wait_seconds=1200):
        deadline, interval = time.monotonic() + wait_seconds, 2
        while time.monotonic() < deadline:
            data = self.get_status(job_id)
            status = data.get("status")
            if status == "COMPLETED":
                result = data.get("output")
                if not isinstance(result, dict) or "scores" not in result:
                    raise RuntimeError("Completed job returned no valid scores")
                return result
            if status in {"FAILED", "CANCELLED", "TIMED_OUT"}:
                raise RuntimeError(f"Runpod job failed: {job_id} ({status})")
            time.sleep(interval)
            interval = min(interval * 1.5, 15)
        raise TimeoutError(f"Job pending: {job_id}; retain ID and poll again later")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pairs", help="CPU baseline JSON or list of [query, passage]")
    parser.add_argument("--job-id", help="Resume existing job instead of creating a duplicate")
    parser.add_argument("--out", default="gpu_scores.json")
    parser.add_argument("--timeout", type=int, default=1200)
    args = parser.parse_args()
    if not args.pairs and not args.job_id:
        parser.error("Specify --pairs or --job-id")
    client = RunpodRerankClient(os.environ.get("RUNPOD_ENDPOINT_ID", ""),
                               os.environ.get("RUNPOD_API_KEY", ""))
    baseline = None
    if args.job_id:
        job_id = args.job_id
    else:
        baseline = json.loads(Path(args.pairs).read_text(encoding="utf-8"))
        pairs = baseline["pairs"] if isinstance(baseline, dict) else baseline
        job_id = client.submit(pairs, "parity-" + uuid.uuid4().hex)
        print("Runpod job ID:", job_id, "-- STORE IN TENDERSENSE", flush=True)
    result = client.wait_result(job_id, args.timeout)
    if isinstance(baseline, dict):
        result["pairs"] = baseline["pairs"]
    Path(args.out).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Saved GPU scores:", args.out)

if __name__ == "__main__":
    main()
