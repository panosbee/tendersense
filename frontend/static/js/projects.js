/* TenderSense — Έργα σε εξέλιξη (vanilla JS, χωρίς Alpine) */
(function () {
    'use strict';

    function el(id) { return document.getElementById(id); }
    function esc(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }
    function fmtDate(iso) {
        if (!iso) return '—';
        try { return new Date(iso).toLocaleDateString('el-GR', { day: '2-digit', month: '2-digit', year: 'numeric' }); }
        catch (e) { return '—'; }
    }
    function fmtEuro(v) {
        if (v == null) return '—';
        return new Intl.NumberFormat('el-GR', { style: 'currency', currency: 'EUR', maximumFractionDigits: 0 }).format(v);
    }

    var STAGE = {
        included: { label: 'Εντάχθηκε', cls: 'bg-emerald-100 text-emerald-800' },
        commitment: { label: 'Ανάληψη', cls: 'bg-indigo-100 text-indigo-800' },
        technical_sheet: { label: 'Τεχνικό δελτίο', cls: 'bg-sky-100 text-sky-800' },
        consultation: { label: 'Διαβούλευση', cls: 'bg-amber-100 text-amber-800' },
        tendered: { label: 'Προκηρύχθηκε', cls: 'bg-violet-100 text-violet-800' },
    };

    var projects = [];
    var twinsByKey = {};

    function twinBudget(tw) {
        var budget = ((tw || {}).fields || {}).budget || {};
        if (budget.abstained) return null;
        var v = budget.value || {};
        return v.last != null ? v.last : (v.max != null ? v.max : (v.min != null ? v.min : null));
    }

    function twinWindow(tw) {
        var w = ((tw || {}).fields || {}).publication_window || {};
        if (w.abstained) return null;
        var v = w.value || {};
        return (v.from || v.to) ? { from: v.from, to: v.to } : null;
    }

    function renderStats() {
        var stats = [
            { label: 'Έργα', value: projects.length },
            { label: 'Με προϋπολογισμό (twin)', value: projects.filter(function (p) { return twinBudget(twinsByKey[p.key]) != null; }).length },
            { label: 'Με παράθυρο προκήρυξης', value: projects.filter(function (p) { return twinWindow(twinsByKey[p.key]) != null; }).length },
            { label: 'Προκηρύχθηκαν', value: projects.filter(function (p) { return p.current_stage === 'tendered'; }).length },
        ];
        el('prj-stats').innerHTML = stats.map(function (s) {
            return '<div class="card !p-3"><div class="text-[11px] uppercase text-slate-500">' + s.label
                + '</div><div class="text-xl font-bold">' + s.value + '</div></div>';
        }).join('');
    }

    function historyHtml(p) {
        var hist = p.stage_history || [];
        if (!hist.length) return '';
        var rows = hist.slice(-6).map(function (h) {
            var st = STAGE[h.stage] || { label: h.stage || '—' };
            return '<div class="text-xs text-slate-500">' + esc(st.label) + ' · ' + fmtDate(h.date)
                + ' <span class="text-slate-400">(' + esc(h.source || '') + ')</span></div>';
        }).join('');
        return '<details class="mt-3"><summary class="text-xs text-slate-500 cursor-pointer">Ιστορικό σταδίων ('
            + hist.length + ')</summary><div class="mt-1 space-y-0.5">' + rows + '</div></details>';
    }

    function render() {
        var q = (el('prj-q').value || '').trim().toLowerCase();
        var stage = el('prj-stage').value;
        var box = el('prj-list');
        box.innerHTML = '';
        var filtered = projects.filter(function (p) {
            if (stage && p.current_stage !== stage) return false;
            if (q) {
                var hay = ((p.canonical_title || '') + ' ' + (p.organization_name || '') + ' '
                    + (p.authorities || []).join(' ')).toLowerCase();
                if (hay.indexOf(q) === -1) return false;
            }
            return true;
        });
        if (!filtered.length) {
            box.innerHTML = '<p class="text-sm text-slate-400">Κανένα έργο για το φίλτρο.</p>';
            return;
        }
        filtered.forEach(function (p) {
            var tw = twinsByKey[p.key];
            var budget = twinBudget(tw);
            var win = twinWindow(tw);
            var st = STAGE[p.current_stage] || { label: p.current_stage || '—', cls: 'bg-slate-100 text-slate-600' };
            var div = document.createElement('div');
            div.className = 'card';
            div.innerHTML =
                '<div class="flex items-start justify-between gap-3 flex-wrap">'
                + '<div class="min-w-0">'
                + '<div class="font-semibold text-slate-900">' + esc(p.canonical_title || p.organization_name || '(χωρίς τίτλο)') + '</div>'
                + '<div class="text-xs text-slate-500 mt-1">' + esc((p.authorities || []).slice(0, 3).join(' · ') || '—') + '</div>'
                + '</div>'
                + '<span class="badge ' + st.cls + '">' + esc(st.label) + '</span>'
                + '</div>'
                + '<div class="grid grid-cols-2 md:grid-cols-4 gap-3 mt-3 text-sm">'
                + '<div><div class="text-[11px] uppercase text-slate-400">Προϋπολογισμός (twin)</div><div class="font-semibold">'
                + (budget != null ? fmtEuro(budget) : '—') + '</div></div>'
                + '<div><div class="text-[11px] uppercase text-slate-400">Παράθυρο προκήρυξης</div><div class="font-semibold">'
                + (win ? (fmtDate(win.from) + ' – ' + fmtDate(win.to)) : '—') + '</div></div>'
                + '<div><div class="text-[11px] uppercase text-slate-400">Έγγραφα</div><div class="font-semibold">'
                + (p.documents_count != null ? esc(p.documents_count) : '—') + '</div></div>'
                + '<div><div class="text-[11px] uppercase text-slate-400">Τελευταίο σήμα</div><div class="font-semibold">'
                + fmtDate(p.last_seen) + '</div></div>'
                + '</div>'
                + historyHtml(p)
                + '<div class="mt-3 flex gap-3 flex-wrap">'
                + '<a href="/radar" class="text-xs text-indigo-700 hover:underline">Άνοιξε στο Radar (twin &amp; γράφος) →</a>'
                + '<a href="/opportunities" class="text-xs text-slate-500 hover:text-indigo-700">Opportunities →</a>'
                + '</div>';
            box.appendChild(div);
        });
    }

    async function load() {
        el('prj-msg').textContent = 'Φόρτωση…';
        try {
            var results = await Promise.all([
                tsApi('/api/agent/projects?limit=100'),
                tsApi('/api/agent/twins?limit=100').catch(function () { return { items: [] }; }),
            ]);
            projects = (results[0] && results[0].items) || [];
            twinsByKey = {};
            ((results[1] && results[1].items) || []).forEach(function (tw) {
                if (tw.key) twinsByKey[tw.key] = tw;
            });
            el('prj-msg').textContent = projects.length + ' έργα · ενημέρωση '
                + new Date().toLocaleTimeString('el-GR');
            renderStats();
            render();
        } catch (e) {
            el('prj-msg').textContent = 'Σφάλμα φόρτωσης: ' + (e.message || '');
        }
    }

    document.addEventListener('DOMContentLoaded', function () {
        el('prj-logout').addEventListener('click', function (e) {
            e.preventDefault();
            localStorage.removeItem('ts_token');
            localStorage.removeItem('ts_me_cache');
            localStorage.removeItem('ts_chat_session');
            window.location.href = '/';
        });
        el('prj-q').addEventListener('input', render);
        el('prj-stage').addEventListener('change', render);
        load();
    });
})();
