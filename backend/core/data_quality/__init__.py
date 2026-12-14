"""Data-quality ευρήματα — deterministic + αφήγηση LLM (ποτέ στον αριθμό).

Ο LLM αφηγείται ΜΟΝΟ τα deterministic ευρήματα (evidence-first, όπως το
Δελτίο v2): τα γεγονότα μπαίνουν στο prompt, η πρόζα βγαίνει — ΠΟΤΕ δεν
παράγει ο ίδιος αριθμούς, ονόματα ή αιτίες.

Cache: μία αναφορά/ημέρα στο ``data_quality_reports``.
"""
