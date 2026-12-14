"""TenderSense Web Agent — DeepSeek function-calling tools.

Each tool is a thin async wrapper over existing repositories / services.
Tool definitions are exposed as OpenAI-compatible JSON schemas via
`get_tool_specs()`, and dispatched by name through `dispatch_tool()`.

All tools are USER-SCOPED — they receive the caller's `user_id` and
must never leak data across users.
"""
from __future__ import annotations

import ipaddress
import json
import re
import urllib.parse
from datetime import datetime
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from bson import ObjectId
from loguru import logger

from backend.config import get_settings
from backend.core.ai.llm_client import NO_THINKING, get_llm_client
from backend.core.ai.service import (
    generate_draft_for_match,
    get_or_create_tender_summary,
)
from backend.core.crawler.service import crawl_isupplies_authority
from backend.core.matching.service import rematch_user
from backend.db.chroma import TENDER_COLLECTION, get_collection
from backend.db.mongo import get_db
from backend.db.repositories import (
    authority_repo,
    draft_repo,
    match_repo,
    tender_repo,
)

# ── Tool specs (OpenAI function-calling schema) ─────────────────────────

TOOL_SPECS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "ontology_object",
            "description": (
                "Το Objective Registry (Economic Ontology v1!): φερε ενα "
                "canonical object (Company/Tender/Award/Authority/Project/"
                "Decision!) με τις σχεσεις του (π.χ. Company -> Awards!). "
                "Χρηση: «Company:key»!"),
            "parameters": {
                "type": "object",
                "properties": {
                    "type_name": {"type": "string",
                                   "enum": ["Company", "Tender", "Authority",
                                            "Award", "Project", "FundingCall",
                                            "Signal", "Surety",
                                            "FinancialStatement", "Decision"]},
                    "object_id": {"type": "string"},
                },
                "required": ["type_name", "object_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "simulate_bid",
            "description": (
                "Ο ΣΥΝΟΜΗΤΗΣ — προσομοίωση προσφοράς με ΥΠΟΘΕΣΕΙΣ: δώσε "
                "παίκτες/τιμή/κόστος → P(win), EV, break-even, σενάρια. "
                "Χρήση: «πόσο να ρίξω;», «αν παίξουν 4 τι EV έχω;», «συμφέρει "
                "στα 50.000€;». ΠΑΝΤΑ ανέφερε ότι = σενάριο με υποθέσεις (όχι "
                "βεβαιότητα!) και κάθε νούμερο με τη βάση του."),
            "parameters": {
                "type": "object",
                "properties": {
                    "value_eur": {"type": "number",
                                  "description": "Εκτιμώμενη αξία (υποχρεωτικό!)"},
                    "cpv": {"type": "string"},
                    "players": {"type": "integer",
                                "description": "Πόσοι θα παίξουν (υπόθεση!)"},
                    "discount_pct": {"type": "number",
                                     "description": "% κάτω από την εκτίμηση"},
                    "your_price_eur": {"type": "number"},
                    "cost_pct": {"type": "number",
                                 "description": "Κόστος % τιμής (default 70!)"},
                    "bid_cost_eur": {"type": "number"},
                },
                "required": ["value_eur"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "market_intel",
            "description": (
                "Market Intelligence από Διαύγεια: ΠΟΙΟΙ παίκτες κερδίζουν "
                "σε ένα CPV ή τι αγοράζει ένας φορέας (νίκες, ποσά, εκπτώσεις!). "
                "Χρήση: «ποιοι παίζουν στο CPV 72;», «ποιοι κερδίζουν στον "
                "φορέα 6053;», «τι έκπτωση παίζει στην αγορά;»."),
            "parameters": {
                "type": "object",
                "properties": {
                    "cpv": {"type": "string",
                            "description": "CPV (2+ ψηφία, π.χ. 72!)"},
                    "org": {"type": "string",
                            "description": "organization_id φορέα (Διαύγεια!)"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "my_projects",
            "description": (
                "Τα ΕΡΓΑ του χρήστη: budget (η σύμβαση!), πραγματικό κόστος "
                "αγορών, % χρόνου, αιτήματα εκτός σύμβασης. Χρήση: «τα έργα "
                "μου», «πόσο πάει το έργο;», «τι περιθώριο έχω;»."),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_project",
            "description": (
                "Δημιουργία ΕΡΓΟΥ με budget (από τη σύμβαση που κέρδισε ο "
                "χρήστης!). Χρήση: «φτιάξε έργο Χ με budget Ψ€»."),
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "budget_eur": {"type": "number"},
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "log_timesheet",
            "description": (
                "Καταγραφή των ΩΡΩΝ της εβδομάδας σε ΠΟΣΟΣΤΑ (π.χ. 60% στο "
                "έργο Α, 40% στο Β — ΠΟΤΕ ώρες!). Χρήση: «δούλεψα 60% στο "
                "ΟΠΣ», «γράψε τις ώρες μου»."),
            "parameters": {
                "type": "object",
                "properties": {
                    "entries": {"type": "array", "items": {
                        "type": "object", "properties": {
                            "project": {"type": "string"},
                            "pct": {"type": "number"},
                        }, "required": ["project", "pct"]}},
                },
                "required": ["entries"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "log_scope_change",
            "description": (
                "Καταγραφή αιτήματος πελάτη ΕΚΤΟΣ σύμβασης (scope creep — "
                "«αυτό ΔΕΝ πληρώνεται!»). Χρήση: «ο πελάτης ζήτησε Χ εκτός "
                "σύμβασης», «κατέγραψέ το»."),
            "parameters": {
                "type": "object",
                "properties": {
                    "project": {"type": "string"},
                    "description": {"type": "string"},
                    "estimated_eur": {"type": "number"},
                },
                "required": ["description"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "margin_summary",
            "description": (
                "Κόστη αγορών/υλικών του χρήστη: σύνολα, ανά προμηθευτή, top "
                "υλικά + μεταβολές τιμών. Χρήση: «τι κόστη έχω;», «τι αγόρασα;»."),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "anomalies",
            "description": (
                "🚨 Ασυνήθιστες αναθέσεις ΚΗΜΔΗΣ (audit view): οριακά κάτω από "
                "τα όρια απευθείας ανάθεσης (60k/25k), ακραίες εκκλίσεις από "
                "τον προϋπολογισμό, ανταγωνιστικές που έκλεισαν στο ακέραιο. "
                "Κάθε εύρημα με ΑΙΤΙΟΛΟΓΙΑ (flags) + IsolationForest score. "
                "Χρήση: «ύποπτες αναθέσεις», «ασυνήθιστα patterns», due "
                "diligence. ΠΟΤΕ μην πεις «διαφθορά» — «ασυνήθιστο pattern, "
                "η αξιολόγηση ανήκει στον άνθρωπο»!"),
            "parameters": {
                "type": "object",
                "properties": {
                    "days": {"type": "integer",
                             "description": "παράθυρο ημερών (default 400)"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "darkroom",
            "description": (
                "🕵️ Dark Room — clearnet OSINT (ISOLATED!): τι λένε δημόσια "
                "threat feeds/paste sites/RSS για ελληνικούς φορείς και "
                "εταιρείες. Δείχνει signals που ΑΦΟΡΟΥΝ γνωστές οντότητες "
                "του γράφου (linked_entities) + GR-relevant + συνθέσεις. "
                "ΚΡΙΣΙΜΟ: τα δεδομένα είναι ISOLATED (dirty pool) — ΠΟΤΕ μην "
                "τα παρουσιάσεις ως επιβεβαιωμένα! Πάντα «προς διερεύνηση» "
                "με πηγή. Χρήση: «τι λένε τα σκοτεινά κανάλια;», «κίνδυνος "
                "για φορείς/ανταγωνιστές;», risk πριν από bid."),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string",
                              "description": "φίλτρο (π.χ. «νοσοκομείο»)"},
                    "limit": {"type": "integer",
                              "description": "max signals (default 10)"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "research",
            "description": (
                "🔬 Research Oracle — «τι λέει η ΕΠΙΣΤΗΜΗ για αυτό;»: "
                "αναζήτηση σε ακαδημαϊκές πηγές (arXiv + OpenAlex — "
                "εκατομμύρια papers ΜΕ abstracts + citations!). Χρήση: όταν "
                "χρειάζεται βιβλιογραφική τεκμηρίωση — π.χ. «collusion "
                "indicators public procurement», «abnormally low bids», "
                "«cost overruns infrastructure», «bid rigging detection». "
                "Επιστρέφει papers ΜΕ πηγές/DOI. Ο κανόνας: «η έρευνα λέει "
                "X (πηγή: paper Y)» — ΠΟΤΕ μην εφευρίσκεις ευρήματα!"),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string",
                              "description": "ακαδημαϊκό ερώτημα (αγγλικά!)"},
                    "limit": {"type": "integer",
                              "description": "max papers (default 8)"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tender_intel",
            "description": (
                "🔎 Ο ΣΥΝΔΕΤΗΡΑΣ — τι ξέρουμε για ένα έργο/φορέα/ανάδοχο: "
                "signals και συνθέσεις που τον αφορούν με ΕΠΑΛΗΘΕΥΜΕΝΗ "
                "αναφορά ονόματος στον γράφο (3499 entities!). Χρήση: «τι "
                "ξέρεις για αυτό το έργο;», «κάτι για τον φορέα Χ;», "
                "«έλεγξε τον ανάδοχο». Args: tender_id ή name (όνομα "
                "φορέα/εταιρείας). ΠΑΝΤΑ «προς διερεύνηση» με πηγή — ΠΟΤΕ "
                "κατηγορίες!"),
            "parameters": {
                "type": "object",
                "properties": {
                    "tender_id": {"type": "string",
                                  "description": "id έργου (αν υπάρχει)"},
                    "name": {"type": "string",
                             "description": "όνομα φορέα/εταιρείας"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "company_profile",
            "description": (
                "🏢 Πλήρες εταιρικό προφίλ του χρήστη: ΑΦΜ, στοιχεία ΓΕΜΗ, "
                "company card (τζίρος/πιστοποιητικά/δημόσια έργα από web + "
                "ΠΗΓΕΣ) και τι έχει ΔΗΛΩΣΕΙ (certifications/references). "
                "ΚΡΙΣΙΜΟ πριν πεις «NO-BID λόγω eligibility»: αν το card "
                "δείχνει ότι ΤΑ ΕΧΕΙ αλλά δεν τα έχει δηλώσει → οι blockers "
                "είναι ΠΛΑΣΜΑΤΙΚΟΙ — πες του ΤΙ να ανεβάσει και ΠΟΥ "
                "(/capabilities → certifications/references, /knowledge για "
                "έγγραφα). Χρήση: «τι ξέρεις για μένα;», «γιατί NO-BID;», "
                "«είμαι eligible;»."),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "invest_decisions",
            "description": (
                "Decision Objects: ολες οι αποφασεις (bid/no-bid) με την AI "
                "προταση, την ανθρωπινη αποφαση, το evidence και το τελικο "
                "outcome + analytics (agreement rate, ROI!). Για «τι "
                "αποφασισαμε», «εποιανε το AI»."),
            "parameters": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string",
                              "enum": ["list", "analytics"]},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "render_card",
            "description": (
                "Δημιουργει ΚΑΡΤΑ (visual block) στο chat — τιτλος, badge, KPI "
                "metrics, bullets, footer! Χρησιμο ΠΑΝΤΑ που μια απαντηση "
                "συνοψιζεται (προφιλ εταιρειας, status διαγωνισμου, risk "
                "περιληψη!) — καλυτερη εμπειρια απο σκετο κειμενο!"),
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "subtitle": {"type": "string"},
                    "badge_label": {"type": "string",
                                    "description": "π.χ. «Risk: Σταθερή»"},
                    "badge_tone": {"type": "string",
                                    "enum": ["green", "amber", "red", "slate"]},
                    "metrics": {"type": "array",
                                "items": {"type": "object",
                                          "properties": {
                                              "label": {"type": "string"},
                                              "value": {"type": "string"}}}},
                    "bullets": {"type": "array",
                                "items": {"type": "string"}},
                    "footer": {"type": "string",
                               "description": "πηγή/σημείωση"},
                },
                "required": ["title"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "invest_portfolio",
            "description": (
                "Portfolio view: ΟΛΕΣ οι ευκαιριες σε ενα risk-adjusted ranking"
                " (score = αξια × timing ÷ concentration!) + presales advice +"
                " clusters. Για «που να ριξω τους presales μου?»"),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "invest_case",
            "description": (
                "CASE = η ΕΝΙΑΙΑ εικονα μιας υποθεσης (π.χ. cybersecurity!):"
                " ποσα εργα, σε ποια σταδια, ποιοι φορεις, τι ερχεται!"
                " Ενα thread — οχι 4 reports!"),
            "parameters": {
                "type": "object",
                "properties": {
                    "concept": {"type": "string",
                                 "description": "π.χ. cybersecurity, data_center, pv"},
                },
                "required": ["concept"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "invest_entity",
            "description": (
                "ENTITY 360 (Aladdin DNA: one object!): ολη η εικονα μιας "
                "εταιρειας σε ενα — ρισκο (direction+Brier!), factors "
                "(εκθεσεις!), propagation (ποσους φορεις εξυπηρετει!), "
                "financials, concepts, signals. Για «τα παντα για την X»."),
            "parameters": {
                "type": "object",
                "properties": {
                    "company_key": {"type": "string",
                                     "description": "Key απο invest_companies"},
                },
                "required": ["company_key"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "invest_propagation",
            "description": (
                "Shock propagation + hidden concentration (sigmaν Aladdin!): "
                "(α) ποιοι αναδοχοι ειναι «μονοδρομοι» για πολλους φορεις? "
                "(β) shock σε αναδοχο -> ποιοι φορεις πληττονται + ποσα €. "
                "Deterministic graph (awards ΔΙΑΥΓΕΙΑΣ)."),
            "parameters": {
                "type": "object",
                "properties": {
                    "contractor": {"type": "string",
                                    "description": "Ονομα αναδοχου (η κενο για concentration!)"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "invest_factors",
            "description": (
                "Factor-based risk (sigmaν Aladdin!): εκθεσεις εταιρειας σε "
                "ενεργεια/cyber/δημοσιο/μοχλευση/συγκεντρωση + stress test "
                "(π.χ. energy +40% -> ποσο % κοστους?). Deterministic, οχι score."),
            "parameters": {
                "type": "object",
                "properties": {
                    "company_key": {"type": "string"},
                    "energy": {"type": "number",
                                "description": "shock π.χ. 0.4 = +40%"},
                    "government": {"type": "number"},
                    "rates": {"type": "number", "description": "bps π.χ. 150"},
                    "cyber": {"type": "number"},
                },
                "required": ["company_key"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "b2g_ontology",
            "description": (
                "Αναλυση ορολογιας B2G: ποιες ΕΝΝΟΙΕΣ/ικανοτητες εμπεριεχονται σε "
                "ενα κειμενο ή τιτλο (π.χ. 'Managed SIEM' -> SOC, 'data centre' -> "
                "Κεντρα Δεδομενων!). Χρησιμο για κατανόηση απαιτησεων tender / "
                "ορολογιας φορεων / αντιστοιχιση διατυπωσεων."),
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string",
                             "description": "Κειμενο ή τιτλος προς αναλυση"},
                },
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "invest_cyber",
            "description": (
                "Cyber threat intel (OTX): νεες απειλες/καμπανιες/malware που "
                "αφορουν κλαδους και χωρες (GR relevance flag). Χρησιμο για "
                "«τι παιζει στον κυβερνοχωρο», cyber risk suppliers."),
            "parameters": {
                "type": "object",
                "properties": {
                    "gr_only": {"type": "boolean",
                                "description": "Μονο threats που αφορουν Ελλαδα"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "invest_telegram",
            "description": (
                "Τελευταια σηματα απο δημοσια καναλια Telegram (data centers/"
                "υποδομες/AI — t.me/s). Χρησιμο για «τι λενε τα καναλια», "
                "«τι ακουγεται», breaking news κλαδου."),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remember",
            "description": (
                "Αποθηκευει σημειωση στη μονιμη μνημη του οργανισμου. Χρησιμε "
                "ΟΤΑΝ ο χρηστης πει «θυμησου…» ή οταν κρινεις οτι κατι πρεπει "
                "να μεινει (αποφαση, προτιμηση, πληροφορια για πελατη)."),
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "Η σημειωση (συντομη!)"},
                    "kind": {"type": "string",
                             "enum": ["note", "fact", "decision"]},
                    "company_name": {"type": "string",
                                     "description": "Αν αφορα εταιρεια/πελατη"},
                },
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "recall",
            "description": (
                "Αναζητηση στη μονιμη μνημη του οργανισμου — τι ξερουμε / τι "
                "εχει σημειωθει. Χρησιμε ΟΤΑΝ ο χρηστης ρωτησει «θυμασαι…», "
                "«τι ξερουμε για…», «τι ειπαμε…»."),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string",
                              "description": "Λεξεις-κλειδια (κενό = ολες)"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "invest_spikes",
            "description": (
                "Trending signal spikes: ποιοι οροι/κλαδοι ΕΚΡΗΓΝΥΝΤΑΙ στα "
                "signals αυτη την εβδομαδα (surge vs 90ημερο baseline, πηγες). "
                "Χρησιμο για «τι τρεχει στην αγορα τωρα» / «τι λεει ο κλαδος»."),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "xa_market_moves",
            "description": (
                "ΧΑΑ: ποιες εισηγμενες κινηθηκαν ασυνηθιστα (|z|>=2 vs 20ημ) "
                "και ΓΙΑΤΙ — explained moves με citations (τιμες/συμβασεις/"
                "ειδησεις/ανακοινωσεις). Για «τι κινηθηκε σημερα» / «γιατι "
                "πεφτει η Χ». ΟΧΙ προβλεψη, ΟΧΙ επενδυτικη συμβουλη."),
            "parameters": {"type": "object", "properties": {
                "limit": {"type": "integer", "default": 5,
                          "minimum": 1, "maximum": 10},
            }},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "xa_announcements",
            "description": (
                "Τελευταιες εταιρικες ανακοινωσεις ΧΑΑ (Euronext Athens): "
                "εταιρεια, τιτλος, τυπος (treasury/voting_rights/AGM/M&A/"
                "stake/dividend), ημερομηνια, link."),
            "parameters": {"type": "object", "properties": {
                "limit": {"type": "integer", "default": 10,
                          "minimum": 1, "maximum": 30},
            }},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "early_warnings",
            "description": (
                "Πριν την κινηση: εισηγμενες με γεγονοτα 3ημ (συμβασεις/"
                "ειδησεις/κυρωσεις) ΧΩΡΙΣ κινηση τιμης ακομα + P(κινηση "
                "10ημ) + Brier απολογισμος. ΔΕΝ ειναι προβλεψη."),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_authority",
            "description": (
                "Αναζήτηση φορέα (νοσοκομείο, υπουργείο, δήμος) στο τοπικό μητρώο "
                "με fuzzy match στο όνομα. Επιστρέφει id, official_name, "
                "isupplies subdomain (αν υπάρχει), active flag."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Μέρος ονόματος φορέα"},
                    "limit": {"type": "integer", "default": 10, "minimum": 1, "maximum": 50},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_my_matches",
            "description": (
                "Επιστρέφει τα matches του τρέχοντος χρήστη. Φιλτράρισε με "
                "user_status (new/saved/dismissed/in_progress/quoted/won/lost/drafted) "
                "ή/και ελάχιστο score."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "user_status": {"type": "string"},
                    "min_score": {"type": "number", "default": 0.45, "minimum": 0, "maximum": 1},
                    "limit": {"type": "integer", "default": 20, "minimum": 1, "maximum": 100},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_my_catalog",
            "description": (
                "Ψάχνει στον πραγματικό κατάλογο προϊόντων του χρήστη με SKU, όνομα, "
                "κατασκευαστή ή κατηγορία. Χρησιμοποίησέ το πριν απαντήσεις για προϊόντα/κωδικούς."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "SKU, όνομα προϊόντος, κατασκευαστής ή λέξεις κλειδιά"},
                    "active_only": {"type": "boolean", "default": True},
                    "limit": {"type": "integer", "default": 20, "minimum": 1, "maximum": 100},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_my_catalog",
            "description": (
                "Λίστα ΟΛΩΝ των προϊόντων του καταλόγου του χρήστη (χωρίς αναζήτηση). "
                "Χρησιμοποίησέ το όταν ο χρήστης ζητάει να δει τον κατάλογό του ή πόσα "
                "προϊόντα έχει — ΠΟΤΕ μη λες ότι δεν έχει κατάλογο χωρίς να το έχεις καλέσει."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "limit": {"type": "integer", "default": 30, "minimum": 1, "maximum": 200},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_product_knowledge",
            "description": (
                "Επιστρέφει έγγραφα/facts από το Product Knowledge Base του χρήστη. "
                "Μπορεί να φιλτράρει με SKU ή αναζήτηση στο filename/summary/facts."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "sku": {"type": "string"},
                    "query": {"type": "string"},
                    "limit": {"type": "integer", "default": 20, "minimum": 1, "maximum": 50},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_opportunities",
            "description": (
                "Επιστρέφει Opportunity Command Center rows και stats για τον χρήστη, "
                "με buckets όπως ready/action_needed/blocked/missing_decision."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "bucket": {
                        "type": "string",
                        "enum": ["all", "ready", "action_needed", "blocked", "deadline_risk", "high_value", "missing_decision"],
                        "default": "all",
                    },
                    "status": {
                        "type": "string",
                        "description": "Alias του user_status, για συμβατότητα με το Opportunities API.",
                    },
                    "user_status": {"type": "string", "default": "new"},
                    "min_score": {"type": "number", "default": 0.45, "minimum": 0, "maximum": 1},
                    "limit": {"type": "integer", "default": 20, "minimum": 1, "maximum": 100},
                    "authority": {"type": "string", "description": "Φίλτρο φορέα (υποσυμβολοσειρά)"},
                    "region": {"type": "string", "description": "Περιφέρεια (π.χ. «Κρήτη», «Αττική»)"},
                    "cpv_prefix": {"type": "string", "description": "CPV ή πρόθεμα CPV (π.χ. 72000000 ή 72)"},
                    "value_min": {"type": "number", "minimum": 0},
                    "value_max": {"type": "number", "minimum": 0},
                    "deadline_days": {"type": "integer", "minimum": 1, "maximum": 730, "description": "Λήγει εντός X ημερών"},
                    "q": {"type": "string", "description": "Αναζήτηση στον τίτλο"},
                    "product_kind": {"type": "string", "enum": ["product", "service"], "description": "Μόνο προϊόντα ή μόνο υπηρεσίες"},
                    "sort": {"type": "string", "enum": ["opportunity", "score", "value", "deadline"], "default": "opportunity"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_tenders",
            "description": (
                "Σημασιολογική αναζήτηση πάνω στους ήδη indexed διαγωνισμούς "
                "(Chroma). Δέχεται φυσική γλώσσα (ελληνικά). Επιστρέφει top-k "
                "tenders με score, τίτλο, φορέα, deadline."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "limit": {"type": "integer", "default": 10, "minimum": 1, "maximum": 30},
                    "authority_name": {
                        "type": "string",
                        "description": "Προαιρετικό φιλτράρισμα ανά φορέα (substring).",
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lookup_tender",
            "description": (
                "Επιστρέφει το πλήρες tender document από τη βάση δεδομένων μέσω "
                "tender_id (Mongo ObjectId) ή ζεύγους source+source_id."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "tender_id": {"type": "string"},
                    "source": {"type": "string"},
                    "source_id": {"type": "string"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "summarize_tender",
            "description": (
                "Παράγει ή επιστρέφει cached AI summary για ένα tender. "
                "Χρησιμοποίησε force=true για ξανά-παραγωγή."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "tender_id": {"type": "string"},
                    "force": {"type": "boolean", "default": False},
                },
                "required": ["tender_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_tender_documents",
            "description": (
                "Αναζήτηση μέσα στα ΠΛΗΡΗ κείμενα διακηρύξεων (RAG). "
                "Βρίσκει αποσπάσματα που απαντούν σε συγκεκριμένη ερώτηση "
                "(π.χ. «τι εγγυητικές ζητάει;») και επιστρέφει κείμενο με "
                "citation (τίτλος, πηγή). Προαιρετικό tender_id περιορίζει "
                "την αναζήτηση σε έναν διαγωνισμό."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "tender_id": {"type": "string"},
                    "limit": {"type": "integer", "default": 5},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "contract_expiry_radar",
            "description": (
                "ΡΑΝΤΑΡ ΛΗΞΗΣ ΣΥΜΒΑΣΕΩΝ (ΚΗΜΔΗΣ): ποιες δημόσιες συμβάσεις "
                "λήγουν σύντομα, ποιος τις κρατάει και σε τι τιμή. "
                "Απάντησε ερωτήσεις τύπου «πότε λήγει η σύμβαση Χ στο Υ». "
                "Το query είναι προαιρετικό φίλτρο στον τίτλο/φορέα."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "authority_name": {"type": "string"},
                    "cpv": {"type": "string"},
                    "limit": {"type": "integer", "default": 8},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "price_per_unit",
            "description": (
                "ΙΣΤΟΡΙΚΗ ΤΙΜΗ ΑΝΑ ΜΟΝΑΔΑ (ΚΗΜΔΗΣ): τι πλήρωσε ένας φορέας "
                "ανά τεμάχιο/κιλό/μονάδα για ένα είδος σε προηγούμενες "
                "συμβάσεις. Απάντησε «πόσο πήρε το Χ νοσοκομείο το Υ υλικό "
                "ανά τεμάχιο;» με πραγματικές συμβάσεις."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "item_query": {"type": "string"},
                    "authority_name": {"type": "string"},
                    "limit": {"type": "integer", "default": 10},
                },
                "required": ["item_query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "market_share",
            "description": (
                "ΜΕΡΙΔΙΟ ΑΓΟΡΑΣ (ΚΗΜΔΗΣ): ποιος προμηθευτής κρατάει μια "
                "κατηγορία, ανά CPV/φορέα/έτος, με συνολικές αξίες. "
                "Φίλτρα: cpv (μερικό), organization_name, year."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "cpv": {"type": "string"},
                    "organization_name": {"type": "string"},
                    "year": {"type": "integer"},
                    "limit": {"type": "integer", "default": 10},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "competitor_profile",
            "description": (
                "ΠΡΟΦΙΛ ΑΝΤΑΓΩΝΙΣΤΗ (ΚΗΜΔΗΣ): πού κερδίζει μια εταιρεία, "
                "πόσες συμβάσεις έχει, σε ποιους φορείς είναι εγκατεστημένη, "
                "και σε ποιες κατηγορίες CPV. Δέχεται επωνυμία ή ΑΦΜ."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "company": {"type": "string"},
                },
                "required": ["company"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "crawl_authority_now",
            "description": (
                "Τρέχει on-demand crawl σε έναν φορέα του iSupplies (μόνο αν "
                "έχει subdomain ενεργοποιημένο). ΠΡΟΣΟΧΗ: αργό call (10-60s)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "authority_id": {"type": "string"},
                    "listing_kind": {
                        "type": "string",
                        "enum": ["active", "completed"],
                        "default": "active",
                    },
                    "max_pages": {"type": "integer", "default": 2, "minimum": 1, "maximum": 10},
                },
                "required": ["authority_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_my_drafts",
            "description": (
                "Λίστα drafts του χρήστη. Προαιρετικό φιλτράρισμα status."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "status": {"type": "string"},
                    "limit": {"type": "integer", "default": 20, "minimum": 1, "maximum": 100},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "generate_draft",
            "description": (
                "Δημιουργεί AI draft προσφοράς για ένα match. Επιστρέφει draft_id "
                "και URL. ΑΠΑΙΤΕΙΤΑΙ ανθρώπινος έλεγχος πριν την υποβολή."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "match_id": {"type": "string"},
                    "force": {"type": "boolean", "default": False},
                },
                "required": ["match_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "rematch_my_catalog",
            "description": (
                "Ξανά-υπολογίζει matches για όλα τα προϊόντα του χρήστη πάνω "
                "σε όλους τους active διαγωνισμούς. Χρήσιμο μετά από αλλαγές "
                "στο catalog."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "refresh_my_opportunities",
            "description": (
                "Ξεκινά background refresh του Opportunity Command Center: γεμίζει missing "
                "Analyzer, Compliance, Pricing, Draft Package και Bid/No-Bid reports."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "user_status": {"type": "string", "default": "new"},
                    "status": {
                        "type": "string",
                        "description": "Alias του user_status, για συμβατότητα με το Opportunities API.",
                    },
                    "min_score": {"type": "number", "default": 0.45, "minimum": 0, "maximum": 1},
                    "max_items": {"type": "integer", "default": 20, "minimum": 1, "maximum": 100},
                    "force": {"type": "boolean", "default": False},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_tender_agent",
            "description": (
                "Τρέχει ή φορτώνει agent report για συγκεκριμένο tender: analyzer, pricing, "
                "compliance, draft package, bid/no-bid, competitors ή deep research."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "tender_id": {"type": "string"},
                    "agent": {
                        "type": "string",
                        "enum": [
                            "tender_analyzer",
                            "price_intelligence",
                            "compliance_matrix",
                            "draft_package",
                            "bid_no_bid",
                            "competitor_intelligence",
                            "deep_competitor_research",
                        ],
                    },
                    "force": {"type": "boolean", "default": False},
                },
                "required": ["tender_id", "agent"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "download_and_summarize_pdf",
            "description": (
                "Κατεβάζει ένα PDF (συνήθως διακήρυξη) από URL, εξάγει κείμενο "
                "και επιστρέφει σύντομη περίληψη στα ελληνικά (αντικείμενο, αξία, "
                "λήξη υποβολής, βασικές απαιτήσεις). Χρήσιμο όταν το tender έχει "
                "PDF documents και ο χρήστης ζητά συμπεράσματα."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Δημόσιο URL του PDF"},
                    "max_pages": {
                        "type": "integer",
                        "default": 30,
                        "minimum": 1,
                        "maximum": 200,
                        "description": "Μέγιστος αριθμός σελίδων για ανάγνωση",
                    },
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "account_overview",
            "description": (
                "Account 360: η πλήρης εικόνα ΕΝΟΣ δημόσιου φορέα σε μία κλήση — "
                "τα έργα του στον γράφο (στάδια, επόμενο αναμενόμενο), το ιστορικό "
                "αγορών ΚΗΜΔΗΣ (τι αγοράζει, πόσο), οι ενεργές προκηρύξεις του και "
                "τι ξαναβγαίνει περιοδικά. Χρήσιμο όταν ο χρήστης ρωτάει «τι ξέρουμε "
                "για τον φορέα Χ» ή «τι ετοιμάζεται ο Δήμος Χ»."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "authority_name": {
                        "type": "string",
                        "description": "Το όνομα του φορέα (π.χ. 'Γενικό Νοσοκομείο Ηρακλείου' ή 'Δήμος Αθηναίων')",
                    },
                    "limit": {
                        "type": "integer",
                        "default": 8,
                        "minimum": 1,
                        "maximum": 20,
                    },
                },
                "required": ["authority_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lookup_diavgeia_awards",
            "description": (
                "Pricing intelligence από τη Διαύγεια — βρίσκει ιστορικές αναθέσεις/"
                "συμβάσεις δημοσίου με τιμές κατακύρωσης. Χρήσιμο για να απαντηθούν "
                "ερωτήσεις τύπου «πόσο πλήρωσε το νοσοκόμειο Χ για το προϊόν Υ» ή για "
                "να προταθεί λογική τιμή σε νέο draft προσφοράς."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Λέξεις κλειδιά (π.χ. 'αναπνευστήρες' ή 'Cisco switches')",
                    },
                    "organization_id": {
                        "type": "string",
                        "description": "Προαιρετικός Διαύγεια organization id για φιλτράρισμα",
                    },
                    "limit": {
                        "type": "integer",
                        "default": 10,
                        "minimum": 1,
                        "maximum": 30,
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "build_opportunity_twin",
            "description": (
                "Χτίζει το Opportunity Twin για ΕΝΑ διαγωνισμό (συνήθως ένα match "
                "του χρήστη): πρόβλεψη επαναπροκήρυξης (περιοδικότητα), κάτοχος/σερί, "
                "χρόνος πληρωμής φορέα, σχετικά προϊόντα του χρήστη, readiness, "
                "blockers και εύρος αξίας. Κάθε εκτίμηση έχει n και πηγή view. "
                "Χρήση: όταν ο χρήστης ρωτά «τι πρέπει να κάνω σήμερα» ή «ανάλυσέ "
                "μου αυτό το match»."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "tender_id": {
                        "type": "string",
                        "description": "Mongo ObjectId του tender (από match ή lookup_tender)",
                    },
                },
                "required": ["tender_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_win_plan",
            "description": (
                "Δημιουργεί πραγματικό πλάνο ενεργειών (Win Plan) για τον χρήστη: "
                "actions με τίτλο, ιδιοκτήτη (προαιρετικό) και προθεσμία σε μέρες. "
                "Χρήση: όταν ο χρήστης λέει «φτιάξε πλάνο» για μια ευκαιρία. Οι "
                "ενέργειες πρέπει να είναι συγκεκριμένες και εφικτές."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Τίτλος πλάνου (π.χ. 'Win Plan — ΕΚΑΒ υγειονομικό υλικό')"},
                    "tender_id": {"type": "string", "description": "Προαιρετικό ObjectId tender"},
                    "tender_title": {"type": "string", "description": "Προαιρετικός τίτλος διαγωνισμού"},
                    "actions": {
                        "type": "array",
                        "description": "Λίστα ενεργειών",
                        "items": {
                            "type": "object",
                            "properties": {
                                "title": {"type": "string"},
                                "owner": {"type": "string"},
                                "due_days": {"type": "integer", "minimum": 0, "maximum": 90},
                                "effect": {
                                    "type": "object",
                                    "description": (
                                        "Μετρητό αναμενόμενο αποτέλεσμα. ΕΙΤΕ "
                                        "readiness_delta: {\"kind\":\"readiness_delta\",\"delta\":0.1,"
                                        "\"detail\":\"...\"} (αύξηση readiness) ΕΙΤΕ "
                                        "clear_blocker: {\"kind\":\"clear_blocker\",\"blocker\":\"compliance_gaps\","
                                        "\"detail\":\"...\"} (αφαιρεί blocker). Σχεδόν πάντα βάλε ένα."
                                    ),
                                },
                            },
                            "required": ["title"],
                        },
                    },
                },
                "required": ["title", "actions"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_win_plans",
            "description": (
                "Επιστρέφει τα πλάνα ενεργειών του χρήστη με τα actions και τα "
                "status τους (pending/done). Χρήση: όταν ο χρήστης ρωτά «τι έχω "
                "σε εκκρεμότητα» ή «δείξε το πλάνο μου»."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "include_done": {"type": "boolean", "default": True},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_action_status",
            "description": (
                "Ενημερώνει το status μιας ενέργειας πλάνου (pending/done/cancelled). "
                "Χρήση: όταν ο χρήστης λέει «έκανα το Χ» ή «ακύρωσε το Ψ»."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action_id": {"type": "string"},
                    "status": {"type": "string", "enum": ["pending", "done", "cancelled"]},
                },
                "required": ["action_id", "status"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_future_opportunities",
            "description": (
                "Pre-tender ευκαιρίες ΠΡΙΝ δημοσιευθούν: οικογένειες CPV του "
                "domain του χρήστη που ξαναβγαίνουν περιοδικά (recurrence με n) "
                "και συμβάσεις που λήγουν σύντομα (άρα αναμένεται επαναπροκήρυξη). "
                "Χρήση: όταν ο χρήστης ρωτά «τι έρχεται» ή «τι να προετοιμάσω». "
                "Η πιθανότητα δημοσίευσης δεν είναι γυμνό ποσοστό — πες την "
                "περιοδικότητα με το n της."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "months": {"type": "integer", "minimum": 1, "maximum": 24},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "simulate_win_scenarios",
            "description": (
                "Win Simulator: τι-εάν σενάρια για μία ευκαιρία — έκπτωση τιμής, "
                "απόκτηση πιστοποίησης, κοινοπραξία, χρόνος παράδοσης. Δείχνει "
                "τις ΜΕΤΡΗΣΙΜΕΣ επιδράσεις (περιθώριο, επιλεξιμότητα, EV) και "
                "δηλώνει ρητά τι ΔΕΝ μπορεί να ποσοτικοποιήσει ακόμα (επίδραση "
                "στο P(νίκης) — θέλει σφόνδυλο). ΠΟΤΕ μην πεις ότι αλλάζει η "
                "P(νίκης) — μένει σταθερή σε κάθε σενάριο."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "tender_id": {"type": "string"},
                    "price_discount_pct": {"type": "number", "minimum": 0, "maximum": 50},
                    "add_certification": {"type": "boolean"},
                    "partner": {"type": "boolean"},
                    "delivery_days": {"type": "integer", "minimum": 1, "maximum": 365},
                },
                "required": ["tender_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "average_award_by_thematic",
            "description": (
                "Μέσες αξίες αναθέσεων ανά θεματική (οικογένεια CPV) από "
                "συμβάσεις ΚΗΜΔΗΣ — benchmark για προσφορές ΥΠΗΡΕΣΙΩΝ όπου δεν "
                "υπάρχει τιμή μονάδας. Επιστρέφει avg/min/max € με n συμβάσεις. "
                "Χρήση: «πόσο κλείνουν κατά μέσο όρο οι συμβάσεις φύλαξης;» ή "
                "«τι προϋπολογισμό να βάλω για καθαρισμούς;». ΠΑΝΤΑ με το n."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Θεματική (π.χ. «υπηρεσίες φύλαξης») ή CPV prefix (π.χ. «7971»)"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_funding_calls",
            "description": (
                "Προσκλήσεις χρηματοδότησης ΕΣΠΑ / Ελλάδα 2.0 (Ταμείο Ανάκαμψης) "
                "και αποφάσεις ένταξης — με ταξινομημένους ICT κλάδους "
                "(cybersecurity, cloud, δίκτυα κλπ). Χρήση: «τι προσκλήσεις "
                "χρηματοδότησης τρέχουν τώρα;» ή «τι έρχεται σε cybersecurity;». "
                "Κάθε εύρημα έχει ΑΔΑ και URL Διαύγειας."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "sector": {"type": "string", "description": "Προαιρετικό φίλτρο κλάδου (π.χ. cybersecurity, cloud, networks)"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "pre_tender_radar",
            "description": (
                "ΟΛΟΚΛΗΡΟ το pre-tender ραντάρ του χρήστη σε μία κλήση: "
                "(1) TED ειδοποιήσεις Ελλάδας στο domain του (δημοσιεύονται ΠΡΙΝ "
                "το ΕΣΗΔΗΣ — early warning), (2) μετρημένο lead-time TED→ΕΣΗΔΗΣ "
                "σε μέρες (n δείγμα), (3) σήματα Διαύγειας πριν την προκήρυξη "
                "(σκοπιμότητα/ανάληψη/τροποποίηση/διαβούλευση), (4) προσκλήσεις "
                "ΕΣΠΑ/Ελλάδα 2.0, (5) μελλοντικές προκηρύξεις (recurrence + "
                "λήξεις), (6) αλλαγές σε sites φορέων. "
                "Χρήση: «τι έρχεται;», «τι δημοσιεύτηκε στο TED;», «πόσο νωρίτερα "
                "τα βλέπω;», «υπάρχουν σήματα πριν τον διαγωνισμό;»."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "sector": {"type": "string", "description": "Προαιρετικό φίλτρο κλάδου (π.χ. cybersecurity, cloud)"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_project_graph",
            "description": (
                "Γράφος έργου: έργα συνδεδεμένα ντετερμινιστικά από τη "
                "χρηματοδότηση (απόφαση ένταξης, ανάληψη υποχρέωσης) μέχρι τον "
                "διαγωνισμό (διακήρυξη) — με κωδικούς ΟΠΣ/ΣΑΕ/ΑΔΑ/ΑΔΑΜ, "
                "confidence 1.0. Κάθε έργο έχει stage_history (στάδιο, "
                "ημερομηνία, πηγή). Χρήση: «ποια έργα εντάχθηκαν και δεν έχουν "
                "προκηρυχθεί ακόμα;», «σε τι στάδιο είναι το έργο ΟΠΣ Χ;», "
                "«δείξε μου την αλυσίδα χρηματοδότησης». Αν ένα έργο δεν "
                "υπάρχει, πες το — ο γράφος δείχνει μόνο ό,τι έχει δει."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "stage": {"type": "string", "description": "Προαιρετικό φίλτρο σταδίου (included, commitment, tendered…)"},
                    "authority_name": {"type": "string", "description": "Προαιρετικό: φιλτράρει τα έργα σε όσα ανήκουν σε αυτόν τον φορέα (Δήμος/Υπουργείο/Περιφέρεια κλπ). Χρήσιμο όταν ο χρήστης εκπροσωπεί συγκεκριμένο φορέα."},
                    "limit": {"type": "integer", "default": 30, "minimum": 1, "maximum": 100},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "transition_stats",
            "description": (
                "Πίνακας μεταβάσεων του γράφου έργου: ΜΕΤΡΗΜΕΝΕΣ διάρκειες "
                "μεταξύ σταδίων (π.χ. ένταξη→προκήρυξη: διάμεσος Χ μέρες, "
                "P25-P75, n=κλειστές αλυσίδες). Πραγματικά δεδομένα — συνέβη. "
                "Χρήση: «πόσο κάνει από την ένταξη στην προκήρυξη;». Αν n=0, "
                "πες το τίμια — ο πίνακας μαζεύει ακόμα δείγμα."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "publication_probability",
            "description": (
                "Βαθμονομημένη P(προκήρυξη) με ΑΡΝΗΤΙΚΑ δείγματα: πόσα έργα "
                "εντάχθηκαν και έφτασαν σε διακήρυξη vs πόσα εντάχθηκαν και "
                "ΔΕΝ προκηρύχθηκαν (μέχρι σήμερα). Wilson 95% CI. Χρήση: "
                "«πόσο πιθανό είναι να προκηρυχθεί ένα έργο που εντάχθηκε;». "
                "Αν n<10, τίμια αποχή — πες ότι το δείγμα είναι μικρό."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "publication_forecast",
            "description": (
                "Αναμενόμενες προκηρύξεις: έργα που χρηματοδοτήθηκαν (ένταξη/"
                "ανάληψη/τεχνικό δελτίο) και ΔΕΝ έχουν προκηρυχθεί ακόμα — με "
                "αναμενόμενο παράθυρο προκήρυξης βασισμένο σε μετρημένη "
                "διάμεσο (n κλειστές αλυσίδες). Χρήση: «τι προκηρύσσεται "
                "προσεχώς;», «ποια έργα έχουν λεφτά και όχι διαγωνισμό;»."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "future_tender_twin",
            "description": (
                "Το Future Tender Twin ενός έργου του γράφου: η πιθανότερη "
                "μελλοντική διακήρυξη ΠΡΙΝ δημοσιευθεί — παράθυρο δημοσίευσης "
                "(μετρημένο), προϋπολογισμός, CPV, πιθανότητα εμφάνισης — κάθε "
                "πεδίο με evidence/βεβαιότητα/μέθοδο, και ΡΗΤΗ ΑΠΟΧΗ όπου το "
                "δείγμα δεν αντέχει (abstained). Ποτέ μην παρουσιάσεις "
                "abstained πεδίο σαν πρόβλεψη — πες «το σύστημα απέχει γιατί…»."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "project_key": {"type": "string", "description": "Το key του project (π.χ. ops:6001234)"},
                },
                "required": ["project_key"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "analyze_project",
            "description": (
                "Πλήρης ανάλυση ΕΝΟΣ έργου του γράφου ΣΕ ΣΧΕΣΗ ΜΕ ΤΟΝ ΧΡΗΣΤΗ: "
                "φέρνει το έργο (στάδια/κωδικοί/φορείς), ΔΕΙΓΜΑ ΤΟΥ ΚΑΤΑΛΟΓΟΥ "
                "ΤΟΥ ΧΡΗΣΤΗ, τα matches του, μετρημένες μεταβάσεις και "
                "P(προκήρυξη) — και ο πράκτορας συνθέτει: τι είναι το έργο, "
                "τι σημαίνει ΓΙΑ ΤΟΝ ΣΥΓΚΕΚΡΙΜΕΝΟ ΧΡΗΣΤΗ, ποια προϊόντα του "
                "κολλάνε, τι πρέπει να κάνει, πότε αναμένεται προκήρυξη. "
                "Χρήση: «ανάλυσέ μου αυτό το έργο», «τι σημαίνει για μένα;»."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "project_key": {"type": "string", "description": "Το key του project (π.χ. ops:6001234)"},
                },
                "required": ["project_key"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "my_capabilities",
            "description": (
                "Το εταιρικό προφίλ ΙΚΑΝΟΤΗΤΩΝ του χρήστη: υπηρεσίες (με CPV), "
                "πιστοποιητικά, έργα αναφοράς, εταίροι/κοινοπραξίες. Χρήση: "
                "«τι υπηρεσίες έχω δηλώσει;», «ποια πιστοποιητικά έχω;» — και "
                "πριν προτείνεις προετοιμασία για έργα/υπηρεσίες."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_service_matches",
            "description": (
                "Τα matches που αφορούν ΥΠΗΡΕΣΙΕΣ του χρήστη (kind=service), όχι "
                "προϊόντα — το κανάλι για έργα. Χρήση: «τι υπηρεσίες μου "
                "ταιριάζουν σε διαγωνισμούς;». Φίλτρα: user_status, min_score, region."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "user_status": {"type": "string"},
                    "min_score": {"type": "number", "default": 0.45, "minimum": 0, "maximum": 1},
                    "region": {"type": "string"},
                    "limit": {"type": "integer", "default": 20, "minimum": 1, "maximum": 100},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "partner_suggestions",
            "description": (
                "Προτεινόμενοι ΕΤΑΙΡΟΙ κοινοπραξίας από δημόσια δεδομένα ΚΗΜΔΗΣ: "
                "ανάδοχοι με συμβάσεις στις ίδιες CPV οικογένειες με τον κατάλογο/"
                "τις υπηρεσίες του χρήστη. Χρήση: «με ποιον να συνεργαστώ για το "
                "έργο Χ;», «ποιος καλύπτει το κενό μου σε CPV Ψ;»."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "cpv": {"type": "string", "description": "CPV ή CPV roots (με κόμμα) — αν λείπει, χρησιμοποιούνται κατάλογος/υπηρεσίες του χρήστη"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "qualification_check",
            "description": (
                "Έλεγχος προϋποθέσεων διαγωνισμού σε σχέση με το προφίλ ικανοτήτων "
                "του χρήστη: ποια πιστοποιητικά/πρότυπα ζητά η διακήρυξη, ποια "
                "καλύπτονται από τα δηλωμένα (/capabilities), τι λείπει και τι "
                "χρειάζεται επιβεβαίωση. Χρήση: «πληρώ τις προϋποθέσεις του "
                "διαγωνισμού Χ;», «τι πιστοποιητικά μου λείπουν;»."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "tender_id": {"type": "string", "description": "Το tender id του διαγωνισμού"},
                },
                "required": ["tender_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_project_documents",
            "description": (
                "Αναζήτηση (RAG) στα ΕΓΓΡΑΦΑ ενός έργου του γράφου: αποφάσεις ένταξης, "
                "αναλήψεις, τεχνικά δελτία, διαβουλεύσεις — ΑΠΟ ΤΟ ΠΛΗΡΕΣ ΚΕΙΜΕΝΟ τους "
                "(Διαύγεια, OCR-aware), με ΑΔΑ. Χρήση: «τι λέει η απόφαση ένταξης για το "
                "έργο Χ;», «τι προϋπολογισμό/ημερομηνίες αναφέρει το τεχνικό δελτίο;». "
                "Χρειάζεται project_key."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "project_key": {"type": "string", "description": "π.χ. ops:6001234"},
                    "limit": {"type": "integer", "default": 6, "minimum": 1, "maximum": 12},
                },
                "required": ["query", "project_key"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "company_bi_snapshot",
            "description": (
                "Το BI ΤΗΣ ΙΔΙΑΣ της εταιρείας του χρήστη (/company-bi, από Business+): "
                "funnel (προτάσεις→ενέργεια→υποβολές→νίκες), win rate, forward pipeline "
                "με πιθανότητες από το ιστορικό του, ιστορικό νικών ΚΗΜΔΗΣ με ΑΦΜ "
                "(αξίες, έκπτωση vs αγορά, ανταγωνιστές, ανανεώσεις) και οι τελευταίες "
                "κάρτες του AI Συμβούλου. Χρήση: «πώς πάω;», «πού χάνω;», «τι με "
                "συμβουλεύεις;», «πόσα έχω κερδίσει;»."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "my_plan",
            "description": (
                "Το πλάνο συνδρομής του χρήστη (Starter/Pro/Business/Enterprise), τα "
                "features/όρια που περιλαμβάνει και η χρήση του τρέχοντος μήνα "
                "(AI ενέργειες, API κλήσεις). Χρήση: «τι πλάνο έχω;», «τι όρια έχω;», "
                "«πόσο έχω χρησιμοποιήσει;», «τι περιλαμβάνει το πλάνο μου;»."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "company_lookup",
            "description": (
                "Δημόσια στοιχεία ελληνικής εταιρείας από το ΓΕΜΗ: επωνυμία, ΑΦΜ, "
                "νομική μορφή, κατάσταση, διεύθυνση, ΚΑΔ δραστηριότητες, κεφάλαιο, "
                "εκπρόσωποι/μέτοχοι. Χρήση: «πες μου για την εταιρεία X», "
                "«τι είναι η Space Hellas;», «προφίλ ανταγωνιστή/προμηθευτή/αναδόχου»."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "afm": {"type": "string", "description": "ΑΦΜ 9 ψηφίων (π.χ. 094149709)"},
                    "name": {"type": "string", "description": "Τμήμα επωνυμίας (τουλάχιστον 3 χαρακτήρες)"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fdi_check",
            "description": (
                "Pre-check ελέγχου Άμεσων Ξένων Επενδύσεων (ν.5202/2025, ΦΕΚ "
                "Α΄84) ή επιλεξιμότητας Κινήτρων ΑΞΕ. mode=screening: τομέας + "
                "ποσοστό + χώρα επενδυτή → LIKELY/POSSIBLE REVIEW/NOT IN SCOPE "
                "(Παράρτημα Α΄ ≥25%, Β΄ ≥10%: άμυνα/κυβερνοασφάλεια/ΤΝ/λιμάνια). "
                "mode=incentives: τομέας + ποσό + ίδια κεφάλαια (10-50M€, ≥40%, "
                "8 τομείς). ΔΕΝ αποτελεί νομική συμβουλή."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "mode": {"type": "string",
                             "enum": ["screening", "incentives"],
                             "default": "screening"},
                    "target_sector": {"type": "string",
                                      "description": "Τομέας στόχου/σχεδίου (π.χ. «νοσοκομείο», «data center», «άμυνα», «AI»)"},
                    "stake_pct": {"type": "number", "description": "Ποσοστό συμμετοχής % (screening)"},
                    "investor_country": {"type": "string", "description": "Χώρα επενδυτή (screening)"},
                    "investor_controlled_by_third_country": {"type": "boolean", "default": False},
                    "amount_eur": {"type": "number", "description": "Επιλέξιμο κόστος € (incentives)"},
                    "equity_pct": {"type": "number", "description": "Ίδια κεφάλαια % (incentives)"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "sanctions_check",
            "description": (
                "Έλεγχος ονόματος/επωνυμίας στη λίστα κυρώσεων της ΕΕ (EU FISMA "
                "Consolidated List — 6.000+ πρόσωπα/οντότητες/οργανισμοί σε "
                "καθεστώτα κυρώσεων). Fuzzy matching με aliases. Χρήση: AML/"
                "compliance πριν από συνεργασία — «έλεγξε τον X για κυρώσεις», "
                "«είναι στη λίστα η εταιρεία Y;». Structured screening, ΟΧΙ "
                "νομική συμβουλή."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Ονοματεπώνυμο ή επωνυμία προς έλεγχο"},
                    "threshold": {"type": "integer", "default": 86, "minimum": 60, "maximum": 100,
                                  "description": "Όριο ομοιότητας (86 = προεπιλογή)"},
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_mandate",
            "description": (
                "Δημιουργεί InvestSense mandate (εντολή επένδυσης) για πελάτη "
                "advisor — AI INTERVIEW. ΡΟΗ: (1) Κάλεσέ το με ό,τι στοιχεία "
                "έχεις· αν λείπουν βασικά (title/client_name) επιστρέφει 'need' "
                "και ρωτάς τον χρήστη. (2) Με πλήρη στοιχεία κάλεσέ το με "
                "confirm=false → preview — ΔΕΙΞΕ το και ζήτα ρητή επιβεβαίωση. "
                "(3) Μόνο αφού συμφωνήσει, κάλεσέ το ΞΑΝΑ με confirm=true. "
                "ΔΕΝ δημιουργεί ποτέ χωρίς ρητή επιβεβαίωση. Παράδειγμα: "
                "«θέλω εντολή για data centers €50-150M στην Ελλάδα»."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Τίτλος της εντολής"},
                    "client_name": {"type": "string", "description": "Ο πελάτης (όνομα)"},
                    "sectors": {"type": "string", "description": "Τομείς με κόμμα: 'data center, ΑΠΕ'"},
                    "ticket_min_eur": {"type": "number", "description": "Ελάχιστο τίκετ €"},
                    "ticket_max_eur": {"type": "number", "description": "Μέγιστο τίκετ €"},
                    "geographies": {"type": "string", "description": "Γεωγραφίες με κόμμα"},
                    "notes": {"type": "string", "description": "Σημειώσεις/κριτήρια"},
                    "org_slug": {"type": "string", "description": "Μόνο αν ο χρήστης ανήκει σε πολλά orgs"},
                    "confirm": {"type": "boolean", "default": False,
                                "description": "true ΜΟΝΟ μετά από ρητή επιβεβαίωση του χρήστη"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "render_chart",
            "description": (
                "Σχεδιάζει ΓΡΑΦΗΜΑ (bar/line/pie/doughnut/radar) ή ΔΙΑΓΡΑΜΜΑ ΡΟΗΣ "
                "(flow) στο chat του χρήστη. ΚΑΝΟΝΑΣ: ΜΟΝΟ με πραγματικά δεδομένα "
                "από άλλα tools/τη βάση — ΠΟΤΕ επινοημένα νούμερα. Για charts: "
                "labels + series [{name, values}]. Για flow: kind='flow' + mermaid "
                "code (π.χ. graph TD; A-->B)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": ["bar", "line", "pie", "doughnut", "radar", "flow"]},
                    "title": {"type": "string"},
                    "labels": {"type": "array", "items": {"type": "string"}},
                    "series": {"type": "array", "items": {"type": "object",
                        "properties": {"name": {"type": "string"},
                                       "values": {"type": "array", "items": {"type": "number"}}}}},
                    "code": {"type": "string", "description": "Mermaid code (μόνο για flow)"},
                    "x_label": {"type": "string"},
                    "y_label": {"type": "string"},
                },
                "required": ["kind"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "invest_companies",
            "description": ("Target Radar: αναζήτηση εταιρειών στο ευρετήριο "
                            "InvestSense (ρόλοι, M&A, ποσά). Π.χ. «βρες τη Μυτιληναίος»."),
            "parameters": {"type": "object", "properties": {
                "q": {"type": "string"}, "limit": {"type": "integer", "default": 10}},
                "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "invest_surety",
            "description": ("Surety Bridge: ευκαιρίες εγγυητικών από αναθέσεις "
                            "ΔΙΑΥΓΕΙΑΣ ≥300k (5% ν.4412/2016)."),
            "parameters": {"type": "object", "properties": {
                "q": {"type": "string"}, "limit": {"type": "integer", "default": 8}},
                "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "invest_company",
            "description": ("Company 360: πλήρες προφίλ εταιρείας από το "
                            "ευρετήριο (key από invest_companies)."),
            "parameters": {"type": "object", "properties": {
                "key": {"type": "string"}}, "required": ["key"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "invest_client_intel",
            "description": ("Τι ξέρουμε για πελάτη/εταιρεία: awards ως ανάδοχος, "
                            "σήματα/αναφορές, surety. Δώσε ΑΦΜ ή/και επωνυμία."),
            "parameters": {"type": "object", "properties": {
                "vat": {"type": "string"}, "name": {"type": "string"}},
                "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "invest_financials",
            "description": ("📊 Ισολογισμός ΓΕΜΗ: κατεβάζει τις ετήσιες οικονομικές "
                            "καταστάσεις και εξάγει deterministic ratios. Παίρνει "
                            "~1 λεπτό την πρώτη φορά. Π.χ. «ανάλυσε τον ισολογισμό "
                            "του ΑΦΜ 099731160»."),
            "parameters": {"type": "object", "properties": {
                "afm": {"type": "string", "description": "9ψήφιο ΑΦΜ"}},
                "required": ["afm"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "meaning",
            "description": ("👁️ THE EYE: deterministic αλυσίδες exact-key — "
                            "χρηματοδότηση→έργο→διαγωνισμός→υποψήφιοι "
                            "ανάδοχοι, εταιρεία→αναθέσεις→εγγυήσεις→οικονομικά "
                            "— και το «1 in a billion» (top scored νόημα) με "
                            "flowchart. kind='top' (προεπιλογή), 'chains' για "
                            "λίστα, 'narrate' + chain_id για αφήγηση+flow."),
            "parameters": {"type": "object", "properties": {
                "kind": {"type": "string",
                         "enum": ["top", "chains", "narrate"]},
                "chain_id": {"type": "string",
                             "description": "id αλυσίδας για kind=narrate"},
                "limit": {"type": "integer",
                          "description": "πλήθος για kind=chains (default 10)"}},
                "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "kalchas_snapshot",
            "description": (
                "Read-only graph snapshot για τον Κάλχα: διαθέσιμα reports "
                "ανά CPV κατηγορία, findings, link hypotheses, επείγοντα "
                "deadlines, χάρτης σελίδων και προτεινόμενες ερωτήσεις. "
                "Χρησιμοποίησέ το για «τι είναι έτοιμο», «τι άλλαξε», "
                "«τι βλέπω σήμερα» και ερωτήσεις για το σύστημα. "
                "Ποτέ μην εφευρίσκεις στοιχεία αν το snapshot δεν τα έχει."),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "system_manifest",
            "description": (
                "Live manifest του TenderSense: σελίδες, εργαλεία, features "
                "ανά πλάνο, API groups και changelog. Χρησιμοποίησέ το για "
                "«τι μπορεί να κάνει το σύστημα», «πού βρίσκεται το X», "
                "«τι εργαλεία/features υπάρχουν» ή «τι άλλαξε πρόσφατα». "
                "Είναι generated από τον κώδικα, όχι από μνήμη."),
            "parameters": {
                "type": "object",
                "properties": {
                    "section": {
                        "type": "string",
                        "enum": ["summary", "pages", "tools", "features",
                                 "api", "changelog", "full"],
                        "description": "Τμήμα του manifest (default summary).",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "canonical_links",
            "description": (
                "Read-only cross-module links για company/project/tender/"
                "funding/award/contract. Χρησιμοποίησέ το για «πώς συνδέεται "
                "αυτή η εταιρεία/έργο/διαγωνισμός», «ποια σύμβαση/ανάθεση», "
                "και για να αποφύγεις εικασίες. Επιστρέφει nodes + edges με "
                "source collection και confidence."),
            "parameters": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string",
                             "enum": ["company", "project", "tender",
                                      "funding", "award", "contract"]},
                    "id": {"type": "string"},
                    "limit": {"type": "integer"},
                },
                "required": ["kind", "id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "unified_graph",
            "description": (
                "Read-only unified cross-graph layer (live 28-29/10/2026): "
                "ενιαίο γράφημα πάνω από procurement, market, tender, project, "
                "semantic, ownership και intel graphs. Χρησιμοποίησέ το για "
                "ερωτήσεις «τι δείχνει το unified graph», «ποια είναι η "
                "διαδρομή/σχέση», «τι ποιότητα έχουν τα edges», «τι λέει το "
                "Group Brief», «τι κατάσταση έχει το μοντέλο/outcomes» ή "
                "«Research Preview». Operations: quality, entity, path, brief, "
                "model, outcomes, preview. Είναι org-scoped για ευαίσθητα "
                "brief/preview. ΠΟΤΕ μην παρουσιάζεις rank ως πιθανότητα· το "
                "preview είναι experimental και όχι automated decision."),
            "parameters": {
                "type": "object",
                "properties": {
                    "operation": {
                        "type": "string",
                        "enum": ["quality", "entity", "path", "brief",
                                 "model", "outcomes", "preview"],
                    },
                    "entity": {
                        "type": "string",
                        "description": "Canonical node id, π.χ. company:094289349 ή authority:υπουργειο...",
                    },
                    "src": {"type": "string", "description": "Αρχικό node για path"},
                    "dst": {"type": "string", "description": "Τελικό node για path"},
                    "company": {"type": "string", "description": "ΑΦΜ για Research Preview"},
                    "limit": {"type": "integer", "default": 100,
                              "minimum": 1, "maximum": 1000},
                },
                "required": ["operation"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_graph",
            "description": (
                "Open the full-screen Graph Workspace for the current user. "
                "Use when the user says «άνοιξε τον γράφο», «δείξε μου τον "
                "κόμβο/διαδρομή» ή ζητά να δει οπτικά τη γειτονιά/διαδρομή "
                "ενός entity. Το UI ανοίγει τον ίδιο Κάλχα και συνεχίζει τη "
                "συνομιλία μέσα στον γράφο."),
            "parameters": {
                "type": "object",
                "properties": {
                    "entity": {
                        "type": "string",
                        "description": "Canonical id, π.χ. company:094265075, authority:..., tender:...",
                    },
                    "mode": {"type": "string", "enum": ["explore", "path", "matches"],
                             "default": "explore"},
                    "dst": {"type": "string", "description": "Προορισμός για mode=path"},
                    "max_hops": {"type": "integer", "minimum": 1, "maximum": 4,
                                 "default": 3},
                    "lenses": {"type": "array", "items": {"type": "string"}},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_tender",
            "description": (
                "Άνοιξε έναν συγκεκριμένο διαγωνισμό στον Graph Workspace, "
                "ως match layer, όταν ο χρήστης ρωτά «πώς θα πάρω τον "
                "διαγωνισμό X», δίνει τίτλο/κωδικό διαγωνισμού ή ζητά το "
                "match/πλάνο του. Δέχεται τίτλο ή source id και ανοίγει "
                "τον αντίστοιχο match κόμβο με reasons και ενέργειες."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Τίτλος διαγωνισμού, τμήμα τίτλου ή source id",
                    },
                },
                "required": ["query"],
            },
        },
    },
]

# ── Tool implementations ────────────────────────────────────────────────

def _oid(s: str) -> ObjectId:
    if not ObjectId.is_valid(s):
        raise ValueError(f"Invalid ObjectId: {s}")
    return ObjectId(s)


def _ser_id(doc: dict[str, Any]) -> dict[str, Any]:
    """Convert ObjectId fields to strings, drop heavy fields."""
    out = {}
    for k, v in doc.items():
        if isinstance(v, ObjectId):
            out[k] = str(v)
        elif k == "_id":
            out["id"] = str(v) if isinstance(v, ObjectId) else v
        else:
            out[k] = v
    return out


def _iso(value: Any) -> str | None:
    return value.isoformat() if hasattr(value, "isoformat") else None


async def _t_search_authority(user_id: ObjectId, query: str, limit: int = 10) -> dict[str, Any]:
    if not query or not query.strip():
        return {"items": [], "total": 0}
    db = get_db()
    # Case-insensitive substring match
    pattern = {"$regex": query.strip(), "$options": "i"}
    cursor = db["contracting_authorities"].find(
        {"$or": [{"official_name": pattern}, {"aliases": pattern}]}
    ).limit(limit)
    items = []
    async for d in cursor:
        items.append({
            "id": str(d["_id"]),
            "official_name": d.get("official_name"),
            "isupplies_subdomain": (d.get("isupplies") or {}).get("subdomain"),
            "isupplies_enabled": (d.get("isupplies") or {}).get("enabled", False),
            "active": d.get("active", True),
        })
    return {"items": items, "total": len(items)}


async def _t_list_my_matches(
    user_id: ObjectId,
    user_status: str | None = None,
    min_score: float = 0.45,
    limit: int = 20,
) -> dict[str, Any]:
    items, total = await match_repo.list_for_user(
        user_id, user_status=user_status, min_score=min_score, limit=limit, skip=0
    )
    out = []
    for m in items:
        out.append({
            "id": str(m["_id"]),
            "score": m.get("score"),
            "user_status": m.get("user_status"),
            "tender_title": m.get("tender_title"),
            "tender_authority_name": m.get("tender_authority_name"),
            "tender_deadline": m.get("tender_deadline").isoformat() if m.get("tender_deadline") else None,
            "tender_url": m.get("tender_url"),
            "product_sku": m.get("product_sku"),
            "product_name": m.get("product_name"),
            "matched_keywords": m.get("matched_keywords", [])[:8],
        })
    return {"items": out, "total": total}


async def _t_search_my_catalog(
    user_id: ObjectId,
    query: str,
    active_only: bool = True,
    limit: int = 20,
) -> dict[str, Any]:
    if not query or not query.strip():
        return {"items": [], "total": 0}
    pattern = {"$regex": re.escape(query.strip()), "$options": "i"}
    mongo_query: dict[str, Any] = {
        "user_id": user_id,
        "$or": [
            {"sku": pattern},
            {"name": pattern},
            {"manufacturer": pattern},
            {"category": pattern},
            {"description": pattern},
        ],
    }
    if active_only:
        mongo_query["active"] = True
    cursor = get_db().catalogs.find(mongo_query).sort("updated_at", -1).limit(limit)
    items = []
    async for product in cursor:
        items.append({
            "id": str(product.get("_id")),
            "sku": product.get("sku"),
            "name": product.get("name"),
            "manufacturer": product.get("manufacturer"),
            "category": product.get("category"),
            "cpv_codes": product.get("ai_generated_cpv") or [],
            "active": product.get("active", True),
            "knowledge_summary": product.get("knowledge_summary") or "",
            "knowledge_completeness": product.get("knowledge_completeness") or 0.0,
            "knowledge_evidence_count": product.get("knowledge_evidence_count") or 0,
        })
    return {"items": items, "total": len(items)}


async def _t_list_my_catalog(
    user_id: ObjectId,
    limit: int = 30,
) -> dict[str, Any]:
    """Λίστα ΟΛΩΝ των προϊόντων του καταλόγου (χωρίς αναζήτηση)."""
    cursor = get_db().catalogs.find(
        {"user_id": user_id, "active": True, "deleted_at": None},
    ).sort("updated_at", -1).limit(limit)
    items = []
    async for product in cursor:
        items.append({
            "sku": product.get("sku"),
            "name": product.get("name"),
            "manufacturer": product.get("manufacturer"),
            "category": product.get("category"),
            "cpv_codes": product.get("ai_generated_cpv") or [],
            "packaging": product.get("packaging") or "",
            "knowledge_completeness": product.get("knowledge_completeness") or 0.0,
            "knowledge_evidence_count": product.get("knowledge_evidence_count") or 0,
        })
    return {"items": items, "total": len(items)}


async def _t_list_product_knowledge(
    user_id: ObjectId,
    sku: str | None = None,
    query: str | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    mongo_query: dict[str, Any] = {"user_id": user_id}
    if sku:
        mongo_query["matched_sku"] = {"$regex": f"^{re.escape(sku.strip())}$", "$options": "i"}
    if query and query.strip():
        pattern = {"$regex": re.escape(query.strip()), "$options": "i"}
        mongo_query["$or"] = [
            {"filename": pattern},
            {"summary_gr": pattern},
            {"extracted_product_names": pattern},
            {"extracted_skus": pattern},
            {"facts.key": pattern},
            {"facts.value": pattern},
            {"certifications.key": pattern},
            {"certifications.value": pattern},
        ]
    cursor = get_db().product_knowledge_documents.find(mongo_query).sort("updated_at", -1).limit(limit)
    items = []
    async for doc in cursor:
        facts = (doc.get("facts") or [])[:12]
        certifications = (doc.get("certifications") or [])[:12]
        items.append({
            "id": str(doc.get("_id")),
            "filename": doc.get("filename"),
            "status": doc.get("status"),
            "matched_sku": doc.get("matched_sku"),
            "matched_product_name": doc.get("matched_product_name"),
            "match_confidence": doc.get("match_confidence"),
            "summary_gr": doc.get("summary_gr"),
            "document_type": doc.get("document_type"),
            "facts": [
                {
                    "key": fact.get("key"),
                    "value": fact.get("value"),
                    "category": fact.get("category"),
                    "confidence": fact.get("confidence"),
                }
                for fact in facts
            ],
            "certifications": [
                {
                    "key": fact.get("key"),
                    "value": fact.get("value"),
                    "confidence": fact.get("confidence"),
                }
                for fact in certifications
            ],
        })
    return {"items": items, "total": len(items)}


async def _t_list_opportunities(
    user_id: ObjectId,
    bucket: str = "all",
    user_status: str | None = "new",
    status: str | None = None,
    min_score: float = 0.45,
    limit: int = 20,
    authority: str | None = None,
    region: str | None = None,
    cpv_prefix: str | None = None,
    value_min: float | None = None,
    value_max: float | None = None,
    deadline_days: int | None = None,
    q: str | None = None,
    product_kind: str | None = None,
    sort: str = "opportunity",
) -> dict[str, Any]:
    from backend.api.opportunities import _build_opportunity, _pick_reports, _stats

    if status is not None:
        user_status = status

    matches, _ = await match_repo.list_for_user(
        user_id,
        user_status=user_status or None,
        min_score=min_score,
        tender_id=None,
        limit=500,
        skip=0,
        authority=authority,
        region=region,
        cpv_prefix=cpv_prefix,
        value_min=value_min,
        value_max=value_max,
        deadline_days=deadline_days,
        q=q,
        product_kind=product_kind,
    )
    tender_ids = list({match["tender_id"] for match in matches})
    report_docs: list[dict[str, Any]] = []
    if tender_ids:
        cursor = get_db().agent_reports.find({
            "tender_id": {"$in": tender_ids},
            "$or": [{"user_id": user_id}, {"user_id": None}],
        }).sort("updated_at", -1)
        report_docs = [doc async for doc in cursor]
    reports = _pick_reports(report_docs, user_id)
    items = [_build_opportunity(match, reports) for match in matches]
    if sort == "score":
        items.sort(key=lambda item: (item["match_score"], item["opportunity_score"]), reverse=True)
    elif sort == "value":
        items.sort(key=lambda item: (item.get("tender_estimated_value_eur") or 0, item["opportunity_score"]), reverse=True)
    elif sort == "deadline":
        items.sort(key=lambda item: (item.get("days_until_deadline") is None, item.get("days_until_deadline") or 10**9, -item["opportunity_score"]))
    else:
        items.sort(key=lambda item: (item["opportunity_score"], item["match_score"]), reverse=True)
    stats = _stats(items)
    if bucket != "all":
        items = [item for item in items if item.get("bucket") == bucket]
    return {"items": items[:limit], "total": len(items), "stats": stats, "bucket": bucket}


async def _t_search_tenders(
    user_id: ObjectId, query: str, limit: int = 10, authority_name: str | None = None
) -> dict[str, Any]:
    from backend.core.embeddings.embedder import embed_single
    if not query or not query.strip():
        return {"items": []}
    vec = embed_single(query.strip(), query=True)
    coll = get_collection(TENDER_COLLECTION)
    res = coll.query(query_embeddings=[vec], n_results=max(limit * 2, 20))
    ids = (res.get("ids") or [[]])[0]
    metas = (res.get("metadatas") or [[]])[0]
    dists = (res.get("distances") or [[]])[0]

    # Εμπλουτισμός τίτλων από Mongo — τα παλιά vectors δεν έχουν title στο
    # payload (προστέθηκε αργότερα). Ένα φτηνό $or για τα top results.
    keys = [(m.get("source"), m.get("source_id")) for m in metas if m]
    titles: dict[tuple[str, str], tuple[str, str]] = {}
    if keys:
        or_q = [{"source": s, "source_id": sid} for s, sid in keys if s and sid]
        if or_q:
            cursor = get_db().tenders.find(
                {"$or": or_q}, {"source": 1, "source_id": 1, "title": 1, "description": 1}
            )
            async for doc in cursor:
                titles[(doc.get("source"), doc.get("source_id"))] = (
                    doc.get("title") or "",
                    (doc.get("description") or "")[:500],
                )

    out = []
    for emb_id, meta, dist in zip(ids, metas, dists, strict=False):
        if not meta:
            continue
        if authority_name and authority_name.lower() not in (meta.get("authority_name", "") or "").lower():
            continue
        sim = max(0.0, 1.0 - float(dist))
        title, description = titles.get(
            (meta.get("source"), meta.get("source_id")),
            (meta.get("title") or "", meta.get("description_snippet") or ""),
        )
        item = {
            "score": round(sim, 3),
            "title": title or None,
            "description_snippet": description or None,
            "authority_name": meta.get("authority_name"),
            "source": meta.get("source"),
            "source_id": meta.get("source_id"),
            "deadline": meta.get("deadline"),
            "url": meta.get("url"),
            "estimated_value_eur": meta.get("estimated_value_eur"),
        }
        out.append(item)
        if len(out) >= limit:
            break
    return {"items": out}


async def _t_search_tender_documents(
    user_id: ObjectId,
    query: str,
    tender_id: str | None = None,
    limit: int = 5,
) -> dict[str, Any]:
    """Citation search over full tender documents (RAG)."""
    from backend.core.embeddings.embedder import embed_single
    from backend.db.chroma import PDF_CHUNK_COLLECTION

    if not query or not query.strip():
        return {"chunks": []}
    vec = embed_single(query.strip(), query=True)
    coll = get_collection(PDF_CHUNK_COLLECTION)
    where: dict[str, Any] | None = None
    if tender_id:
        where = {"tender_id": tender_id}
    try:
        res = coll.query(
            query_embeddings=[vec],
            n_results=max(limit * 2, 8),
            where=where,
            include=["documents", "metadatas", "distances"],
        )
    except Exception:
        res = coll.query(
            query_embeddings=[vec],
            n_results=max(limit * 2, 8),
            where=where,
        )
    docs = (res.get("documents") or [[]])[0]
    metas = (res.get("metadatas") or [[]])[0]
    dists = (res.get("distances") or [[]])[0]
    out = []
    for doc, meta, dist in zip(docs, metas, dists, strict=False):
        if not meta or not doc:
            continue
        sim = max(0.0, 1.0 - float(dist))
        out.append({
            "tender_id": meta.get("tender_id"),
            "source": meta.get("source"),
            "source_id": meta.get("source_id"),
            "title": meta.get("title"),
            "chunk_index": meta.get("chunk_index"),
            "page": meta.get("page"),
            "ocr": meta.get("ocr"),
            "source_file": meta.get("source_file"),
            "score": round(sim, 3),
            "text": doc[:1400],
        })
        if len(out) >= limit:
            break
    return {"chunks": out}


async def _t_contract_expiry_radar(
    user_id: ObjectId,
    query: str | None = None,
    authority_name: str | None = None,
    cpv: str | None = None,
    limit: int = 8,
) -> dict[str, Any]:
    """Ραντάρ λήξης συμβάσεων: ποιες συμβάσεις λήγουν σύντομα (ΚΗΜΔΗΣ)."""
    from backend.core.bi import EXPIRIES

    db = get_db()
    q: dict[str, Any] = {}
    if authority_name:
        q["organization_name"] = {"$regex": authority_name, "$options": "i"}
    if cpv:
        digits = "".join(ch for ch in cpv if ch.isdigit())
        if digits:
            q["cpvs"] = {"$regex": digits[:6]}
    cursor = db[EXPIRIES].find(q).sort("computed_expiry", 1).limit(limit * 2)
    items: list[dict[str, Any]] = []
    async for doc in cursor:
        title = doc.get("title") or ""
        org = doc.get("organization_name") or ""
        hay = (title + " " + org).lower()
        if query and query.lower() not in hay:
            continue
        expiry = doc.get("computed_expiry")
        items.append({
            "adam": doc.get("adam"),
            "title": title,
            "authority": org,
            "expires_at": expiry.isoformat() if expiry else None,
            "days_until_expiry": doc.get("days_until_expiry"),
            "contractors": [c.get("name") for c in (doc.get("contractors") or [])],
            "contractor_vats": [c.get("vat_number") for c in (doc.get("contractors") or [])],
            "total_cost_eur": doc.get("total_cost_without_vat") or doc.get("total_cost_with_vat"),
            "budget_eur": doc.get("contract_budget"),
            "cpvs": doc.get("cpvs"),
            "source": "ΚΗΜΔΗΣ",
        })
        if len(items) >= limit:
            break
    return {"items": items}


async def _t_price_per_unit(
    user_id: ObjectId,
    item_query: str,
    authority_name: str | None = None,
    limit: int = 10,
) -> dict[str, Any]:
    """Ιστορική τιμή ανά μονάδα (ΚΗΜΔΗΣ συμβάσεις, quantity→unit price)."""
    from backend.db.repositories import kimdis_repo

    db = get_db()
    q: dict[str, Any] = {
        "cancelled": False,
        "objects.unit_price_eur": {"$ne": None},
        "objects.short_description": {"$regex": item_query, "$options": "i"},
    }
    if authority_name:
        q["organization_name"] = {"$regex": authority_name, "$options": "i"}
    cursor = (
        db[kimdis_repo.CONTRACTS]
        .find(q, {
            "adam": 1, "title": 1, "organization_name": 1,
            "contract_signed_date": 1, "objects": 1, "contractors": 1,
        })
        .sort("contract_signed_date", -1)
        .limit(limit * 3)
    )
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    async for doc in cursor:
        for obj in doc.get("objects") or []:
            desc = (obj.get("short_description") or "").lower()
            if item_query.lower() not in desc or obj.get("unit_price_eur") is None:
                continue
            key = f"{doc.get('adam')}:{desc[:60]}"
            if key in seen:
                continue
            seen.add(key)
            rows.append({
                "adam": doc.get("adam"),
                "title": doc.get("title"),
                "authority": doc.get("organization_name"),
                "signed_date": doc.get("contract_signed_date").isoformat() if doc.get("contract_signed_date") else None,
                "description": (obj.get("short_description") or "")[:200],
                "quantity": obj.get("quantity"),
                "unit": obj.get("unit"),
                "unit_price_eur": obj.get("unit_price_eur"),
                "total_cost_eur": obj.get("cost_without_vat"),
                "cpvs": obj.get("cpvs"),
                "contractors": [c.get("name") for c in (doc.get("contractors") or [])],
            })
            if len(rows) >= limit:
                break
        if len(rows) >= limit:
            break
    return {"items": rows}


async def _t_market_share(
    user_id: ObjectId,
    cpv: str | None = None,
    organization_name: str | None = None,
    year: int | None = None,
    limit: int = 10,
) -> dict[str, Any]:
    """Μερίδιο αγοράς ανά ΑΦΜ/CPV/φορέα/έτος (ΚΗΜΔΗΣ)."""
    from backend.core.bi import MARKET_SHARE

    db = get_db()
    q: dict[str, Any] = {}
    if cpv:
        digits = "".join(ch for ch in cpv if ch.isdigit())
        if digits:
            q["cpv"] = {"$regex": digits[:6]}
    if organization_name:
        q["organization_name"] = {"$regex": organization_name, "$options": "i"}
    if year:
        q["year"] = year
    cursor = db[MARKET_SHARE].find(q).sort("total_cost_eur", -1).limit(limit)
    items = []
    async for doc in cursor:
        items.append({
            "company": doc.get("name") or doc.get("vat_number"),
            "vat_number": doc.get("vat_number"),
            "cpv": doc.get("cpv"),
            "authority": doc.get("organization_name"),
            "year": doc.get("year"),
            "contracts": doc.get("contract_count"),
            "total_cost_eur": doc.get("total_cost_eur"),
        })
    return {"items": items}


async def _t_competitor_profile(
    user_id: ObjectId,
    company: str,
) -> dict[str, Any]:
    """Προφίλ ανταγωνιστή: πού κερδίζει, πόσο, σε ποιους φορείς (ΚΗΜΔΗΣ)."""
    from backend.core.bi import COMPETITORS

    db = get_db()
    q: dict[str, Any] = {
        "$or": [
            {"name": {"$regex": company, "$options": "i"}},
            {"vat_number": company.strip()},
        ]
    }
    doc = await db[COMPETITORS].find_one(q)
    if not doc:
        return {"error": "Δεν βρέθηκε ανάδοχος με αυτά τα στοιχεία στο ΚΗΜΔΗΣ."}
    return {
        "company": doc.get("name"),
        "vat_number": doc.get("vat_number"),
        "contracts": doc.get("contract_count"),
        "total_cost_eur": doc.get("total_cost_eur"),
        "organizations": doc.get("organizations"),
        "top_cpvs": doc.get("top_cpvs"),
        "first_signed": doc.get("first_signed").isoformat() if doc.get("first_signed") else None,
        "last_signed": doc.get("last_signed").isoformat() if doc.get("last_signed") else None,
        "source": "ΚΗΜΔΗΣ Open Data",
    }


async def _t_lookup_tender(
    user_id: ObjectId,
    tender_id: str | None = None,
    source: str | None = None,
    source_id: str | None = None,
) -> dict[str, Any]:
    doc = None
    if tender_id:
        doc = await tender_repo.get_by_id(tender_id)
    elif source and source_id:
        doc = await tender_repo.get_by_source(source, source_id)
    else:
        raise ValueError("Provide tender_id OR (source AND source_id)")
    if not doc:
        return {"error": "Not found"}
    return {
        "id": str(doc["_id"]),
        "source": doc.get("source"),
        "source_id": doc.get("source_id"),
        "title": doc.get("title"),
        "authority_name": doc.get("authority_name"),
        "description": (doc.get("description") or "")[:2000],
        "cpv_codes": doc.get("cpv_codes", []),
        "estimated_value_eur": doc.get("estimated_value_eur"),
        "deadline": doc.get("deadline").isoformat() if doc.get("deadline") else None,
        "status": doc.get("status"),
        "url": doc.get("url"),
        "items_count": len(doc.get("items") or []),
        "ai_summary": (doc.get("extra_metadata") or {}).get("ai_summary"),
        # 🏆 ΤΙ ΕΓΙΝΕ ΜΕΤΑ (από το temporal join Διαύγειας — αν βρέθηκε):
        "awarded_amount_eur": doc.get("awarded_amount_eur"),
        "awarded_discount_pct": doc.get("awarded_discount_pct"),
        "awarded_contractor": doc.get("awarded_contractor"),
        "awarded_afm": doc.get("awarded_afm"),
        "awarded_ada": doc.get("awarded_ada"),
        "awarded_at": (str(doc.get("awarded_at"))[:10]
                       if doc.get("awarded_at") else None),
    }


async def _t_summarize_tender(
    user_id: ObjectId, tender_id: str, force: bool = False
) -> dict[str, Any]:
    return await get_or_create_tender_summary(tender_id, force=force)


async def _t_crawl_authority_now(
    user_id: ObjectId,
    authority_id: str,
    listing_kind: str = "active",
    max_pages: int = 2,
) -> dict[str, Any]:
    doc = await authority_repo.get_authority(authority_id)
    if not doc:
        raise ValueError(f"Authority not found: {authority_id}")
    return await crawl_isupplies_authority(
        doc, listing_kind=listing_kind, max_pages=max_pages
    )


async def _t_list_my_drafts(
    user_id: ObjectId, status: str | None = None, limit: int = 20
) -> dict[str, Any]:
    items, total = await draft_repo.list_for_user(
        user_id, status=status, limit=limit, skip=0
    )
    out = []
    for d in items:
        out.append({
            "id": str(d["_id"]),
            "status": d.get("status"),
            "tender_title": d.get("tender_title"),
            "tender_authority_name": d.get("tender_authority_name"),
            "product_sku": d.get("product_sku"),
            "product_name": d.get("product_name"),
            "user_price_eur": d.get("user_price_eur"),
            "suggested_price_eur": (d.get("price") or {}).get("suggested_price_eur"),
            "updated_at": d.get("updated_at").isoformat() if d.get("updated_at") else None,
        })
    return {"items": out, "total": total}


async def _t_generate_draft(
    user_id: ObjectId, match_id: str, force: bool = False
) -> dict[str, Any]:
    doc = await generate_draft_for_match(user_id, match_id, force=force)
    return {
        "id": str(doc["_id"]) if "_id" in doc else None,
        "url": f"/drafts/{doc['_id']}" if "_id" in doc else None,
        "status": doc.get("status"),
        "tender_title": doc.get("tender_title"),
        "warning": "DRAFT — απαιτείται ανθρώπινος έλεγχος πριν την υποβολή.",
    }


async def _t_rematch_my_catalog(user_id: ObjectId) -> dict[str, Any]:
    from backend.core.matching.rematch_queue import enqueue_rematch

    result = await enqueue_rematch(user_id, reason="chat_tool")
    return {
        "queued": result.get("queued", False),
        "status": result.get("status"),
        "note": ("Το rematch μπήκε στην ουρά — εκτελείται από τον dedicated "
                 "worker εντός ωραρίου (Δευ 06:00 → Παρ 15:00)."),
    }


async def _t_refresh_my_opportunities(
    user_id: ObjectId,
    user_status: str | None = "new",
    status: str | None = None,
    min_score: float = 0.45,
    max_items: int = 20,
    force: bool = False,
) -> dict[str, Any]:
    from backend.core.opportunities.service import queue_opportunity_refresh

    if status is not None:
        user_status = status

    return queue_opportunity_refresh(
        user_id,
        user_status=user_status,
        min_score=min_score,
        max_items=max_items,
        force=force,
        reason="chat_agent",
    )


async def _t_run_tender_agent(
    user_id: ObjectId,
    tender_id: str,
    agent: str,
    force: bool = False,
) -> dict[str, Any]:
    from backend.core.agents.service import (
        get_or_create_bid_no_bid_decision,
        get_or_create_competitor_intel,
        get_or_create_compliance_matrix,
        get_or_create_deep_competitor_research,
        get_or_create_draft_package,
        get_or_create_pricing_analysis,
        get_or_create_tender_analysis,
    )

    if not ObjectId.is_valid(tender_id):
        raise ValueError(f"Invalid tender_id: {tender_id}")
    user_doc = await get_db().users.find_one({"_id": user_id})
    user_company = (user_doc or {}).get("company_name")

    async def _compliance_with_concepts(tid, uid, f):
        from backend.core.investsense.ontology import \
            compliance_report_with_concepts

        return await compliance_report_with_concepts(tid, user_id=uid,
                                                     force=f)

    runners = {
        "tender_analyzer": lambda: get_or_create_tender_analysis(tender_id, user_id=user_id, force=force),
        "price_intelligence": lambda: get_or_create_pricing_analysis(tender_id, user_id=user_id, force=force),
        "compliance_matrix": lambda: _compliance_with_concepts(tender_id, user_id, force),
        "draft_package": lambda: get_or_create_draft_package(tender_id, user_id=user_id, force=force),
        "bid_no_bid": lambda: get_or_create_bid_no_bid_decision(tender_id, user_id=user_id, force=force),
        "competitor_intelligence": lambda: get_or_create_competitor_intel(tender_id, user_id=user_id, force=force),
        "deep_competitor_research": lambda: get_or_create_deep_competitor_research(
            tender_id,
            user_id=user_id,
            user_company=user_company,
            force=force,
        ),
    }
    runner = runners.get(agent)
    if runner is None:
        raise ValueError(f"Unsupported agent: {agent}")
    # ΣΤΟ CHAT: το bid_no_bid ΔΕΝ χτίζει την πλήρη αλυσίδα inline — είναι
    # 2-3' σιωπής (compliance 30s + pricing + draft + bid). Επιστρέφουμε
    # αμέσως τι λείπει, με οδηγία για το Bid Room.
    if agent == "bid_no_bid" and not force:
        db = get_db()
        needed = ("tender_analyzer", "compliance_matrix",
                  "price_intelligence", "draft_package")
        done: set[str] = set()
        async for r in db.agent_reports.find(
                {"tender_id": ObjectId(tender_id),
                 "kind": {"$in": list(needed)}, "status": "completed",
                 "$or": [{"user_id": user_id}, {"user_id": None}]},
                {"kind": 1}):
            done.add(r["kind"])
        missing = [k for k in needed if k not in done]
        if missing:
            return {
                "agent": agent,
                "status": "prerequisites_missing",
                "missing": missing,
                "message": (
                    "Το Bid/No-Bid χρειάζεται πρώτα: " + ", ".join(missing) +
                    ". Άνοιξε το Bid Room του διαγωνισμού και τρέξε τα στάδια "
                    "(1-2 λεπτά) — ή ζήτα μου κάποιο συγκεκριμένο report."),
            }
    report = await runner()
    payload = report.get("payload") or {}
    return {
        "agent": agent,
        "status": report.get("status"),
        "cached": report.get("cached", False),
        "error": report.get("error"),
        "summary": payload.get("summary_gr") or payload.get("decision_rationale") or payload.get("package_status"),
        "decision": payload.get("decision"),
        "score": payload.get("decision_score") or payload.get("coverage_score") or payload.get("participation_score"),
        "report_id": report.get("id"),
        "tender_id": tender_id,
    }


def _is_private_url(url: str) -> bool:
    """True αν το URL δείχνει σε private/internal address (SSRF guard)."""
    try:
        parsed = urllib.parse.urlparse(url)
        host = parsed.hostname
        if not host:
            return True
        ip = ipaddress.ip_address(host)
        return (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        )
    except ValueError:
        # Δεν είναι IP — ελέγχουμε DNS ανάλυση πριν το fetch
        return False


async def _t_download_and_summarize_pdf(
    user_id: ObjectId, url: str, max_pages: int = 30
) -> dict[str, Any]:
    if not url.lower().startswith(("http://", "https://")):
        return {"error": "Επιτρέπονται μόνο http/https URLs."}
    if _is_private_url(url):
        return {"error": "Δεν επιτρέπονται εσωτερικές/ιδιωτικές διευθύνσεις."}
    try:
        async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as client:
            r = await client.get(url)
            if r.status_code != 200:
                return {"error": f"HTTP {r.status_code} κατά τη λήψη του PDF."}
            # SSRF guard #2: το τελικό URL μετά τα redirects
            if _is_private_url(str(r.url)):
                return {"error": "Δεν επιτρέπονται εσωτερικές/ιδιωτικές διευθύνσεις."}
            blob = r.content
    except Exception as e:
        return {"error": f"Αποτυχία λήψης: {e}"}

    if len(blob) > 25 * 1024 * 1024:
        return {"error": "Το PDF είναι μεγαλύτερο από 25MB."}

    try:
        from backend.core.ingestion.pdf_extractor import extract_pdf_text
        extraction = extract_pdf_text(blob, max_pages=max_pages)
    except ModuleNotFoundError as e:
        return {"error": f"Λείπει dependency για PDF parsing: {e}"}
    except Exception as e:
        return {"error": f"Αποτυχία εξαγωγής κειμένου: {e}"}

    text = (extraction.text or "").strip()
    if not text:
        return {"error": "Δεν βρέθηκε εξαγώγιμο κείμενο (πιθανώς scanned PDF)."}

    # Truncate to keep prompt budget reasonable
    snippet = text[:18000]

    settings = get_settings()
    client = get_llm_client()
    try:
        resp = await client.chat.completions.create(
            model=settings.llm_model_chat,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Είσαι ειδικός ανάλυσης δημοσίων διαγωνισμών. Δίνεται κείμενο "
                        "διακήρυξης. Επέστρεψε ΣΥΝΟΠΤΙΚΗ περίληψη στα ελληνικά με τα "
                        "πεδία: Αντικείμενο, Προϋπολογισμός, Καταληκτική ημερομηνία, "
                        "Κύριες απαιτήσεις (bullet points), Τυχόν εγγυητική επιστολή, "
                        "Σημαντικές ποινικές ρήτρες. Αν κάποιο πεδίο δεν αναφέρεται, "
                        "γράψε «δεν αναφέρεται»."
                    ),
                },
                {"role": "user", "content": snippet},
            ],
            temperature=0.2,
            max_tokens=2000,
            extra_body=NO_THINKING,
        )
    except Exception as e:
        return {"error": f"LLM σφάλμα: {e}"}

    summary = resp.choices[0].message.content if resp.choices else ""
    return {
        "url": url,
        "pages_read": extraction.page_count,
        "chars_extracted": len(text),
        "truncated": len(text) > len(snippet),
        "summary": summary,
        "warning": "Περίληψη AI — πρέπει πάντα να ελέγχεται από άνθρωπο πριν χρησιμοποιηθεί.",
    }


async def _t_account_overview(
    user_id: ObjectId,
    authority_name: str,
    limit: int = 8,
) -> dict[str, Any]:
    """Account 360 — η πλήρης εικόνα ΕΝΟΣ φορέα σε μία κλήση.

    Συγκεντρώνει (όλα read-only, από υπάρχοντα δεδομένα):
    - τα έργα του φορέα στον γράφο (στάδια + επόμενο αναμενόμενο στάδιο)
    - το ιστορικό αγορών ΚΗΜΔΗΣ (top CPV, πλήθος, ποσά)
    - τις ενεργές προκηρύξεις του
    - τι ξαναβγαίνει (περιοδικότητα/λήξεις)
    Ο πράκτορας συνθέτει μετά την απάντηση σε φυσική γλώσσα.
    """
    from backend.db.mongo import get_db

    db = get_db()
    q = (authority_name or "").strip()
    if len(q) < 3:
        return {"error": "Δώσε τουλάχιστον 3 χαρακτήρες για τον φορέα."}
    esc = re.escape(q)

    def _fold_gr(text: str) -> str:
        import unicodedata

        s = unicodedata.normalize("NFD", text or "")
        return "".join(c for c in s if not unicodedata.combining(c)).lower()

    folded_q = _fold_gr(q)
    name_or = [
        {"authority_name": {"$regex": f".*{esc}.*", "$options": "i"}},
        {"authorities": {"$elemMatch": {"$regex": f".*{esc}.*", "$options": "i"}}},
        {"organization_name": {"$regex": f".*{esc}.*", "$options": "i"}},
    ]
    # Άτονη εκδοχή (δεδομένα ΚΕΦΑΛΑΙΑ χωρίς τόνους: «ΑΘΗΝΑΙΩΝ»)
    name_or.extend([
        {"authority_name": {"$regex": f".*{re.escape(folded_q)}.*", "$options": "i"}},
        {"authorities": {"$elemMatch": {"$regex": f".*{re.escape(folded_q)}.*", "$options": "i"}}},
        {"organization_name": {"$regex": f".*{re.escape(folded_q)}.*", "$options": "i"}},
    ])
    # Normalized ΧΩΡΙΣ κενά (graph: «δημοςαθηναιων»)
    compact_q = "".join(folded_q.split())
    name_or.extend([
        {"authority_name": {"$regex": f".*{re.escape(compact_q)}.*", "$options": "i"}},
        {"authorities": {"$elemMatch": {"$regex": f".*{re.escape(compact_q)}.*", "$options": "i"}}},
        {"organization_name": {"$regex": f".*{re.escape(compact_q)}.*", "$options": "i"}},
    ])
    limit = max(1, min(20, int(limit)))

    # 1) Γράφος έργου — projects του φορέα (LLM-resolved variants)
    from backend.core.authority.resolver import resolve_authority_variants

    variants = await resolve_authority_variants(q)
    project_q = ({"authorities": {"$in": variants}} if variants
                 else {"$or": name_or})
    projects_cursor = db["projects"].find(
        project_q,
    ).sort("last_seen", -1).limit(limit)
    projects = []
    async for p in projects_cursor:
        stages = p.get("stage_history") or []
        last_stage = stages[-1].get("stage") if stages else None
        next_stage = None
        if last_stage and last_stage != "tendered":
            next_stage = last_stage
        projects.append({
            "key": p.get("key"),
            "title": (p.get("canonical_title") or "")[:140],
            "stage": last_stage,
            "last_seen": p.get("last_seen"),
            "next_expected": next_stage,
            "tendered": any(s.get("stage") == "tendered" for s in stages),
        })

    # 2) Ιστορικό αγορών ΚΗΜΔΗΣ (συμβάσεις) — top CPV + ποσά
    contracts = await db["kimdis_contracts"].find(
        {"$or": name_or},
        {"objects": 1, "contract_budget": 1, "total_cost_without_vat": 1},
    ).limit(500).to_list(500)
    cpv_counts: dict[str, int] = {}
    amounts: list[float] = []
    for c in contracts:
        for o in (c.get("objects") or [])[:3]:
            for cpv in (o.get("cpvs") or [])[:2]:
                cpv6 = (str(cpv) or "")[:6]
                if cpv6:
                    cpv_counts[cpv6] = cpv_counts.get(cpv6, 0) + 1
        for k in ("contract_budget", "total_cost_without_vat"):
            v = c.get(k)
            if isinstance(v, (int, float)) and v > 0:
                amounts.append(float(v))
    top_cpvs = sorted(cpv_counts.items(), key=lambda kv: -kv[1])[:6]
    history = {
        "contracts_seen": len(contracts),
        "top_cpv6": [{"cpv": c, "count": n} for c, n in top_cpvs],
        "total_value_eur": round(sum(amounts), 2) if amounts else None,
        "with_amount": len(amounts),
    }

    # 3) Ενεργές προκηρύξεις του φορέα
    active_tenders = await db["tenders"].find(
        {"$or": name_or, "status": "active"},
        {"title": 1, "cpv_codes": 1, "deadline": 1},
    ).sort("deadline", 1).limit(limit).to_list(limit)
    tenders_out = [
        {"title": (t.get("title") or "")[:140],
         "cpv": (t.get("cpv_codes") or [])[:3],
         "deadline": t.get("deadline")}
        for t in active_tenders
    ]

    # 4) Περιοδικότητα/λήξεις για τον φορέα (recurrence views)
    recurring: list[dict[str, Any]] = []
    try:
        rec_cursor = db["bi_recurring_procurements"].find(
            {"$or": name_or}).sort("next_prediction", 1).limit(limit)
        async for r in rec_cursor:
            recurring.append({
                "cpv6": r.get("cpv6"),
                "next_prediction": r.get("next_prediction"),
                "appearances": r.get("appearances"),
                "cycle_years": r.get("cycle_years"),
                "avg_cost_eur": r.get("avg_cost_eur"),
                "top_contractors": (r.get("top_contractors") or [])[:3],
            })
    except Exception:  # noqa: BLE001 — το view μπορεί να μην έχει δημιουργηθεί ακόμα
        recurring = []

    return {
        "authority": authority_name,
        "projects_graph": projects,
        "projects_count": len(projects),
        "procurement_history": history,
        "active_tenders": tenders_out,
        "recurring": recurring,
        "note": (
            "Όλα τα παραπάνω από εσωτερικά δεδομένα (γράφος, ΚΗΜΔΗΣ, tenders). "
            "Ό,τι δεν υπάρχει, λέγεται ρητά — ποτέ εικασία."
        ),
    }


async def _t_lookup_diavgeia_awards(
    user_id: ObjectId,
    query: str,
    organization_id: str | None = None,
    limit: int = 10,
) -> dict[str, Any]:
    from backend.core.diavgeia.client import (
        aggregate_pricing,
        search_awards,
    )
    from backend.db.repositories import award_repo

    limit = max(1, min(30, int(limit)))
    cached = await award_repo.get_cached_search(query, organization_id, 0, limit, True)
    if cached:
        result = cached
    else:
        try:
            result = await search_awards(
                query, organization_id=organization_id, page=0, size=limit, award_only=True
            )
        except Exception as e:
            return {"error": f"Διαύγεια unavailable: {e}"}
        result["pricing"] = aggregate_pricing(result["decisions"])
        await award_repo.set_cached_search(query, organization_id, 0, limit, True, result)
        await award_repo.upsert_decisions(result["decisions"])

    # Compact projection for the LLM
    decisions = [
        {
            "ada": d.get("ada"),
            "subject": (d.get("subject") or "")[:200],
            "organization": d.get("organization_label"),
            "issue_date": d.get("issue_date").isoformat() if d.get("issue_date") else None,
            "amount_eur": d.get("amount_eur"),
            "contractor": d.get("contractor_name"),
            "url": d.get("url"),
        }
        for d in result.get("decisions", [])
    ]
    return {
        "query": query,
        "total": result.get("total"),
        "pricing": result.get("pricing"),
        "decisions": decisions,
        "note": (
            "Δεδομένα από δημόσιο API της Διαύγειας. Οι τιμές είναι ιστορικές "
            "κατακυρώσεις — να χρησιμοποιούνται ως αναφορά, όχι ως δέσμευση."
        ),
    }


# ── Dispatcher ─────────────────────────────────────────────────────────

ToolFn = Callable[..., Awaitable[dict[str, Any]]]


async def _t_build_opportunity_twin(user_id: ObjectId, tender_id: str) -> dict[str, Any]:
    """Opportunity Twin — σύνθεση BI views + καταλόγου + matches."""
    from backend.core.agent.opportunity_twin import build_opportunity_twin

    tid = _oid(tender_id)
    result = await build_opportunity_twin(user_id, tid)
    if "error" in result:
        return result
    # Serialize datetimes για JSON
    result = json.loads(json.dumps(result, default=str))
    result["note"] = (
        "Οι εκτιμήσεις είναι μοντελοποιημένα σενάρια με πηγή και n — ΟΧΙ "
        "βεβαιότητες. Παρουσίασε τα νούμερα ΜΕ την πηγή τους."
    )
    return result


async def _t_create_win_plan(
    user_id: ObjectId,
    title: str,
    actions: list[dict[str, Any]],
    tender_id: str | None = None,
    tender_title: str | None = None,
) -> dict[str, Any]:
    """Win Plan — πραγματικά actions στην DB."""
    from backend.core.agent.win_plan import create_win_plan

    tid = _oid(tender_id) if tender_id else None
    return await create_win_plan(
        user_id=user_id, title=title, actions=actions,
        tender_id=tid, tender_title=tender_title,
    )


async def _t_list_win_plans(user_id: ObjectId, include_done: bool = True) -> dict[str, Any]:
    from backend.core.agent.win_plan import list_win_plans

    return await list_win_plans(user_id, include_done=include_done)


async def _t_update_action_status(
    user_id: ObjectId, action_id: str, status: str
) -> dict[str, Any]:
    from backend.core.agent.win_plan import update_action_status

    return await update_action_status(user_id, action_id, status)


async def _t_list_future_opportunities(
    user_id: ObjectId, months: int = 12
) -> dict[str, Any]:
    from backend.core.agent.future_opportunities import list_future_opportunities

    result = await list_future_opportunities(user_id, months=months)
    return json.loads(json.dumps(result, default=str))


async def _t_simulate_win_scenarios(
    user_id: ObjectId,
    tender_id: str,
    price_discount_pct: float = 0.0,
    add_certification: bool = False,
    partner: bool = False,
    delivery_days: int | None = None,
) -> dict[str, Any]:
    from backend.core.agent.win_simulator import simulate_win_scenarios

    result = await simulate_win_scenarios(
        user_id, _oid(tender_id),
        price_discount_pct=price_discount_pct,
        add_certification=add_certification,
        partner=partner,
        delivery_days=delivery_days,
    )
    return json.loads(json.dumps(result, default=str))


async def _t_average_award_by_thematic(
    user_id: ObjectId, query: str
) -> dict[str, Any]:
    from backend.core.bi.award_pricing import average_awards_by_thematic

    return await average_awards_by_thematic(prefix=query)


async def _t_list_funding_calls(
    user_id: ObjectId, sector: str | None = None
) -> dict[str, Any]:
    from backend.core.crawler.funding_calls import list_funding_calls

    items = await list_funding_calls(sector=sector, limit=30)
    return {
        "items": json.loads(json.dumps(items, default=str)),
        "note": (
            "Προσκλήσεις χρηματοδότησης ΕΣΠΑ / Ελλάδα 2.0 από τη Διαύγεια — "
            "κάθε εύρημα με ΑΔΑ, URL και ταξινομημένους ICT κλάδους."
        ),
    }


async def _t_pre_tender_radar(
    user_id: ObjectId, sector: str | None = None
) -> dict[str, Any]:
    """Το πλήρες pre-tender ραντάρ — ίδιο scope με τη σελίδα /radar."""
    from backend.core.agent.future_opportunities import list_future_opportunities
    from backend.core.crawler.funding_calls import list_funding_calls
    from backend.core.crawler.pre_tender_signals import list_pre_tender_signals
    from backend.core.crawler.site_watch import list_site_watch
    from backend.core.crawler.ted_crawler import list_ted_notices
    from backend.core.crawler.ted_lead_time import compute_ted_lead_time
    from backend.db.repositories import catalog_profile_repo

    profile = await catalog_profile_repo.get_profile(user_id)
    roots = [str(r) for r in (profile.cpv_roots if profile else [])]

    ted = await list_ted_notices(limit=100)
    if roots:
        ted = [
            t for t in ted
            if (t.get("cpv_codes") or [])
            and any((c or "").startswith(r) for c in (t.get("cpv_codes") or []) for r in roots)
        ]
    if sector:
        ted = [t for t in ted if sector in (t.get("sectors") or [])]

    signals = await list_pre_tender_signals(limit=40)
    funding = await list_funding_calls(limit=40)
    if sector:
        signals = [s for s in signals if sector in (s.get("sectors") or [])]
        funding = [f for f in funding if sector in (f.get("sectors") or [])]
    future = await list_future_opportunities(user_id, months=12, limit=12)
    sites = await list_site_watch(limit=10)
    if sector:
        sites = [s for s in sites if sector in (s.get("sectors") or [])]
    lead_time = await compute_ted_lead_time()

    return json.loads(json.dumps({
        "ted": ted[:6],
        "signals": signals[:6],
        "funding": funding[:6],
        "future": future.get("items")[:6] or [],
        "sites": sites[:6],
        "lead_time": lead_time,
        "note": (
            "Το TED δημοσιεύει τις προκηρύξεις ΠΡΙΝ τα εθνικά portals "
            "(άρθρο 52 Οδηγίας 2014/24/ΕΕ) — early warning. Το lead_time "
            "είναι μετρημένο από ιστορικά ζεύγη TED→ΕΣΗΔΗΣ· αν n=0, πες το "
            "τίμια: «δεν έχουμε ακόμα μετρημένο δείγμα»."
        ),
    }, default=str))


async def _t_list_project_graph(
    user_id: ObjectId,
    stage: str | None = None,
    authority_name: str | None = None,
    limit: int = 30,
) -> dict[str, Any]:
    from backend.core.agent.project_graph import list_projects

    raw = await list_projects(limit=limit, stage=stage, authority_name=authority_name)
    items: list[dict[str, Any]] = []
    for p in raw.get("items") or []:
        from collections import Counter

        stage_counts = Counter(s.get("stage") for s in (p.get("stage_history") or []))
        contracts = p.get("contracts") or []
        items.append({
            "key": p.get("key"),
            "title": (p.get("canonical_title") or p.get("title") or "")[:140],
            "current_stage": p.get("current_stage") or (stage_counts.most_common(1)[0][0] if stage_counts else None),
            "stage_summary": ", ".join(f"{k}×{v}" for k, v in stage_counts.most_common(8)),
            "tendered": "tendered" in stage_counts,
            "last_seen": str(p.get("last_seen"))[:10] if p.get("last_seen") else None,
            "ada_count": len(p.get("ada_refs") or []),
            "adam_count": len(p.get("adam_refs") or []),
            "contracts_count": len(contracts),
            "authorities": (p.get("authorities") or [])[:3],
            "source_kinds": sorted({s.get("source") for s in (p.get("stage_history") or []) if s.get("source")}),
        })
    return {
        "items": items,
        "total": raw.get("total"),
        "note": "Συμπαγής όψη — για πλήρες χρονολόγιο ΕΝΟΣ έργου κάλεσε analyze_project με το key του.",
    }


async def _t_transition_stats(user_id: ObjectId) -> dict[str, Any]:
    from backend.core.agent.transitions import transition_stats

    return await transition_stats()


async def _t_publication_probability(user_id: ObjectId) -> dict[str, Any]:
    from backend.core.agent.transitions import publication_probability

    return await publication_probability()


async def _t_publication_forecast(user_id: ObjectId) -> dict[str, Any]:
    from backend.core.agent.transitions import forecast_publications

    return await forecast_publications()


async def _t_future_tender_twin(user_id: ObjectId, project_key: str) -> dict[str, Any]:
    from backend.core.agent.future_twin.service import generate_twin, get_twin

    twin = await get_twin(project_key)
    if not twin:
        await generate_twin(project_key)
        twin = await get_twin(project_key)
    if not twin:
        return {"error": f"twin {project_key} δεν μπόρεσε να παραχθεί"}
    return twin


async def _t_analyze_project(user_id: ObjectId, project_key: str) -> dict[str, Any]:
    """Ένα έργο του γράφου + ΟΛΑ όσα χρειάζεται ο πράκτορας για να το
    κάνει κατανοητό ΓΙΑ ΤΟΝ ΣΥΓΚΕΚΡΙΜΕΝΟ ΧΡΗΣΤΗ."""
    from backend.core.agent.transitions import publication_probability, transition_stats

    db = get_db()
    project = await db["projects"].find_one({"key": project_key})
    if not project:
        return {"error": f"Δεν βρέθηκε έργο με κλειδί {project_key} στον γράφο."}
    for s in project.get("stage_history") or []:
        if isinstance(s.get("date"), datetime):
            s["date"] = s["date"].isoformat()

    catalog = await db["catalogs"].find(
        {"user_id": user_id, "active": True, "deleted_at": None},
        {"sku": 1, "name": 1, "category": 1, "_id": 0},
    ).limit(12).to_list(12)

    matches = await db["matches"].find(
        {"user_id": user_id},
        {"tender_title": 1, "product_sku": 1, "score": 1, "user_status": 1, "_id": 0},
    ).sort("created_at", -1).limit(12).to_list(12)

    return json.loads(json.dumps({
        "project": {
            "key": project.get("key"),
            "title": project.get("canonical_title"),
            "authorities": project.get("authorities"),
            "mis_codes": project.get("mis_codes"),
            "ada_refs": project.get("ada_refs"),
            "adam_refs": project.get("adam_refs"),
            "proclamations": project.get("proclamations"),
            "current_stage": project.get("current_stage"),
            "stage_history": project.get("stage_history"),
        },
        "user_context": {
            "catalog_sample": catalog,
            "recent_matches": matches,
        },
        "transitions": (await transition_stats()).get("items") or [],
        "publication_probability": await publication_probability(),
        "instruction": (
            "Συνέθεσε για τον χρήστη: (1) ΤΙ είναι το έργο (μία πρόταση). "
            "(2) ΓΙΑΤΙ ΤΟΝ ΑΦΟΡΑ — ποια προϊόντα του καταλόγου του κολλάνε "
            "στο αντικείμενο (πραγματικά matches, όχι εικασίες)· αν δεν "
            "κολλάνε, πες το τίμια. (3) ΤΙ ΞΕΡΟΥΜΕ από τα δεδομένα (στάδια "
            "με ημερομηνίες) vs τι λείπει. (4) ΤΙ ΝΑ ΚΑΝΕΙ — 2-3 συγκεκριμένες "
            "κινήσεις. (5) ΠΟΤΕ αναμένεται προκήρυξη — ΜΟΝΟ αν η μετάβαση "
            "έχει n≥10· αλλιώς «δεν έχουμε ακόμα μετρημένο δείγμα». "
            "Κάθε αριθμός με την πηγή του."
        ),
    }, default=str))


async def _t_my_capabilities(user_id: ObjectId) -> dict[str, Any]:
    """Φ2.1 — το προφίλ ικανοτήτων του χρήστη (υπηρεσίες/certs/έργα/εταίροι)."""
    from types import SimpleNamespace

    from backend.api.capabilities import get_capabilities

    data = await get_capabilities(SimpleNamespace(id=user_id))
    return json.loads(json.dumps({
        "services": (data.get("services") or [])[:20],
        "certifications": (data.get("certifications") or [])[:30],
        "references": (data.get("references") or [])[:20],
        "partners": (data.get("partners") or [])[:20],
        "counts": {
            "services": len(data.get("services") or []),
            "certifications": len(data.get("certifications") or []),
            "references": len(data.get("references") or []),
            "partners": len(data.get("partners") or []),
        },
        "note": "Για να γίνει μια υπηρεσία matchable: /capabilities → «→ Κατάλογος».",
    }, default=str))


async def _t_list_service_matches(
    user_id: ObjectId,
    user_status: str | None = "new",
    min_score: float = 0.45,
    region: str | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    """Φ2.2 — matches που αφορούν υπηρεσίες (kind=service)."""
    matches, total = await match_repo.list_for_user(
        user_id,
        user_status=user_status or None,
        min_score=min_score,
        tender_id=None,
        limit=min(int(limit or 20), 100),
        skip=0,
        region=region,
        product_kind="service",
    )
    items = [{
        "match_id": str(m.get("_id")),
        "tender_id": str(m.get("tender_id")),
        "service": m.get("product_name"),
        "service_sku": m.get("product_sku"),
        "tender_title": m.get("tender_title"),
        "authority": m.get("tender_authority_name"),
        "region": m.get("tender_region"),
        "value_eur": m.get("tender_estimated_value_eur"),
        "deadline": m.get("tender_deadline"),
        "score": round(float(m.get("score") or 0), 3),
        "user_status": m.get("user_status"),
    } for m in matches[:int(limit or 20)]]
    return json.loads(json.dumps({"items": items, "total": total}, default=str))


async def _t_partner_suggestions(user_id: ObjectId, cpv: str | None = None) -> dict[str, Any]:
    """Φ2.4 — προτεινόμενοι εταίροι κοινοπραξίας από δίκτυο αναδόχων ΚΗΜΔΗΣ."""
    from types import SimpleNamespace

    from backend.api.capabilities import partner_suggestions

    return await partner_suggestions(cpv=cpv, user=SimpleNamespace(id=user_id))


async def _t_qualification_check(user_id: ObjectId, tender_id: str) -> dict[str, Any]:
    """Φ2.3 — qualification check για συγκεκριμένο διαγωνισμό."""
    from types import SimpleNamespace

    from fastapi import HTTPException

    from backend.api.capabilities import qualification

    try:
        return await qualification(tender_id=tender_id, user=SimpleNamespace(id=user_id))
    except HTTPException as exc:
        return {"error": exc.detail}


async def _t_search_project_documents(
    user_id: ObjectId,
    query: str,
    project_key: str,
    limit: int = 6,
) -> dict[str, Any]:
    """Pre-tender RAG: αναζήτηση στα έγγραφα ενός έργου (Διαύγεια, με ΑΔΑ)."""
    from backend.core.documents.project_docs import (
        search_project_documents as _search,
    )

    if not query or not query.strip() or not project_key:
        return {"error": "Χρειάζονται query και project_key."}
    chunks = await _search(project_key.strip(), query.strip(), limit=min(int(limit or 6), 12))
    return json.loads(json.dumps({"project_key": project_key, "chunks": chunks}, default=str))


async def _t_company_bi_snapshot(user_id: ObjectId) -> dict[str, Any]:
    """Company BI digest για το chat — funnel/pipeline/ΚΗΜΔΗΣ/Σύμβουλος."""
    from types import SimpleNamespace

    from backend.core.billing.plans import has_feature
    from backend.core.company_bi.service import funnel, pipeline

    db = get_db()
    user_doc = await db.users.find_one({"_id": user_id})
    if not user_doc:
        return {"error": "Ο χρήστης δεν βρέθηκε"}
    check = SimpleNamespace(plan=user_doc.get("plan"),
                            is_admin=bool(user_doc.get("is_admin")),
                            role=user_doc.get("role"))
    if not has_feature(check, "company_bi"):
        return {
            "available": False,
            "upgrade": "Το Company BI (και ο AI Σύμβουλος) διατίθεται από το πλάνο "
                       "Business. Σελίδα πλάνων: /pricing — ενεργοποίηση με κλειδί.",
        }

    matches = [m async for m in db["matches"].find(
        {"user_id": user_id, "product_deleted_at": None},
        {"user_status": 1, "score": 1, "created_at": 1, "user_feedback_at": 1,
         "tender_id": 1, "tender_deadline": 1},
    ).limit(3000)]
    f = funnel(matches)
    open_ids = [m.get("tender_id") for m in matches
                if m.get("user_status") in ("interested", "drafted") and m.get("tender_id")]
    values: dict[str, float] = {}
    if open_ids:
        async for t in db["tenders"].find(
                {"_id": {"$in": open_ids}}, {"estimated_value_eur": 1}):
            if t.get("estimated_value_eur"):
                values[str(t["_id"])] = float(t["estimated_value_eur"])
    p = pipeline(matches, values)

    out: dict[str, Any] = {
        "available": True,
        "funnel": f,
        "pipeline": {k: p.get(k) for k in (
            "open_count", "expected_value_eur", "submit_probability",
            "win_probability", "basis")},
        "page": "/company-bi",
    }
    from backend.core.company_bi.vat_flow import resolve_user_vat

    vat = await resolve_user_vat(
        db, SimpleNamespace(id=user_id, vat_number=user_doc.get("vat_number")))
    if vat:
        try:
            from backend.core.company_bi.awards import load_awards

            aw = await load_awards(db, vat)
            if aw.get("found"):
                out["kimdis"] = {
                    "total_contracts": aw["total_contracts"],
                    "total_value_eur": aw["total_value_eur"],
                    "by_year": aw.get("by_year", [])[-3:],
                    "top_cpvs": aw.get("top_cpvs", [])[:3],
                    "own_discount_avg": aw.get("own_discount_avg"),
                    "market_discount_p50": aw.get("market_p50"),
                    "top_authorities": aw.get("top_authorities", [])[:3],
                    "competitors": [
                        {"name": c["name"][:60], "contracts": c["contracts"]}
                        for c in (aw.get("competitors") or [])[:3]
                    ],
                    "renewals_next_12m": len(aw.get("renewals") or []),
                }
            else:
                out["kimdis"] = {"found": False, "reason": aw.get("reason")}
        except Exception as exc:  # noqa: BLE001
            out["kimdis"] = {"found": False, "error": str(exc)[:120]}
    else:
        out["kimdis"] = {"found": False, "reason": "no_vat",
                         "hint": "Συμπλήρωσε ΑΦΜ στις Ρυθμίσεις για ιστορικό νικών."}

    insights = await db["company_insights"].find_one({"user_id": user_id})
    if insights:
        out["consultant"] = {
            "generated_at": str(insights.get("generated_at")),
            "cards": (insights.get("cards") or [])[:4],
            "needs_data": (insights.get("needs_data") or [])[:3],
        }
    try:
        from backend.core.company_bi.snapshots import aggregate_portfolio, build_entries

        agg = aggregate_portfolio(await build_entries(
            db, SimpleNamespace(id=user_id, economics=user_doc.get("economics"))))
        out["portfolio"] = {k: agg.get(k) for k in (
            "open_count", "pipeline_value_eur", "expected_eur", "expected_gross_eur")}
    except Exception as exc:  # noqa: BLE001
        out["portfolio"] = {"error": str(exc)[:100]}
    out["capital_allocation_available"] = has_feature(check, "capital_allocation")
    return json.loads(json.dumps(out, default=str))


async def _t_my_plan(user_id: ObjectId) -> dict[str, Any]:
    """Πλάνο/όρια/χρήση — για ερωτήσεις συνδρομής στο chat."""
    from types import SimpleNamespace

    from backend.core.billing.plans import (
        effective_plan, features_for, get_plan, limits_for,
    )
    from backend.core.usage import get_month

    db = get_db()
    user_doc = await db.users.find_one({"_id": user_id})
    if not user_doc:
        return {"error": "Ο χρήστης δεν βρέθηκε"}
    user = SimpleNamespace(plan=user_doc.get("plan"),
                           is_admin=bool(user_doc.get("is_admin")),
                           role=user_doc.get("role"), id=user_id)
    plan_key = effective_plan(user)
    plan = get_plan(plan_key)
    return {
        "plan": plan_key,
        "label": plan["label"],
        "price_eur_month": plan["price_eur_month"],
        "price_label": ("Κατόπιν συνεννόησης"
                        if plan["price_eur_month"] is None
                        else f"{plan['price_eur_month']:,}€/μήνα"),
        "features": features_for(user),
        "limits": limits_for(user),
        "usage_this_month": await get_month(user_id),
        "page": "/pricing",
        "note": ("Η ενεργοποίηση/αναβάθμιση γίνεται με κλειδί κατόπιν αιτήματος "
                 "(τιμολόγιο) — όχι αυτόματα."),
    }


async def _t_company_lookup(user_id: ObjectId, afm: str | None = None,
                            name: str | None = None) -> dict[str, Any]:
    """ΓΕΜΗ Open Data — δημόσια στοιχεία εταιρείας (throttled/cached στο gemi).

    Το user_id δεν χρειάζεται (δημόσιο δεδομένο) — τηρείται το tool contract.
    """
    from backend.core.investsense import gemi

    afm = (afm or "").strip() or None
    name = (name or "").strip() or None
    if afm:
        doc = await gemi.get_company_by_afm(afm)
        if not doc:
            return {"found": False,
                    "note": f"Δεν βρέθηκε εταιρεία με ΑΦΜ {afm} στο ΓΕΜΗ."}
        return {"found": True, "company": gemi.normalize_company(doc)}
    if name and len(name) >= 3:
        results = await gemi.search_companies(name=name, limit=8)
        return {"found": bool(results),
                "results": [gemi.normalize_company(r) for r in results]}
    return {"found": False,
            "note": "Δώσε ΑΦΜ ή τουλάχιστον 3 χαρακτήρες επωνυμίας."}


async def _t_fdi_check(user_id: ObjectId, mode: str = "screening",
                       target_sector: str | None = None,
                       stake_pct: float | None = None,
                       investor_country: str | None = None,
                       investor_controlled_by_third_country: bool = False,
                       amount_eur: float | None = None,
                       equity_pct: float | None = None) -> dict[str, Any]:
    """FDI screening / Κίνητρα ΑΞΕ — deterministic pre-check (ν.5202/2025)."""
    from backend.core.investsense import fdi

    if mode == "incentives":
        return fdi.check_axe_incentives(
            sector_text=target_sector, amount_eur=amount_eur,
            equity_pct=equity_pct)
    return fdi.classify_fdi(
        target_sector=target_sector, stake_pct=stake_pct,
        investor_country=investor_country,
        investor_controlled_by_third_country=investor_controlled_by_third_country)


async def _t_sanctions_check(user_id: ObjectId, name: str,
                             threshold: int = 86) -> dict[str, Any]:
    """EU FISMA sanctions screening (AML/Big-5 compliance) — fuzzy matching."""
    from backend.core.investsense.sanctions import screen_name
    from backend.db.mongo import get_db

    matches = await screen_name(get_db(), name, limit=5, threshold=threshold)
    return {
        "query": name,
        "flagged": bool(matches),
        "matches": matches,
        "note": ("ΠΡΟΣΟΧΗ: πιθανό match στη λίστα EU FISMA — απαιτείται έλεγχος "
                 "ταυτότητας πριν από οποιαδήποτε συναλλαγή (structured "
                 "screening, ΟΧΙ νομική συμβουλή)." if matches else
                 "Δεν βρέθηκαν matches στη λίστα EU FISMA."),
    }


async def _resolve_advisor_org(user_id: ObjectId,
                               org_slug: str = "") -> tuple[dict | None, dict]:
    """Advisor org του χρήστη (guard για mandate δημιουργία μέσω chat)."""
    from backend.core.agent.context import chat_context
    from backend.db.repositories.organization_repo import list_orgs_for_user

    orgs = [o for o in await list_orgs_for_user(user_id)
            if o.get("edition") == "advisor"]
    current_org = (chat_context.get() or {}).get("org_id")
    if current_org is not None:
        current = next((o for o in orgs
                        if str(o.get("_id")) == str(current_org)), None)
        if current is None:
            return None, {"ok": False,
                          "note": "Το τρέχον Host org δεν είναι advisor org."}
        if org_slug and (current.get("slug") or "") != org_slug.strip().lower():
            return None, {"ok": False,
                          "note": "Το mandate πρέπει να δημιουργηθεί στο τρέχον org."}
        return current, {}
    if not orgs:
        return None, {"ok": False,
                      "note": ("Δεν ανήκεις σε οργανισμό InvestSense — η "
                               "δημιουργία mandate γίνεται από το portal του "
                               "οργανισμού σου.")}
    slug = (org_slug or "").strip().lower()
    if slug:
        org = next((o for o in orgs if (o.get("slug") or "") == slug), None)
        if org is None:
            return None, {"ok": False,
                          "note": (f"Δεν βρήκα org '{org_slug}'. Διαθέσιμα: "
                                   + ", ".join(str(o.get("slug")) for o in orgs))}
        return org, {}
    if len(orgs) > 1:
        return None, {"ok": False, "orgs": [o.get("slug") for o in orgs],
                      "note": "Ανήκεις σε πολλούς οργανισμούς — δώσε org_slug."}
    return orgs[0], {}


def _split_field(value: Any) -> list[str]:
    """'data center, ΑΠΕ' ή λίστα → καθαρή λίστα (dedup, max 10)."""
    if isinstance(value, str):
        items: list[Any] = value.split(",")
    elif isinstance(value, list):
        items = value
    else:
        return []
    out: list[str] = []
    for item in items:
        s = str(item or "").strip()
        if s and s not in out:
            out.append(s)
    return out[:10]


def _match_client(clients: list[dict[str, Any]],
                  name: str) -> dict[str, Any] | None:
    """Fuzzy match πελάτη (accent-insensitive, exact→contains)."""
    from backend.utils.greek_text import strip_accents

    needle = strip_accents((name or "").strip().lower())
    if not needle:
        return None
    norm = [(c, strip_accents(str(c.get("name") or "").lower()))
            for c in clients]
    for c, n in norm:
        if n == needle:
            return c
    for c, n in norm:
        if needle in n or (n and n in needle):
            return c
    return None


async def _t_create_mandate(user_id: ObjectId, title: str = "",
                            client_name: str = "", sectors: Any = None,
                            ticket_min_eur: float | None = None,
                            ticket_max_eur: float | None = None,
                            geographies: Any = None, notes: str = "",
                            org_slug: str = "",
                            confirm: bool = False) -> dict[str, Any]:
    """AI interview → InvestSense mandate. Preview → επιβεβαίωση → create."""
    from backend.core.investsense import service

    org, err = await _resolve_advisor_org(user_id, org_slug)
    if org is None:
        return err
    org_id = org.get("_id")

    title_clean = (title or "").strip()[:300]
    client_clean = (client_name or "").strip()[:200]
    need: list[str] = []
    if not title_clean:
        need.append("title — τίτλος της εντολής")
    if not client_clean:
        need.append("client_name — ο πελάτης της εντολής")
    if need:
        return {"ok": False, "need": need,
                "note": ("Συνέχισε τη συνέντευξη: ρώτησε τον χρήστη για τα "
                         "πεδία που λείπουν και κάλεσε ξανά το create_mandate.")}

    clients = await service.list_clients(org_id)
    match = _match_client(clients, client_clean)
    new_client = match is None

    preview = {
        "org": org.get("slug"),
        "title": title_clean,
        "client": (match or {}).get("name") if match
        else f"ΝΕΟΣ πελάτης: {client_clean}",
        "new_client": new_client,
        "sectors": _split_field(sectors),
        "ticket_eur": [ticket_min_eur, ticket_max_eur],
        "geographies": _split_field(geographies),
        "notes": (notes or "").strip()[:1000] or None,
    }

    if not confirm:
        return {"ok": True, "created": False, "preview": preview,
                "note": ("ΔΕΙΞΕ το preview στον χρήστη και ζήτα ΡΗΤΗ "
                         + ("επιβεβαίωση (θα δημιουργηθεί και ΝΕΟΣ πελάτης). "
                            if new_client else "επιβεβαίωση. ")
                         + "Μόνο αφού συμφωνήσει, κάλεσε ΞΑΝΑ το "
                           "create_mandate με confirm=true και τα ίδια πεδία.")}

    try:
        if match is None:
            match = await service.create_client(org_id, name=client_clean)
        doc = await service.create_mandate(
            org_id, client_id=match["_id"], title=title_clean,
            sectors=_split_field(sectors),
            ticket_min_eur=ticket_min_eur, ticket_max_eur=ticket_max_eur,
            geographies=_split_field(geographies),
            notes=(notes or "").strip() or None)
    except ValueError as exc:
        return {"ok": False, "note": f"Δεν δημιουργήθηκε: {exc}"}
    return {"ok": True, "created": True, "org": org.get("slug"),
            "mandate_id": str(doc.get("_id") or ""),
            "client_id": str(match.get("_id") or ""),
            "title": title_clean, "new_client": new_client,
            "note": ("Το mandate δημιουργήθηκε (status: draft) — είναι "
                     "διαθέσιμο στο InvestSense portal → Mandates.")}


async def _t_render_chart(user_id: ObjectId, kind: str = "bar",
                          title: str = "", labels: Any = None,
                          series: Any = None, code: str = "",
                          x_label: str = "", y_label: str = "") -> dict[str, Any]:
    """Σχεδιάζει γράφημα/διάγραμμα ροής στο chat (Chart.js / Mermaid στο UI).

    kind: bar | line | pie | doughnut | radar | flow (το flow θέλει ``code``).
    Για charts: ``labels`` (λίστα) + ``series`` [{name, values}].
    """
    if str(kind) == "flow":
        c = str(code or "").strip()
        if not c:
            return {"render": "flow", "error": "Λείπει το mermaid code."}
        return {"render": "flow", "code": c[:4000],
                "note": "Το διάγραμμα ροής σχεδιάστηκε στο chat."}
    kinds = {"bar", "line", "pie", "doughnut", "radar"}
    k = str(kind) if str(kind) in kinds else "bar"
    labs = [str(x)[:60] for x in (labels or [])][:30]
    ser: list[dict[str, Any]] = []
    for s in (series or [])[:6]:
        if not isinstance(s, dict):
            continue
        vals: list[float] = []
        for v in (s.get("values") or [])[:30]:
            try:
                vals.append(round(float(v), 3))
            except (TypeError, ValueError):
                vals.append(0.0)
        if vals:
            ser.append({"name": str(s.get("name") or "")[:60], "values": vals})
    if not labs or not ser:
        return {"render": "chart",
                "error": "Λείπουν labels/series — δώσε πραγματικά δεδομένα."}
    return {"render": "chart", "kind": k, "title": str(title or "")[:120],
            "labels": labs, "series": ser,
            "x_label": str(x_label or "")[:40], "y_label": str(y_label or "")[:40],
            "note": "Το γράφημα εμφανίζεται στο chat."}


async def _t_invest_companies(user_id: ObjectId, q: str = "",
                              limit: int = 10) -> dict[str, Any]:
    """Target Radar — αναζήτηση εταιρειών (ρόλοι/M&A/ποσά)."""
    from backend.core.investsense.companies import list_companies
    from backend.db.mongo import get_db

    docs = await list_companies(get_db(), q=q,
                                limit=min(max(1, int(limit)), 20))
    return {"query": q, "count": len(docs), "companies": [{
        "key": d.get("key"), "name": d.get("name"), "roles": d.get("roles"),
        "signals_count": d.get("signals_count"), "ma_count": d.get("ma_count"),
        "budget_eur": d.get("budget_eur"),
    } for d in docs]}


async def _t_invest_surety(user_id: ObjectId, q: str = "",
                           limit: int = 8) -> dict[str, Any]:
    """Surety Bridge — ευκαιρίες εγγυήσεων (αναθέσεις ≥300k → 5%)."""
    from backend.core.investsense.surety import list_surety
    from backend.db.mongo import get_db

    docs = await list_surety(get_db(), q=q, limit=min(max(1, int(limit)), 20))
    return {"query": q, "count": len(docs), "opportunities": [{
        "contractor": d.get("contractor"),
        "contractor_afm": d.get("contractor_afm"),
        "contracts_count": d.get("contracts_count"),
        "total_eur": d.get("total_eur"),
        "guarantee_eur": d.get("guarantee_eur"),
    } for d in docs],
        "disclaimer": "Εκτίμηση 5% ν.4412/2016 — ΟΧΙ ασφαλιστική προσφορά."}


async def _t_invest_company(user_id: ObjectId, key: str) -> dict[str, Any]:
    """Company 360 — πλήρες προφίλ εταιρείας από το index."""
    from backend.core.investsense.companies import get_company
    from backend.db.mongo import get_db

    doc = await get_company(get_db(), key or "")
    if doc is None:
        return {"found": False, "note": f"Δεν βρέθηκε εταιρεία για '{key}'."}
    doc.pop("_id", None)
    doc.pop("built_at", None)
    return {"found": True, "company": doc}


async def _t_invest_client_intel(user_id: ObjectId, vat: str = "",
                                 name: str = "") -> dict[str, Any]:
    """Τι ξέρουμε για πελάτη/εταιρεία — awards/signals/surety/mentions."""
    from backend.core.investsense.intel import client_intel
    from backend.db.mongo import get_db

    return await client_intel(get_db(), vat=(vat or None),
                              name=(name or None), use_llm=True)


async def _t_meaning(user_id: ObjectId, kind: str = "top",
                     chain_id: str = "", limit: int = 10) -> dict[str, Any]:
    """👁️ THE EYE — αλυσίδες exact-key + το 1-in-a-billion + αφήγηση."""
    from backend.core.investsense.meaning import (chain_to_mermaid,
                                                  company_chains,
                                                  narrate_chain_llm,
                                                  project_chains,
                                                  score_chains, top_meaning)
    from backend.db.mongo import get_db

    db = get_db()
    if kind == "narrate" and chain_id:
        chains = await project_chains(db) + await company_chains(db)
        scored = score_chains(chains)
        chain = next((c for c in scored if c.get("id") == chain_id), None)
        if chain is None:
            return {"error": f"Δεν βρέθηκε αλυσίδα {chain_id}"}
        return await narrate_chain_llm(chain)
    if kind == "chains":
        chains = await project_chains(db) + await company_chains(db)
        scored = score_chains(chains)
        items = [{
            "id": c.get("id"), "kind": c.get("kind"),
            "title": c.get("title"), "score": c.get("score"),
            "value_eur": c.get("value_eur"), "reasons": c.get("reasons"),
            "links": [f"{lk.get('type')}: {lk.get('label')}"
                      for lk in (c.get("links") or [])],
        } for c in scored[:max(1, min(int(limit or 10), 25))]]
        return {"count": len(scored), "chains": items,
                "hint": "narrate + chain_id για αφήγηση και flowchart"}
    out = await top_meaning(db)
    m = out.get("meaning")
    if m:
        flow = m.get("flow") or chain_to_mermaid(m)
        return {"render": "flow", "code": flow,
                "meaning": {k: v for k, v in m.items() if k != "flow"},
                "runners_up": out.get("runners_up"),
                "method": out.get("method"),
                "disclaimer": out.get("disclaimer")}
    return out


async def _t_kalchas_snapshot(user_id: ObjectId) -> dict[str, Any]:
    """Read-only graph snapshot for reports/findings/links/deadlines."""
    from backend.core.agent.knowledge import graph_snapshot
    from backend.db.mongo import get_db

    return await graph_snapshot(get_db(), user_id)


async def _t_system_manifest(
    user_id: ObjectId, section: str = "summary",
) -> dict[str, Any]:
    """Live manifest generated from pages, tools, plans and routes."""
    from backend.core.agent.manifest import system_manifest

    return system_manifest(section)


async def _t_canonical_links(
    user_id: ObjectId, kind: str, id: str, limit: int = 20,
) -> dict[str, Any]:
    """Read-only cross-module object links."""
    from backend.core.links.canonical import resolve_links
    from backend.db.mongo import get_db

    return await resolve_links(get_db(), kind, id, limit=limit)


async def _t_unified_graph(
    user_id: ObjectId,
    operation: str,
    entity: str | None = None,
    src: str | None = None,
    dst: str | None = None,
    company: str | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    """Read-only unified cross-graph evidence for Kalchas."""
    from types import SimpleNamespace

    from backend.config import get_settings
    from backend.core.graph.brief import build_org_brief
    from backend.core.graph.builder import graph_quality
    from backend.core.graph.model import load_active_model
    from backend.core.graph.outcomes import readiness
    from backend.core.graph.preview import build_preview, preview_allowed
    from backend.core.graph.query import fetch_edges, shortest_path
    from backend.core.graph.schema import authority_node, company_node
    from backend.core.tenancy import resolve_org_for_user
    from backend.db.mongo import get_db

    db = get_db()
    org = await resolve_org_for_user(None, user_id)
    org_id = (org or {}).get("_id")
    op = str(operation or "").strip().lower()
    try:
        n = max(1, min(int(limit or 100), 1000))
    except (TypeError, ValueError):
        n = 100

    if op == "quality":
        return await graph_quality(db, org_id=org_id)
    if op == "brief":
        if not org:
            return {"error": "org context required"}
        return await build_org_brief(db, org["_id"])
    if op == "entity":
        if not entity:
            return {"error": "entity required"}
        ent = str(entity).strip()
        if ":" not in ent:
            ent = company_node(ent) or authority_node(ent) or ent
        items = await fetch_edges(db, entity=ent, org_id=org_id,
                                  limit=min(n, 300))
        return {"entity": ent, "items": items, "count": len(items)}
    if op == "path":
        if not src or not dst:
            return {"error": "src and dst required"}
        return await shortest_path(db, src=src, dst=dst, max_hops=3,
                                   org_id=org_id)
    if op == "model":
        artifact = await load_active_model(db)
        settings = get_settings()
        user_doc = await db["users"].find_one(
            {"_id": user_id}, {"is_admin": 1}) or {}
        fake_user = SimpleNamespace(is_admin=bool(user_doc.get("is_admin")))
        if not artifact:
            return {"available": False, "predictions_enabled": False,
                    "preview_enabled": preview_allowed(settings, org, fake_user)}
        validation = artifact.get("validation") or {}
        segment = await db["graph_label_runs"].find_one(
            {"kind": "segment_validation"},
            {"period": 1, "overall": 1, "segments": 1},
            sort=[("created_at", -1)])
        segment_summary = None
        if segment:
            buckets = segment.get("segments") or {}
            failed = []
            total = 0
            for rows in buckets.values():
                for row in rows or []:
                    total += 1
                    if not (row.get("gate") or {}).get("passed"):
                        failed.append(row.get("name"))
            segment_summary = {
                "period": segment.get("period"),
                "overall_gate_passed": bool(
                    (segment.get("overall") or {}).get("gate", {}).get("passed")),
                "segments_checked": total,
                "segments_failed": len(failed),
                "example_failed": failed[:5],
            }
        return {
            "available": True,
            "version": artifact.get("version"),
            "status": artifact.get("status"),
            "production_ready": bool(artifact.get("production_ready")),
            "decision_mode": (validation.get("decision_mode")
                              or artifact.get("decision_mode")),
            "validation_period": validation.get("validation_period"),
            "validation_gate": validation.get("validation_gate"),
            "production_gate": validation.get("production_gate"),
            "predictions_enabled": bool(settings.graph_predictions_enabled
                                        and artifact.get("production_ready")),
            "preview_enabled": preview_allowed(settings, org, fake_user),
            "segment_validation": segment_summary,
        }
    if op == "outcomes":
        return await readiness(db)
    if op == "preview":
        if not company:
            return {"error": "company (ΑΦΜ) required"}
        user_doc = await db["users"].find_one(
            {"_id": user_id}, {"is_admin": 1}) or {}
        fake_user = SimpleNamespace(is_admin=bool(user_doc.get("is_admin")))
        if not preview_allowed(get_settings(), org, fake_user):
            return {"error": "Research Preview δεν είναι διαθέσιμο για αυτόν τον org."}
        return await build_preview(db, company, limit=min(n, 20))
    return {"error": "unknown operation"}


async def _t_open_graph(
    user_id: ObjectId,
    entity: str | None = None,
    mode: str = "explore",
    dst: str | None = None,
    max_hops: int = 3,
    lenses: list[str] | None = None,
) -> dict[str, Any]:
    """UI navigation action: open the full-screen Graph Workspace."""
    from backend.core.graph.schema import company_node
    from backend.db.mongo import get_db

    ent = str(entity or "").strip()
    if not ent:
        user = await get_db()["users"].find_one(
            {"_id": user_id}, {"vat_number": 1}) or {}
        ent = company_node(user.get("vat_number")) or ""
    try:
        hops = max(1, min(int(max_hops or 3), 4))
    except (TypeError, ValueError):
        hops = 3
    action = {
        "type": "open_graph",
        "entity": ent,
        "mode": mode if mode in ("explore", "path", "matches") else "explore",
        "dst": str(dst or "") or None,
        "max_hops": hops,
        "lenses": lenses or ["verified"],
    }
    return {"ui_action": action,
            "message": "Ανοίγω το Graph Workspace με τον ίδιο Κάλχα."}


async def _t_open_tender(user_id: ObjectId, query: str) -> dict[str, Any]:
    """UI navigation action: resolve a tender and open its match/node."""
    from backend.core.graph.tender_resolve import resolve_tender

    text = str(query or "").strip()
    if not text:
        return {"error": "Χρειάζεται τίτλος ή κωδικός διαγωνισμού."}
    result = await resolve_tender(user_id, text)
    if not result.get("found"):
        return {
            "error": "Δεν βρήκα διαγωνισμό με αυτόν τον τίτλο/κωδικό.",
            "query": text,
        }
    action = {
        "type": "open_tender",
        "query": text,
        "match_id": result.get("match_id"),
        "tender_id": result.get("tender_id"),
        "title": result.get("title"),
        "authority": result.get("authority"),
    }
    return {"ui_action": action, "resolved": result,
            "message": "Ανοίγω τον διαγωνισμό στον γράφο."}


async def _t_invest_financials(user_id: ObjectId, afm: str) -> dict[str, Any]:
    """Οικονομικές καταστάσεις ΓΕΜΗ — extraction + deterministic ratios."""
    from backend.core.investsense.financials import analyze_company_financials
    from backend.db.mongo import get_db

    afm = str(afm or "").strip()
    if len(afm) != 9:
        return {"error": "Χρειάζεται 9ψήφιο ΑΦΜ."}
    return await analyze_company_financials(get_db(), afm)


async def _t_invest_spikes(user_id: ObjectId) -> dict[str, Any]:
    """📈 Spike detection — deterministic μηχανή (port από Αίολο keyword_spikes)."""
    from backend.core.investsense.spikes import detect_spikes
    from backend.db.mongo import get_db

    from backend.core.investsense.spikes import spikes_themes_llm

    out = await detect_spikes(get_db())
    themes = await spikes_themes_llm(out)
    return {
        "themes": themes or [],
        "spikes": out.get("spikes"),
        "trending": (out.get("trending") or [])[:10],
        "window_days": out.get("window_days"),
        "baseline_days": out.get("baseline_days"),
        "note": out.get("note"),
    }


async def _org_id_for(user_id: ObjectId):
    """Current chat Host org, falling back to the first membership."""
    from backend.core.agent.context import chat_context
    from backend.db.repositories import organization_repo

    org_id = (chat_context.get() or {}).get("org_id")
    if org_id is not None:
        return org_id
    orgs = await organization_repo.list_orgs_for_user(user_id)
    return orgs[0]["_id"] if orgs else None


async def _t_remember(user_id: ObjectId, text: str = "",
                      kind: str = "note", company_name: str = "") -> dict[str, Any]:
    """🧠 Μόνιμη μνήμη — αποθήκευση."""
    from backend.core.investsense.memory import add_memory
    from backend.db.mongo import get_db

    org_id = await _org_id_for(user_id)
    if org_id is None:
        return {"error": "Δεν βρέθηκε οργανισμός για τον χρήστη."}
    doc = await add_memory(get_db(), org_id, text, kind=kind,
                           user_id=user_id, company_name=company_name)
    if doc is None:
        return {"error": "Κενή σημείωση."}
    return {"stored": True, "kind": doc.get("kind"),
            "message": "Αποθηκεύτηκε στη μόνιμη μνήμη — θα τη θυμάμαι!"}


async def _t_recall(user_id: ObjectId, query: str = "") -> dict[str, Any]:
    """🧠 Μόνιμη μνήμη — ανάκληση."""
    from backend.core.investsense.memory import list_memories
    from backend.db.mongo import get_db

    org_id = await _org_id_for(user_id)
    if org_id is None:
        return {"error": "Δεν βρέθηκε οργανισμός για τον χρήστη."}
    items = await list_memories(get_db(), org_id, q=query, limit=20)
    return {
        "count": len(items),
        "memories": [{"text": m.get("text"), "kind": m.get("kind"),
                      "company_name": m.get("company_name"),
                      "created_at": str(m.get("created_at"))[:10]}
                     for m in items],
    }


async def _t_xa_market_moves(user_id: ObjectId,
                             limit: int = 5) -> dict[str, Any]:
    """📈 ΧΑΑ: τι κινήθηκε (|z|>=2) + ΓΙΑΤΙ (explained, cached!)."""
    from backend.core.market.explained import explain_move
    from backend.db.mongo import get_db

    db = get_db()
    quotes = await db.market_quotes.find(
        {"z20": {"$ne": None}},
        {"_id": 0, "ticker": 1, "afm": 1, "name": 1, "last_close": 1,
         "pct_1d": 1, "pct_5d": 1, "z20": 1, "last_date": 1},
    ).to_list(500)
    movers = sorted(
        (q for q in quotes
         if q.get("z20") is not None),
        key=lambda q: -abs(float(q["z20"])))[:max(1, min(int(limit), 10))]
    out: list[dict[str, Any]] = []
    for q in movers:
        try:
            ex = await explain_move(db, str(q.get("afm")))
        except Exception:  # noqa: BLE001
            ex = {}
        out.append({
            "ticker": q.get("ticker"), "name": q.get("name"),
            "afm": q.get("afm"), "close": q.get("last_close"),
            "pct_1d": q.get("pct_1d"), "pct_5d": q.get("pct_5d"),
            "z20": q.get("z20"), "last_date": q.get("last_date"),
            "explained": str(ex.get("narrative")
                             or ex.get("reason") or "")[:600],
            "available": bool(ex.get("available")),
        })
    return {"items": out, "n": len(out),
            "note": ("z = απόκλιση vs 20ημ. Explained = πιθανές συνδέσεις "
                     "με citations. ΟΧΙ πρόβλεψη / ΟΧΙ επενδυτική συμβουλή.")}


async def _t_xa_announcements(user_id: ObjectId,
                               limit: int = 10) -> dict[str, Any]:
    """🏛 Τελευταίες ανακοινώσεις ΧΑΑ (Euronext)."""
    from backend.db.mongo import get_db

    db = get_db()
    n = max(1, min(int(limit), 30))
    items = await db.invest_signals.find(
        {"source": "xa_announcements"},
        {"_id": 0, "title": 1, "authority": 1, "signal_type": 1,
         "observed_at": 1, "source_url": 1},
    ).sort("observed_at", -1).limit(n).to_list(n)
    for it in items:
        it["observed_at"] = str(it.get("observed_at"))[:10]
    return {"items": items, "n": len(items)}


async def _t_early_warnings(user_id: ObjectId) -> dict[str, Any]:
    """📌 Early warnings ημέρας + Brier (πριν την κίνηση!)."""
    from datetime import datetime, timezone

    from backend.core.market.early_warning import prediction_stats
    from backend.db.mongo import get_db

    db = get_db()
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    doc = await db.market_early_warnings.find_one(
        {"date": day}, {"_id": 0}) or {}
    stats = await prediction_stats(db)
    return {"date": day, "items": (doc.get("items") or [])[:10],
            "brier": {"n": stats["resolved"],
                      "mean": stats["mean_brier"]},
            "note": ("Γεγονότα 3ημ χωρίς κίνηση τιμής ακόμα — "
                     "ΔΕΝ είναι πρόβλεψη.")}

async def _t_invest_telegram(user_id: ObjectId) -> dict[str, Any]:
    """📱 Telegram Sense — τελευταία σήματα από δημόσια κανάλια."""
    from backend.core.investsense.telegram_sense import \
        recent_telegram_signals
    from backend.db.mongo import get_db

    items = await recent_telegram_signals(get_db(), limit=12)
    return {"count": len(items), "signals": items,
            "note": "Δημόσια κανάλια (t.me/s) — κανάλια ορίζονται από τον οργανισμό."}


async def _t_invest_cyber(user_id: ObjectId,
                           gr_only: bool = False) -> dict[str, Any]:
    """🛡️ Cyber Watchtower — OTX threat intel."""
    from backend.core.investsense.cyber import recent_cyber_signals
    from backend.db.mongo import get_db

    items = await recent_cyber_signals(get_db(), limit=10,
                                       gr_only=bool(gr_only))
    return {"count": len(items), "signals": items,
            "note": "OTX (AlienVault) subscribed pulses — threat intel."}


async def _t_b2g_ontology(user_id: ObjectId, text: str = "") -> dict[str, Any]:
    """🧠 B2G Ontology — ορολογία δημοσίου → έννοιες."""
    from backend.core.investsense.ontology import resolve_text
    from backend.db.mongo import get_db

    if not str(text or "").strip():
        return {"error": "Χρειάζεται κείμενο προς ανάλυση."}
    items = await resolve_text(get_db(), text)
    return {
        "count": len(items),
        "concepts": items,
        "note": ("Έννοιες της B2G οντολογίας (ορολογία δημοσίων φορέων → "
                 "ικανότητες)."),
    }


async def _t_invest_factors(user_id: ObjectId, company_key: str = "",
                              energy: float | None = None,
                              government: float | None = None,
                              rates: float | None = None,
                              cyber: float | None = None) -> dict[str, Any]:
    """🧪 Factor exposures + stress (Aladdin DNA!)."""
    from backend.core.investsense.companies import get_company
    from backend.core.investsense.factors import (company_factor_profile,
                                                  company_stress)
    from backend.db.mongo import get_db

    db = get_db()
    if not company_key or await get_company(db, company_key) is None:
        return {"error": "Δώσε έγκυρο company_key (δες invest_companies)."}
    profile = await company_factor_profile(db, company_key)
    shocks: dict[str, float] = {}
    for k, v in (("energy", energy), ("government", government),
                 ("rates", rates), ("cyber", cyber)):
        if v is not None:
            shocks[k] = float(v)
    out: dict[str, Any] = {"profile": profile}
    if shocks:
        out["stress"] = await company_stress(db, company_key, shocks)
    return out


async def _t_invest_propagation(user_id: ObjectId,
                                    contractor: str = "") -> dict[str, Any]:
    """🧪 Shock propagation + hidden concentration."""
    from backend.core.investsense.propagation import (hidden_concentration,
                                                      propagate_shock)
    from backend.db.mongo import get_db

    db = get_db()
    if str(contractor or "").strip():
        out = await propagate_shock(db, contractor)
        return out or {"error": "Δεν βρέθηκαν συμβάσεις για αυτόν τον ανάδοχο."}
    return await hidden_concentration(db)


async def _t_invest_entity(user_id: ObjectId,
                                  company_key: str = "") -> dict[str, Any]:
    """🧠 Entity 360 — ένα object με τα πάντα."""
    from backend.core.investsense.companies import get_company
    from backend.core.investsense.entity import build_entity_cached
    from backend.db.mongo import get_db

    db = get_db()
    key = str(company_key or "").strip()
    if not key or await get_company(db, key) is None:
        return {"error": "Δώσε έγκυρο company_key (δες invest_companies)."}
    out = await build_entity_cached(db, key)
    return out or {"error": "Δεν βρέθηκε."}


async def _t_invest_portfolio(user_id: ObjectId) -> dict[str, Any]:
    """📊 Portfolio — risk-adjusted pursuits!"""
    from backend.core.investsense.portfolio import portfolio_view
    from backend.db.mongo import get_db

    return await portfolio_view(get_db(), user_id)


async def _t_invest_case(user_id: ObjectId, concept: str = "") -> dict[str, Any]:
    """📁 Case — η ενιαία εικόνα μιας υπόθεσης (advisor context only!)."""
    from backend.core.agent.context import chat_context
    from backend.core.investsense.case import build_case
    from backend.db.mongo import get_db

    _ctx = chat_context.get() or {}
    if _ctx.get("mode") not in ("advisor", "fundsense"):
        return {
            "available": False,
            "reason": ("Το invest_case είναι διαθέσιμο μόνο σε Invest/Risk "
                       "context — στο TenderSense μιλάς για supplier."),
            "active_context": _ctx.get("label"),
        }

    c = str(concept or "").strip()
    if not c:
        return {"error": "Δώσε concept (π.χ. cybersecurity, data_center, pv!)."}
    return await build_case(get_db(), concept=c)


def render_card_spec(*, title: str, subtitle: str = "",
                      badge_label: str = "", badge_tone: str = "slate",
                      metrics: list[dict[str, str]] | None = None,
                      bullets: list[str] | None = None,
                      footer: str = "") -> dict[str, Any]:
    """Pure: validated card spec (testable!) — caps για ασφάλεια."""
    tone = badge_tone if badge_tone in ("green", "amber", "red", "slate") \
        else "slate"
    clean_metrics = []
    for m in (metrics or [])[:6]:
        if not isinstance(m, dict):
            continue
        label = str(m.get("label") or "").strip()[:40]
        value = str(m.get("value") or "").strip()[:40]
        if label and value:
            clean_metrics.append({"label": label, "value": value})
    clean_bullets = [str(b).strip()[:200] for b in (bullets or [])[:8]
                     if str(b).strip()]
    return {
        "render": "card",
        "title": str(title or "").strip()[:90],
        "subtitle": str(subtitle or "").strip()[:140],
        "badge": ({"label": str(badge_label).strip()[:40], "tone": tone}
                  if str(badge_label or "").strip() else None),
        "metrics": clean_metrics,
        "bullets": clean_bullets,
        "footer": str(footer or "").strip()[:140],
    }


async def _t_render_card(user_id: ObjectId, title: str = "", **kwargs: Any) \
        -> dict[str, Any]:
    """🃏 Κάρτα στο chat — visual summary (validated!)."""
    if not str(title or "").strip():
        return {"error": "Χρειάζεται title."}
    return render_card_spec(title=title, **kwargs)



async def _t_simulate_bid(user_id: ObjectId, value_eur: Any = None,
                            cpv: Any = None, players: Any = None,
                            discount_pct: Any = None,
                            your_price_eur: Any = None, cost_pct: Any = None,
                            bid_cost_eur: Any = None) -> dict[str, Any]:
    """🎲 Ο ΣΥΝΟΜΗΤΗΣ: υποθέσεις → P(win)/EV/σενάρια!"""
    from types import SimpleNamespace

    from backend.api.simulate import BidSimRequest, simulate_bid

    try:
        req = BidSimRequest(
            value_eur=float(value_eur or 0), cpv=str(cpv) if cpv else None,
            players=int(players) if players else None,
            discount_pct=float(discount_pct) if discount_pct is not None else None,
            your_price_eur=float(your_price_eur) if your_price_eur else None,
            cost_pct=float(cost_pct) if cost_pct is not None else 70.0,
            bid_cost_eur=float(bid_cost_eur or 0))
    except Exception as e:  # noqa: BLE001
        return {"error": f"Χρειάζεται value_eur > 0. ({e})"}
    return await simulate_bid(req, user=SimpleNamespace(id=user_id))


async def _t_market_intel(user_id: ObjectId, cpv: str = "",
                           org: str = "") -> dict[str, Any]:
    """🏆 Ποιοι παίζουν/κερδίζουν (Διαύγεια markets!)."""
    from backend.db.mongo import get_db

    db = get_db()
    out: dict[str, Any] = {}
    if cpv:
        fam = "".join(ch for ch in cpv if ch.isdigit())[:2]
        doc = await db["intel_market"].find_one({"_id": f"cpv:{fam}"})
        if doc:
            doc.pop("_id", None)
            out["market"] = doc
    if org:
        doc = await db["intel_market"].find_one({"_id": f"org:{org}"})
        if doc:
            doc.pop("_id", None)
            out["org"] = doc
    if not out:
        rows = await db["intel_market"].find(
            {"kind": "cpv_family"},
            {"cpv_prefix": 1, "awards_n": 1, "total_eur": 1, "orgs_n": 1}
        ).sort("total_eur", -1).limit(20).to_list(20)
        out["markets"] = [{"prefix": r.get("cpv_prefix"),
                           "awards_n": r.get("awards_n"),
                           "total_eur": r.get("total_eur"),
                           "orgs_n": r.get("orgs_n")} for r in rows]
    disc = await db["intel_market"].find_one({"_id": "discounts:overall"})
    if disc:
        out["discounts"] = {k: v for k, v in disc.items() if k != "_id"}
    return out


async def _t_my_projects(user_id: ObjectId) -> dict[str, Any]:
    """🏗️ Τα έργα (budget vs πραγματικό!)."""
    from types import SimpleNamespace

    from backend.api.margin import list_projects

    return await list_projects(user=SimpleNamespace(id=user_id))


async def _t_add_project(user_id: ObjectId, name: str = "",
                         budget_eur: Any = None) -> dict[str, Any]:
    """🏗️ Νέο έργο."""
    from types import SimpleNamespace

    from backend.api.margin import create_project

    try:
        return await create_project(
            payload={"name": name, "budget_eur": budget_eur},
            user=SimpleNamespace(id=user_id))
    except Exception as e:  # noqa: BLE001
        return {"error": str(getattr(e, "detail", e))[:200]}


async def _t_log_timesheet(user_id: ObjectId,
                           entries: Any = None) -> dict[str, Any]:
    """⏱️ Οι ώρες σε ποσοστά."""
    from types import SimpleNamespace

    from backend.api.margin import save_timesheet

    try:
        return await save_timesheet(
            payload={"entries": entries or []},
            user=SimpleNamespace(id=user_id))
    except Exception as e:  # noqa: BLE001
        return {"error": str(getattr(e, "detail", e))[:200]}


async def _t_log_scope_change(user_id: ObjectId, project: str = "",
                              description: str = "",
                              estimated_eur: Any = None) -> dict[str, Any]:
    """🚩 Εκτός σύμβασης."""
    from types import SimpleNamespace

    from backend.api.margin import add_change

    try:
        return await add_change(
            payload={"project": project, "description": description,
                     "estimated_eur": estimated_eur},
            user=SimpleNamespace(id=user_id))
    except Exception as e:  # noqa: BLE001
        return {"error": str(getattr(e, "detail", e))[:200]}


async def _t_margin_summary(user_id: ObjectId) -> dict[str, Any]:
    """🧾 Κόστη + μεταβολές τιμών."""
    from types import SimpleNamespace

    from backend.api.margin import margin_summary

    return await margin_summary(user=SimpleNamespace(id=user_id))


async def _t_company_profile(user_id: ObjectId) -> dict[str, Any]:
    """🏢 Εταιρικό προφίλ: ΑΦΜ, ΓΕΜΗ, discovered card, δηλωμένα."""
    from types import SimpleNamespace

    from backend.core.company_bi.discovery import get_card
    from backend.core.company_bi.vat_flow import resolve_user_vat
    from backend.db.mongo import get_db

    db = get_db()
    doc = await db["users"].find_one(
        {"_id": user_id}, {"vat_number": 1, "company_name": 1}) or {}
    stub = SimpleNamespace(id=user_id, vat_number=doc.get("vat_number"))
    vat = await resolve_user_vat(db, stub)
    card = await get_card(db, vat) if vat else {"found": False}
    caps = await db["company_capabilities"].find_one(
        {"user_id": user_id}) or {}
    return {
        "company_name": doc.get("company_name"),
        "afm": vat,
        "card": card if card.get("found") else None,
        "declared": {
            "certifications": [
                c.get("name") for c in (caps.get("certifications") or [])
            ][:10],
            "references_count": len(caps.get("references") or []),
            "services_count": len(caps.get("services") or []),
        },
        "rule": (
            "Το card (web+ΓΕΜΗ) ≠ δηλώσεις. Αν το card δείχνει στοιχείο που "
            "ΔΕΝ είναι στα declared (π.χ. ISO, τζίρος, έργα) → ΟΧΙ NO-BID: "
            "«blocker πλασματικός — ανέβασέ το στο /capabilities ή /knowledge»."
        ),
    }


async def _t_anomalies(user_id: ObjectId,
                       days: int = 400) -> dict[str, Any]:
    """🚨 Ασυνήθιστες αναθέσεις (flags + IsolationForest)."""
    from backend.core.ml.anomaly import scan_anomalies
    from backend.db.mongo import get_db

    try:
        out = await scan_anomalies(get_db(), days=int(days or 400), limit=10)
        return out
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)[:200]}


async def _t_darkroom(user_id: ObjectId, query: str = "",
                      limit: int = 10) -> dict[str, Any]:
    """🕵️ Dark Room — isolated clearnet OSINT (linked + GR signals)."""
    import re as _re

    from backend.db.mongo import get_db

    try:
        db = get_db()

        # 🔒 TENANT: ΜΟΝΟ επεξεργασμένα reports! (raw = operator/admin!)
        user_doc = await db["users"].find_one(
            {"_id": user_id}, {"is_admin": 1})
        if not bool((user_doc or {}).get("is_admin")):
            syms = []
            cursor = db["dark_whisper_syntheses"].find(
                {}, {"_id": 0}).sort("created_at", -1).limit(5)
            async for d in cursor:
                syms.append({
                    "headline": (d.get("hypothesis") or "")[:400],
                    "verdict": d.get("verdict"),
                    "confidence": d.get("confidence"),
                    "created_at": d.get("created_at"),
                })
            return {
                "reports": syms,
                "note": ("Reports ανάλυσης από δημόσιες/θεσμικές πηγές — "
                         "πάντα «προς διερεύνηση» με πηγή, ΠΟΤΕ "
                         "επιβεβαιωμένα!"),
            }

        lim = max(1, min(int(limit or 10), 25))
        pool_total = await db["dark_signals_raw"].count_documents({})
        gr_n = await db["dark_signals_raw"].count_documents(
            {"gr_relevant": True})
        linked_n = await db["dark_signals_raw"].count_documents(
            {"linked_entities.0": {"$exists": True}})

        q: dict[str, Any] = {
            "$or": [{"linked_entities.0": {"$exists": True}},
                    {"gr_relevant": True},
                    {"triage_result.themes.0": {"$exists": True}}]}
        if query:
            q["text"] = {"$regex": _re.escape(query[:60]), "$options": "i"}

        items = []
        cursor = db["dark_signals_raw"].find(q).sort(
            "collected_at", -1).limit(lim)
        async for d in cursor:
            tr = d.get("triage_result") or {}
            items.append({
                "summary": (d.get("sanitized_summary")
                            or (d.get("text") or "")[:200]),
                "source": d.get("channel_name") or d.get("source_type"),
                "collected_at": d.get("collected_at"),
                "entities": [e.get("name") for e in
                             (d.get("linked_entities") or [])][:5],
                "themes": (tr.get("themes") or d.get("themes") or []),
                "gr": bool(d.get("gr_relevant")),
                "verdict": tr.get("verdict"),
            })

        syntheses = []
        cursor = db["dark_whisper_syntheses"].find(
            {}, {"_id": 0}).sort("created_at", -1).limit(3)
        async for d in cursor:
            syntheses.append({
                "headline": (d.get("hypothesis") or "")[:160],
                "verdict": d.get("verdict"),
                "confidence": d.get("confidence"),
            })

        return {
            "pool_total": pool_total,
            "gr_relevant": gr_n,
            "linked_to_graph": linked_n,
            "items": items,
            "syntheses": syntheses,
            "isolation_note": ("ISOLATED dirty pool — ΠΟΤΕ ως επιβεβαιωμένα! "
                               "Πάντα «προς διερεύνηση» + πηγή!"),
        }
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)[:200]}


async def _t_research(user_id: ObjectId, query: str = "",
                      limit: int = 8) -> dict[str, Any]:
    """🔬 Research Oracle — ακαδημαϊκή αναζήτηση (arXiv + OpenAlex)."""
    from backend.core.investsense.cross_domain import research_topic

    try:
        return await research_topic(
            query, limit=max(1, min(int(limit or 8), 12)))
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)[:200]}


async def _t_tender_intel(user_id: ObjectId, tender_id: str = "",
                          name: str = "") -> dict[str, Any]:
    """🔎 Ο ΣΥΝΔΕΤΗΡΑΣ — τι ξέρουμε για έργο/φορέα (verified!)."""
    from backend.core.investsense.tender_intel import tender_intelligence
    from backend.db.mongo import get_db

    try:
        if not tender_id and not name:
            return {"error": "Δώσε tender_id ή name."}
        return await tender_intelligence(
            get_db(), tender_id=str(tender_id or "")[:40],
            names=[name] if name else None, limit=6)
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)[:200]}


async def _t_invest_decisions(user_id: ObjectId,
                                  kind: str = "list") -> dict[str, Any]:
    """🧠 Decision Objects — λίστα/analytics!"""
    from backend.core.investsense.decisions import (decision_analytics,
                                                    list_decisions)
    from backend.db.mongo import get_db

    db = get_db()
    org_id = await _org_id_for(user_id)
    if kind == "analytics":
        items = await list_decisions(db, org_id=org_id, user_id=user_id,
                                     limit=200)
        from backend.core.investsense.decisions import analytics_from
        return analytics_from(items)
    items = await list_decisions(db, org_id=org_id, user_id=user_id, limit=25)
    return {"count": len(items), "decisions": items}


async def _t_ontology_object(user_id: ObjectId,
                                   type_name: str = "",
                                   object_id: str = "") -> dict[str, Any]:
    """🧠 Ontology object + relations!"""
    from backend.core.investsense.registry import (object_links,
                                                   resolve_object)
    from backend.db.mongo import get_db

    db = get_db()
    org_id = await _org_id_for(user_id)
    obj = await resolve_object(db, type_name, object_id, org_id=org_id)
    if obj is None:
        return {"error": f"Άγνωστο object: {type_name}:{object_id}",
                "hint": "Company/Tender/Award/etc — δες /api/investsense/"
                        "ontology/objects!"}
    links = await object_links(db, type_name, object_id)
    obj["relations"] = (links or {}).get("relations") or []
    return obj


_TOOL_REGISTRY: dict[str, ToolFn] = {
    "search_authority": _t_search_authority,
    "company_lookup": _t_company_lookup,
    "fdi_check": _t_fdi_check,
    "sanctions_check": _t_sanctions_check,
    "create_mandate": _t_create_mandate,
    "render_chart": _t_render_chart,
    "render_card": _t_render_card,
    "invest_companies": _t_invest_companies,
    "invest_surety": _t_invest_surety,
    "invest_company": _t_invest_company,
    "invest_client_intel": _t_invest_client_intel,
    "invest_financials": _t_invest_financials,
    "meaning": _t_meaning,
    "kalchas_snapshot": _t_kalchas_snapshot,
    "system_manifest": _t_system_manifest,
    "canonical_links": _t_canonical_links,
    "unified_graph": _t_unified_graph,
    "open_graph": _t_open_graph,
    "open_tender": _t_open_tender,
    "remember": _t_remember,
    "recall": _t_recall,
    "invest_spikes": _t_invest_spikes,
    "xa_market_moves": _t_xa_market_moves,
    "xa_announcements": _t_xa_announcements,
    "early_warnings": _t_early_warnings,
    "invest_telegram": _t_invest_telegram,
    "invest_cyber": _t_invest_cyber,
    "b2g_ontology": _t_b2g_ontology,
    "invest_factors": _t_invest_factors,
    "invest_propagation": _t_invest_propagation,
    "invest_entity": _t_invest_entity,
    "invest_portfolio": _t_invest_portfolio,
    "invest_decisions": _t_invest_decisions,
    "ontology_object": _t_ontology_object,
    "market_intel": _t_market_intel,
    "simulate_bid": _t_simulate_bid,
    "my_projects": _t_my_projects,
    "add_project": _t_add_project,
    "log_timesheet": _t_log_timesheet,
    "log_scope_change": _t_log_scope_change,
    "margin_summary": _t_margin_summary,
    "company_profile": _t_company_profile,
    "anomalies": _t_anomalies,
    "darkroom": _t_darkroom,
    "research": _t_research,
    "tender_intel": _t_tender_intel,
    "invest_case": _t_invest_case,
    "list_my_matches": _t_list_my_matches,
    "search_my_catalog": _t_search_my_catalog,
    "list_my_catalog": _t_list_my_catalog,
    "list_product_knowledge": _t_list_product_knowledge,
    "list_opportunities": _t_list_opportunities,
    "search_tenders": _t_search_tenders,
    "lookup_tender": _t_lookup_tender,
    "summarize_tender": _t_summarize_tender,
    "search_tender_documents": _t_search_tender_documents,
    "contract_expiry_radar": _t_contract_expiry_radar,
    "price_per_unit": _t_price_per_unit,
    "market_share": _t_market_share,
    "competitor_profile": _t_competitor_profile,
    "crawl_authority_now": _t_crawl_authority_now,
    "list_my_drafts": _t_list_my_drafts,
    "generate_draft": _t_generate_draft,
    "rematch_my_catalog": _t_rematch_my_catalog,
    "refresh_my_opportunities": _t_refresh_my_opportunities,
    "run_tender_agent": _t_run_tender_agent,
    "download_and_summarize_pdf": _t_download_and_summarize_pdf,
    "lookup_diavgeia_awards": _t_lookup_diavgeia_awards,
    "account_overview": _t_account_overview,
    "build_opportunity_twin": _t_build_opportunity_twin,
    "create_win_plan": _t_create_win_plan,
    "list_win_plans": _t_list_win_plans,
    "update_action_status": _t_update_action_status,
    "list_future_opportunities": _t_list_future_opportunities,
    "simulate_win_scenarios": _t_simulate_win_scenarios,
    "average_award_by_thematic": _t_average_award_by_thematic,
    "list_funding_calls": _t_list_funding_calls,
    "pre_tender_radar": _t_pre_tender_radar,
    "list_project_graph": _t_list_project_graph,
    "transition_stats": _t_transition_stats,
    "publication_probability": _t_publication_probability,
    "publication_forecast": _t_publication_forecast,
    "future_tender_twin": _t_future_tender_twin,
    "analyze_project": _t_analyze_project,
    "my_capabilities": _t_my_capabilities,
    "list_service_matches": _t_list_service_matches,
    "partner_suggestions": _t_partner_suggestions,
    "qualification_check": _t_qualification_check,
    "search_project_documents": _t_search_project_documents,
    "company_bi_snapshot": _t_company_bi_snapshot,
    "my_plan": _t_my_plan,
}

# Authority Mode: ΜΟΝΟ read-only tools — ποτέ bid/no-bid, opportunities,
# pricing, draft ή win plans (μηχανές προμηθευτή).
AUTHORITY_TOOL_NAMES = {
    "account_overview",
    "list_project_graph",
    "analyze_project",
    "contract_expiry_radar",
    "price_per_unit",
    "market_share",
    "competitor_profile",
    "pre_tender_radar",
    "list_funding_calls",
    "list_future_opportunities",
    "future_tender_twin",
    "search_project_documents",
    "search_authority",
    "search_tenders",
    "lookup_tender",
    "summarize_tender",
    "search_tender_documents",
    "transition_stats",
    "publication_probability",
    "publication_forecast",
    "list_pre_tender_signals",
    "list_deliberations",
    "company_lookup",
    "fdi_check",
    "sanctions_check",
    "unified_graph",
}


def get_tool_specs(is_authority: bool = False) -> list[dict[str, Any]]:
    """Return OpenAI-compatible function-calling specs.

    Σε Authority Mode εκτίθενται ΜΟΝΟ read-only tools — ποτέ μηχανές
    bid/no-bid, opportunities, pricing ή draft (αυτές είναι προμηθευτικές).
    """
    if not is_authority:
        return TOOL_SPECS
    return [t for t in TOOL_SPECS if t.get("function", {}).get("name") in AUTHORITY_TOOL_NAMES]


async def dispatch_tool(
    user_id: ObjectId,
    name: str,
    arguments_json: str,
    *,
    is_authority: bool = False,
) -> dict[str, Any]:
    """Execute a tool call and return JSON-serializable result."""
    if is_authority and name not in AUTHORITY_TOOL_NAMES:
        return {"error": f"Tool {name} δεν είναι διαθέσιμο σε Authority Mode."}
    fn = _TOOL_REGISTRY.get(name)
    if not fn:
        return {"error": f"Unknown tool: {name}"}
    try:
        args = json.loads(arguments_json) if arguments_json else {}
    except json.JSONDecodeError as e:
        return {"error": f"Invalid JSON arguments: {e}"}
    if not isinstance(args, dict):
        return {"error": "Arguments must be a JSON object"}
    try:
        logger.debug("agent tool {} args={}", name, args)
        return await fn(user_id=user_id, **args)
    except TypeError as e:
        return {"error": f"Bad arguments: {e}"}
    except (ValueError, LookupError) as e:
        return {"error": str(e)}
    except Exception as e:
        logger.exception("Tool {} crashed: {}", name, e)
        return {"error": f"Internal error: {e}"}
