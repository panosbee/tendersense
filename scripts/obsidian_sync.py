"""📓 Obsidian Sync — pull το vault από το TenderSense + push τις σημειώσεις σου!

Χρήση (στον υπολογιστή σου — με Python 3.10+):
    python obsidian_sync.py --token ΤΟ_TOKEN_ΣΟΥ --dir ./TenderSense-Vault

Το token: στο tendersense.gr → F12 (Developer Tools) → Application →
Local Storage → ts_token (αντίγραψέ το!).

Τι κάνει:
  1. PULL: κατεβάζει το vault (διαγωνισμοί, φορείς, σήματα!) — ΜΟΝΟ ό,τι άλλαξε!
  2. PUSH: αν έγραψες σημειώσεις/αποφάσεις στα notes → τις στέλνει πίσω
     (γίνονται context για το AI σου — ΤΙΠΟΤΑ δεν χάνεται!)

Άνοιξε τον φάκελο ως Vault στο Obsidian. Καλή εξερεύνηση! 🎯
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

STATE_FILE = ".tendersense_sync.json"


def _api(url: str, token: str, method: str = "GET", body: dict | None = None):
    req = urllib.request.Request(
        f"{url.rstrip('/')}/api/export/{'vault' if method == 'GET' else 'notes'}",
        method=method,
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json"})
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body else None
    with urllib.request.urlopen(req, data=data, timeout=120) as r:
        return json.loads(r.read().decode("utf-8"))


def _parse_note(content: str) -> dict:
    """Pure: tender_id + notes + decision από ένα note."""
    out = {"tender_id": "", "notes": "", "decision": ""}
    m = re.search(r"^tender_id:\s*(\S+)", content, re.MULTILINE)
    if m:
        out["tender_id"] = m.group(1).strip()
    sec = re.search(
        r"##\s*📋\s*Ανάλυση.*?\n(.*?)(?=\n##\s|\Z)", content, re.DOTALL)
    if sec:
        body = sec.group(1).strip()
        body = re.sub(r"^>\s*✍️.*$", "", body, flags=re.MULTILINE).strip()
        body = re.sub(
            r"^-\s*\[[ x]\]\s*(Έλεγχος|Απόφαση|Προσομοίωση).*$",
            "", body, flags=re.MULTILINE).strip()
        out["notes"] = body[:3000]
    if re.search(r"-\s*\[x\]\s*Απόφαση\s*bid", content, re.IGNORECASE):
        out["decision"] = "bid"
    elif re.search(r"-\s*\[x\]\s*Απόφαση\s*no", content, re.IGNORECASE):
        out["decision"] = "no_bid"
    return out


def pull(url: str, token: str, out_dir: Path, state: dict) -> int:
    data = _api(url, token, "GET")
    files = data.get("files") or {}
    written = 0
    for path, content in files.items():
        p = out_dir / path
        p.parent.mkdir(parents=True, exist_ok=True)
        old_hash = state.get("hashes", {}).get(path, "")
        new_hash = str(hash(content))
        if p.exists() and old_hash == new_hash:
            continue  # δεν άλλαξε — μην το αγγίξεις (σημειώσεις χρήστη!)
        if not p.exists():
            p.write_text(content, encoding="utf-8")
            written += 1
        else:
            # υπάρχει: ΜΗΝ χαλάσεις τις σημειώσεις — ενημέρωσε μόνο το header!
            existing = p.read_text(encoding="utf-8")
            if "tender_id:" in existing and "tender_id:" in content:
                # αντικατέστησε ΜΟΝΟ το frontmatter + metadata (πριν το «## 📋»)
                old_head = existing.split("## 📋", 1)[0]
                new_head = content.split("## 📋", 1)[0]
                if old_head != new_head:
                    p.write_text(new_head + "## 📋" + existing.split("## 📋", 1)[1],
                                 encoding="utf-8")
                    written += 1
            else:
                p.write_text(content, encoding="utf-8")
                written += 1
        state.setdefault("hashes", {})[path] = new_hash
    return written


def push(url: str, token: str, vault_dir: Path) -> int:
    items = []
    folder = vault_dir / "01-Διαγωνισμοί"
    if not folder.exists():
        return 0
    for f in folder.glob("*.md"):
        try:
            content = f.read_text(encoding="utf-8")
        except Exception:  # noqa: BLE001
            continue
        parsed = _parse_note(content)
        if parsed["tender_id"] and (parsed["notes"] or parsed["decision"]):
            items.append(parsed)
    if not items:
        return 0
    res = _api(url, token, "POST", {"items": items})
    return int(res.get("saved") or 0)


def main() -> None:
    ap = argparse.ArgumentParser(description="TenderSense ⇄ Obsidian sync")
    ap.add_argument("--url", default="https://tendersense.gr")
    ap.add_argument("--token", required=True,
                    help="ts_token από το localStorage του tendersense.gr")
    ap.add_argument("--dir", default="TenderSense-Vault")
    args = ap.parse_args()

    out_dir = Path(args.dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    state_path = out_dir / STATE_FILE
    state: dict = {}
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            state = {}

    print(f"📥 Pull από {args.url} …")
    written = pull(args.url, args.token, out_dir, state)
    print(f"   ✓ {written} αρχεία ενημερώθηκαν")

    print("📤 Push των σημειώσεών σου …")
    saved = push(args.url, args.token, out_dir)
    print(f"   ✓ {saved} σημειώσεις στάλθηκαν (γίνονται AI context!)")

    state["last_sync"] = datetime.now(timezone.utc).isoformat()
    state_path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    print(f"✅ Έτοιμο! Άνοιξε τον φάκελο «{out_dir}» ως Vault στο Obsidian.")


if __name__ == "__main__":
    try:
        main()
    except urllib.error.HTTPError as e:  # noqa: F821
        print(f"❌ Σφάλμα API: {e.code} — έλεγξε το token σου!")
        sys.exit(1)
    except Exception as e:  # noqa: BLE001
        print(f"❌ {e}")
        sys.exit(1)
