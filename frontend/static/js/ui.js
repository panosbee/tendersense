/* TenderSense OS — shared UI helpers (design system mini).
 *
 * ΜΙΑ πηγή αλήθειας για labels/χρώματα/μορφοποίηση — χρησιμοποιείται από
 * τις σελίδες που θέλουν συνέπεια (morning, investsense, ...).
 * Καθαρά functions — καμία εξάρτηση, κανένα side effect.
 */
(function () {
    var STAGE_LABELS = {
        tender: 'Σε διαγωνισμό',
        market_testing: 'Market testing',
        tender_preparation: 'Προετοιμασία διαγωνισμού',
        announced: 'Ανακοινώθηκε',
        planning: 'Σχεδιασμός',
        awarded: 'Ανατέθηκε',
        feasibility: 'Μελέτη σκοπιμότητας',
        environmental_permit: 'Περιβαλλοντική άδεια (ΑΕΠΟ)',
        funding_call: 'Πρόσκληση χρηματοδότησης',
        included: 'Ένταξη χρηματοδότησης',
        commitment: 'Ανάληψη δέσμευσης',
        corporate_action: 'Εταιρική πράξη',
        ma: 'Συναλλαγή M&A',
        ppp: 'ΣΔΙΤ'
    };
    var STAGE_CLASSES = {
        tender: 'ui-stage-amber',
        market_testing: 'ui-stage-violet',
        awarded: 'ui-stage-emerald',
        environmental_permit: 'ui-stage-teal',
        included: 'ui-stage-emerald',
        funding_call: 'ui-stage-sky',
        announced: 'ui-stage-slate',
        planning: 'ui-stage-slate'
    };

    window.tsStageLabel = function (stage) {
        var s = String(stage || '');
        return STAGE_LABELS[s] || s || '';
    };
    window.tsStageClass = function (stage) {
        return STAGE_CLASSES[String(stage || '')] || 'ui-stage-slate';
    };
    window.tsEuroShort = function (v) {
        if (!v && v !== 0) return '';
        var n = Number(v);
        if (!isFinite(n) || n <= 0) return '';
        if (n >= 1e9) return (n / 1e9).toFixed(2) + ' δισ. €';
        if (n >= 1e6) return Math.round(n / 1e6) + ' εκ. €';
        return Math.round(n).toLocaleString('el-GR') + ' €';
    };
    window.tsFmtDate = function (v) {
        if (!v) return '—';
        try {
            return new Date(v).toLocaleDateString('el-GR',
                { year: 'numeric', month: 'short', day: 'numeric' });
        } catch (e) { return String(v); }
    };
})();
