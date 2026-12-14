"""Ελαφρύ ελληνικό stemming για lexical matching (deterministic, χωρίς deps).

ΣΚΟΠΟΣ: «ανταλλακτικό/ανταλλακτικών/ανταλλακτικά» → ίδιο stem ώστε το
keyword overlap του matcher (engine.keyword_score) να μη χάνει μορφολογικές
παραλλαγές που δεν πιάνει το substring/exact match.

ΣΧΕΔΙΑΣΗ:
- Συντηρητικό: αφαιρείται ΜΟΝΟ μία κατάληξη από λίστα, και μόνο αν το
  υπόλοιπο stem έχει μήκος ≥ 4 — αποφεύγουμε επιθετικό over-stemming.
- Λειτουργεί σε **normalized** κείμενο (greek_text.normalize: πεζά, χωρίς
  τόνους/διαλυτικά) — τα suffixes είναι χωρίς τόνους.
- Deterministic, ταχύτατο (set lookups), χωρίς μοντέλα/βάρη.

Δεν αντικαθιστά τον reranker/embeddings — βελτιώνει το deterministic 20% του
τελικού score και χρησιμεύει ως φθηνό προ-φίλτρο.
"""
from __future__ import annotations

from functools import lru_cache

MIN_STEM_LEN = 4

# Σειρά: μεγαλύτερα (πιο ειδικά) πρώτα ώστε το ένα match να αρκεί.
# ΠΡΟΣΟΧΗ: τα suffixes γράφονται στο normalized αλφάβητο (χωρίς τόνους) και
# περιλαμβάνουν το τελικό «ς» όπου υπάρχει — ΔΕΝ γίνεται ξεχωριστό strip
# σίγματος (θα έσπαγε το «ικες»→«ικε»).
_RAW_SUFFIXES: tuple[str, ...] = (
    # -ικότητα οικογένεια
    "ικοτητας", "ικοτητες", "ικοτητων", "ικοτητα",
    "ιτικοτητας", "ιτικοτητες",
    # -ιτικός οικογένεια
    "ιτικους", "ιτικες", "ιτικων", "ιτικος", "ιτικη", "ιτικο", "ιτικα",
    # -ικός οικογένεια
    "ικους", "ικες", "ικων", "ικος", "ικη", "ικο", "ικα",
    # -ότητα οικογένεια
    "οτητας", "οτητες", "οτητων", "οτητα",
    # -ήσεις / -ηση (συντήρηση, ενημέρωση...)
    "ησεων", "ησεως", "ησεις", "ησης", "ηση",
    # -ειών / -εια (προμήθεια, υπηρεσία...)
    "ειων", "ειες", "ειας", "εια",
    # -ιών / -ιά / -ίες (υπηρεσίες, κατηγορίες...)
    "ιους", "ιων", "ιες", "ιας", "ιου", "ιο", "ια",
    # -τήρας/-τήρες (εκτυπωτήρας...)
    "τηρων", "τηρες", "τηρας",
    # μετοχές/ρήματα πληθυντικοί
    "ουμε", "ησε", "ουν", "εις", "ωνω", "ησα",
    # κοινές πτώσεις (2-3 γραμμάτων, τελευταίες)
    "ους", "ες", "ης", "ας", "ος", "ου", "ων", "οι",
    # ελάχιστα 1-γράμματα: μόνο όταν απομένει ≥ MIN_STEM_LEN
    "α", "η", "ο", "ι", "ε", "υ", "ω",
)

_SUFFIXES: tuple[str, ...] = tuple(
    sorted(_RAW_SUFFIXES, key=len, reverse=True))


@lru_cache(maxsize=16384)
def stem_token(word: str) -> str:
    """Stem μιας normalized λέξης — αν δεν αλλάξει, επιστρέφεται ως έχει."""
    w = (word or "").strip()
    if len(w) <= MIN_STEM_LEN:
        return w
    for suffix in _SUFFIXES:
        if w.endswith(suffix) and len(w) - len(suffix) >= MIN_STEM_LEN:
            return w[: -len(suffix)]
    return w


def stem_set(text: str, min_len: int = 3) -> set[str]:
    """Stemmed tokens από ήδη-normalized κείμενο."""
    return {
        stem_token(word)
        for word in (text or "").split()
        if len(word) >= min_len
    }


def stems_match(a: str, b: str) -> bool:
    """True αν δύο normalized λέξεις/φράσεις μοιράζονται stem."""
    tokens_a = [t for t in (a or "").split() if len(t) >= 3]
    tokens_b = [t for t in (b or "").split() if len(t) >= 3]
    if not tokens_a or not tokens_b:
        return False
    return any(stem_token(ta) == stem_token(tb)
               for ta in tokens_a for tb in tokens_b)
