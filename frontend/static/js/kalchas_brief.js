/* Graph-backed Kalchas login briefing (one per day). */
(function () {
    'use strict';

    function el(id) { return document.getElementById(id); }
    function esc(value) {
        return String(value == null ? '' : value)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;')
            .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }

    function close() {
        var modal = el('kalchas-brief');
        if (modal) modal.classList.add('hidden');
        try {
            localStorage.setItem('ts_kalchas_brief',
                new Date().toISOString().slice(0, 10));
        } catch (e) { /* ignore */ }
    }

    async function load() {
        var modal = el('kalchas-brief');
        var body = el('kalchas-brief-body');
        if (!modal || !body || typeof tsApi !== 'function') return;
        var today = new Date().toISOString().slice(0, 10);
        try {
            if (localStorage.getItem('ts_kalchas_brief') === today) return;
            var d = await tsApi('/api/agent/briefing');
            var reports = d.reports || [];
            var findings = d.findings || [];
            var urgent = d.urgent || [];
            if (!reports.length && !findings.length && !urgent.length) return;
            var html = '';
            if (reports.length) {
                html += '<div class="text-sm font-semibold text-slate-800">Τα reports σου είναι έτοιμα:</div>';
                reports.forEach(function (p) {
                    var c = p.counts || {};
                    html += '<a href="/cases" class="block border border-indigo-200 bg-indigo-50 rounded-lg p-3 hover:bg-indigo-100">'
                        + '<div class="font-semibold text-slate-900">' + esc(p.name || '') + '</div>'
                        + '<div class="text-xs text-slate-600 mt-1">'
                        + (c.tenders || 0) + ' διαγωνισμοί · '
                        + (c.ted || 0) + ' TED · '
                        + (c.deliberations || 0) + ' διαβουλεύσεις · '
                        + (c.no_value || 0) + ' χωρίς αξία</div></a>';
                });
            }
            if (urgent.length) {
                html += '<div class="text-xs text-amber-800 bg-amber-50 border border-amber-200 rounded-lg p-2 mt-2">'
                    + '⏰ ' + urgent.length + ' κοντινές προθεσμίες — η πιο κοντινή: '
                    + esc(urgent[0].title || '') + '</div>';
            }
            if (findings.length) {
                html += '<div class="text-xs text-slate-600 mt-2">🚩 '
                    + findings.length + ' findings προς έλεγχο</div>';
            }
            var questions = d.suggested_questions || [];
            if (questions.length) {
                html += '<div class="text-xs text-slate-500 mt-3">Ρώτησέ με:</div>'
                    + '<div class="flex flex-wrap gap-1 mt-1">'
                    + questions.map(function (q) {
                        return '<a href="/chat" class="text-[11px] border border-slate-300 rounded-full px-2 py-0.5 hover:bg-slate-100">'
                            + esc(q) + '</a>';
                    }).join('') + '</div>';
            }
            body.innerHTML = html;
            modal.classList.remove('hidden');
        } catch (e) { /* silent, briefing must never break the page */ }
    }

    document.addEventListener('DOMContentLoaded', function () {
        var closeBtn = el('kalchas-brief-close');
        if (closeBtn) closeBtn.addEventListener('click', close);
        var modal = el('kalchas-brief');
        if (modal) modal.addEventListener('click', function (e) {
            if (e.target === modal) close();
        });
        load();
    });
})();
