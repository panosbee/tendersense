/* TenderSense — Γράφος Δημόσιων Έργων (vanilla JS + vis-network, χωρίς Alpine) */
(function () {
    'use strict';

    let network = null;
    let currentData = null;

    function el(id) { return document.getElementById(id); }

    function escapeHtml(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }

    function fmtEuro(v) {
        if (v == null) return '—';
        return new Intl.NumberFormat('el-GR', { style: 'currency', currency: 'EUR', maximumFractionDigits: 0 }).format(v);
    }

    async function loadUnifiedModel() {
        const box = el('unified-model');
        if (!box) return;
        try {
            const m = await tsApi('/api/graph/unified/model');
            if (!m.available) {
                box.textContent = 'Model: δεν υπάρχει ενεργό artifact';
                return;
            }
            const gate = m.validation_gate && m.validation_gate.passed ? 'validation PASS' : 'validation pending';
            box.textContent = 'Model: ' + (m.status || 'experimental') + ' · ' +
                (m.validation_period || '—') + ' ' + gate +
                ' · predictions ' + (m.predictions_enabled ? 'ON' : 'OFF');
            const panel = el('unified-preview');
            if (panel) panel.classList.toggle('hidden', !m.preview_enabled);
        } catch (e) {
            box.textContent = 'Model: μη διαθέσιμο';
        }
    }

    async function loadUnifiedPreview() {
        const input = el('unified-preview-company');
        const target = el('unified-preview-result');
        const company = (input && input.value || '').trim();
        if (!company || !target) return;
        target.textContent = 'Φόρτωση preview…';
        try {
            const data = await tsApi('/api/graph/unified/preview?company=' +
                encodeURIComponent(company) + '&limit=10');
            const items = data.candidates || [];
            if (!items.length) {
                target.textContent = 'Δεν βρέθηκαν candidate authorities.';
                return;
            }
            target.innerHTML =
                '<div class="text-[11px] mb-1"><b>' + escapeHtml(data.company_name || data.company) +
                '</b> · ' + escapeHtml(data.model_status || 'experimental') +
                ' · rank-only</div>' +
                items.map(function (c) {
                    return '<div class="border-t border-amber-200 py-1.5 flex items-start gap-2 flex-wrap">' +
                        '<div class="flex-1 min-w-[220px]">' +
                        '<div><b>#' + c.rank + '</b> ' + escapeHtml(c.authority_label || c.authority) +
                        ' <span class="text-[10px] px-1 rounded bg-white border border-amber-200">' + escapeHtml(c.band) + '</span></div>' +
                        '<div class="text-[10px] text-amber-800">' + escapeHtml((c.why || []).join(' · ')) + '</div>' +
                        '</div>' +
                        '<div class="flex gap-1">' +
                        '<button data-feedback="relevant" data-company="' + escapeHtml(company) + '" data-authority="' + escapeHtml(c.authority) + '" class="px-2 py-1 rounded bg-emerald-600 text-white text-[10px]">✓</button>' +
                        '<button data-feedback="not_relevant" data-company="' + escapeHtml(company) + '" data-authority="' + escapeHtml(c.authority) + '" class="px-2 py-1 rounded bg-rose-600 text-white text-[10px]">✗</button>' +
                        '</div></div>';
                }).join('') + '<div class="text-[10px] text-amber-700 mt-1">' + escapeHtml(data.disclaimer || '') + '</div>';
            target.querySelectorAll('[data-feedback]').forEach(function (btn) {
                btn.addEventListener('click', function () { sendPreviewFeedback(btn); });
            });
        } catch (e) {
            target.innerHTML = '<span class="text-rose-700">' + escapeHtml(e.message || 'preview error') + '</span>';
        }
    }

    async function sendPreviewFeedback(btn) {
        try {
            await tsApi('/api/graph/unified/preview/feedback', {
                method: 'POST',
                body: {
                    company: btn.getAttribute('data-company'),
                    authority: btn.getAttribute('data-authority'),
                    verdict: btn.getAttribute('data-feedback'),
                },
            });
                        btn.textContent = '✓';
            btn.disabled = true;
        } catch (e) {
            btn.textContent = '!';
        }
    }

    async function loadUnifiedBrief() {
        const panel = el('unified-brief');
        const target = el('unified-brief-items');
        if (!panel || !target) return;
        try {
            const data = await tsApi('/api/graph/unified/brief');
            if (!data.available) {
                panel.classList.add('hidden');
                return;
            }
            panel.classList.remove('hidden');
            target.innerHTML = (data.insights || []).map(function (x) {
                const risk = x.kind === 'concentration';
                const box = risk ? 'bg-amber-50 border-amber-300' : 'bg-white/70 border-emerald-200';
                const title = risk ? 'text-amber-900' : 'text-emerald-900';
                const body = risk ? 'text-amber-800' : 'text-emerald-800';
                return '<div class="' + box + ' border rounded p-2">' +
                    '<div class="text-xs font-semibold ' + title + '">' + escapeHtml(x.title) + '</div>' +
                    '<div class="text-[11px] ' + body + ' mt-0.5">' + escapeHtml(x.detail) + '</div>' +
                    '</div>';
            }).join('');
            const period = el('unified-brief-period');
            if (period) {
                const p = data.period || {};
                const rw = data.recent_window || null;
                let text = p.label ? ('Περίοδος δημόσιων συμβάσεων: ' + p.label) : '';
                if (rw && rw.value_eur != null) {
                    const windowLabel = (rw.from || '').slice(0, 4) + '–' +
                        (rw.to || '').slice(0, 4);
                    text += ' · ' + windowLabel + ': €' +
                        Number(rw.value_eur).toLocaleString('el-GR', {maximumFractionDigits: 0}) +
                        ' σε ' + rw.contracts + ' συμβάσεις';
                }
                period.textContent = text;
            }
            const context = el('unified-brief-context');
            if (context) {
                context.textContent = [data.scope_note, data.comparison_note]
                    .filter(Boolean).join(' ');
            }
            const note = el('unified-brief-note');
            if (note) note.textContent = data.disclaimer || '';
            panel.querySelectorAll('[data-brief-feedback]').forEach(function (btn) {
                btn.addEventListener('click', async function () {
                    try {
                        await tsApi('/api/graph/unified/evidence/feedback', {
                            method: 'POST',
                            body: { module: 'brief', src: 'brief:group',
                                    dst: 'brief:group', relation: 'BRIEF',
                                    verdict: btn.getAttribute('data-brief-feedback') },
                        });
            btn.textContent = '✓';
                        btn.disabled = true;
                    } catch (e) { btn.textContent = '!'; }
                });
            });
        } catch (e) {
            panel.classList.add('hidden');
        }
    }

    async function loadUnifiedQuality() {
        const box = el('unified-quality');
        if (!box) return;
        try {
            const q = await tsApi('/api/graph/unified/quality');
            const t = q.by_temporal_quality || {};
            const domains = q.by_domain || {};
            const tiers = q.by_tier || {};
            box.innerHTML =
                '<b class="text-slate-800">' + Number(q.total || 0).toLocaleString('el-GR') + '</b> edges · ' +
                'event <b>' + Number(t.event || 0).toLocaleString('el-GR') + '</b> · ' +
                'aggregate <b>' + Number(t.aggregate || 0).toLocaleString('el-GR') + '</b> · ' +
                'snapshot <b>' + Number(t.snapshot || 0).toLocaleString('el-GR') + '</b> · ' +
                'A/B/C/D <b>' + [tiers.A || 0, tiers.B || 0, tiers.C || 0, tiers.D || 0].join('/') + '</b><br>' +
                '<span class="text-slate-400">' +
                Object.keys(domains).map(k => escapeHtml(k) + ' ' + Number(domains[k]).toLocaleString('el-GR')).join(' · ') +
                '</span>';
        } catch (e) {
            box.innerHTML = '<span class="text-rose-600">Unified graph: ' + escapeHtml(e.message || 'σφάλμα') + '</span>';
        }
    }

    function renderUnifiedEdges(target, data) {
        const items = data.items || [];
        if (!items.length) {
            target.innerHTML = '<span class="text-slate-400">Δεν βρέθηκαν edges.</span>';
            return;
        }
        const priority = { procurement: 0, market: 1, ownership: 2, intel: 3,
                           project: 4, tender: 5, semantic: 6 };
        const ordered = items.slice().sort((a, b) =>
            (priority[a.domain] == null ? 9 : priority[a.domain]) -
            (priority[b.domain] == null ? 9 : priority[b.domain]));
        target.innerHTML = ordered.slice(0, 12).map(e =>
            '<div class="border-t border-slate-100 py-1.5">' +
            '<div class="font-mono text-[11px] text-slate-700 break-all">' +
            escapeHtml(e.src) + ' <span class="text-indigo-600">→' + escapeHtml(e.relation) + '→</span> ' + escapeHtml(e.dst) + '</div>' +
            '<div class="text-[10px] text-slate-400">' +
            escapeHtml(e.domain) + ' · tier ' + escapeHtml(e.source_tier) + ' · ' +
            escapeHtml(e.temporal_quality) + ' · ' + escapeHtml(e.status) +
            (e.source ? ' · ' + escapeHtml(e.source) : '') + '</div></div>'
        ).join('');
    }

    async function loadUnifiedEntity() {
        const input = el('unified-entity');
        const target = el('unified-entity-result');
        const value = (input && input.value || '').trim();
        if (!value || !target) return;
        target.textContent = 'Φόρτωση…';
        try {
            const data = await tsApi('/api/graph/unified/entity/' + encodeURIComponent(value) + '?limit=50');
            renderUnifiedEdges(target, data);
        } catch (e) {
            target.innerHTML = '<span class="text-rose-600">' + escapeHtml(e.message || 'σφάλμα') + '</span>';
        }
    }

    async function loadUnifiedPath() {
        const src = (el('unified-src') && el('unified-src').value || '').trim();
        const dst = (el('unified-dst') && el('unified-dst').value || '').trim();
        const target = el('unified-path-result');
        if (!src || !dst || !target) return;
        target.textContent = 'Αναζήτηση path…';
        try {
            const params = new URLSearchParams({ src: src, dst: dst, max_hops: '3' });
            const data = await tsApi('/api/graph/unified/path?' + params.toString());
            if (!data.found) {
                target.innerHTML = '<span class="text-amber-600">Δεν βρέθηκε path έως 3 hops.</span>';
                return;
            }
            target.innerHTML = '<div class="text-emerald-700 font-semibold">' + data.hops + ' hop(s)</div>' +
                (data.edges || []).map(e =>
                    '<div class="font-mono text-[11px] text-slate-600">' +
                    escapeHtml(e.src) + ' →' + escapeHtml(e.relation) + '→ ' + escapeHtml(e.dst) + '</div>'
                ).join('');
        } catch (e) {
            target.innerHTML = '<span class="text-rose-600">' + escapeHtml(e.message || 'σφάλμα') + '</span>';
        }
    }

    function buildQuery() {
        const params = new URLSearchParams();
        const stageSel = el('graph-stage').value;
        const authority = el('graph-authority').value.trim();
        if (stageSel === 'live') {
            params.set('view', 'live');
        } else if (stageSel === 'all') {
            params.set('view', 'all');
        } else {
            params.set('view', 'all');
            params.set('stage', stageSel);
        }
        if (authority) params.set('authority_name', authority);
        params.set('include_authorities', el('graph-authnodes').checked ? 'true' : 'false');
        const qs = params.toString();
        return qs ? '?' + qs : '';
    }

    function renderLegend(data) {
        const box = el('graph-legend');
        box.innerHTML = (data.legend || []).map(l =>
            '<span class="inline-flex items-center gap-1.5 text-slate-600">' +
            '<span class="legend-dot" style="background:' + l.color + '"></span>' + escapeHtml(l.label) + '</span>'
        ).join('');
    }

    function stageLabel(stage) {
        return { funding_call: 'Πρόσκληση/χρηματοδότηση', included: 'Ένταξη',
                 tendered: 'Προκήρυξη/Σύμβαση', paid: 'Πληρωμές' }[stage] || stage || '—';
    }

    async function loadReviewQueue() {
        var box = el('review-list');
        if (!box) return;
        var token = localStorage.getItem('ts_token') || '';
        try {
            var r = await fetch('/api/graph/review-queue', {
                headers: { 'Authorization': 'Bearer ' + token }
            });
            var d = await r.json();
            var items = d.items || [];
            el('review-count').textContent = (d.total || 0) + ' σε εκκρεμότητα';
            if (!items.length) {
                box.innerHTML = '<div class="text-sm text-slate-400">Καθαρό — καμία εκκρεμότητα! 🎉</div>';
                return;
            }
            box.innerHTML = items.map(function (it) {
                return '<div class="border border-slate-100 rounded-lg p-3 flex items-start justify-between gap-3 flex-wrap">'
                    + '<div style="flex:1;min-width:240px">'
                    + '<div class="text-sm"><b>🏗️ ' + escapeHtml(it.project_title || it.project_key || '') + '</b></div>'
                    + '<div class="text-xs text-slate-500 mt-1">+ σύμβαση: <b>' + escapeHtml(it.contract_adam || '') + '</b> — ' + escapeHtml(it.doc_title || '') + '</div>'
                    + '<div class="text-xs text-amber-600 mt-1 font-bold">score ' + (it.score || 0) + '</div></div>'
                    + '<div class="flex gap-2 items-center">'
                    + '<button onclick="graphDecide(\'' + it.id + '\', true, this)" class="bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-bold px-3 py-1.5 rounded-lg">✓ Έγκριση</button>'
                    + '<button onclick="graphDecide(\'' + it.id + '\', false, this)" class="border border-rose-200 text-rose-600 hover:bg-rose-50 text-xs font-bold px-3 py-1.5 rounded-lg">✗ Απόρριψη</button>'
                    + '</div></div>';
            }).join('');
        } catch (e) {
            box.innerHTML = '<div class="text-xs text-slate-400">—</div>';
        }
    }

    window.graphDecide = async function (id, accept, btn) {
        btn.disabled = true;
        var token = localStorage.getItem('ts_token') || '';
        try {
            var r = await fetch('/api/graph/review-queue/' + id + '/decide', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json',
                           'Authorization': 'Bearer ' + token },
                body: JSON.stringify({ accept: accept })
            });
            if (!r.ok) throw new Error((await r.json()).detail || 'Σφάλμα');
            loadReviewQueue();
        } catch (e) {
            alert(e.message);
            btn.disabled = false;
        }
    };

    async function load() {
        const token = localStorage.getItem('ts_token');
        if (!token) { window.location.href = '/login'; return; }
        try {
            const data = await tsApi('/api/graph' + buildQuery());
            currentData = data;
            renderLegend(data);

            const nodes = new vis.DataSet((data.nodes || []).map(n => ({
                id: n.id, label: n.label, group: n.group,
                color: { background: n.color, border: '#ffffff' },
                size: n.size,
                title: n.label + (n.value_eur ? '\n' + fmtEuro(n.value_eur) : ''),
                raw: n,
            })));
            const edges = new vis.DataSet((data.edges || []).map(e => ({
                from: e.from, to: e.to,
                color: { color: '#64748b', highlight: '#4f46e5', opacity: 0.75 },
                smooth: { enabled: true, type: 'continuous' },
                width: 1.5,
            })));

            const container = el('graph-canvas');
            const options = {
                nodes: {
                    shape: 'dot',
                    font: { size: 11, color: '#334155', face: 'ui-sans-serif' },
                    borderWidth: 2,
                    shadow: { enabled: true, color: 'rgba(15,23,42,.25)', size: 8, x: 0, y: 2 },
                },
                edges: { hoverWidth: 3, selectionWidth: 3 },
                physics: {
                    enabled: true,
                    solver: 'barnesHut',
                    barnesHut: {
                        gravitationalConstant: -3000,
                        springLength: 140,
                        springConstant: 0.04,
                        damping: 0.45,
                        avoidOverlap: 0.3,
                    },
                    stabilization: { iterations: 200, fit: true },
                },
                interaction: { hover: true, tooltipDelay: 120, zoomView: true, dragView: true },
            };

            network = new vis.Network(container, { nodes, edges }, options);
            network.on('click', function (params) {
                if (!params.nodes || !params.nodes.length) return;
                const n = nodes.get(params.nodes[0]);
                showNodeInfo(n);
            });

            const s = data.stats || {};
            const mode = data.include_authorities
                ? s.authorities + ' φορείς'
                : (data.view === 'live' ? 'ζωντανές προκηρύξεις' : 'όλα τα στάδια');
            el('graph-stats').textContent =
                s.projects + ' έργα · ' + s.edges + ' συνδέσεις · ' + mode;
        } catch (e) {
            el('graph-canvas').innerHTML =
                '<div class="h-full flex items-center justify-center text-rose-600 text-sm">' +
                escapeHtml(e.message || 'Αποτυχία φόρτωσης γράφου') + '</div>';
        }
        loadReviewQueue();
    }

    function showNodeInfo(n) {
        const box = el('graph-node-info');
        const r = n.raw || {};
        if (!r || r.group === 'authority') {
            box.innerHTML =
                '<div class="font-semibold text-slate-900">🏛 ' + escapeHtml(r ? r.label : '') + '</div>' +
                '<div class="text-xs text-slate-500 mt-1">Φορέας — συνδέεται με τα έργα του γράφου. ' +
                'Φιλτράρισε με το όνομά του για τον δικό του γράφο.</div>';
            return;
        }
        box.innerHTML =
            '<div class="font-semibold text-slate-900 leading-snug">' + escapeHtml(r.label) + '</div>' +
            '<div class="mt-2 space-y-1 text-xs">' +
            '<div>Στάδιο: <b>' + escapeHtml(stageLabel(r.stage)) + '</b></div>' +
            '<div>Αξία: <b>' + escapeHtml(fmtEuro(r.value_eur)) + '</b></div>' +
            '<div>Κωδικός γράφου: <span class="font-mono">' + escapeHtml(r.key) + '</span></div>' +
            '<div class="text-slate-400">Φορείς: ' + escapeHtml((r.authorities || []).slice(0, 4).join(', ')) + '</div>' +
            '</div>';
    }

    function logout() {
        localStorage.removeItem('ts_token');
        localStorage.removeItem('ts_me_cache');
        localStorage.removeItem('ts_chat_session');
        window.location.href = '/';
    }

    // Role-aware header: ο φορέας ΔΕΝ βλέπει ποτέ τα προμηθευτικά links.
    async function applyRoleNav() {
        const token = localStorage.getItem('ts_token');
        if (!token) return;
        try {
            const me = await tsApi('/api/auth/me');
            const isAuthority = me && me.role === 'public_authority';
            document.querySelectorAll('[data-role="supplier"]').forEach(a => {
                a.style.display = isAuthority ? 'none' : '';
            });
            document.querySelectorAll('[data-role="authority"]').forEach(a => {
                a.style.display = isAuthority ? '' : 'none';
            });
        } catch (e) { /* supplier default */ }
    }

    document.addEventListener('DOMContentLoaded', function () {
        // Logout ΠΡΩΤΑ — να μην πέφτει από άλλα σφάλματα.
        const logoutBtn = el('graph-logout');
        if (logoutBtn) {
            logoutBtn.addEventListener('click', function (e) { e.preventDefault(); logout(); });
        }
        const applyBtn = el('graph-apply');
        if (applyBtn) applyBtn.addEventListener('click', load);
        const stageSel = el('graph-stage');
        if (stageSel) stageSel.addEventListener('change', load);
        const authNodes = el('graph-authnodes');
        if (authNodes) authNodes.addEventListener('change', load);
        const resetBtn = el('graph-reset');
        if (resetBtn) {
            resetBtn.addEventListener('click', function () {
                if (stageSel) stageSel.value = 'live';
                const authInput = el('graph-authority');
                if (authInput) authInput.value = '';
                if (authNodes) authNodes.checked = false;
                load();
            });
        }
        const authInput = el('graph-authority');
        if (authInput) {
            authInput.addEventListener('keydown', function (e) {
                if (e.key === 'Enter') load();
            });
        }
        const unifiedEntityBtn = el('unified-entity-load');
        if (unifiedEntityBtn) unifiedEntityBtn.addEventListener('click', loadUnifiedEntity);
        const unifiedEntityInput = el('unified-entity');
        if (unifiedEntityInput) {
            unifiedEntityInput.addEventListener('keydown', function (e) {
                if (e.key === 'Enter') loadUnifiedEntity();
            });
        }
        const previewBtn = el('unified-preview-load');
        if (previewBtn) previewBtn.addEventListener('click', loadUnifiedPreview);
        const previewInput = el('unified-preview-company');
        if (previewInput) {
            previewInput.addEventListener('keydown', function (e) {
                if (e.key === 'Enter') loadUnifiedPreview();
            });
        }
        const unifiedPathBtn = el('unified-path-load');
        if (unifiedPathBtn) unifiedPathBtn.addEventListener('click', loadUnifiedPath);
        const unifiedDst = el('unified-dst');
        if (unifiedDst) {
            unifiedDst.addEventListener('keydown', function (e) {
                if (e.key === 'Enter') loadUnifiedPath();
            });
        }
        applyRoleNav();
        loadUnifiedQuality();
        loadUnifiedModel();
        loadUnifiedBrief();
        // Deep link: /graph?authority=… — προγεμίζει το φίλτρο φορέα
        const q = new URLSearchParams(window.location.search).get('authority');
        if (q && authInput) authInput.value = q;
        load();
    });
})();
