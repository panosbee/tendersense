"""Τμηματοποίηση εγγράφων Knowledge Base ανά SKU.

Τα εμπορικά PDF (κατάλογοι, τεχνικά φυλλάδια, πιστοποιητικά) είναι σχεδόν
πάντα ΠΟΛΥΠΡΟΪΟΝΤΙΚΑ. Το παλιό μοντέλο «έγγραφο → 1 SKU» έστηνε ολόκληρο
το έγγραφο σε ένα προϊόν (και το Compliance Matrix τεκμηρίωνε άλλα
προϊόντα με ξένα facts — ψευδής δήλωση συμμόρφωσης).

Ντετερμινιστικά πρώτα: βρίσκουμε τους κωδικούς SKU του καταλόγου του
χρήστη μέσα στο κείμενο — κάθε εύρεση ανοίγει νέο τμήμα (chunk) που
κλείνει στην επόμενη εύρεση. Το LLM segmentation έρχεται ΜΟΝΟ ως
fallback όταν δεν βρεθεί κανένα SKU (και τότε ΔΕΝ γίνεται auto-link).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# Μοτίβο SKU του καταλόγου (π.χ. MF-GLV-7501, MF-CTH-1602) και γενικό
# fallback για άγνωστους κωδικούς.
_SKU_TOKEN_RE = re.compile(
    r"\b[A-Z0-9]{2,6}[-][A-Z0-9]{2,8}(?:[-]\d{2,6})?\b",
    re.IGNORECASE,
)
_PAGE_RE = re.compile(r"\[PAGE\s+(\d+)\]", re.IGNORECASE)

# Μέγιστο μέγεθος chunk κειμένου που αποθηκεύουμε (για evidence lookup).
_MAX_CHUNK_CHARS = 12_000


@dataclass
class DocumentChunk:
    sku: str | None  # None = άγνωστο/γενικό τμήμα (μπλοκάρει το auto-link)
    text: str
    page_start: int | None = None
    page_end: int | None = None
    extraction_method: str = "sku_regex"
    facts: list[dict] = field(default_factory=list)
    certifications: list[dict] = field(default_factory=list)


def _page_at(lines: list[str], index: int) -> int | None:
    found: int | None = None
    for line in lines[max(0, index - 30): index + 1]:
        m = _PAGE_RE.search(line)
        if m:
            found = int(m.group(1))  # το κοντινότερο κερδίζει (τελευταίο)
    return found


def _find_sku_in_line(line: str, catalog_skus: list[str]) -> str | None:
    """Επιστρέφει το SKU του καταλόγου που εμφανίζεται στη γραμμή (ή None)."""
    upper = line.upper()
    for sku in catalog_skus:
        pattern = rf"(?<![A-Z0-9-]){re.escape(sku.upper())}(?![A-Z0-9-])"
        if re.search(pattern, upper):
            return sku
    return None


def split_document_by_skus(text: str, catalog_skus: list[str]) -> tuple[list[DocumentChunk], set[str], bool]:
    """Χωρίζει το κείμενο σε chunks με βάση τα SKU του καταλόγου.

    Returns:
        chunks: λίστα DocumentChunk (πάντα ≥1 — ολόκληρο κείμενο αν δεν
                βρεθεί τίποτα)
        found_skus: διακριτά SKU καταλόγου που βρέθηκαν
        has_unknown_skus: True αν βρέθηκαν κωδικοί που ΔΕΝ είναι του
                καταλόγου (μπλοκάρει το auto-link)
    """
    lines = text.splitlines()
    catalog_skus = sorted({s.strip().upper() for s in catalog_skus if s and s.strip()}, key=len, reverse=True)

    starts: list[tuple[int, str | None]] = []  # (line_index, sku)
    unknown_found = False
    for idx, line in enumerate(lines):
        sku = _find_sku_in_line(line, catalog_skus)
        if sku:
            starts.append((idx, sku))
            continue
        # Γενικός κωδικός που δεν ανήκει στον κατάλογο
        for m in _SKU_TOKEN_RE.finditer(line):
            token = m.group(0).upper()
            if token not in catalog_skus:
                unknown_found = True
                break

    if not starts:
        single = DocumentChunk(
            sku=None,
            text=text[:_MAX_CHUNK_CHARS],
            page_start=1,
            page_end=None,
            extraction_method="none" if not unknown_found else "unknown_sku",
        )
        return [single], set(), unknown_found

    chunks: list[DocumentChunk] = []
    found: set[str] = set()
    for i, (start_idx, sku) in enumerate(starts):
        end_idx = starts[i + 1][0] if i + 1 < len(starts) else len(lines)
        # Συμπερίλαβε έως 2 προηγούμενες μη κενές γραμμές (το όνομα προϊόντος
        # συχνά γράφεται ακριβώς πάνω από το SKU)
        head = start_idx
        included_head = 0
        while head > 0 and included_head < 2:
            head -= 1
            if lines[head].strip():
                included_head += 1
        body = "\n".join(lines[head:end_idx]).strip()
        chunk = DocumentChunk(
            sku=sku,
            text=body[:_MAX_CHUNK_CHARS],
            page_start=_page_at(lines, start_idx),
            page_end=_page_at(lines, min(end_idx, len(lines) - 1)) if end_idx < len(lines) else None,
        )
        chunks.append(chunk)
        found.add(sku)
    return chunks, found, unknown_found


def attribute_facts_to_chunks(
    facts: list[dict],
    certifications: list[dict],
    chunks: list[DocumentChunk],
) -> None:
    """Μοιράζει τα extracted facts στα chunks (in-place στα chunk.facts).

    Κάθε fact πάει στο chunk που περιέχει την value/quote του — αλλιώς
    στο πρώτο chunk με sku=None (γενικό/μη αποδοτέο τμήμα).
    """
    def _candidates(fact: dict) -> list[str]:
        out: list[str] = []
        ev = fact.get("evidence") or []
        if isinstance(ev, list) and ev and isinstance(ev[0], dict):
            quote = ev[0].get("quote") or ""
            if quote:
                out.append(quote)
        value = fact.get("value") or ""
        key = fact.get("key") or ""
        if value:
            out.append(value)
        if key:
            out.append(key)
        return out

    lowered_chunks = [c.text.lower() for c in chunks]
    default_chunk = next((c for c in chunks if c.sku is None), None)

    def _assign(fact: dict, bucket: str) -> None:
        # 1) Απόδοση με ΣΕΛΙΔΑ: πιο αξιόπιστη από quote matching (φράσεις σαν
        #    «CE 0426» εμφανίζονται σε όλες τις σελίδες ενός πολυπροϊοντικού PDF).
        ev = fact.get("evidence") or []
        page: int | None = None
        if isinstance(ev, list) and ev and isinstance(ev[0], dict):
            page = ev[0].get("page_number")
        target = None
        if page is not None:
            for chunk in chunks:
                start = chunk.page_start
                end = chunk.page_end
                if start is not None and start <= page <= (end if end is not None else start + 5):
                    target = chunk
                    break
        # 2) Fallback: quote/value/key substring
        if target is None:
            for candidate in _candidates(fact):
                hay = candidate.lower().strip()[:120]
                if len(hay) < 3:
                    continue
                for chunk, low in zip(chunks, lowered_chunks):
                    if hay in low:
                        target = chunk
                        break
                if target is not None:
                    break
        target = target or default_chunk
        if target is None:
            return
        if bucket == "certifications":
            target.certifications.append(fact)
        else:
            target.facts.append(fact)

    for fact in facts:
        _assign(fact, "facts")
    for cert in certifications:
        _assign(cert, "certifications")
