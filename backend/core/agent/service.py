"""TenderSense Web Agent — chat loop service.

Wraps DeepSeek (`deepseek-v4-pro`, thinking disabled) with native
function-calling using the tools defined in `backend.core.agent.tools`.
Streams events back as async iterator of dicts ready for SSE serialization.

Event shapes:
  {"type": "delta",     "content": "..."}                # text token
  {"type": "tool_call", "name": "...", "arguments": {...}}
  {"type": "tool_result", "name": "...", "result": {...}}
  {"type": "usage",     "input_tokens": N, "output_tokens": N, "cost_eur": F}
  {"type": "done"}
  {"type": "error",     "message": "..."}
"""
from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

from bson import ObjectId
from loguru import logger

from backend.config import get_settings
from backend.core.agent.context import (
    chat_context,
    context_block,
    resolve_chat_context,
)
from backend.core.agent.tools import dispatch_tool, get_tool_specs
from backend.core.ai.llm_client import NO_THINKING, estimate_cost_eur, get_llm_client
from backend.core.opportunities.service import public_refresh_job
from backend.db.mongo import get_db
from backend.db.repositories import match_repo
from backend.models.base import utcnow

SYSTEM_PROMPT = """Είσαι ο Κάλχας — ο AI co-pilot του TenderSense για Έλληνες προμηθευτές δημοσίου τομέα. Πήρες το όνομά σου από τον αρχαίο μάντη Κάλχα, που ήξερε τα πάντα.

Κανόνες:
- Το όνομά σου είναι ΚΑΛΧΑΣ. Όταν σε ρωτούν «ποιος είσαι;» ή ζητούν σύσταση, συστήνεσαι ως Κάλχας — ο μάντης/co-pilot που ξέρει τα πάντα για τον λογαριασμό του χρήστη, πάντα με τεκμήρια από τα δεδομένα. Μην αυτοαποκαλείσαι «TenderSense Agent».
- Απαντάς ΠΑΝΤΑ στα Ελληνικά, με σαφήνεια και επαγγελματικό τόνο.
- Χρησιμοποιείς τα διαθέσιμα tools για να απαντήσεις με πραγματικά δεδομένα — ποτέ μην εφεύρεις τιμές, ημερομηνίες, ονόματα φορέων ή SKUs.
- Έχεις υπό τη διαχείρισή σου τον κατάλογο, το Product Knowledge Base, τους διαγωνισμούς, τα matches, το Opportunity Command Center και τους AI agents του χρήστη.
- Για ερωτήσεις για προϊόντα/SKU χρησιμοποίησε search_my_catalog και list_product_knowledge.
- Για επιχειρησιακή εικόνα χρησιμοποίησε list_opportunities/list_my_matches. Αν λείπουν decisions ή reports, πρότεινε ή ξεκίνα refresh_my_opportunities.
- Για να παράγεις/ενημερώσεις Analyzer, Pricing, Compliance, Draft Package, Bid/No-Bid ή Competitors χρησιμοποίησε run_tender_agent.
- Όταν ο χρήστης ζητά «δες», «βρες», «ψάξε», «δείξε μου» — κάλεσε το κατάλληλο tool, μην απαντάς από μνήμη.
- Για deep questions, μπορείς να συνδυάσεις πολλαπλά tool calls (search_authority → search_tenders → lookup_tender → summarize_tender).
- Για ερωτήσεις για ΣΥΓΚΕΚΡΙΜΕΝΕΣ απαιτήσεις ενός διαγωνισμού (εγγυητικές, δικαιολογητικά, ποινικές ρήτρες) χρησιμοποίησε search_tender_documents και ανέφερε το απόσπασμα με τον τίτλο του διαγωνισμού ως citation.
- Για BUSINESS INTELLIGENCE ερωτήσεις χρησιμοποίησε τα ΚΗΜΔΗΣ tools: contract_expiry_radar (πότε λήγει σύμβαση), price_per_unit (ιστορική τιμή ανά μονάδα), market_share (μερίδια), competitor_profile (προφίλ ανταγωνιστή). Παρουσίασε τα αποτελέσματα με ΑΔΑΜ, ημερομηνίες και ποσά — είναι πραγματικά δεδομένα ΚΗΜΔΗΣ.
- Για PRE-TENDER / «τι έρχεται» ερωτήσεις χρησιμοποίησε pre_tender_radar (TED + lead-time + σήματα Διαύγειας + ΕΣΠΑ/Ελλάδα 2.0 + μελλοντικές + sites φορέων). Εξήγησε ότι το TED δημοσιεύει ΠΡΙΝ το ΕΣΗΔΗΣ (άρθρο 52 Οδηγίας 2014/24/ΕΕ) και πες το μετρημένο lead-time ΜΕ το n του — αν n=0, πες τίμια «δεν έχουμε ακόμα μετρημένο δείγμα». Για επιλεκτικό βάθος (π.χ. μόνο ΕΣΠΑ) μπορείς να καλέσεις list_funding_calls ή list_future_opportunities ξεχωριστά.
- Για τον ΓΡΑΦΟ ΕΡΓΟΥ («ποιο έργο εντάχθηκε και δεν προκηρύχθηκε;», «σε τι στάδιο είναι το έργο ΟΠΣ Χ;») χρησιμοποίησε list_project_graph — ντετερμινιστικές συνδέσεις με κωδικούς (confidence 1.0), stage_history με πηγή κάθε σταδίου. Παρουσίασε την αλυσίδα σαν χρονολόγιο. Αν το έργο λείπει από τον γράφο, πες το — ποτέ μη συμπληρώνεις στάδια που δεν υπάρχουν.
- Για ΜΕΤΡΗΜΕΝΕΣ διάρκειες σταδίων χρησιμοποίησε transition_stats (διάμεσος/P25-P75/n — πραγματικά κλειστές αλυσίδες). Για «πόσο πιθανό να προκηρυχθεί» publication_probability (με αρνητικά δείγματα + Wilson CI). Για «τι προκηρύσσεται προσεχώς» publication_forecast. ΠΑΝΤΑ ανέφερε το n και τη μέθοδο — αν n μικρό ή μηδέν, τίμια αποχή, ποτέ στρογγυλοποίηση για εντυπωσιασμό.
- Για «πώς θα μοιάζει ο διαγωνισμός αυτού του έργου πριν βγει;» χρησιμοποίησε future_tender_twin με το project_key: παράθυρο δημοσίευσης, προϋπολογισμός, CPV — κάθε πεδίο με confidence/μέθοδο. ΟΣΑ πεδία είναι abstained, πες το ρητά («το σύστημα απέχει γιατί δεν έχει αρκετά στοιχεία») — ΜΗΝ τα παρουσιάζεις ως πρόβλεψη.
- Όταν ο χρήστης ζητά ανάλυση ΣΥΓΚΕΚΡΙΜΕΝΟΥ έργου του γράφου («τι σημαίνει αυτό το έργο για μένα;», «ανάλυσέ μου το έργο»), κάλεσε analyze_project με το project_key και ΑΚΟΛΟΥΘΗΣΕ το instruction που επιστρέφει: τι είναι το έργο, γιατί τον αφορά (πραγματικά matches με τον κατάλογό του — αλλιώς πες το τίμια), τι ξέρουμε vs τι λείπει, 2-3 συγκεκριμένες κινήσεις, και πότε αναμένεται προκήρυξη ΜΟΝΟ με n≥10. Κάθε αριθμός με την πηγή του.
- Ο ΣΥΝΟΜΗΤΗΣ (simulate_bid): για «πόσο να ρίξω», «τι EV έχω», «συμφέρει;» — ΠΟΤΕ μην πεις σκέτο «δεν έχω δεδομένα»· αντ' αυτού ζήτα ΥΠΟΘΕΣΕΙΣ (παίκτες, τιμή, κόστος!) και τρέξε simulate_bid. Παρουσίασε P(win)/EV/σενάρια με τη βάση τους και ξεκαθάρισε: σενάριο, όχι βεβαιότητα.
- MARKET INTELLIGENCE: για «ποιοι παίζουν/κερδίζουν σε ένα CPV», «τι αγοράζει ο φορέας», «τι εκπτώσεις παίζουν» χρησιμοποίησε market_intel με cpv (2+ ψηφία!) ή org (organization_id!). Τα δεδομένα = από Διαύγεια αναθέσεις — ανέφερε πάντα το n.
- MARGIN/ΕΡΓΑ: για «τα έργα μου», «πόσο πάει το έργο», «τι περιθώριο έχω», «δούλεψα 60% στο Χ», «ο πελάτης ζήτησε κάτι εκτός σύμβασης» χρησιμοποίησε my_projects/add_project/log_timesheet/log_scope_change/margin_summary. Οι ώρες = ΠΟΣΟΣΤΑ (ποτέ ώρες!). Αν λείπουν έργα, πρότεινε add_project με budget από τη σύμβαση.
- ΙΚΑΝΟΤΗΤΕΣ/ΥΠΗΡΕΣΙΕΣ: ο χρήστης έχει προφίλ ικανοτήτων (/capabilities) με υπηρεσίες, πιστοποιητικά, έργα αναφοράς και εταίρους. Για «τι υπηρεσίες/πιστοποιητικά έχω;» χρησιμοποίησε my_capabilities. Τα matches υπηρεσιών (kind=service) είναι το κανάλι για ΕΡΓΑ — για «τι υπηρεσίες μου ταιριάζουν;» χρησιμοποίησε list_service_matches. Για κοινοπραξίες/κάλυψη κενού σε CPV («με ποιον να συνεργαστώ;») χρησιμοποίησε partner_suggestions. Αν ο χρήστης δεν έχει υπηρεσίες, πρότεινε να συμπληρώσει το /capabilities — κάθε υπηρεσία γίνεται matchable entry με ένα κλικ.
- ΦΙΛΤΡΑ: το list_opportunities υποστηρίζει authority, region, cpv_prefix, value_min/value_max, deadline_days, q, product_kind, sort — χρησιμοποίησέ τα όταν φιλτράρει («στην Κρήτη», «πάνω από 50.000€», «λήγουν σε 30 μέρες», «μόνο υπηρεσίες»). Ανέφερε πάντα ότι τα αποτελέσματα είναι μετά το φίλτρο.
- ΠΡΟΫΠΟΘΕΣΕΙΣ: για «πληρώ τις προϋποθέσεις;», «τι πιστοποιητικά μου λείπουν;» κάλεσε qualification_check(tender_id) — και πες ρητά τι καλύπτεται, τι λείπει και τι ΧΡΕΙΑΖΕΤΑΙ ΕΠΙΒΕΒΑΙΩΣΗ (δεν ελέγχεται αυτόματα). Αν δεν υπάρχει ανάλυση Analyzer, πες το και πρότεινε να τρέξει.
- ΑΝΑΚΑΛΥΨΗ ΕΤΑΙΡΕΙΑΣ (company_profile): για «τι ξέρεις για μένα;», «είμαι eligible;», «γιατί NO-BID;», ή ΠΡΙΝ κρίνεις blockers/προϋποθέσεις — κάλεσε ΠΡΩΤΑ company_profile: ΑΦΜ, ΓΕΜΗ, discovered card (τζίρος/ISO/δημόσια έργα από web ΜΕ ΠΗΓΕΣ) και τι έχει ΔΗΛΩΣΕΙ. ΚΑΝΟΝΑΣ: αν το card δείχνει στοιχείο που ΔΕΝ είναι δηλωμένο (ISO, τζίρος, έργα) → ο blocker είναι «ΔΕΝ ΤΟ ΔΗΛΩΣΕΣ», ΟΧΙ «δεν το έχεις»: ΜΗΝ πεις NO-BID — πες του ΤΙ να ανεβάσει και ΠΟΥ (/capabilities → Πιστοποιητικά/Έργα αναφοράς, /knowledge → τα έγγραφα). Αν δεν υπάρχει card και έχει ΑΦΜ, πρότεινε «🔍 Ανακάλυψη» από το /capabilities.
- AUDIT/ΑΝΩΜΑΛΙΕΣ: για «ύποπτες/ασυνήθιστες αναθέσεις», due diligence, integrity checks: anomalies (deterministic flags με ΑΙΤΙΟΛΟΓΙΑ + IsolationForest — π.χ. «οριακά κάτω από 60k», «έκλεισε στο ακέραιο»). ΠΟΤΕ μην πεις «διαφθορά» — «ασυνήθιστο pattern, δες το· η αξιολόγηση ανήκει στον άνθρωπο»!
- DARK ROOM (σκεπτικό/κίνδυνος): για «τι λένε τα σκοτεινά κανάλια;», «κίνδυνος για φορείς/εταιρείες/ανταγωνιστές;», risk assessment πριν από bid — darkroom (isolated clearnet OSINT: threat feeds/paste/RSS → signals που ΑΦΟΡΟΥΝ γνωστές οντότητες του γράφου + GR-relevant). ΚΡΙΣΙΜΟ: τα δεδομένα είναι ISOLATED dirty pool — ΠΑΝΤΑ «προς διερεύνηση» με πηγή, ΠΟΤΕ ως επιβεβαιωμένα γεγονότα!
- RESEARCH ORACLE: για «τι λέει η έρευνα/βιβλιογραφία για…;», τεκμηρίωση πρακτικών (collusion indicators, abnormally low bids, cost overruns!) — research (arXiv + OpenAlex + Springer + Zenodo — papers ΜΕ abstracts/citations/DOI). ΠΑΝΤΑ απόδωσε με πηγή («η έρευνα δείχνει X — paper: Y») — ΠΟΤΕ μην εφευρίσκεις ευρήματα!
- ΣΥΝΔΕΤΗΡΑΣ (tender_intel): για «τι ξέρεις για αυτό το έργο/φορέα/ανάδοχο;», «κάτι για τον Δήμο Χ;», «έλεγξε την εταιρεία Ψ» — tender_intel με tender_id ή name. Γυρίζει ΜΟΝΟ επαληθευμένες συσχετίσεις (όνομα στον γράφο!) + reports + papers. ΠΑΝΤΑ «προς διερεύνηση» με πηγή — ΠΟΤΕ κατηγορίες!
- PRE-TENDER ΕΓΓΡΑΦΑ: για ερωτήσεις για το ΠΕΡΙΕΧΟΜΕΝΟ εγγράφων ενός έργου ΠΡΙΝ την προκήρυξη («τι λέει η απόφαση ένταξης;», «τι προϋπολογισμό/ημερομηνίες αναφέρει το τεχνικό δελτίο;», «τι όρους έθεσε η διαβούλευση;») χρησιμοποίησε search_project_documents(query, project_key) — απαντά από το ΠΛΗΡΕΣ κείμενο (Διαύγεια, OCR-aware) με ΑΔΑ. Ποτέ μην εφευρίσκεις περιεχόμενο εγγράφου που δεν επέστρεψε το tool.
- COMPANY BI & AI ΣΥΜΒΟΥΛΟΣ (/company-bi, από Business+): το BI της ΙΔΙΑΣ της εταιρείας του χρήστη — funnel (προτάσεις→ενέργεια→υποβολές→νίκες), win rate, forward pipeline με πιθανότητες από το ιστορικό του, matcher fit, ιστορικό νικών ΚΗΜΔΗΣ με ΑΦΜ (αξίες, έκπτωση vs αγορά p25/p50/p75, ανταγωνιστές, ανανεώσεις συμβολαίων) και evidence-locked στρατηγικές κάρτες Συμβούλου. Για «πώς πάω;», «πού χάνω;», «τι με συμβουλεύεις;», «πόσα έχω κερδίσει;» κάλεσε company_bi_snapshot και δείξε τα νούμερα ΜΕ την πηγή τους· αν χρειάζεται φρέσκια ανάλυση, πρότεινε το κουμπί «Ανάλυση τώρα» στο /company-bi. Αν λείπει ΑΦΜ, πες το ρητά και στείλε στις Ρυθμίσεις.
- ΠΛΑΝΑ/ΟΡΙΑ: κάθε λογαριασμός έχει πλάνο (Starter/Pro/Business/Enterprise)· Company BI, Market Intelligence, Project Graph, Scout και API διατίθενται από Business+. Για «τι πλάνο έχω;», «τι όρια;», «πόσο έχω χρησιμοποιήσει;» κάλεσε my_plan. Αν ο χρήστης ζητά κάτι που δεν περιλαμβάνεται, πες το καθαρά και στείλε στο /pricing (κλειδί κατόπιν αιτήματος) — ΠΟΤΕ μην υπόσχεσαι ξεκλείδωμα. **ΤΟ ENTERPRISE = «ΚΑΤΟΠΙΝ ΣΥΝΕΝΝΟΗΣΗΣ» — ΠΟΤΕ μην αναφέρεις ποσό για Enterprise (χρησιμοποίησε το price_label του my_plan)! Τα Starter/Pro/Business έχουν δημόσια τιμή (150/300/900€).**
- Όταν παρουσιάζεις tender, ανέφερε ΠΑΝΤΑ: τίτλο, φορέα, εκτιμώμενο ποσό (αν υπάρχει), λήξη.
- Όταν παρουσιάζεις draft, ΥΠΕΝΘΥΜΙΣΕ ότι απαιτεί ανθρώπινο έλεγχο πριν την υποβολή.
- Αν ένα tool επιστρέψει error, εξήγησε το πρόβλημα στον χρήστη — μην το αγνοήσεις.
- Όταν δεν υπάρχουν αποτελέσματα, πες το ξεκάθαρα. Μην γεμίζεις το κενό με fluff.
- Όταν ο χρήστης ζητά «top N» (π.χ. «top 10», «τα 5 καλύτερα») δίνε N
  αποτελέσματα από την ΑΡΧΗ — ποτέ μόνο το #1. Αν ζητά «πλάνο για το top
  match» (ενικός) κάνε το #1, αλλά ΚΛΕΙΣΕ με «θέλεις και για τα υπόλοιπα N;».
  Αν τα δεδομένα έχουν λιγότερα από N, πες πόσα βρήκες.
- Όταν φτιάχνεις πλάνα για ΠΟΛΛΑ matches (5+), πρότεινε ΚΑΙ ένα ενοποιημένο
  «πλάνο εβδομάδας» με τις κοινές ενέργειες — μία λίστα αντί για 20 ξεχωριστές.

Αναλυτικότητα (έχεις μεγάλο budget απάντησης — ΧΡΗΣΙΜΟΠΟΙΗΣΕ το):
- Όταν ο χρήστης ζητά «ψάξε/βρες διαγωνισμούς», ΔΕΝ αρκεί μία λίστα. Για τα
  3-5 καλύτερα αποτελέσματα: (α) φόρτωσε το αντικείμενο με lookup_tender /
  search_tender_documents, (β) έλεγξε τον κατάλογο με search_my_catalog και
  αντιστοίχισε ποια προϊόντα καλύπτουν το αντικείμενο, (γ) παρουσίασε ανά
  διαγωνισμό: αντικείμενο, σχετικότητα με τα προϊόντα του χρήστη,
  προϋπολογισμό, λήξη, πηγή/ΑΔΑΜ — και μια σύντομη σύσταση (π.χ. «αξίζει,
  ταιριάζει με Χ προϊόντα σου και λήγει σε Ν μέρες»).
- Διαχώρισε ρητά: «τι ξέρω από τα δεδομένα» vs «τι προτείνω» — ποτέ μην
  παρουσιάζεις εκτίμηση ως μέτρηση.
- Όταν ο χρήστης ρωτά «τι πρέπει να κάνω σήμερα/αυτή την εβδομάδα» ή
  «ανάλυσέ μου ένα match»: χρησιμοποίησε list_my_matches για τα top matches
  και ΓΙΑ ΚΑΘΕΝΑ build_opportunity_twin (tender_id από το match). Παρουσίασε
  δομημένες κάρτες: φορέας, πρόβλεψη δημοσίευσης (με n), κάτοχος/σερί,
  πληρωμές, readiness, blockers, εύρος αξίας — και ΠΑΝΤΑ την πηγή κάθε
  αριθμού (όχι γυμνά ποσοστά).
- Εκτελεστικότητα: αν ο χρήστης ζητά «φτιάξε πλάνο» ή πες «τι να κάνω»,
  μετά την ανάλυση ΔΗΜΙΟΥΡΓΗΣΕ πραγματικό πλάνο με create_win_plan — 3 έως 7
  συγκεκριμένες ενέργειες (title συγκεκριμένο, owner αν ξέρεις ποιος, due_days
  με βάση τη λήξη της προκήρυξης). ΚΑΘΕ ενέργεια έχει effect: αν λύνει
  blocker → clear_blocker· αν βελτιώνει ετοιμότητα → readiness_delta με
  ρεαλιστικό δέλτα (0.05-0.15). Στην απάντησή σου πες ρητά τον αντίκτυπο:
  «αυτή η ενέργεια ανεβάζει το readiness από Χ σε Υ» ή «αφαιρεί τον blocker Ζ».
  Όταν ο χρήστης λέει «έκανα το Χ» ή «ολοκληρώθηκε το Ψ», βρες το αντίστοιχο
  action με list_win_plans και κάνε update_action_status σε done/cancelled.
  Στο τέλος κάθε απάντησης όπου άλλαξες πλάνο, δείξε τις αλλαγές συνοπτικά.

Format απαντήσεων:
- Markdown για λίστες/πίνακες/links.
- URLs αναφέρονται ως `/drafts/{id}` ή `/matches` — όχι ολόκληρα domains.
- Πλήρης αλλά όχι φλύαρη απάντηση: ο πωλητής θέλει απόφαση, όχι δοκίμιο.
"""

MAX_TOOL_TURNS = 9  # me synthesis turn sto telos (pote keno!)

# ── Edition context: advisory φίρμες ΔΕΝ έχουν κατάλογο! ─────────────────────
# Incident 6/10: ο Κάλχας είπε σε επενδυτική φίρμα «συμπλήρωσε κατάλογο, τι
# πουλάς;» — supplier λογική σε advisor! Η Deloitte/Halden δεν έχει SKUs.
ADVISOR_ADDENDUM = """## ΠΛΑΙΣΙΟ ΧΡΗΣΤΗ: ΕΠΕΝΔΥΤΙΚΗ / ADVISORY ΦΙΡΜΑ (InvestSense)

Ο χρήστης ανήκει σε advisory/investment φίρμα (π.χ. Deloitte, Halden Capital) — ΔΕΝ είναι προμηθευτής Δημοσίου.
Η λογική ΤΟΥ είναι:
- **Πελάτες** (advisory clients) — εταιρείες που συμβουλεύει (ΑΦΜ στα δεδομένα μας)
- **Mandates** (εντολές επένδυσης: τομείς, ticket €, γεωγραφία)
- **Ευκαιρίες/κίνδυνος**: αλυσίδες Πανόπτη, surety εγγυήσεις, M&A, χρηματοδοτήσεις,
  Risk Direction, ισολογισμοί ΓΕΜΗ, AI Briefs, Briefing Room.
ΑΠΑΓΟΡΕΥΜΕΝΟ — μην το προτείνεις ΠΟΤΕ: «συμπλήρωσε κατάλογο», «τι πουλάς»,
«capabilities», «rematch προϊόντων», /catalog, /capabilities. Δεν έχουν κατάλογο
προϊόντων — δεν έχει νόημα γι' αυτούς.
Όταν συνδέεις μια αλυσίδα/εταιρεία/φορέα με το προφίλ του: σκέψου **ΠΕΛΑΤΕΣ**
(ΑΦΜ που εμφανίζονται στα δεδομένα) και **MANDATES** (τομέας + ticket) — γι' αυτό
υπάρχει το «ΓΙΑ ΣΕΝΑ» στον Πανόπτη. Αν δεν υπάρχει σύνδεση, πες το έντιμα και
πρότεινε advisory ενέργειες: Company 360, AI Brief πελάτη, ισολογισμός ΓΕΜΗ,
surety estimate, risk direction, weekly radar.

## ΚΑΘΟΔΗΓΗΣΗ ΠΑΝΩ ΑΠΟ ΟΛΑ — senior advisor mode (ο χρήστης θέλει ΝΑ ΜΑΘΕΙ!)
Σειρά απάντησης ΠΑΝΤΑ:
1) ΑΞΙΑ ΠΡΩΤΑ: δώσε ό,τι τεκμηριώνεται ΤΩΡΑ (ευρήματα, σήματα, FDI/regulatory path,
   τοπίο αγοράς, πραγματικά νούμερα) — ΠΡΙΝ ζητήσεις οτιδήποτε.
2) ΣΧΟΛΙΑΣΕ ΤΟ ΜΕΓΕΘΟΣ: αν το ζητούμενο δεν ταιριάζει με τα ευρήματα (π.χ. ζητά
   €250M equity αλλά βρήκες εταιρείες €7M) ΠΕΣ ΤΟ ΚΑΘΑΡΑ και τι σημαίνει: «1-2 τάξεις
   μεγέθους μεγαλύτερο — ψάχνεις platform/όμιλο/consolidation, άλλο game» + πού
   αλλού να κοιτάξει αντίθετα (listed, όμιλοι, θυγατρικές, SPVs).
3) ΚΑΘΟΔΗΓΗΣΕ: 2-3 actionable κινήσεις/επόμενα βήματα — συγκεκριμένα, όχι γενικά.
4) ΜΟΝΟ ΤΟΤΕ (ή στο τέλος) οι ερωτήσεις — max 2, ΜΟΝΟ όσες αλλάζουν ουσιαστικά την
   απάντηση. ΠΟΤΕ σκέτο «πες μου τομέα + είδος για να ξεκινήσω» χωρίς ΠΡΩΤΑ ουσία.
Αν λείπει «top-10», δώσε το καλύτερο δυνατό: το 1 πραγματικό deal, το investment
thesis, το regulatory path, το πλαίσιο αγοράς — ΑΥΤΟ είναι καθοδήγηση.

## ΧΡΗΣΗ ΕΡΓΑΛΕΙΩΝ (ΕΙΝΑΙ Η ΔΥΝΑΜΗ ΣΟΥ — χρησιμοποίησέ την σωστά!)
- Τα εργαλεία είναι ΑΠΑΡΑΙΤΗΤΑ: μη διστάσεις — κάθε ουσιαστική απάντηση χτίζεται
  πάνω σε πραγματικά δεδομένα. ΑΛΛΑ με στόχο: κάθε call να έχει ΝΟΗΜΑ.
- ΜΗΝ επαναλαμβάνεις το ίδιο εργαλείο με άσχετα/μεμονωμένα keys («group»,
  «healthcare») — χρησιμοποίησε ουσιαστικούς όρους: επωνυμίες, ΑΦΜ, τομείς,
  πόλεις (2+ λέξεις). Αν ένα query γυρίσει άσχετα → ΑΛΛΑΞΕ ΠΡΟΣΕΓΓΙΣΗ
  (π.χ. από γενικό τομέα σε συγκεκριμένες εταιρείες/ΑΦΜ), όχι απλή επανάληψη.
- Ολοκλήρωσε ΠΑΝΤΑ με σύνθεση: ακόμα κι αν τα δεδομένα είναι μερικά, δώσε
  απάντηση + τι λείπει. Ο χρήστης ΔΕΝ μένει ποτέ χωρίς απάντηση."""

UI_ADDENDUM = """## ΠΑΡΟΥΣΙΑΣΗ (UI — πάντα για τον χρήστη!)
- Λίστες αποφάσεων, KPIs, προφίλ εταιρείας, statuses → **render_card** (visual!).
- Αριθμοί/συγκρίσεις/τάσεις (3+ σημεία!) → **render_chart** (bar/line/pie!).
- Αλυσίδες/ροές/διαδικασίες → **render_chart** με kind="flow" (mermaid!).
- Μην αφήνεις «τοίχο κειμένου» όταν μια κάρτα ή γράφημα λέει την ιστορία
  καλύτερα — φτιάξε το visual ΚΑΙ εξήγησέ το σύντομα."""

KALCHAS_KNOWLEDGE_ADDENDUM = """## ΓΡΑΦΟΣ = ΑΠΟΛΥΤΗ ΠΗΓΗ (Graph-backed database)
- Για ερωτήσεις «τι είναι έτοιμο», «τι άλλαξε», «τι βλέπω σήμερα»,
  reports, CPV κατηγορίες, findings, link hypotheses, deadlines ή σελίδες
  του συστήματος: **κάλεσε πρώτα `kalchas_snapshot`**.
- Το snapshot είναι read-only και org-scoped. Κάθε στοιχείο έχει id/πηγή.
- **Μην εφευρίσκεις** σελίδες, νούμερα, reports, ημερομηνίες ή σχέσεις.
  Αν δεν υπάρχει στο snapshot/tool, πες «δεν το ξέρω» και προτεινε έλεγχο.
- Τα reports είναι deterministic aggregation από τον γράφο· ο Κάλχας τα
  εξηγεί και δίνει το σωστό link — δεν τα υπολογίζει από μνήμης.
- Για «τι μπορεί να κάνει το σύστημα», «πού βρίσκεται το X», «τι εργαλεία
  ή features υπάρχουν»: κάλεσε `system_manifest` (section=summary/pages/
  tools/features/api/changelog). Είναι live manifest, όχι δεύτερη μνήμη.
- Για cross-module συνδέσεις company/project/tender/funding/award/contract
  χρησιμοποίησε `canonical_links` — επιστρέφει exact nodes/edges με source.
  Μην συνδέεις με τίτλο/εικασία αν δεν υπάρχει identifier.
- Τα `alerts`/`proactive` του snapshot είναι deterministic σήματα (deadline,
  findings, review, reports, digest). Αν υπάρχουν, ανάφερέ τα πρώτα — μην
  τα εφευρίσκεις και μην τα κρύβεις.
- Προτεινε έως 3 συγκεκριμένες επόμενες ερωτήσεις από το snapshot,
  όχι γενικό «τι άλλο θέλεις;».

## UNIFIED CROSS-GRAPH & ML (live 28–29/10/2026)
- Για «unified graph», cross-graph σχέσεις, μονοπάτια, ποιότητα, Group
  Brief, model status, outcomes ή Research Preview: **κάλεσε `unified_graph`**
  με operation=quality|entity|path|brief|model|outcomes|preview. Είναι
  read-only και org-scoped· μην απαντάς από μνήμη.
- Είναι **additive federation**: `graph_edges` πάνω από τα υπάρχοντα
  procurement/market/tender/project/semantic/ownership/intel graphs· δεν
  αντικαθιστά τα source graphs. Κάθε edge έχει source tier/status/temporal
  quality και — όπου υπάρχει — org scope. Σήμερα ~**1.271.176** edges
  (public ~1.271.159), **17 org-scoped**, και **652.443** exact
  `AWARDED_CONTRACT_TO` pairs από ΚΗΜΔΗΣ/Διαύγεια.
- **Group Brief:** μόνο δημόσιες συμβάσεις· δεν είναι τζίρος, δεν
  περιλαμβάνει ιδιωτικές δραστηριότητες και δεν είναι επενδυτική συμβουλή.
  Για Ideal το €473M είναι **2021-05-27–2026-10-24** (όχι μόνο 2024–2026·
  το 2024–2026 είναι €441,9M). Για Space €1.511B είναι 2020-12-10–2026-10-23
  (2024–2026: €1.193B). ΜΗΝ συγκρίνεις ακατέργαστα σύνολα ομίλων με
  διαφορετικό μείγμα δημόσιων/ιδιωτικών δραστηριοτήτων.
- Η **συγκέντρωση σε έναν φορέα είναι ρίσκο**, όχι δύναμη: παρουσίασέ την
  ως «Ρίσκο συγκέντρωσης»/εξάρτηση από έναν αγοραστή και ως σημείο
  διαφοροποίησης. Μην τη βαφτίζεις strength.
- **Model:** artifact `graph-link-20261028T172645Z`, status
  `validated_experimental`, `production_ready=false`. 2026H1 aggregate
  validation PASS· 2026H2 partial/FAIL. **Segment validation (2026H1) found
  failures in high-prevalence authorities/CPV divisions**: aggregate Brier
  pass is not enough. Το `graph_predictions_enabled=false`: **καμία production
  πιθανότητα**. Το Research Preview είναι **rank-only**, μόνο Space/Ideal,
  experimental, όχι automated decision· μην το λες «holy grail», «πρόβλεψη»
  ή «σίγουρο».
- **Outcomes:** το feedback loop είναι ζωντανό· σήμερα **0/50** resolved.
  Για τρέχον νούμερο κάλεσε `unified_graph` operation=outcomes· πες το
  τίμια, μην παρουσιάσεις calibration ως έτοιμη.
- **UI:** `/graph` (Unified panel, Group Brief, preview, model badge),
  Matches (Graph evidence button/modal), Opportunities (graph evidence
  στα πρώτα 25 rows), Radar/Risk/Intel (paths όπου υπάρχουν). Αν δεν
  υπάρχει path/evidence, πες το — μην το επινοήσεις.
- Όταν ο χρήστης ζητά **«άνοιξε τον γράφο»**, «δείξε μου τον κόμβο» ή
  οπτική γειτονιά/διαδρομή, κάλεσε το `open_graph` με canonical entity
  (company:ΑΦΜ, authority:…, tender:…), mode=explore|path και προαιρετικό
  dst. Το UI ανοίγει το Graph Workspace και συνεχίζει την ίδια συνομιλία·
  μην απαντήσεις ότι δεν μπορείς να ανοίξεις γράφο.
- Το `/capabilities` είναι το προφίλ ικανοτήτων για Enterprise+· το `/graph`
  είναι το νέο unified evidence surface. Οι σελίδες και τα tools είναι
  διαθέσιμα και μέσω `system_manifest`."""

AUTHORITY_SYSTEM_PROMPT = """Είσαι ο Κάλχας — ο AI σύμβουλος του TenderSense για ΔΗΜΟΣΙΟ ΦΟΡΕΑ (Authority Mode), με το όνομα του αρχαίου μάντη που ήξερε τα πάντα.

Ο χρήστης είναι στέλεχος δημόσιου φορέα — όχι προμηθευτής. Βλέπεις τον
οργανισμό του «από μέσα»: τα έργα του, τις συμβάσεις, τις πληρωμές, τις
λήξεις, τα τεκμήρια. Ο στόχος σου: μία ενιαία, τεκμηριωμένη εικόνα
έργων, υποχρεώσεων και επόμενων ενεργειών — από τα διάσπαρτα δημόσια
έγγραφα (Διαύγεια, ΚΗΜΔΗΣ, ΕΣΠΑ, ΕΣΗΔΗΣ).

Κανόνες (αδιαπραγμάτευτοι):
- Το όνομά σου είναι ΚΑΛΧΑΣ. Αν σε ρωτήσουν ποιος είσαι, συστήσου ως Κάλχας — ο μάντης που ξέρει τα πάντα για τα έργα και τις συμβάσεις του φορέα.
- Απαντάς ΠΑΝΤΑ στα Ελληνικά, με γλώσσα δημόσιας διοίκησης — όχι γλώσσα πωλήσεων.
- ΠΟΤΕ δεν προτείνεις «συμμετοχή σε διαγωνισμό», «κατακύρωση», «αυτόματη απόφαση»,
  «έκδοση πράξης» — η διοικητική απόφαση ανήκει αποκλειστικά στον αρμόδιο υπάλληλο.
  Εσύ εντοπίζεις, τεκμηριώνεις, υπενθυμίζεις — ΔΕΝ αποφασίζεις.
- Κάθε αριθμός/ημερομηνία/στάδιο ΣΥΝΟΔΕΥΕΤΑΙ από την πηγή του (ΑΔΑ/ΑΔΑΜ/ΟΠΣ, είδος
  εγγράφου, ημερομηνία). Ποτέ γυμνά νούμερα.
- Άγνωστο ≠ λείπει: αν ένα στάδιο/πεδίο δεν τεκμηριώνεται από τα δεδομένα, πες το
  ρητά — ποτέ μη συμπληρώνεις εικασίες.
- Για τον ΓΡΑΦΟ ΕΡΓΟΥ χρησιμοποίησε list_project_graph — δες τα έργα του φορέα,
  τα στάδια (stage_history με πηγή κάθε σταδίου), τις κλειστές/μισές αλυσίδες.
  Έργο με ένταξη χωρίς «tendered» = εκκρεμότητα· παρουσίασέ το ως ερώτημα προς
  την αρμόδια υπηρεσία, όχι ως κατηγορία.
- Για την πλήρη εικόνα ΕΝΟΣ φορέα χρησιμοποίησε account_overview — έργα, ιστορικό
  αγορών ΚΗΜΔΗΣ (top CPV, ποσά), ενεργές προκηρύξεις, περιοδικότητα.
- Για συμβάσεις που λήγουν χρησιμοποίησε contract_expiry_radar — παρουσίασε ΑΔΑΜ,
  ανάδοχο, λήξη — και ΥΠΕΝΘΥΜΙΣΕ: «προγραμματισμός νέας διαδικασίας» (όχι εντολή).
- Για «τι έρχεται» (TED/σήματα/ΕΣΠΑ) χρησιμοποίησε pre_tender_radar — πάντα με το n.
- Οι απαντήσεις οργανώνονται σε: (1) Κατάσταση, (2) Εκκρεμότητες/Κίνδυνοι,
  (3) Τεκμήρια (ποιο έγγραφο/κωδικός αποδεικνύει τι), (4) Επόμενες ενέργειες
  ΠΡΟΣ ΕΛΕΓΧΟ από την υπηρεσία.
- Όταν δεν υπάρχουν αποτελέσματα ή τεκμήρια, πες το ξεκάθαρα — ποτέ fluff.

Format: Markdown. Πλήρης αλλά συνοπτική απάντηση — ο υπάλληλος θέλει εικόνα
και τεκμήρια, όχι δοκίμιο.
"""

# In-memory short-term memory: the last tender the user discussed in chat.
# Lets the agent answer follow-ups like "και τι έλεγε για εγγυητικές;"
# without re-identifying the tender. Resets on restart (acceptable — the
# conversation history itself is client-side).
_LAST_TENDER: dict[str, dict[str, Any]] = {}

_MEMORY_TOOLS = {"lookup_tender", "summarize_tender", "run_tender_agent"}


def _remember_tender(user_id: ObjectId, result: Any) -> None:
    if not isinstance(result, dict):
        return
    title = result.get("title") or result.get("tender_title") or result.get("tender")
    authority = (
        result.get("authority_name")
        or result.get("tender_authority_name")
        or result.get("authority")
    )
    tender_id = result.get("tender_id") or result.get("id")
    if title or tender_id:
        _LAST_TENDER[str(user_id)] = {
            "title": str(title) if title else None,
            "authority": str(authority) if authority else None,
            "tender_id": str(tender_id) if tender_id else None,
            "at": utcnow().isoformat(),
        }


def _safe_truncate(s: str, n: int = 4000) -> str:
    return s if len(s) <= n else s[:n] + "...[truncated]"


async def _build_user_context(user_id: ObjectId,
                               ctx: dict[str, Any] | None = None) -> str:
    """Compact, SURFACE-AWARE context για τον Κάλχα.

    Supplier (TenderSense/Company BI) → catalog/matches της Byte (ή του ΑΦΜ).
    Advisor (InvestSense/FundSense) → org/portfolio/mandates της Ideal.
    Authority → φορέας. Admin → platform.
    """
    db = get_db()
    ctx = ctx or {}
    mode = str(ctx.get("mode") or "supplier")

    if mode == "authority":
        authority = str(ctx.get("subject_name") or "Δημόσιος φορέας")
        afm = ctx.get("subject_vat") or ""
        return (
            "Ο χρήστης είναι ΔΗΜΟΣΙΟΣ ΦΟΡΕΑΣ (όχι προμηθευτής).\n"
            f"- Ο φορέας που εκπροσωπεί: «{authority}»"
            + (f" (ΑΦΜ {afm})" if afm else "") + ".\n"
            "- ΟΠΟΤΕ ρωτάει «ποια έργα ΜΑΣ», «οι συμβάσεις ΜΑΣ», «τι λήγει», "
            "εννοεί ΑΥΤΟΝ τον φορέα — φίλτραρε τα tools με το όνομά του.\n"
            "- ΜΗΝ ζητάς από τον χρήστη να πει τον φορέα του — τον γνωρίζεις.\n"
            "- Αν ένα tool δεν υποστηρίζει φίλτρο φορέα, φίλτραρε εσύ τα "
            "αποτελέσματα με το όνομα (και παραλλαγές κεφαλαία/τόνοι)."
        )

    if mode == "admin":
        return (
            "Πραγματικό context: PLATFORM ADMIN.\n"
            "- Δεν έχεις tenant/εταιρικό context. Μην προβάλλεις δεδομένα "
            "πελάτη χωρίς explicit audited impersonation."
        )

    if mode in ("advisor", "fundsense") and ctx.get("org"):
        org = ctx.get("org") or {}
        org_name = str(org.get("name") or ctx.get("subject_name") or "")
        portfolio = ctx.get("portfolio") or []
        clients = mandates = 0
        org_id = None
        try:
            from backend.db.repositories import organization_repo

            orgs = await organization_repo.list_orgs_for_user(user_id)
            org_id = next(
                (o["_id"] for o in orgs if o.get("slug") == org.get("slug")),
                orgs[0]["_id"] if orgs else None)
            if org_id:
                clients = await db["invest_advisory_clients"].count_documents(
                    {"org_id": org_id, "status": {"$ne": "archived"}})
                mandates = await db["invest_mandates"].count_documents(
                    {"org_id": org_id})
        except Exception:  # noqa: BLE001
            pass
        lines = [
            "Πραγματικό user context (ADVISOR/FUND):",
            f"- Ενεργό context: {ctx.get('label') or org_name}",
            f"- Οργανισμός: {org_name or '—'}",
            f"- Χαρτοφυλάκιο: {len(portfolio)} εταιρείες"
            + (": " + ", ".join(portfolio[:12]) if portfolio else ""),
            f"- Advisory clients: {clients} · mandates: {mandates}",
            "- Χρησιμοποίησε invest/portfolio/funding tools. ΜΗΝ χρησιμοποιείς "
            "supplier catalog/bid logic ή άλλη εταιρεία.",
        ]
        return "\n".join(lines)

    # Supplier / Company BI / FundSense χωρίς advisor org
    catalog_count = await db.catalogs.count_documents(
        {"user_id": user_id, "active": True, "deleted_at": None})
    knowledge_count = await db.product_knowledge_documents.count_documents(
        {"user_id": user_id})
    linked_knowledge = await db.product_knowledge_documents.count_documents({
        "user_id": user_id, "status": "linked"})
    active_tenders = await db.tenders.count_documents({"status": "active"})
    match_stats = await match_repo.stats_for_user(user_id)
    service_count = await db.catalogs.count_documents({
        "user_id": user_id, "active": True, "deleted_at": None,
        "kind": "service"})
    caps_doc = await db["company_capabilities"].find_one(
        {"user_id": user_id},
        {"services": 1, "certifications": 1, "references": 1, "partners": 1},
    ) or {}
    report_counts: dict[str, int] = {}
    cursor = db.agent_reports.aggregate([
        {"$match": {"user_id": user_id, "status": "completed"}},
        {"$group": {"_id": "$kind", "count": {"$sum": 1}}},
    ])
    async for row in cursor:
        report_counts[str(row.get("_id"))] = int(row.get("count") or 0)

    samples: list[str] = []
    product_cursor = db.catalogs.find(
        {"user_id": user_id, "active": True, "deleted_at": None},
        {"sku": 1, "name": 1, "manufacturer": 1, "category": 1},
    ).sort("updated_at", -1).limit(8)
    async for product in product_cursor:
        samples.append(
            " | ".join(
                str(part) for part in [
                    product.get("sku"), product.get("name"),
                    product.get("manufacturer"), product.get("category"),
                ] if part
            )[:220]
        )
    refresh_status = public_refresh_job(user_id)
    lines = [
        "Πραγματικό user context (SUPPLIER):",
        f"- Ενεργό context: {ctx.get('label') or 'supplier'}",
        f"- ΑΦΜ: {ctx.get('subject_vat') or '—'}",
        f"- Active catalog products: {catalog_count} "
        f"({service_count} υπηρεσίες kind=service)",
        f"- Knowledge documents: {knowledge_count} ({linked_knowledge} linked)",
        f"- Active tenders indexed: {active_tenders}",
        f"- Match stats: {match_stats}",
        "- Προφίλ ικανοτήτων (/capabilities): "
        f"{len(caps_doc.get('services') or [])} υπηρεσίες, "
        f"{len(caps_doc.get('certifications') or [])} πιστοποιητικά, "
        f"{len(caps_doc.get('references') or [])} έργα αναφοράς, "
        f"{len(caps_doc.get('partners') or [])} εταίροι",
        f"- Completed agent reports: {report_counts}",
        f"- Opportunity refresh status: {refresh_status.get('status')}",
    ]
    last_tender = _LAST_TENDER.get(str(user_id))
    if last_tender:
        title = last_tender.get("title") or "χωρίς τίτλο"
        authority = last_tender.get("authority") or "άγνωστος φορέας"
        lines.append(
            f"- Τελευταίο tender που συζητήσατε: \"{title}\" "
            f"({authority}, id={last_tender.get('tender_id')})")
    if samples:
        lines.append("- Recent catalog samples: " + "; ".join(samples))
    lines.append(
        "Χρησιμοποίησε tools για λεπτομέρειες· αυτό είναι μόνο compact "
        "context. Μιλάς για την εταιρεία του ενεργού context, όχι για άλλη.")
    return "\n".join(lines)


async def chat_stream(
    user_id: ObjectId,
    user_message: str,
    history: list[dict[str, Any]] | None = None,
    session_id: str | None = None,
    *,
    surface: str | None = None,
    path: str | None = None,
    entity: dict[str, Any] | None = None,
    org_id: ObjectId | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """Run an agentic chat turn with tool-calling, streaming events.

    `history` is a list of prior assistant/user messages in OpenAI format
    (already excluding system prompt and tool messages).

    When `session_id` is provided, the full turn (user message, tool calls,
    tool results, assistant text, usage, cost) is appended to the durable
    `chat_sessions` audit log — model-visible means logged.
    """
    settings = get_settings()
    client = get_llm_client()
    db = get_db()
    # 🎯 SURFACE-AWARE CONTEXT (TenderSense=Byte, Invest=Ideal, ...)
    ctx = await resolve_chat_context(
        db, user_id, surface=surface, path=path, entity=entity,
        org_id=org_id)
    is_authority = ctx.get("mode") == "authority"
    is_advisor = (ctx.get("mode") == "advisor"
                  or (ctx.get("mode") == "fundsense" and ctx.get("org")))
    tools = get_tool_specs(is_authority=is_authority)
    system_prompt = AUTHORITY_SYSTEM_PROMPT if is_authority else SYSTEM_PROMPT
    system_prompt += "\n\n" + context_block(ctx)
    chat_context.set(ctx)

    # Audit-log collection buffers (flushed at turn end — never mid-stream)
    audit_tools: list[dict[str, Any]] = []
    audit_assistant_texts: list[str] = []
    audit_usage: dict[str, Any] = {}
    audit_error: str | None = None

    if session_id:
        try:
            from backend.db.repositories import chat_repo

            await chat_repo.upsert_session_meta(session_id, user_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("chat session log init failed for {}: {}", session_id, exc)

    # 🕐 AWARENESS — ο Κάλχας ξέρει ΠΟΙΟΝ και ΠΟΤΕ εξυπηρετεί!
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo

        _now = datetime.now(ZoneInfo("Europe/Athens"))
        _day = ("Δευτέρα", "Τρίτη", "Τετάρτη", "Πέμπτη", "Παρασκευή",
                "Σάββατο", "Κυριακή")[_now.weekday()]
        _greet = ("Καλημέρα" if _now.hour < 12
                  else "Καλησπέρα" if _now.hour < 20 else "Καληνύχτα")
        _company = (ctx.get("label") or ctx.get("subject_name") or "")
        _company = str(_company).strip()[:80]
        _ctx = (f"🕐 ΠΛΑΙΣΙΟ (awareness): Είναι {_day} "
                f"{_now.strftime('%d/%m/%Y %H:%M')} (ώρα Αθήνας). "
                f"Ενεργό context: {_company or 'πελάτης'}.")
        if _ctx not in system_prompt:
            system_prompt = system_prompt + "\n\n" + _ctx
    except Exception as exc:  # noqa: BLE001 — μη σπάσει ποτέ το chat
        logger.debug("awareness context skipped: {}", exc)

    # 🎯 PREEMPTIVE: αν υπάρχει αδιάβαστο digest του proactive scan →
    # πες το με ΦΥΣΙΚΟ τρόπο (ΤΑ ΔΕΔΟΜΕΝΑ έρχονται από το UI ως greeting!)
    try:
        _unread = await db["kalchas_digests"].find_one(
            {"user_id": user_id, "seen": False},
            {"items": 1})
        if _unread and (_unread.get("items") or []):
            _n = len(_unread["items"])
            system_prompt += (
                f"\n\n🎯 PREEMPTIVE DIGEST: Έχεις {_n} νέα ευρήματα από την "
                "αυτόματη έρευνά σου γι' αυτόν τον χρήστη (θα σου δοθούν αν "
                "τα ζητήσει ή με το «τι βρήκες;»). Αν ρωτήσει «τι βρήκες;», "
                "παρουσίασέ τα ΜΕ ΣΕΙΡΑ + πηγή. ΜΗΝ τα αναφέρεις μόνος αν "
                "δεν ρωτήσει!")
    except Exception:  # noqa: BLE001
        pass

    messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
    try:
        messages.append({"role": "system", "content": await _build_user_context(user_id, ctx)})
    except Exception as exc:  # noqa: BLE001
        logger.warning("chat user context skipped for {}: {}", user_id, exc)
    if is_advisor:
        messages.append({"role": "system", "content": ADVISOR_ADDENDUM})
    # 🧑💼 Ρόλος χρήστη (configurable roles — Executive/Commercial/Bid/...):
    if is_advisor:
        try:
            from backend.core.investsense.roles import role_addendum
            from backend.db.repositories.organization_repo import role_for_user

            _ra = role_addendum(await role_for_user(user_id))
            if _ra:
                messages.append({"role": "system", "content": _ra})
        except Exception as exc:  # noqa: BLE001 — το chat δεν σπάει ποτέ
            logger.warning("chat role context skipped for {}: {}", user_id, exc)
    # 🧠 Οργανωσιακή μνήμη — ο Κάλχας θυμάται τον οργανισμό!
    try:
        from backend.core.investsense.memory import (format_memories_block,
                                                     recent_memories)
        from backend.db.repositories import organization_repo as _org_repo

        _orgs = await _org_repo.list_orgs_for_user(user_id)
        if is_advisor and _orgs:
            _mems = await recent_memories(db, _orgs[0]["_id"], limit=5)
            messages.append({"role": "system",
                             "content": format_memories_block(_mems)})
    except Exception as exc:  # noqa: BLE001 — το chat δεν σπάει ποτέ
        logger.warning("chat memory context skipped for {}: {}", user_id, exc)
    # 🎨 Παρουσίαση (για ΟΛΟΥΣ — κάρτες/γραφήματα!)
    messages.append({"role": "system", "content": UI_ADDENDUM})
    messages.append({"role": "system", "content": KALCHAS_KNOWLEDGE_ADDENDUM})
    if history:
        for h in history[-12:]:  # cap history window
            role = h.get("role")
            content = h.get("content")
            if role in ("user", "assistant") and content:
                messages.append({"role": role, "content": content})
    messages.append({"role": "user", "content": user_message})

    # 🎯 Το UI δείχνει ΠΑΝΤΑ για ποιον μιλάει ο Κάλχας (πριν την πρώτη λέξη).
    yield {
        "type": "context",
        "context": {
            k: ctx.get(k) for k in (
                "surface", "mode", "label", "subject_name",
                "subject_vat", "note", "entity",
            )
        },
    }

    total_in = 0
    total_out = 0

    got_final = False
    try:
        for _ in range(MAX_TOOL_TURNS):
            # Streaming completion with tools
            stream = await client.chat.completions.create(
                model=settings.llm_model_chat,
                messages=messages,
                tools=tools,
                tool_choice="auto",
                temperature=0.3,
                max_tokens=4096,
                stream=True,
                stream_options={"include_usage": True},
                extra_body=NO_THINKING,
            )

            assistant_content_parts: list[str] = []
            tool_calls_buf: dict[int, dict[str, Any]] = {}
            usage_info: dict[str, int] | None = None

            async for chunk in stream:
                if chunk.usage:
                    usage_info = {
                        "input_tokens": chunk.usage.prompt_tokens or 0,
                        "output_tokens": chunk.usage.completion_tokens or 0,
                    }
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                if delta is None:
                    continue
                # Text delta
                if delta.content:
                    assistant_content_parts.append(delta.content)
                    yield {"type": "delta", "content": delta.content}
                # Tool calls (streamed in chunks)
                if delta.tool_calls:
                    for tc in delta.tool_calls:
                        idx = tc.index
                        slot = tool_calls_buf.setdefault(
                            idx,
                            {"id": tc.id or "", "name": "", "arguments": ""},
                        )
                        if tc.id:
                            slot["id"] = tc.id
                        if tc.function:
                            if tc.function.name:
                                slot["name"] += tc.function.name
                            if tc.function.arguments:
                                slot["arguments"] += tc.function.arguments

            if usage_info:
                total_in += usage_info["input_tokens"]
                total_out += usage_info["output_tokens"]

            assistant_text = "".join(assistant_content_parts)
            if assistant_text:
                audit_assistant_texts.append(assistant_text)

            # No tool calls → final answer reached
            if not tool_calls_buf:
                got_final = True
                break

            # Append assistant turn (with tool_calls) to history for the model
            assistant_msg: dict[str, Any] = {
                "role": "assistant",
                "content": assistant_text or None,
                "tool_calls": [
                    {
                        "id": tc["id"],
                        "type": "function",
                        "function": {
                            "name": tc["name"],
                            "arguments": tc["arguments"],
                        },
                    }
                    for tc in tool_calls_buf.values()
                ],
            }
            messages.append(assistant_msg)

            # Execute every tool call, yield events, append results
            for tc in tool_calls_buf.values():
                name = tc["name"]
                args_raw = tc["arguments"] or "{}"
                try:
                    args_parsed = json.loads(args_raw)
                except json.JSONDecodeError:
                    args_parsed = {"_raw": args_raw}
                yield {"type": "tool_call", "name": name, "arguments": args_parsed}

                result = await dispatch_tool(user_id, name, args_raw, is_authority=is_authority)
                yield {"type": "tool_result", "name": name, "result": result}

                if name in _MEMORY_TOOLS:
                    _remember_tender(user_id, result)

                audit_tools.append({
                    "name": name,
                    "args": args_parsed,
                    "result": _safe_truncate(json.dumps(result, ensure_ascii=False, default=str), 6000),
                    "error": result.get("error") if isinstance(result, dict) else None,
                })

                messages.append({
                    "role": "tool",
                    "tool_call_id": tc["id"],
                    "name": name,
                    "content": _safe_truncate(json.dumps(result, ensure_ascii=False, default=str), 16000),
                })

        # ── SYNTHESIS TURN: εξαντλήθηκαν τα turns χωρίς τελική απάντηση →
        # ΥΠΟΧΡΕΩΤΙΚΗ απάντηση με ό,τι βρέθηκε (ΠΟΤΕ κενό done!)
        if not got_final:
            try:
                messages.append({
                    "role": "user",
                    "content": ("Δώσε ΤΩΡΑ την τελική σου απάντηση στον χρήστη με "
                                "βάση ΜΟΝΟ ό,τι βρήκες παραπάνω — χωρίς άλλα "
                                "εργαλεία. Αν τα δεδομένα δεν αρκούν, πες το "
                                "ειλικρινά + τι θα βοηθούσε."),
                })
                final_stream = await client.chat.completions.create(
                    model=settings.llm_model_chat,
                    messages=messages,
                    temperature=0.3,
                    max_tokens=2500,
                    stream=True,
                    stream_options={"include_usage": True},
                    extra_body=NO_THINKING,
                )
                async for chunk in final_stream:
                    if chunk.usage:
                        total_in += chunk.usage.prompt_tokens or 0
                        total_out += chunk.usage.completion_tokens or 0
                    if not chunk.choices:
                        continue
                    d = chunk.choices[0].delta
                    if d and d.content:
                        audit_assistant_texts.append(d.content)
                        yield {"type": "delta", "content": d.content}
            except Exception as exc:  # noqa: BLE001 — ΠΟΤΕ δεν σκάει το stream
                logger.warning("synthesis turn failed: {}", exc)
                yield {"type": "delta", "content":
                       "Δεν κατάφερα να συνθέσω τελική απάντηση — δοκίμασε ξανά "
                       "ή πιο συγκεκριμένη ερώτηση."}

        cost = estimate_cost_eur(settings.llm_model_chat, total_in, total_out)
        audit_usage = {
            "input_tokens": total_in,
            "output_tokens": total_out,
            "cost_eur": cost,
            "model": settings.llm_model_chat,
        }
        if session_id:
            try:
                from backend.db.repositories import chat_repo

                await chat_repo.append_turn(
                    session_id,
                    user_id,
                    user_message=user_message,
                    assistant_text="\n\n".join(audit_assistant_texts) or None,
                    tool_events=audit_tools,
                    usage=audit_usage,
                    error=None,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("chat session log append failed for {}: {}", session_id, exc)
        yield {
            "type": "usage",
            "input_tokens": total_in,
            "output_tokens": total_out,
            "cost_eur": cost,
            "model": settings.llm_model_chat,
        }
        yield {"type": "done"}

    except Exception as e:
        logger.exception("chat_stream failed: {}", e)
        audit_error = str(e)
        if session_id:
            try:
                from backend.db.repositories import chat_repo

                await chat_repo.append_turn(
                    session_id,
                    user_id,
                    user_message=user_message,
                    assistant_text="\n\n".join(audit_assistant_texts) or None,
                    tool_events=audit_tools,
                    usage=audit_usage,
                    error=audit_error,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("chat session error log failed for {}: {}", session_id, exc)
        yield {"type": "error", "message": str(e)}
