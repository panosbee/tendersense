"""IndexNow submission — άμεση ειδοποίηση δεικτοδότησης (Bing/Yandex/Seznam).

Χρήση: python scripts/indexnow.py [όλα | λίστα urls]
Μετά από κάθε deploy δημόσιων σελίδων: python scripts/indexnow.py

Αναφορά: https://www.indexnow.org/documentation
"""
from __future__ import annotations

import json
import sys
import urllib.request

HOST = "tendersense.gr"
KEY = "64b78e388b8ce4a490e4b8b5c84dddcd"

ALL_URLS = [
    "https://tendersense.gr/",
    "https://tendersense.gr/os",
    "https://tendersense.gr/docs",
    "https://tendersense.gr/data-coverage",
    "https://tendersense.gr/revenue-os",
    "https://tendersense.gr/authority-os",
    "https://tendersense.gr/developers",
    "https://tendersense.gr/evidence",
    "https://tendersense.gr/modules",
    "https://tendersense.gr/guide",
    "https://tendersense.gr/en/",
    "https://tendersense.gr/blog/kimdis-esidis-diavgeia",
    "https://tendersense.gr/blog/prognosi-diagonismou",
    "https://tendersense.gr/blog/project-graph",
    "https://tendersense.gr/blog/liksi-symvaseon",
    "https://tendersense.gr/blog/aggregator-vs-os",
    "https://tendersense.gr/about",
    "https://tendersense.gr/contact",
]


def submit(urls: list[str]) -> None:
    payload = json.dumps({
        "host": HOST,
        "key": KEY,
        "keyLocation": f"https://{HOST}/{KEY}.txt",
        "urlList": urls,
    }).encode()
    req = urllib.request.Request(
        "https://api.indexnow.org/indexnow",
        data=payload,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        print("IndexNow:", resp.status, "—", len(urls), "urls")


if __name__ == "__main__":
    urls = sys.argv[1:] if len(sys.argv) > 1 else ALL_URLS
    submit([u for u in urls if u.startswith("https://")])
