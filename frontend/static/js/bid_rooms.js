/* TenderSense — Bid Rooms (vanilla JS, χωρίς Alpine) */
(function () {
    'use strict';

    const NEXT_STAGE = {
        draft: 'team_assembled',
        team_assembled: 'plan_ready',
        plan_ready: 'approved',
        approved: 'submitted',
    };
    const STAGE_LABEL = {
        draft: 'Draft', team_assembled: 'Ομάδα έτοιμη', plan_ready: 'Πλάνο έτοιμο',
        approved: 'Εγκεκριμένο', submitted: 'Υποβλήθηκε', won: 'Κερδήθηκε',
        lost: 'Χάθηκε', cancelled: 'Ακυρώθηκε',
    };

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

    let rooms = [];
    let selectedId = null;

    function statusClass(status) {
        if (status === 'submitted' || status === 'won') return 'bg-emerald-100 text-emerald-800';
        if (status === 'lost' || status === 'cancelled') return 'bg-rose-100 text-rose-800';
        if (status === 'approved') return 'bg-indigo-100 text-indigo-800';
        return 'bg-amber-100 text-amber-800';
    }

    async function load() {
        el('br-error').textContent = '';
        try {
            const data = await tsApi('/api/bid-rooms');
            rooms = data.items || [];
            renderList();
        } catch (e) {
            const errEl = el('br-error');
            if (errEl) errEl.textContent = e.message || 'Αποτυχία φόρτωσης';
            const emptyEl = el('br-list-empty');
            if (emptyEl) {
                emptyEl.style.display = '';
                emptyEl.textContent = 'Σφάλμα φόρτωσης.';
            }
        }
    }

    function renderList() {
        const box = el('br-list');
        const emptyEl = el('br-list-empty');
        box.innerHTML = '';
        if (!rooms.length) {
            if (emptyEl) {
                emptyEl.style.display = '';
                emptyEl.textContent = 'Κανένα Bid Room ακόμα. Δημιούργησε το πρώτο σου.';
            }
            return;
        }
        if (emptyEl) emptyEl.style.display = 'none';
        rooms.forEach(function (r) {
            const div = document.createElement('div');
            div.className = 'card cursor-pointer hover:border-violet-400'
                + (r.id === selectedId ? ' ring-2 ring-violet-500' : '');
            div.innerHTML =
                '<div class="font-semibold text-slate-900 text-sm leading-snug">' + esc(r.title) + '</div>'
                + '<div class="text-xs text-slate-500 mt-1">' + esc(r.authority_name)
                + (r.owner_email ? ' · 👤 ' + esc(r.owner_email) : '') + '</div>'
                + '<div class="text-[10px] text-slate-400 font-mono mt-0.5">ID: ' + esc(r.id) + '</div>'
                + '<div class="flex items-center justify-between mt-2 text-xs">'
                + '<span class="status-badge ' + statusClass(r.status) + '">' + (STAGE_LABEL[r.status] || r.status) + '</span>'
                + '<span class="text-slate-400">' + fmtDate(r.deadline) + '</span></div>';
            div.addEventListener('click', function () { selectedId = r.id; renderList(); renderDetail(); });
            box.appendChild(div);
        });
    }

    function renderDetail() {
        const r = rooms.find(function (x) { return x.id === selectedId; });
        const box = el('br-detail');
        if (!r) { box.innerHTML = '<p class="text-sm text-slate-400">Επίλεξε Bid Room.</p>'; return; }
        const next = NEXT_STAGE[r.status];
        const checklistHtml = (r.checklist || []).map(function (c) {
            const st = c.status || 'needs_review';
            const color = st === 'covered' ? 'text-emerald-700'
                : (st === 'missing' ? 'text-rose-700' : 'text-amber-700');
            const icon = st === 'covered' ? '✓' : (st === 'missing' ? '✕' : '•');
            return '<div class="text-xs flex items-start gap-2 py-0.5"><span class="'
                + color + ' font-bold">' + icon + '</span>'
                + '<span class="text-slate-700">' + esc(c.requirement) + '</span>'
                + '<span class="ml-auto text-[10px] text-slate-400">' + esc(st) + '</span></div>';
        }).join('');
        const tasksHtml = (r.workback || []).map(function (t) {
            return '<label class="flex items-start gap-2 text-sm py-1.5 cursor-pointer">'
                + '<input type="checkbox" data-task="' + t.id + '" ' + (t.done ? 'checked' : '')
                + ' class="mt-0.5 accent-violet-600">'
                + '<span class="' + (t.done ? 'line-through text-slate-400' : 'text-slate-800') + '">'
                + esc(t.title) + '</span>'
                + '<span class="text-xs text-slate-400 ml-auto shrink-0">' + esc(t.role) + ' · ' + fmtDate(t.due_at) + '</span>'
                + '</label>';
        }).join('');
        const teamHtml = (r.team || []).map(function (m) {
            return '<span class="text-xs bg-slate-100 rounded px-2 py-0.5">' + esc(m.name) + ' · ' + esc(m.role) + '</span>';
        }).join(' ');
        const transitionsHtml = (r.transitions || []).map(function (tr) {
            return '<div class="text-xs text-slate-500 py-0.5">' + esc((STAGE_LABEL[tr.from] || tr.from))
                + ' → <b>' + esc((STAGE_LABEL[tr.to] || tr.to)) + '</b> · ' + fmtDate(tr.at) + '</div>';
        }).join('');

        box.innerHTML =
            '<div class="flex items-start justify-between gap-3">'
            + '<div><h2 class="text-lg font-bold text-slate-900">' + esc(r.title) + '</h2>'
            + '<div class="text-sm text-slate-500">' + esc(r.authority_name) + ' · ' + fmtEuro(r.estimated_value_eur)
            + ' · λήξη ' + fmtDate(r.deadline) + '</div>'
            + '<div class="text-xs text-slate-400 mt-1">ID: <code class="bg-slate-100 px-1.5 py-0.5 rounded font-mono select-all">' + esc(r.id) + '</code> '
            + '<button id="br-copy-id" class="text-violet-600 hover:text-violet-800 font-semibold">⧉ Αντιγραφή</button></div></div>'
            + '<span class="status-badge ' + statusClass(r.status) + '">' + (STAGE_LABEL[r.status] || r.status) + '</span></div>'
            + '<div class="mt-3"><div class="text-xs font-semibold text-slate-500 uppercase">Ομάδα</div>'
            + '<div class="flex flex-wrap gap-1.5 mt-1">' + (teamHtml || '<span class="text-xs text-slate-400">—</span>') + '</div></div>'
            + '<div class="mt-3"><div class="text-xs font-semibold text-slate-500 uppercase">Workback</div>'
            + '<div class="mt-1">' + (tasksHtml || '<span class="text-xs text-slate-400">—</span>') + '</div></div>'
            + (checklistHtml
                ? '<div class="mt-3"><div class="text-xs font-semibold text-slate-500 uppercase">Checklist</div>'
                  + '<div class="mt-1">' + checklistHtml + '</div></div>'
                : '')
            + (transitionsHtml
                ? '<div class="mt-3 border-t border-slate-100 pt-2"><div class="text-xs font-semibold text-slate-500 uppercase">Μεταβάσεις</div>'
                  + transitionsHtml + '</div>'
                : '')
            + '<div class="mt-4 border-t border-slate-200 pt-3">'
            + '<div class="flex items-center justify-between gap-2">'
            + '<div class="text-xs font-semibold text-slate-500 uppercase">Requirements</div>'
            + '<div class="flex gap-1.5"><button id="br-req-extract" class="text-xs bg-indigo-600 hover:bg-indigo-700 text-white px-2.5 py-1.5 rounded-lg">Εξαγωγή</button>'
            + '<button id="br-req-match" class="text-xs bg-emerald-700 hover:bg-emerald-800 text-white px-2.5 py-1.5 rounded-lg">Match evidence</button>'
            + '<button id="br-req-index" class="text-xs border border-slate-300 text-slate-700 px-2.5 py-1.5 rounded-lg">Index</button>'
            + '<button id="br-req-semantic" class="text-xs border border-emerald-300 text-emerald-700 px-2.5 py-1.5 rounded-lg">Semantic</button></div>'
            + '</div><div id="br-req-list" class="mt-2 text-xs text-slate-500">Φόρτωση…</div></div>'
            + '<div class="mt-4 border-t border-slate-200 pt-3">'
            + '<div class="flex items-center justify-between gap-2">'
            + '<div class="text-xs font-semibold text-slate-500 uppercase">Proposal draft</div>'
            + '<div class="flex gap-1.5"><button id="br-prop-generate" class="text-xs bg-violet-700 hover:bg-violet-800 text-white px-2.5 py-1.5 rounded-lg">Generate LLM draft</button>'
            + '<button id="br-prop-export" class="text-xs bg-slate-800 hover:bg-slate-900 text-white px-2.5 py-1.5 rounded-lg">Export Word</button></div>'
            + '</div><div id="br-prop-list" class="mt-2 text-xs text-slate-500">Φόρτωση…</div></div>'
            + (next
                ? '<button id="br-next" class="mt-4 w-full bg-violet-700 hover:bg-violet-800 text-white py-2 rounded-lg text-sm font-semibold">'
                  + '→ Επόμενο στάδιο: ' + (STAGE_LABEL[next] || next) + '</button>'
                : '<p class="mt-4 text-xs text-slate-400 text-center">Η διαδικασία ολοκληρώθηκε — δεν υπάρχει επόμενο.</p>');

        const copyIdBtn = el('br-copy-id');
        if (copyIdBtn) {
            copyIdBtn.addEventListener('click', function () {
                navigator.clipboard.writeText(r.id).then(function () {
                    copyIdBtn.textContent = '✓ αντιγράφηκε';
                    setTimeout(function () { copyIdBtn.textContent = '📋 αντιγραφή'; }, 1500);
                });
            });
        }

        const reqExtract = el('br-req-extract');
        if (reqExtract) reqExtract.addEventListener('click', async function () {
            const out = el('br-req-list');
            if (out) out.textContent = 'Εξαγωγή απαιτήσεων από τον Analyzer…';
            try {
                await tsApi('/api/bid-rooms/' + r.id + '/requirements/extract', { method: 'POST' });
                await loadRequirements(r.id);
            } catch (e) {
                if (out) out.textContent = e.message || 'Αποτυχία εξαγωγής. Χρειάζεται πρώτα Analyzer.';
            }
        });
        const reqIndex = el('br-req-index');
        if (reqIndex) reqIndex.addEventListener('click', async function () {
            const out = el('br-req-list');
            if (out) out.textContent = 'Δημιουργία Qdrant index για το evidence…';
            try {
                const res = await tsApi('/api/bid-rooms/' + r.id + '/compliance/index', { method: 'POST' });
                if (out) out.textContent = 'Indexed ' + (res.indexed || 0) + ' evidence items.';
            } catch (e) {
                if (out) out.textContent = e.message || 'Αποτυχία indexing.';
            }
        });
        const reqSemantic = el('br-req-semantic');
        if (reqSemantic) reqSemantic.addEventListener('click', async function () {
            const out = el('br-req-list');
            if (out) out.textContent = 'Semantic matching με embeddings… (μπορεί να πάρει λίγο)';
            try {
                await tsApi('/api/bid-rooms/' + r.id + '/compliance/match?semantic=true', { method: 'POST' });
                await loadRequirements(r.id);
            } catch (e) {
                if (out) out.textContent = e.message || 'Αποτυχία semantic matching.';
            }
        });
        const reqMatch = el('br-req-match');
        if (reqMatch) reqMatch.addEventListener('click', async function () {
            const out = el('br-req-list');
            if (out) out.textContent = 'Matching requirements με εταιρικό evidence…';
            try {
                await tsApi('/api/bid-rooms/' + r.id + '/compliance/match', { method: 'POST' });
                await loadRequirements(r.id);
            } catch (e) {
                if (out) out.textContent = e.message || 'Αποτυχία matching.';
            }
        });
        loadRequirements(r.id);
        const propGenerate = el('br-prop-generate');
        if (propGenerate) propGenerate.addEventListener('click', async function () {
            const out = el('br-prop-list');
            propGenerate.disabled = true;
            try {
                const job = await tsApi('/api/bid-rooms/' + r.id + '/proposal/jobs', { method: 'POST' });
                for (let i = 0; i < 120; i += 1) {
                    const state = await tsApi('/api/bid-rooms/' + r.id + '/proposal/jobs/' + job.job_id);
                    if (out) out.textContent = 'LLM draft · ' + (state.step || state.status) + ' · ' + (state.percent || 0) + '%';
                    if (state.status === 'completed') { await loadProposal(r.id); return; }
                    if (state.status === 'failed' || state.status === 'cancelled') { if (out) out.textContent = state.error || 'Draft cancelled'; return; }
                    await new Promise(function (resolve) { setTimeout(resolve, 2000); });
                }
                if (out) out.textContent = 'Draft is taking too long';
            } catch (e) {
                if (out) out.textContent = e.message || 'Draft failed';
            } finally {
                propGenerate.disabled = false;
            }
        });
        const propExport = el('br-prop-export');
        if (propExport) propExport.addEventListener('click', async function () {
            const out = el('br-prop-list');
            if (out) out.textContent = 'Έλεγχος gates και εξαγωγή…';
            try {
                const res = await fetch('/api/bid-rooms/' + r.id + '/proposal/export', {
                    headers: { 'Authorization': 'Bearer ' + localStorage.getItem('ts_token') },
                    cache: 'no-store',
                });
                if (!res.ok) {
                    let detail = null;
                    try { detail = await res.json(); } catch (e) { /* no json */ }
                    const info = (detail && detail.detail) || detail || {};
                    const pending = (info.pending || []).slice(0, 5).map(function (row) {
                        return '<li>' + esc(row.title) + ' ? ' + esc(row.status) + '</li>';
                    }).join('');
                    if (out) out.innerHTML = '<div class="text-rose-700"><b>Export blocked</b><div>' +
                        esc(info.message || 'Δεν πληρούνται οι προϋποθέσεις export.') + '</div>' +
                        (pending ? '<ul class="list-disc pl-4 mt-1">' + pending + '</ul>' : '') +
                        '<div class="mt-1">Άνοιξε το Bid Room και ολοκλήρωσε compliance/approvals.</div></div>';
                    return;
                }
                const blob = await res.blob();
                const a = document.createElement('a');
                a.href = URL.createObjectURL(blob);
                a.download = 'bid_proposal.docx';
                a.click();
                URL.revokeObjectURL(a.href);
            } catch (e) {
                if (out) out.textContent = e.message || 'Αποτυχία export.';
            }
        });
        loadProposal(r.id);
        loadAudit(r.id);

        const afBtn = el('br-autofill');
        if (afBtn) afBtn.addEventListener('click', async function () {
            const out = el('br-v2out');
            out.textContent = 'Auto-fill από Compliance Matrix…';
            try {
                const res = await tsApi('/api/bid-rooms/' + r.id + '/autofill', { method: 'POST' });
                out.textContent = res.ok
                    ? ('Ενημερώθηκαν ' + (res.added || 0) + ' απαιτήσεις (σύνολο ' + (res.total || 0) + ').')
                    : (res.reason || 'Δεν έγινε auto-fill.');
                if (res.ok) { await load(); renderDetail(); }
            } catch (e) { out.textContent = e.message || 'Σφάλμα'; }
        });
        const nvBtn = el('br-newversion');
        if (nvBtn) nvBtn.addEventListener('click', async function () {
            const out = el('br-v2out');
            const note = prompt('Σημείωση έκδοσης (προαιρετικό):') || '';
            try {
                const res = await tsApi('/api/bid-rooms/' + r.id + '/versions', {
                    method: 'POST', body: JSON.stringify({ note: note }),
                });
                out.textContent = '📸 Αποθηκεύτηκε έκδοση v' + res.version + '.';
            } catch (e) { out.textContent = e.message || 'Σφάλμα'; }
        });
        const vhBtn = el('br-versions');
        if (vhBtn) vhBtn.addEventListener('click', async function () {
            const out = el('br-v2out');
            out.textContent = 'Φόρτωση εκδόσεων…';
            try {
                const res = await tsApi('/api/bid-rooms/' + r.id + '/versions');
                if (!res.items || !res.items.length) {
                    out.textContent = 'Δεν υπάρχουν εκδόσεις ακόμα.';
                    return;
                }
                out.innerHTML = res.items.map(function (v) {
                    return '<div class="py-0.5">• v' + v.version + ' — '
                        + esc(v.status || '') + ' · ' + fmtDate(v.created_at)
                        + (v.note ? ' · ' + esc(v.note) : '') + '</div>';
                }).join('');
            } catch (e) { out.textContent = e.message || 'Σφάλμα'; }
        });
        const stBtn = el('br-savetpl');
        if (stBtn) stBtn.addEventListener('click', async function () {
            const out = el('br-v2out');
            const name = prompt('Όνομα template:', r.title || '');
            if (!name) return;
            try {
                await tsApi('/api/bid-rooms/' + r.id + '/save-template', {
                    method: 'POST', body: JSON.stringify({ name: name }),
                });
                out.textContent = '💾 Αποθηκεύτηκε ως template.';
            } catch (e) { out.textContent = e.message || 'Σφάλμα'; }
        });

        box.querySelectorAll('input[data-task]').forEach(function (input) {
            input.addEventListener('change', async function () {
                try {
                    const updated = await tsApi('/api/bid-rooms/' + r.id + '/tasks', {
                        method: 'PATCH',
                        body: JSON.stringify({ task_id: input.getAttribute('data-task'), done: input.checked }),
                    });
                    const idx = rooms.findIndex(function (x) { return x.id === r.id; });
                    rooms[idx] = updated;
                    renderDetail();
                } catch (e) {
                    el('br-error').textContent = e.message || 'Αποτυχία ενημέρωσης εργασίας';
                    input.checked = !input.checked;
                }
            });
        });
        const nextBtn = el('br-next');
        if (nextBtn) {
            nextBtn.addEventListener('click', async function () {
                try {
                    const updated = await tsApi('/api/bid-rooms/' + r.id + '/transition', {
                        method: 'POST',
                        body: JSON.stringify({ to_stage: next }),
                    });
                    const idx = rooms.findIndex(function (x) { return x.id === r.id; });
                    rooms[idx] = updated;
                    renderList();
                    renderDetail();
                } catch (e) {
                    el('br-error').textContent = e.message || 'Αποτυχία μετάβασης';
                }
            });
        }
    }

    const REQUIREMENT_CATEGORY = {
        participation_document: 'Δικαιολογητικό',
        technical_capacity: 'Τεχνική ικανότητα',
        financial_capacity: 'Οικονομική επάρκεια',
        technical_specification: 'Τεχνική προδιαγραφή',
        methodology: 'Μεθοδολογία',
        staffing: 'Στελέχωση',
        timeline: 'Χρονοδιάγραμμα',
        guarantee: 'Εγγυητική',
        deliverable: 'Παραδοτέο',
        contract_term: 'Συμβατικός όρος',
        other: 'Άλλο',
    };

    const ASSESSMENT_STYLE = {
        verified: ['VERIFIED', 'border-emerald-300 bg-emerald-50 text-emerald-900'],
        needs_review: ['NEEDS REVIEW', 'border-amber-300 bg-amber-50 text-amber-900'],
        missing: ['MISSING', 'border-rose-300 bg-rose-50 text-rose-900'],
        non_compliant: ['NON-COMPLIANT', 'border-slate-400 bg-slate-100 text-slate-900'],
    };

    async function loadRequirements(roomId) {
        const out = el('br-req-list');
        if (!out) return;
        try {
            const results = await Promise.all([
                tsApi('/api/bid-rooms/' + roomId + '/requirements'),
                tsApi('/api/bid-rooms/' + roomId + '/compliance').catch(function () { return {}; }),
            ]);
            const data = results[0] || {};
            const compliance = results[1] || {};
            if (!data.total) {
                out.innerHTML = '<span class="text-slate-400">Δεν έχουν εξαχθεί απαιτήσεις. Πάτησε «Εξαγωγή».</span>';
                return;
            }
            const assessments = {};
            (compliance.assessments || []).forEach(function (row) { assessments[row.requirement_id] = row; });
            const rows = (data.requirements || []).slice(0, 40).map(function (req) {
                const assessment = assessments[req.id] || null;
                const mandatory = req.mandatory ? '<span class="text-rose-700 font-semibold">υποχρεωτικό</span>' : 'προαιρετικό';
                const style = assessment ? (ASSESSMENT_STYLE[assessment.status] || [assessment.status, 'border-slate-200 bg-white text-slate-700']) : ['—', 'border-slate-200 bg-white text-slate-500'];
                const gap = assessment && assessment.gap ? '<div class="text-[10px] text-rose-700 mt-1">' + esc(assessment.gap.slice(0, 140)) + '</div>' : '';
                const action = assessment && assessment.action ? '<div class="text-[10px] text-slate-500 mt-1">' + esc(assessment.action.slice(0, 140)) + '</div>' : '';
                const matches = (assessment && assessment.matches) || [];
                const evidenceCount = matches.reduce(function (count, match) {
                    return count + ((match.evidence_refs || []).length);
                }, 0);
                const matchHtml = matches.length
                    ? '<div class="flex flex-wrap gap-1 mt-1.5">' + matches.slice(0, 3).map(function (match) {
                        return '<span class="text-[10px] bg-slate-100 border border-slate-200 text-slate-700 rounded px-1.5 py-0.5">'
                            + esc(match.label || match.candidate_type) + ' · ' + Math.round((match.score || 0) * 100) + '%</span>';
                    }).join('') + '</div>'
                    : '';
                let firstCitation = null;
                matches.some(function (match) {
                    (match.evidence_refs || []).some(function (ref) {
                        if (ref.quote) { firstCitation = ref; return true; }
                        return false;
                    });
                    return Boolean(firstCitation);
                });
                const citationHtml = firstCitation
                    ? '<div class="text-[10px] text-slate-500 mt-1 border-l-2 border-slate-300 pl-2">'
                        + (firstCitation.page_number ? 'σελ. ' + firstCitation.page_number + ' · ' : '')
                        + '“' + esc(String(firstCitation.quote).slice(0, 180)) + '”</div>'
                    : '';
                const controls = assessment
                    ? '<div class="flex flex-wrap gap-1 mt-1.5">'
                        + '<button data-assess-act="assign" data-assessment="' + esc(assessment.id) + '" data-requirement="' + esc(req.id) + '" class="text-[10px] border border-slate-300 rounded px-1.5 py-0.5">Ανάθεση</button>'
                        + (assessment.status === 'verified'
                            ? '<span class="text-[10px] text-emerald-700 font-semibold px-1.5 py-0.5">VERIFIED</span>'
                            : '<button data-assess-act="approve" data-assessment="' + esc(assessment.id) + '" data-requirement="' + esc(req.id) + '" class="text-[10px] bg-emerald-700 text-white rounded px-1.5 py-0.5">Έγκριση</button>')
                        + '<button data-assess-act="reject" data-assessment="' + esc(assessment.id) + '" data-requirement="' + esc(req.id) + '" class="text-[10px] border border-rose-300 text-rose-700 rounded px-1.5 py-0.5">Μη συμμόρφωση</button>'
                        + '</div>'
                    : '';
                return '<div class="border border-slate-200 rounded-lg p-2">'
                    + '<div class="flex items-center justify-between gap-2">'
                    + '<span class="font-mono text-[10px] text-slate-400">' + esc(req.source_key || '') + '</span>'
                    + '<span class="text-[10px] px-1.5 py-0.5 rounded border ' + style[1] + ' font-semibold">' + esc(style[0]) + '</span></div>'
                    + '<div class="text-slate-800 mt-1">' + esc((req.text || '').slice(0, 180)) + '</div>'
                    + '<div class="text-[10px] text-slate-400 mt-1">' + esc(REQUIREMENT_CATEGORY[req.category] || req.category || 'Άλλο')
                    + ' · ' + esc(req.stage || '') + ' · ' + mandatory
                    + (assessment ? ' · owner: ' + esc(assessment.owner_role || '—')
                        + (assessment.due_at ? ' · due: ' + esc(String(assessment.due_at).slice(0, 10)) : '') : '') + '</div>'
                    + matchHtml + citationHtml
                    + (evidenceCount ? '<div class="text-[10px] text-slate-400 mt-1">evidence refs: ' + evidenceCount + '</div>' : '')
                    + gap + action + controls + '</div>';
            }).join('');
            const counts = compliance.by_status || {};
            const gate = compliance.gate || {};
            const gateText = gate.ready
                ? '<span class="text-emerald-700 font-semibold">Export gate: READY</span>'
                : '<span class="text-rose-700 font-semibold">Export gate: BLOCKED</span> · '
                    + (gate.missing || 0) + ' missing · ' + (gate.needs_review || 0) + ' review';
            out.innerHTML = '<div class="text-slate-700 mb-1"><b>' + data.total + '</b> απαιτήσεις · '
                + (data.mandatory || 0) + ' υποχρεωτικές · '
                + (counts.verified || 0) + ' verified · ' + (counts.needs_review || 0) + ' review · '
                + (counts.missing || 0) + ' missing</div><div class="text-[11px] mb-1">' + gateText + '</div>'
                + '<div class="space-y-1">' + rows + '</div>';
            bindAssessmentActions(out, roomId);
        } catch (e) {
            out.innerHTML = '<span class="text-rose-600">' + esc(e.message || 'Σφάλμα φόρτωσης απαιτήσεων') + '</span>';
        }
    }

    function bindAssessmentActions(out, roomId) {
        out.querySelectorAll('[data-assess-act]').forEach(function (button) {
            button.addEventListener('click', async function () {
                const act = button.getAttribute('data-assess-act');
                const assessmentId = button.getAttribute('data-assessment');
                const body = {};
                if (act === 'assign') {
                    const role = prompt('Owner role (legal / finance / technical / hr / bid_manager):', 'bid_manager');
                    if (!role) return;
                    const due = prompt('Due date (YYYY-MM-DD):', '');
                    body.owner_role = role;
                    if (due) body.due_at = due;
                } else if (act === 'approve') {
                    if (!confirm('Να επισημανθεί ως VERIFIED;')) return;
                    body.status = 'verified';
                    body.approved = true;
                } else if (act === 'reject') {
                    const note = prompt('Αιτιολογία μη συμμόρφωσης:', '');
                    if (note === null) return;
                    body.status = 'non_compliant';
                    body.notes = note;
                }
                try {
                    await tsApi('/api/bid-rooms/' + roomId + '/compliance/' + assessmentId, {
                        method: 'PATCH',
                        body: JSON.stringify(body),
                    });
                    await loadRequirements(roomId);
                } catch (e) {
                    const outBox = el('br-req-list');
                    if (outBox) outBox.textContent = e.message || 'Αποτυχία ενημέρωσης assessment.';
                }
            });
        });
    }

    async function loadProposal(roomId) {
        const out = el('br-prop-list');
        if (!out) return;
        try {
            const data = await tsApi('/api/bid-rooms/' + roomId + '/proposal');
            const sections = data.sections || [];
            if (!sections.length) {
                out.innerHTML = '<span class="text-slate-400">Δεν υπάρχει draft. Πάτησε «Generate LLM draft».</span>';
                return;
            }
            const rows = sections.map(function (section) {
                const approved = section.status === 'approved';
                return '<details ' + (approved ? '' : 'open ') + 'class="border border-slate-200 rounded-lg p-2">' +
                    '<summary class="cursor-pointer flex items-center justify-between gap-2">' +
                    '<b>' + esc(section.title || section.section_key) + '</b>' +
                    '<span class="text-[10px] ' + (approved ? 'text-emerald-700' : 'text-slate-400') + '">' +
                    esc(section.status || 'draft') + ' · v' + esc(section.version || 1) + '</span></summary>' +
                    '<div class="mt-2 text-[11px] text-slate-700 whitespace-pre-wrap">' +
                    esc(String(section.body_md || '').slice(0, 1200)) + '</div>' +
                    '<div class="mt-1 text-[10px] text-slate-400">citations: ' + ((section.citations || []).length) + '</div>' +
                    (approved ? '' : '<button data-prop-approve="' + esc(section.id) + '" class="mt-2 text-[10px] bg-emerald-700 text-white rounded px-2 py-1">Έγκριση ενότητας</button>') +
                    '</details>';
            }).join('');
            out.innerHTML = '<div class="mb-2 text-slate-600"><b>' + sections.length + '</b> ενότητες</div><div class="space-y-1">' + rows + '</div>';
            out.querySelectorAll('[data-prop-approve]').forEach(function (button) {
                button.addEventListener('click', async function () {
                    try {
                        await tsApi('/api/bid-rooms/' + roomId + '/proposal/' + button.getAttribute('data-prop-approve'), {
                            method: 'PATCH', body: JSON.stringify({ status: 'approved' }),
                        });
                        await loadProposal(roomId);
                    } catch (e) {
                        out.textContent = e.message || 'Αποτυχία έγκρισης.';
                    }
                });
            });
        } catch (e) {
            out.innerHTML = '<span class="text-rose-600">' + esc(e.message || 'Σφάλμα φόρτωσης proposal') + '</span>';
        }
    }

    async function loadAudit(roomId) {
        const out = el('br-audit-list');
        if (!out) return;
        try {
            const data = await tsApi('/api/bid-rooms/' + roomId + '/audit?limit=100');
            const rows = (data.items || []).map(function (row) {
                return '<div class="border-t border-slate-100 py-1">' +
                    '<b>' + esc(row.action || '') + '</b> ? ' + esc(row.entity_type || '') +
                    (row.previous ? ' ? ' + esc(row.previous) + ' ? ' + esc(row.current || '') : '') +
                    '<div class="text-[10px] text-slate-400">' + esc(row.at || '') +
                    (row.metadata && row.metadata.sha256 ? ' ? sha256 ' + esc(String(row.metadata.sha256).slice(0, 12)) : '') +
                    '</div></div>';
            }).join('');
            out.innerHTML = rows || '<span class="text-slate-400">Καμία εγγραφή audit.</span>';
        } catch (e) {
            out.innerHTML = '<span class="text-rose-600">' + esc(e.message || 'Σφάλμα audit') + '</span>';
        }
    }

    async function loadTenderOptions() {
        const sel = el('br-new-tender');
        if (!sel) return;
        try {
            const data = await tsApi('/api/matches?limit=200');
            const seen = new Map();
            (data.items || []).forEach(function (m) {
                if (m.tender_id && !seen.has(m.tender_id)) {
                    seen.set(m.tender_id, (m.tender_title || 'Χωρίς τίτλο')
                        + (m.tender_authority_name ? ' · ' + m.tender_authority_name : ''));
                }
            });
            if (!seen.size) {
                sel.innerHTML = '<option value="">— Δεν βρέθηκαν matches —</option>';
                return;
            }
            sel.innerHTML = '<option value="">— Επίλεξε διαγωνισμό —</option>'
                + Array.from(seen.entries()).map(function (entry) {
                    return '<option value="' + esc(entry[0]) + '">' + esc(entry[1]) + '</option>';
                }).join('');
        } catch (e) {
            sel.innerHTML = '<option value="">— Σφάλμα φόρτωσης —</option>';
        }
    }

    document.addEventListener('DOMContentLoaded', function () {
        el('br-logout').addEventListener('click', function (e) {
            e.preventDefault();
            localStorage.removeItem('ts_token');
            localStorage.removeItem('ts_me_cache');
            localStorage.removeItem('ts_chat_session');
            window.location.href = '/';
        });
        el('br-new-btn').addEventListener('click', function () {
            el('br-new-form').classList.toggle('hidden');
        });
        el('br-create-btn').addEventListener('click', async function () {
            const tenderId = el('br-new-tender').value.trim();
            const msg = el('br-new-msg');
            msg.className = 'text-xs mt-2';
            if (!tenderId) { msg.textContent = 'Διάλεξε διαγωνισμό από τη λίστα.'; msg.className += ' text-rose-600'; return; }
            try {
                await tsApi('/api/bid-rooms', {
                    method: 'POST',
                    body: JSON.stringify({ tender_id: tenderId }),
                });
                msg.textContent = 'Δημιουργήθηκε ✓';
                msg.className += ' text-emerald-600';
                el('br-new-tender').value = '';
                await load();
            } catch (e) {
                msg.textContent = e.message || 'Αποτυχία';
                msg.className += ' text-rose-600';
            }
        });
        load();
        loadTenderOptions();
    });
})();
