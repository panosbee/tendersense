"""Set Modal reranking mode: auto, modal (forced), or local."""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone

from backend.core.matching.rerank_control import read_control, write_control


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("auto", "modal", "local"))
    parser.add_argument("--minutes", type=int, default=0,
                        help="For modal mode: temporary override duration")
    args = parser.parse_args()
    now = datetime.now(timezone.utc)
    state = dict(read_control())
    state["mode"] = args.mode
    state.pop("force_until", None)
    if args.mode == "modal" and args.minutes > 0:
        state["mode"] = "auto"
        state["force_until"] = (
            now + timedelta(minutes=args.minutes)).isoformat()
    state["active"] = args.mode == "modal" or bool(state.get("force_until"))
    state["reason"] = "manual_" + args.mode
    write_control(state)
    print(json.dumps(read_control(), indent=2, default=str))


if __name__ == "__main__":
    main()
