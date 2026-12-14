"""ICT Taxonomy — ταξινόμηση ευρημάτων στους κλάδους της Nova ICT.

Ντετερμινιστικό keyword matching (ελληνικά + αγγλικά + ακρωνύμια) + CPV
ομάδες — ΟΧΙ LLM: τα ακρωνύμια (SIEM, SOC, NIS2, IAM, DLP, ERP) είναι
κωδικοί, όχι γλώσσα. Ακριβές, εξηγήσιμο, μηδέν κόστος.
"""
from __future__ import annotations

import re
import unicodedata

# Κλάδος → (keywords, cpv_prefixes)
ICT_SECTORS: dict[str, tuple[list[str], tuple[str, ...]]] = {
    "cybersecurity": (
        ["κυβερνοασφάλεια", "cybersecurity", "κυβερνοεπιθέσ", "penetration",
         "vulnerability", "firewall", "SOC", "SIEM", "NIS2", "NIS 2",
         "ISO 27001", "ISMS", "zero trust"],
        ("3511", "3523", "4873"),
    ),
    "cloud": (
        ["cloud", "υπολογιστικό νέφος", "iaas", "paas", "saas", "azure", "aws",
         "gcp", "google cloud", "kubernetes", "openstack", "virtualization",
         "εικονικοποίηση", "φιλοξενία"],
        ("7250", "4873"),
    ),
    "data_center": (
        ["data center", "datacenter", "κέντρο δεδομένων", "κέντρων δεδομένων",
         "ups", "κλιματισμό ακριβείας", "raised floor", "ψύξη"],
        ("4521", "3115"),
    ),
    "networks": (
        ["δίκτυ", "δικτυακ", "network", "switching", "routing", "οπτικ", "wan",
         "lan", "wifi", "wi-fi", "ασύρματ", "cisco", "juniper", "aruba",
         "palto alto", "fortinet", "hpe aruba"],
        ("3241", "3242", "3256", "3257"),
    ),
    "telecommunications": (
        ["τηλεπικοινωνι", "telecom", "5g", "4g", "voip", "τηλεφωνικ",
         "κινητή τηλεφωνία", "συναγερμ", "οπτική ίνα"],
        ("6421", "3255"),
    ),
    "software_development": (
        ["λογισμικ", "software", "εφαρμογ", "πλατφόρμ", "ανάπτυξη", "api",
         "microservice", "web service", "opensource", "open source"],
        ("4800", "7221", "7224", "7226"),
    ),
    "erp_business": (
        ["ERP", "CRM", "SAP", "dynamics", "επιχειρησιακό λογισμικό",
         "ηλεκτρονική τιμολόγηση", "EDI"],
        ("4844", "4845"),
    ),
    "identity_access": (
        ["IAM", "PAM", "SSO", "MFA", "ταυτοποίηση", "identity management",
         "access management", "δικαιώματα πρόσβασης"],
        ("4873", "3511"),
    ),
    "data_protection": (
        ["DLP", "data loss", "διαρροή δεδομένων", "προστασία δεδομένων",
         "GDPR", "κρυπτογράφηση", "encryption", "αντίγραφα ασφαλείας", "backup"],
        ("4873", "7231"),
    ),
    "interoperability": (
        ["διαλειτουργικότητ", "interoperability", "open data", "ανοιχτά δεδομένα",
         "api διασύνδεση", "ολοκλήρωση συστημάτων", "integration"],
        ("7224", "7226"),
    ),
    "digital_transformation": (
        ["ψηφιακό μετασχηματισμό", "ψηφιακ", "ψηφιοποίησ", "digital transformation",
         "ηλεκτρονική διακυβέρνηση", "e-government", "ηλεκτρονικές υπηρεσίες",
         "ηλεκτρονική πλατφόρμ"],
        ("7200", "7226"),
    ),
    "ai": (
        ["τεχνητή νοημοσύνη", "τεχνητής νοημοσύνης", "AI", "μηχανική μάθηση",
         "machine learning", "LLM", "νευρωνικ", "chatbot", "ανάλυση δεδομένων",
         "big data", "data analytics"],
        ("7226", "7231"),
    ),
    "iot_smart_city": (
        ["smart city", "έξυπνη πόλη", "IoT", "αισθητήρ", "sensor",
         "τηλεμετρία", "έξυπνος φωτισμός", "έξυπνη στάθμευση"],
        ("3171", "3255"),
    ),
    "cameras_monitoring": (
        ["κάμερ", "βιντεοεπιτήρηση", "CCTV", "video surveillance",
         "παρακολούθηση εικόνας", "κλειστό κύκλωμα"],
        ("3512", "3223"),
    ),
    "c4i_defense": (
        ["C4I", "C4ISR", "τακτική επικοινωνία", "άμυν", "στρατιωτικ",
         "defense", "επιχειρησιακή εικόνα", "ραντάρ", "radar"],
        ("3570", "3572"),
    ),
    "health_ict": (
        ["νοσοκομειακό πληροφοριακό", "ηλεκτρονικός φάκελος υγείας", "HIS",
         "LIS", "PACS", "τηλεϊατρική", "ιατρικός εξοπλισμός πληροφορικής",
         "διασύνδεση νοσοκομείων"],
        ("3319", "4881"),
    ),
    "consulting_ict": (
        ["συμβουλευτικ", "consulting", "μελέτη", "τεχνικός σύμβουλος",
         "υπηρεσίες μηχανικού πληροφορικής", "PMO", "project management"],
        ("7222", "7940", "7135"),
    ),
}

ICT_SECTOR_SLUGS = list(ICT_SECTORS.keys())

_ACRONYMS = {"SOC", "SIEM", "NIS2", "IAM", "PAM", "SSO", "MFA", "DLP",
             "ERP", "CRM", "SAP", "EDI", "CCTV", "C4I", "C4ISR", "IoT",
             "LLM", "PMO", "GDPR", "HIS", "LIS", "PACS", "AI", "EDI"}


def _fold(text: str) -> str:
    s = unicodedata.normalize("NFD", text or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return s.lower()


def classify_ict_sectors(
    text: str | None,
    cpv_codes: list[str] | None = None,
) -> list[str]:
    """Επιστρέφει ταξινομημένους κλάδους (slugs) για κείμενο + CPV.

    Ντετερμινιστικό: keyword match (με word-boundary για ακρωνύμια ώστε
    το «AI» να μην πιάνει «ΑΙΤΗΣΗ») + CPV prefix match.
    """
    hay = _fold(text or "")
    hits: list[tuple[int, str]] = []

    for slug, (keywords, prefixes) in ICT_SECTORS.items():
        score = 0
        for kw in keywords:
            kw_folded = _fold(kw)
            if not kw_folded:
                continue
            if kw_folded in _ACRONYMS or len(kw_folded) <= 3:
                # word-boundary: «SOC» να πιάσει «SOC-as-a-service» αλλά όχι «society»
                if re.search(rf"(?<![a-zα-ω0-9]){re.escape(kw_folded)}(?![a-zα-ω0-9])", hay):
                    score += 2
            elif kw_folded in hay:
                score += 1
        for code in cpv_codes or []:
            digits = "".join(ch for ch in str(code) if ch.isdigit())
            for p in prefixes:
                if digits.startswith(p):
                    score += 2
                    break
        if score > 0:
            hits.append((score, slug))

    hits.sort(key=lambda x: (-x[0], x[1]))
    return [slug for _score, slug in hits]
