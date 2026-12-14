#!/usr/bin/env python3
"""Export του Vendor Pack για εξωτερική αποστολή — WHITELIST ONLY.

Πηγή: docs/security/external/ (τα 100% έτοιμα: .md + pdf/).
Δημιουργεί φάκελο ./vendor_pack_YYYYMMDD/ με ΟΛΑ (md + pdf + cover email).

    python scripts/export_vendor_pack.py
"""
from __future__ import annotations

import shutil
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "docs" / "security" / "external"

COVER = """\
Θέμα: TenderSense OS — Τεχνικός Φάκελος

Αγαπητέ/ή [όνομα],

όπως ζητήσατε, επισυνάπτουμε τον τεχνικό φάκελο του TenderSense OS:
Security Overview, isolation & penetration-test status, αποτελέσματα
restore/load tests (πραγματικές μετρήσεις) και αρχιτεκτονική δεδομένων & AI,
μαζί με την περιγραφή υπηρεσίας και SLA.

Είμαστε στη διάθεσή σας για επαλήθευση ή επιπλέον στοιχεία.

Με εκτίμηση,
[υπογραφή]
"""


def main() -> int:
    if not SRC.exists():
        print("ΛΕΙΠΕΙ ο φάκελος:", SRC)
        return 1
    out = ROOT / f"vendor_pack_{date.today().strftime('%Y%m%d')}"
    out.mkdir(exist_ok=True)
    copied = 0
    for f in sorted(SRC.glob("*.md")):
        if f.name.startswith("00_"):
            continue  # το 00_README = εσωτερικές οδηγίες, δεν αποστέλλεται
        shutil.copy2(f, out / f.name)
        copied += 1
    pdf_dir = SRC / "pdf"
    if pdf_dir.exists():
        (out / "pdf").mkdir(exist_ok=True)
        for f in sorted(pdf_dir.glob("*.pdf")):
            shutil.copy2(f, out / "pdf" / f.name)
            copied += 1
    (out / "00_COVER_EMAIL.txt").write_text(COVER, encoding="utf-8")
    print(f"OK — {out}/  ({copied} αρχεία + cover email)")
    for f in sorted(out.rglob("*")):
        if f.is_file():
            print("  ", f.relative_to(out))
    print("\nΣτείλε τα PDF (φάκελος pdf/). Επισύναψε το cover email από 00_COVER_EMAIL.txt.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
