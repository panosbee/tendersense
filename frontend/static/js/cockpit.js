/* TenderSense — Cockpit (vanilla JS, χωρίς Alpine) */
(function () {
    'use strict';

    function el(id) { return document.getElementById(id); }
    function esc(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }
    function fmtEuro(v) {
        if (v == null) return '—';
        return new Intl.NumberFormat('el-GR', { style: 'currency', currency: 'EUR', maximumFractionDigits: 0 }).format(v);
    }

    function card(title, value, sub, tone) {
        const tones = {
            danger: 'text-rose-700', warn: 'text-amber-700',
            ok: 'text-emerald-700', neutral: 'text-slate-900',
        };
        return '<div class="bg-white border border-slate-200 rounded-xl p-4">'
            + '<div class="text-xs uppercase tracking-wide text-slate-500">' + esc(title) + '</div>'
            + '<div class="text-2xl font-bold mt-1 ' + (tones[tone] || 'text-slate-900') + '">' + value + '</div>'
            + (sub ? '<div class="text-xs text-slate-400 mt-0.5">' + esc(sub) + '</div>' : '')
            + '</div>';
    }

    document.addEventListener('DOMContentLoaded', async function () {
        el('cp-logout').addEventListener('click', function (e) {
            e.preventDefault();
            localStorage.removeItem('ts_token');
            localStorage.removeItem('ts_me_cache');
            localStorage.removeItem('ts_chat_session');
            window.location.href = '/';
        });
        try {
            const d = await tsApi('/api/cockpit');
            const cards = [
                card('Εκκρεμείς εγκρίσεις',
                     (d.decisions.pending_actions + d.decisions.pending_bid_approvals),
                     d.decisions.pending_bid_approvals + ' Bid Rooms προς έγκριση',
                     (d.decisions.pending_actions + d.decisions.pending_bid_approvals) > 0 ? 'warn' : 'ok'),
                card('Προθεσμίες 7ημ χωρίς απόφαση', d.risk.deadlines_7d_without_decision,
                     d.risk.guarantees_90d + ' εγγυητικές λήγουν σε 90 ημέρες',
                     d.risk.deadlines_7d_without_decision > 0 ? 'danger' : 'ok'),
                card('Συμβάσεις που λήγουν', d.risk.contracts_expiring, 'status expiring',
                     d.risk.contracts_expiring > 0 ? 'warn' : 'ok'),
                card('Ενεργές συμβάσεις', d.revenue.active_contracts,
                     'αξία ' + fmtEuro(d.revenue.total_value_eur), 'neutral'),
                card('Εισπράξεις', fmtEuro(d.revenue.total_paid_eur),
                     'υπόλοιπο ' + fmtEuro(d.revenue.outstanding_eur), 'ok'),
            ];
            el('cp-cards').innerHTML = cards.join('');

            const stages = d.pipeline.bid_rooms || {};
            const stageLabel = {
                draft: 'Draft', team_assembled: 'Ομάδα', plan_ready: 'Πλάνο',
                approved: 'Εγκεκριμένα', submitted: 'Υποβλήθηκαν',
                won: 'Κερδήθηκαν', lost: 'Χάθηκαν', cancelled: 'Ακυρώθηκαν',
            };
            const rows = Object.entries(stages).map(function ([k, v]) {
                return '<div class="flex justify-between py-1 border-b border-slate-100">'
                    + '<span>' + esc(stageLabel[k] || k) + '</span><b>' + v + '</b></div>';
            }).join('');
            el('cp-pipeline').innerHTML = rows || '<p class="text-slate-400 text-xs">—</p>';

            const core = d.core_24h || {};
            const coreRows = Object.entries(core).map(function ([k, v]) {
                return '<div class="flex justify-between py-1 border-b border-slate-100">'
                    + '<span class="font-mono text-xs">' + esc(k) + '</span><b>' + v + '</b></div>';
            }).join('');
            el('cp-core').innerHTML = coreRows || '<p class="text-slate-400 text-xs">Καμία κίνηση — ο πυρήνας ήσυχος.</p>';
        } catch (e) {
            const errEl = el('cp-error');
            if (errEl) errEl.textContent = e.message || 'Αποτυχία φόρτωσης cockpit';
        }
    });
})();
