"""Watchlist — «Ακολουθώ» (Phase 1, Σχέδιο Α).

Modules:
  - matching: PURE deterministic matching + entry builders (tests!).
  - sweep:    incremental εντοπισμός κινήσεων (scheduler job).

(Το __init__ μένει σκόπιμα «ελαφρύ» — μηδέν imports — ώστε το matching
να φορτώνεται χωρίς το sweep/DB layers, χωρίς import cycles.)
"""
