"""Κυρώσεις (sanctions) — δημόσιες λίστες σε μία συλλογή + matching.

ΓΙΑΤΙ: το γνήσιο κενό του Entity 360 — έλεγχος οντοτήτων/προσώπων σε
δημόσιες λίστες κυρώσεων (UN + OFAC· EU consolidated απαιτεί token).

ΑΡΧΕΣ: precision-first (καλύτερα false negative παρά false positive σε
κυρώσεις) — exact ή ισχυρό token-subset match, ΠΟΤΕ substring μόνο.
Το absence ΔΕΝ σημαίνει «καθαρή» — πάντα με ημερομηνία ελέγχου.
"""
