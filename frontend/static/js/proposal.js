/* TenderSense — «Η προσφορά σου» (vanilla JS, χωρίς Alpine) */
(function () {
    'use strict';

    function el(id) { return document.getElementById(id); }

    function escapeHtml(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }

    function renderMarkdown(text) {
        if (!text) return '';
        let s = escapeHtml(text);
        s = s.replace(/```([\s\S]*?)```/g, (_, code) =>
            '<pre class="bg-slate-100 rounded p-2 my-2 overflow-x-auto text-xs"><code>' + code + '</code></pre>');
        s = s.replace(/`([^`]+)`/g, '<code>$1</code>');
        s = s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
        s = s.replace(/^### (.+)$/gm, '<h3>$1</h3>');
        s = s.replace(/^## (.+)$/gm, '<h2>$1</h2>');
        s = s.replace(/(^|\n)([-*] .+(?:\n[-*] .+)*)/g, (_, lead, block) => {
            const items = block.split(/\n/).map(l => l.replace(/^[-*]\s+/, ''))
                .map(li => '<li>' + li + '</li>').join('');
            return lead + '<ul>' + items + '</ul>';
        });
        s = s.replace(/\n/g, '<br>');
        return s;
    }

    function fmtEuro(v) {
        if (v == null || v === '') return '—';
        return new Intl.NumberFormat('el-GR', { style: 'currency', currency: 'EUR', maximumFractionDigits: 0 }).format(v);
    }

    function fmtDate(iso) {
        if (!iso) return '—';
        try { return new Date(iso).toLocaleString('el-GR', { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' }); }
        catch (e) { return '—'; }
    }

    function renderExportGate(gate) {
        const box = el('p-export-gate');
        const button = el('p-export');
        if (!box) return;
        const ready = Boolean(gate && gate.ready);
        box.classList.remove('hidden');
        box.className = 'mt-4 rounded-lg border p-3 text-sm ' + (ready
            ? 'border-emerald-200 bg-emerald-50 text-emerald-900'
            : 'border-rose-200 bg-rose-50 text-rose-900');
        if (ready) {
            box.innerHTML = '<b>Export gate: READY</b><div class="text-xs mt-1">' +
                escapeHtml(gate.message || '') + '</div>';
            if (button) { button.disabled = false; button.classList.remove('opacity-50'); }
            return;
        }
        const rows = (gate && gate.blocking || []).slice(0, 6).map(function (row) {
            return '<li class="mt-0.5"><b>' + escapeHtml(row.status || '') + '</b> ? ' +
                escapeHtml((row.text || '').slice(0, 140)) +
                (row.owner_role ? ' ? owner: ' + escapeHtml(row.owner_role) : '') +
                (row.due_at ? ' ? due: ' + escapeHtml(String(row.due_at).slice(0, 10)) : '') + '</li>';
        }).join('');
        box.innerHTML = '<b>Export gate: BLOCKED</b><div class="text-xs mt-1">' +
            escapeHtml((gate && gate.message) || 'Η εξαγωγή δεν είναι έτοιμη.') + '</div>' +
            (rows ? '<ul class="text-xs mt-2 list-disc pl-4">' + rows + '</ul>' : '') +
            '<div class="text-xs mt-2">Άνοιξε το <a class="underline font-semibold" href="' +
            escapeHtml((gate && gate.bid_room_url) || '/bid-rooms') + '">Bid Room</a> για να κλείσεις τις εκκρεμότητες.</div>';
        if (button) { button.disabled = true; button.classList.add('opacity-50'); }
    }

    async function loadExportGate(tenderId) {
        try {
            const res = await fetch('/api/agents/proposal/' + tenderId + '/export-gate', {
                headers: { 'Authorization': 'Bearer ' + localStorage.getItem('ts_token') },
                cache: 'no-store',
            });
            if (!res.ok) return;
            renderExportGate(await res.json());
        } catch (e) { /* keep export enabled if gate check fails */ }
    }

    document.addEventListener('DOMContentLoaded', async function () {
        el('proposal-logout').addEventListener('click', function (e) {
            e.preventDefault();
            localStorage.removeItem('ts_token');
            localStorage.removeItem('ts_me_cache');
            localStorage.removeItem('ts_chat_session');
            window.location.href = '/';
        });
        el('p-back').addEventListener('click', function () {
            history.length > 1 ? history.back() : (window.location.href = '/opportunities');
        });

        const parts = window.location.pathname.split('/');
        const tenderId = parts[parts.length - 1];
        const token = localStorage.getItem('ts_token');
        if (!token) { window.location.href = '/login'; return; }

        const loadingText = el('proposal-loading-text');
        const phrases = [
            'Διαβάζει τη διακήρυξη…',
            'Συνθέτει τη συμμόρφωση…',
            'Γράφει την επιστολή υποβολής…',
            'Οργανώνει τα δικαιολογητικά…',
        ];
        let pi = 0;
        const phraseTimer = setInterval(function () {
            pi = (pi + 1) % phrases.length;
            loadingText.textContent = phrases[pi];
        }, 3500);

        try {
            const d = await tsApi('/api/agents/proposal/' + tenderId);
            clearInterval(phraseTimer);
            el('proposal-loading').classList.add('hidden');

            const p = d.payload || {};
            el('p-title').textContent = d.tender_title || '—';
            el('p-authority').textContent = d.authority_name || '—';
            el('p-company').textContent = d.company_name || '—';
            el('p-deadline').textContent = fmtDate(d.deadline);

            el('p-rationale').innerHTML = p.decision_rationale
                ? '<div class="bg-indigo-50 border border-indigo-200 rounded-lg p-3 text-sm text-indigo-900 leading-relaxed">'
                  + renderMarkdown(p.decision_rationale) + '</div>'
                : '';

            const sections = (p.sections || []).map(s =>
                '<h2>' + escapeHtml(s.title || '') + '</h2>' + renderMarkdown(s.body_md || '')).join('');
            if (!sections) {
                el('p-sections').innerHTML =
                    '<div class="bg-amber-50 border border-amber-200 rounded-lg p-4 text-sm text-amber-900">'
                    + 'Το προσχέδιο βγήκε ατελές — πάτησε «Αναγέννηση» για πλήρη έκδοση.</div>'
                    + '<button id="p-regen" class="mt-2 bg-amber-600 hover:bg-amber-700 text-white px-4 py-2 rounded-lg text-sm">↻ Αναγέννηση</button>';
                el('p-regen').addEventListener('click', async function () {
                    window.location.reload();
                    // force re-run — το reload ξαναφέρνει cached· force μέσω query
                });
                el('p-regen').addEventListener('click', function () {
                    tsApi('/api/agents/proposal/' + tenderId + '?force=true', { method: 'POST' })
                        .then(function () { window.location.reload(); })
                        .catch(function () { window.location.reload(); });
                });
                el('p-regen').addEventListener('click', function () {
                    tsApi('/api/agents/proposal/' + tenderId + '?force=true', { method: 'POST' })
                        .then(function () { window.location.reload(); })
                        .catch(function () { window.location.reload(); });
                });
            } else {
                el('p-sections').innerHTML = sections;
            }

            if (p.suggested_total_price_eur != null) {
                el('p-pricing').innerHTML =
                    '<h2 class="text-lg font-bold text-slate-900">Οικονομική προσφορά</h2>'
                    + '<div class="mt-2 text-sm text-slate-800">Προτεινόμενο σύνολο: <b class="text-emerald-700">'
                    + fmtEuro(p.suggested_total_price_eur) + '</b>'
                    + (p.suggested_discount_pct != null ? ' · έκπτωση <b>' + p.suggested_discount_pct + '%</b>' : '')
                    + (p.pricing_strategy ? ' · στρατηγική: <b>' + escapeHtml(p.pricing_strategy) + '</b>' : '')
                    + '</div>';
            } else {
                el('p-pricing').classList.add('hidden');
            }

            const checklist = p.checklist || [];
            el('p-checklist').innerHTML = checklist.length
                ? '<h2 class="text-lg font-bold text-slate-900 mb-2">Checklist δικαιολογητικών</h2>'
                  + checklist.map(c =>
                    '<div class="flex items-start gap-2 text-sm py-1">'
                    + '<span class="mt-0.5">' + (c.have_it ? '✅' : '⬜') + '</span>'
                    + '<span class="text-slate-800">' + escapeHtml(c.label || '') + '</span>'
                    + (c.notes ? '<span class="text-xs text-slate-500"> — ' + escapeHtml(c.notes) + '</span>' : '')
                    + '</div>').join('')
                : '';

            const gaps = p.gaps || [];
            el('p-gaps').innerHTML = gaps.length
                ? '<h2 class="text-lg font-bold text-slate-900 mb-2">Κενά & κίνδυνοι</h2>'
                  + gaps.map(g =>
                    '<div class="border-l-2 pl-3 py-1.5 text-sm ' +
                    (g.severity === 'blocker' ? 'border-rose-500 bg-rose-50/50' : 'border-amber-400') + '">'
                    + '<span class="font-semibold ' + (g.severity === 'blocker' ? 'text-rose-700' : 'text-amber-700') + '">'
                    + (g.severity === 'blocker' ? '⛔ ' : '⚠️ ') + escapeHtml(g.description || '') + '</span>'
                    + (g.mitigation ? '<div class="text-xs text-slate-500 mt-0.5">Λύση: ' + escapeHtml(g.mitigation) + '</div>' : '')
                    + '</div>').join('')
                : '';

            el('p-disclaimer').textContent = d.disclaimer || '';
            el('p-export').addEventListener('click', async function () {
                const res = await fetch('/api/agents/proposal/' + tenderId + '/export?format=docx', {
                    headers: { 'Authorization': 'Bearer ' + token },
                });
                if (!res.ok) {
                    alert('Αποτυχία εξαγωγής');
                    return;
                }
                const blob = await res.blob();
                const a = document.createElement('a');
                a.href = URL.createObjectURL(blob);
                a.download = 'proposal.docx';
                a.click();
                URL.revokeObjectURL(a.href);
            });

            el('proposal-doc').classList.remove('hidden');
            loadExportGate(tenderId);
        } catch (e) {
            clearInterval(phraseTimer);
            el('proposal-loading').classList.add('hidden');
            const err = el('proposal-error');
            err.textContent = e.message || 'Αποτυχία προετοιμασίας πρότασης';
            err.classList.remove('hidden');
        }
    });
})();
