/* TenderSense — Dark Room (vanilla JS, isolated OSINT view!) */
(function () {
    'use strict';

    function el(id) { return document.getElementById(id); }
    function esc(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;')
            .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }

    function render(d) {
        const pool = d.pool || {};
        el('dr-total').textContent = pool.total || 0;
        el('dr-linked').textContent = pool.linked_to_graph || 0;
        el('dr-gr').textContent = pool.gr_relevant || 0;
        el('dr-dormant').textContent = d.dormant_count || 0;

        const badge = el('dr-enabled');
        if (d.enabled) {
            badge.textContent = 'ΕΝΕΡΓΟ';
            badge.className = 'align-middle text-xs px-2 py-0.5 rounded-full bg-emerald-900 text-emerald-300 font-bold';
        } else {
            badge.textContent = '🔒 ΑΝΕΝΕΡΓΟ (μόνο συλλογή)';
            badge.className = 'align-middle text-xs px-2 py-0.5 rounded-full bg-amber-900 text-amber-300 font-bold';
        }

        const box = el('dr-signals');
        const rows = d.relevant_signals || [];
        if (!rows.length) {
            box.innerHTML = '<div class="text-sm text-slate-500">Κανένα σχετικό signal ακόμα. '
                + 'Τα νέα signals εμφανίζονται εδώ όταν αφορούν οντότητες του γράφου ή την Ελλάδα.</div>';
            return;
        }
        box.innerHTML = rows.map(s => {
            const verified = (s.entities || []).map(e =>
                '<span class="dr-chip" title="Επαληθευμένο στον γράφο">✓ ' + esc(e.name || e) + '</span>').join('');
            const proposed = (s.llm_entities || []).map(e =>
                '<span class="dr-chip opacity-60" title="AI-identified — υπό επαλήθευση">' + esc(e) + '</span>').join('');
            const themes = (s.themes || []).map(t =>
                '<span class="dr-theme">' + esc(t) + '</span>').join(' ');
            const gr = s.gr ? '<span class="dr-gr">GR</span> ' : '';
            const verdict = s.verdict
                ? '<span class="' + (s.verdict === 'YES' ? 'dr-verdict-yes' : 'dr-verdict-maybe')
                  + '">' + esc(s.verdict) + '</span> '
                : '';
            const link = s.url
                ? ' · <a href="' + esc(s.url) + '" target="_blank" rel="noopener" class="text-indigo-400 hover:underline">πηγή ↗</a>'
                : '';
            const pathList = (s.graph_paths || []);
            const pathHtml = pathList.length
                ? '<div class="mt-1 text-[11px] text-indigo-300">Graph: ' +
                  esc(String(pathList[0].from || '').replace('signal:', '')) + ' →' +
                  esc(pathList[0].relation || '') + '→ ' +
                  esc(String(pathList[0].to || '').replace('project:', '')) + '</div>'
                : '';
            return '<div class="border border-slate-800 rounded-lg p-3">'
                + '<div class="text-sm text-slate-200">' + esc(s.summary || '') + '</div>'
                + '<div class="mt-2 flex flex-wrap items-center gap-1">'
                + gr + themes + verdict + verified + proposed
                + '<span class="text-[11px] text-slate-500 ml-auto">'
                + esc(s.source || '') + ' · ' + esc((s.collected_at || '').slice(0, 16).replace('T', ' '))
                + link + '</span>' + pathHtml + '</div></div>';
        }).join('');
    }

    function renderSyntheses(list) {
        const box = el('dr-syntheses');
        if (!list || !list.length) {
            box.innerHTML = '<div class="text-sm text-slate-500">Καμία σύνθεση ακόμα — '
                + 'οι συνθέσεις δημιουργούνται από το triage.</div>';
            return;
        }
        box.innerHTML = list.map(function (s, i) {
            const badge = s.verdict === 'YES'
                ? '<span class="dr-verdict-yes">YES</span>'
                : '<span class="dr-verdict-maybe">' + esc(s.verdict || 'MAYBE') + '</span>';
            const h = esc(s.headline || '');
            const long = h.length > 320;
            const body = long
                ? '<span id="syn-short-' + i + '">' + h.slice(0, 320) + '…</span>'
                  + '<span id="syn-full-' + i + '" style="display:none">' + h + '</span> '
                  + '<button data-syn="' + i + '" class="dr-more text-indigo-400 text-xs hover:underline">Περισσότερα ↓</button>'
                : h;
            const reasoning = s.reasoning
                ? '<div class="mt-2 text-xs text-slate-400 border-l-2 border-slate-700 pl-2">'
                  + '<b>Συλλογισμός:</b> ' + esc(s.reasoning) + '</div>'
                : '';
            const research = (s.research_papers && s.research_papers.length)
                ? '<div class="mt-2 text-xs text-slate-400 border-l-2 border-indigo-700 pl-2">'
                  + '<b>🔬 Έρευνα:</b> '
                  + s.research_papers.map(function (p) {
                      return '<a href="' + esc(p.url) + '" target="_blank"'
                          + ' rel="noopener" class="text-indigo-400 hover:underline">'
                          + esc((p.title || '').slice(0, 90)) + '</a>';
                  }).join(' · ')
                  + '</div>'
                : '';
            return '<div class="border border-slate-800 rounded-lg p-3">'
                + '<div class="text-sm text-slate-200">' + body + '</div>'
                + reasoning
                + research
                + '<div class="mt-1 text-[11px] text-slate-500">'
                + badge + ' · confidence ' + (s.confidence != null ? s.confidence : '—')
                + (s.speculative_nexus ? ' · <span class="text-violet-400">SPECULATIVE bridge</span>' : '')
                + '</div></div>';
        }).join('');
        box.querySelectorAll('.dr-more').forEach(function (b) {
            b.addEventListener('click', function () {
                const i = b.getAttribute('data-syn');
                el('syn-short-' + i).style.display = 'none';
                el('syn-full-' + i).style.display = 'inline';
                b.remove();
            });
        });
    }

    function renderTenant(d) {
        // TENANT MODE — ΜΟΝΟ επεξεργασμένα reports! (raw = operator!)
        const stats = el('dr-stats');
        if (stats) stats.style.display = 'none';
        const sig = el('dr-signals-section');
        if (sig) sig.style.display = 'none';
        const note = el('dr-tenant-note');
        if (note) note.classList.remove('hidden');
        const t = el('dr-syn-title');
        if (t) t.innerHTML = '🧠 Intelligence Reports '
            + '<span class="text-xs text-slate-500 font-normal">'
            + '(ανάλυση από δημόσιες πηγές — πάντα «προς διερεύνηση»)</span>';
        renderSyntheses(d.reports);
    }

    async function load() {
        try {
            const d = await tsApi('/api/intel/darkroom');
            if (Array.isArray(d.reports) && d.relevant_signals === undefined) {
                renderTenant(d);  // tenant view!
                return;
            }
            render(d);
            renderSyntheses(d.syntheses);
        } catch (e) {
            const m = el('dr-msg');
            if (m) { m.textContent = 'Σφάλμα φόρτωσης: ' + (e.message || e); m.className = 'text-sm text-rose-400'; }
        }
    }

    // ── INTEL ROOM (unified: Dark Room + Intel Watch) ─────────────────
    var intelState = { draft: null, busy: false, hasProfiles: false };
    var TAB_ACTIVE = 'px-3 py-1.5 rounded-lg text-sm font-semibold bg-indigo-600 text-white';
    var TAB_INACTIVE = 'px-3 py-1.5 rounded-lg text-sm font-semibold bg-slate-800 text-slate-300';

    function srcLabel(k) {
        return ({
            telegram: 'Telegram', rss: 'RSS', gr_media: 'ΜΜΕ',
            paste: 'Pastebin', vouliwatch: 'Vouliwatch',
        })[k] || k;
    }

    function setIntelErr(msg) {
        var e = el('dr-intel-err');
        if (!e) return;
        e.textContent = msg || '';
        if (msg) e.classList.remove('hidden'); else e.classList.add('hidden');
    }

    function setIntelMsg(msg) {
        var e = el('dr-intel-msg');
        if (!e) return;
        e.textContent = msg || '';
        if (msg) e.classList.remove('hidden'); else e.classList.add('hidden');
    }

    function setTab(tab) {
        var isIntel = tab === 'intel';
        var dark = el('dr-dark-panel');
        if (dark) dark.classList.toggle('hidden', isIntel);
        var intel = el('dr-intel-panel');
        if (intel) intel.classList.toggle('hidden', !isIntel);
        var bd = el('dr-tab-dark');
        if (bd) bd.className = isIntel ? TAB_INACTIVE : TAB_ACTIVE;
        var bi = el('dr-tab-intel');
        if (bi) bi.className = isIntel ? TAB_ACTIVE : TAB_INACTIVE;
        if (isIntel) loadIntel();
    }

    function credNum(value, fallback) {
        var n = Number(value);
        if (!isFinite(n)) n = fallback;
        return Math.max(0.05, Math.min(0.8, n));
    }

    function setIntelRunState(hasProfiles) {
        var btn = el('dr-intel-run');
        if (!btn) return;
        btn.disabled = !hasProfiles;
        btn.style.opacity = hasProfiles ? '1' : '.5';
        btn.style.cursor = hasProfiles ? 'pointer' : 'not-allowed';
        btn.title = hasProfiles ? '' : 'Χρειάζεται πρώτα ενεργό profile';
    }

    function renderIntelProfiles(profiles) {
        var host = el('dr-intel-profiles');
        intelState.hasProfiles = !!(profiles && profiles.length);
        setIntelRunState(intelState.hasProfiles);
        if (!host) return;
        if (!profiles || !profiles.length) {
            host.innerHTML = '<div class="text-sm text-slate-500">Κανένα ενεργό profile. Γράψε τι σε ενδιαφέρει πιο πάνω, πάτησε «Πρότεινε Profile» και μετά «Αποθήκευση & Ενεργοποίηση». Χωρίς profile δεν παράγονται hits.</div>';
            return;
        }
        host.innerHTML = profiles.map(function (p) {
            var kw = p.keywords || [];
            var ents = p.entities || [];
            var srcs = p.sources || [];
            return '<div class="border border-slate-800 rounded-lg p-3">' +
                '<div class="flex items-start justify-between gap-2">' +
                '<div class="min-w-0"><div class="text-sm font-semibold text-slate-100">' + esc(p.name) + '</div>' +
                '<div class="text-xs text-slate-400">' + esc(p.intent || '—') + '</div></div>' +
                '<button type="button" data-intel-del="' + esc(p.id) + '" ' +
                'class="text-slate-500 hover:text-rose-400" title="Διαγραφή">🗑</button>' +
                '</div>' +
                '<div class="text-[11px] text-slate-500 mt-1">' + kw.length + ' όροι · ' +
                ents.length + ' οντότητες · ' +
                (srcs.length ? srcs.map(srcLabel).join(', ') : 'όλες οι πηγές') +
                ' · cred ≥ ' + Number(p.min_credibility || 0).toFixed(2) + '</div>' +
                '<div class="flex flex-wrap gap-1 mt-1">' +
                kw.slice(0, 8).map(function (k) {
                    return '<span class="dr-chip">' + esc(k) + '</span>';
                }).join('') + '</div></div>';
        }).join('');
    }

    function renderIntelHits(hits) {
        var host = el('dr-intel-hits');
        if (!host) return;
        if (!hits || !hits.length) {
            host.innerHTML = '<div class="text-sm text-slate-500">Κανένα hit ακόμα. Τα hits δημιουργούνται μόνο από ενεργά profiles — φτιάξε πρώτα ένα profile και μετά τρέξε το watch cycle.</div>';
            return;
        }
        host.innerHTML = hits.map(function (h) {
            var verdict = h.llm_relevant === false
                ? '<span class="text-rose-300">AI: άσχετο</span>'
                : (h.llm_relevant ? '<span class="text-emerald-300">AI: σχετικό</span>'
                   : '<span class="text-slate-500">AI: —</span>');
            var link = h.url
                ? ' · <a href="' + esc(h.url) + '" target="_blank" rel="noopener" class="text-indigo-300 hover:underline">πηγή ↗</a>'
                : '';
            return '<div class="border border-slate-800 rounded-lg p-3">' +
                '<div class="text-[11px] text-slate-500 flex items-center gap-2 flex-wrap">' +
                '<span>' + esc(h.channel || '—') + '</span> · ' +
                '<span>' + esc(String(h.collected_at || '').slice(0, 10)) + '</span> · ' +
                'cred ' + Number(h.credibility || 0).toFixed(2) + ' · ' + verdict +
                '</div>' +
                '<div class="text-sm text-slate-200 mt-1">' + esc(String(h.text || '').slice(0, 260)) + '</div>' +
                '<div class="text-[11px] text-indigo-300">matched: ' +
                esc((h.matched || []).join(', ')) + link + '</div>' +
                (h.llm_reason ? '<div class="text-[11px] text-slate-500">' + esc(h.llm_reason) + '</div>' : '') +
                '</div>';
        }).join('');
    }

    var FINDINGS_BUSY = false;

    async function findingsFetch(path, opts) {
        opts = opts || {};
        var token = localStorage.getItem('ts_token') || '';
        var headers = Object.assign({}, opts.headers || {}, {
            'Authorization': 'Bearer ' + token,
        });
        if (opts.body && !(opts.body instanceof FormData)
                && !headers['Content-Type']) {
            headers['Content-Type'] = 'application/json';
            opts.body = typeof opts.body === 'string'
                ? opts.body : JSON.stringify(opts.body);
        }
        var res = await fetch(path, Object.assign({}, opts, {
            headers: headers, cache: 'no-store',
        }));
        if (res.status === 402) {
            var e402 = new Error('Απαιτείται Enterprise πλάνο.');
            e402.upgradeRequired = true;
            throw e402;
        }
        if (!res.ok) {
            var detail = 'HTTP ' + res.status;
            try {
                var payload = await res.json();
                if (payload && payload.detail) {
                    detail = typeof payload.detail === 'string'
                        ? payload.detail : JSON.stringify(payload.detail);
                }
            } catch (e) {}
            throw new Error(detail);
        }
        if (res.status === 204) return null;
        return await res.json();
    }

    function setFindingsMsg(msg, isError) {
        var e = el('dr-findings-msg');
        if (!e) return;
        e.textContent = msg || '';
        e.className = msg
            ? (isError ? 'text-xs text-rose-300 bg-rose-950/40 border border-rose-900 rounded p-2'
                       : 'text-xs text-emerald-300 bg-emerald-950/40 border border-emerald-900 rounded p-2')
            : 'hidden text-xs';
    }

    function findingSeverityClass(sev) {
        if (sev === 'critical') return 'text-rose-300';
        if (sev === 'high') return 'text-amber-300';
        if (sev === 'medium') return 'text-indigo-300';
        return 'text-slate-300';
    }

    function findingCard(f) {
        var mat = f.materiality || {};
        var bits = [];
        if (mat.contract_eur) bits.push('Συμβάσεις ' + Number(mat.contract_eur).toLocaleString('el-GR') + '€');
        if (mat.exposure_eur) bits.push('Exposure ' + Number(mat.exposure_eur).toLocaleString('el-GR') + '€');
        if (mat.dependency_pct != null) bits.push('Εξάρτηση ' + mat.dependency_pct + '%');
        var actions = f.actions || [];
        var firstAction = actions.length ? actions[0] : null;
        var evidence = f.evidence || [];
        var sources = evidence.slice(0, 3).map(function (e) {
            return e.url
                ? '<a href="' + esc(e.url) + '" target="_blank" rel="noopener" class="text-indigo-300 hover:underline">' + esc(e.source || 'πηγή') + '</a>'
                : esc(e.source || '');
        }).filter(Boolean).join(' · ');
        var feedback = '<div class="flex items-center gap-2 mt-2">'
            + '<button type="button" data-finding-feedback="1" data-fid="' + esc(f.id) + '" class="text-[11px] text-emerald-300 hover:underline">Χρήσιμο</button>'
            + '<button type="button" data-finding-feedback="0" data-fid="' + esc(f.id) + '" class="text-[11px] text-rose-300 hover:underline">Όχι</button>'
            + '<span class="text-[10px] text-slate-500">' + esc(f.status || 'new') + '</span>'
            + '</div>';
        return '<div class="border border-slate-800 rounded-lg p-3">'
            + '<div class="flex items-start justify-between gap-2 flex-wrap">'
            + '<div class="text-sm font-semibold text-slate-100">' + esc(f.title || '') + '</div>'
            + '<span class="text-[11px] font-bold ' + findingSeverityClass(f.severity) + '">'
            + esc((f.severity || '').toUpperCase()) + '</span></div>'
            + '<div class="text-xs text-slate-300 mt-1">' + esc(f.summary || '') + '</div>'
            + (f.why_now ? '<div class="text-[11px] text-slate-400 mt-1">' + esc(f.why_now) + '</div>' : '')
            + (bits.length ? '<div class="text-[11px] text-slate-500 mt-1">' + bits.join(' · ') + '</div>' : '')
            + (firstAction ? '<div class="text-[11px] text-indigo-300 mt-2">Ενέργεια: ' + esc(firstAction.action) + '</div>' : '')
            + '<div class="text-[10px] text-slate-500 mt-1">' + evidence.length + ' τεκμήρια'
            + (sources ? ' · ' + sources : '') + '</div>'
            + feedback + '</div>';
    }

    function renderFindings(items, summaryData) {
        var host = el('dr-findings-list');
        var summaryEl = el('dr-findings-summary');
        if (!host) return;
        if (summaryEl && summaryData) {
            var sev = summaryData.by_severity || {};
            summaryEl.textContent = (summaryData.total || 0) + ' ενεργά · '
                + (sev.critical || 0) + ' critical · '
                + (sev.high || 0) + ' high';
        }
        if (!items || !items.length) {
            host.innerHTML = '<div class="text-sm text-slate-500">Κανένα finding ακόμα. '
                + 'Βάλε ΑΦΜ και πάτησε «Έλεγχος» ή «Σάρωση org».</div>';
            return;
        }
        host.innerHTML = items.map(findingCard).join('');
    }

    async function loadFindings() {
        var card = el('dr-findings-card');
        if (!card) return;
        try {
            var results = await Promise.all([
                findingsFetch('/api/intel/findings?limit=20'),
                findingsFetch('/api/intel/findings/summary'),
            ]);
            renderFindings((results[0] && results[0].items) || [], results[1] || {});
            setFindingsMsg('', false);
        } catch (e) {
            if (e && e.upgradeRequired) {
                card.style.display = 'none';
                return;
            }
            setFindingsMsg(e.message || 'Αποτυχία φόρτωσης findings', true);
        }
    }

    async function runFinding() {
        var input = el('dr-findings-afm');
        var typeEl = el('dr-findings-type');
        var afm = String((input && input.value) || '').replace(/\D/g, '');
        var type = String((typeEl && typeEl.value) || 'cash_stress');
        if (afm.length !== 9) {
            setFindingsMsg('Χρειάζεται έγκυρο 9ψήφιο ΑΦΜ.', true);
            return;
        }
        if (FINDINGS_BUSY) return;
        FINDINGS_BUSY = true;
        var btn = el('dr-findings-run');
        var old = btn ? btn.textContent : '';
        if (btn) { btn.disabled = true; btn.textContent = 'Έλεγχος…'; }
        setFindingsMsg('', false);
        try {
            var r = await findingsFetch('/api/intel/findings/run', {
                method: 'POST',
                body: {type: type, afm: afm, force: true},
            });
            setFindingsMsg(
                r.status === 'created' || r.status === 'updated'
                    ? 'Βρέθηκε finding για ΑΦΜ ' + afm + '.'
                    : (r.reason || 'Δεν προέκυψε finding για αυτό το ΑΦΜ.'),
                r.status !== 'created' && r.status !== 'updated');
            await loadFindings();
        } catch (e) {
            setFindingsMsg(e.message || 'Αποτυχία ελέγχου', true);
        } finally {
            FINDINGS_BUSY = false;
            if (btn) { btn.disabled = false; btn.textContent = old; }
        }
    }

    async function sweepFindings() {
        if (FINDINGS_BUSY) return;
        FINDINGS_BUSY = true;
        var btn = el('dr-findings-sweep');
        var old = btn ? btn.textContent : '';
        if (btn) { btn.disabled = true; btn.textContent = 'Σάρωση…'; }
        setFindingsMsg('', false);
        try {
            var r = await findingsFetch('/api/intel/findings/sweep', {
                method: 'POST', body: {},
            });
            setFindingsMsg(
                'Σάρωση: ' + (r.subjects || 0) + ' εταιρείες · '
                + (r.findings || 0) + ' findings.', false);
            await loadFindings();
        } catch (e) {
            setFindingsMsg(e.message || 'Αποτυχία σάρωσης', true);
        } finally {
            FINDINGS_BUSY = false;
            if (btn) { btn.disabled = false; btn.textContent = old; }
        }
    }

    async function findingFeedback(id, useful) {
        try {
            await findingsFetch('/api/intel/findings/' + encodeURIComponent(id) + '/feedback', {
                method: 'POST',
                body: {useful: useful, confirmed: useful, reason: ''},
            });
            await loadFindings();
        } catch (e) {
            setFindingsMsg(e.message || 'Αποτυχία feedback', true);
        }
    }

    function setLinksMsg(msg, isError) {
        var e = el('dr-links-msg');
        if (!e) return;
        e.textContent = msg || '';
        e.className = msg
            ? (isError ? 'text-xs text-rose-300 bg-rose-950/40 border border-rose-900 rounded p-2'
                       : 'text-xs text-emerald-300 bg-emerald-950/40 border border-emerald-900 rounded p-2')
            : 'hidden text-xs';
    }

    function relationLabel(rel) {
        return ({
            vehicle: 'όχημα / vehicle',
            parent: 'μητρική',
            subsidiary: 'θυγατρική',
            affiliate: 'συνδεδεμένη',
            related_party: 'συνδεδεμένο μέρος',
            consortium: 'κοινοπραξία',
            revolving_network: 'δίκτυο / revolving',
            unknown: 'άγνωστη',
        })[rel] || rel || '—';
    }

    function linkCard(h) {
        var target = h.target || {};
        var candidate = h.candidate || {};
        var facts = (h.fact_basis || []).map(function (f) {
            return '<span class="dr-chip">' + esc(f) + '</span>';
        }).join(' ');
        var auths = ((h.context || {}).authority_rotation || []).map(function (a) {
            return '<span class="dr-chip">' + esc(a.label || a.key || '')
                + ' · ' + (a.contracts || 0) + '/' + (a.peer_contracts || 0)
                + '</span>';
        }).join(' ');
        var gaps = (h.evidence_gaps || []).map(function (g) {
            return '<li>' + esc(g) + '</li>';
        }).join('');
        var queries = (h.research_queries || []).map(function (q) {
            return '<li>' + esc(q) + '</li>';
        }).join('');
        var review = '';
        if (h.status === 'proposed' || h.status === 'needs_review') {
            review = '<div class="flex items-center gap-2 mt-2">'
                + '<button type="button" data-link-review="accept" data-lid="' + esc(h.id) + '" class="text-[11px] text-emerald-300 hover:underline">Αποδοχή</button>'
                + '<button type="button" data-link-review="reject" data-lid="' + esc(h.id) + '" class="text-[11px] text-rose-300 hover:underline">Απόρριψη</button>'
                + '</div>';
        } else {
            review = '<div class="text-[10px] text-slate-500 mt-2">status: ' + esc(h.status || '') + '</div>';
        }
        return '<div class="border border-slate-800 rounded-lg p-3">'
            + '<div class="flex items-start justify-between gap-2 flex-wrap">'
            + '<div class="text-sm font-semibold text-slate-100">'
            + esc(target.name || target.vat || '?') + ' ↔ ' + esc(candidate.name || candidate.vat || '?')
            + '</div><span class="text-[11px] text-indigo-300">' + esc(relationLabel(h.relation))
            + ' · ' + Math.round((Number(h.confidence) || 0) * 100) + '%</span></div>'
            + '<div class="text-xs text-slate-300 mt-1">' + esc(h.hypothesis || '') + '</div>'
            + (h.why ? '<div class="text-[11px] text-slate-400 mt-1">' + esc(h.why) + '</div>' : '')
            + (facts ? '<div class="mt-2">' + facts + '</div>' : '')
            + (auths ? '<div class="mt-1">' + auths + '</div>' : '')
            + (gaps ? '<div class="text-[11px] text-amber-300 mt-2"><b>Τι λείπει:</b><ul class="list-disc ml-4">' + gaps + '</ul></div>' : '')
            + (queries ? '<div class="text-[11px] text-slate-500 mt-1"><b>Επόμενες έρευνες:</b><ul class="list-disc ml-4">' + queries + '</ul></div>' : '')
            + '<div class="text-[10px] text-slate-500 mt-1">' + esc(h.status || '') + '</div>'
            + review + '</div>';
    }

    async function loadHypotheses() {
        var card = el('dr-links-card');
        if (!card) return;
        try {
            var results = await Promise.all([
                findingsFetch('/api/intel/link-hypotheses?limit=20'),
                findingsFetch('/api/intel/link-hypotheses/summary'),
            ]);
            var items = (results[0] && results[0].items) || [];
            var summary = results[1] || {};
            var st = summary.by_status || {};
            var summaryEl = el('dr-links-summary');
            if (summaryEl) {
                summaryEl.textContent = (summary.total || 0) + ' hypotheses · '
                    + (st.needs_review || 0) + ' needs review · '
                    + (st.verified || 0) + ' verified';
            }
            var host = el('dr-links-list');
            if (!host) return;
            if (!items.length) {
                host.innerHTML = '<div class="text-sm text-slate-500">Κανένα link hypothesis ακόμα. Βάλε ΑΦΜ νέας εταιρείας και πάτησε «Έλεγχος σχέσης».</div>';
                return;
            }
            host.innerHTML = items.map(linkCard).join('');
        } catch (e) {
            if (e && e.upgradeRequired) {
                card.style.display = 'none';
                return;
            }
            setLinksMsg(e.message || 'Αποτυχία φόρτωσης link hypotheses', true);
        }
    }

    async function runHypotheses() {
        var input = el('dr-links-afm');
        var afm = String((input && input.value) || '').replace(/\D/g, '');
        if (afm.length !== 9) {
            setLinksMsg('Χρειάζεται έγκυρο 9ψήφιο ΑΦΜ.', true);
            return;
        }
        var btn = el('dr-links-run');
        var old = btn ? btn.textContent : '';
        if (btn) { btn.disabled = true; btn.textContent = 'Έλεγχος…'; }
        setLinksMsg('', false);
        try {
            var r = await findingsFetch('/api/intel/link-hypotheses/run', {
                method: 'POST', body: {afm: afm, force: false},
            });
            setLinksMsg(
                'Έλεγχος: ' + (r.candidates || 0) + ' candidates · '
                + (r.hypotheses || 0) + ' hypotheses · LLM ' + (r.llm_used || 0) + '.',
                false);
            await loadHypotheses();
        } catch (e) {
            setLinksMsg(e.message || 'Αποτυχία ελέγχου σχέσης', true);
        } finally {
            if (btn) { btn.disabled = false; btn.textContent = old; }
        }
    }

    async function runSharedOwnership() {
        var input = el('dr-links-afm');
        var afm = String((input && input.value) || '').replace(/\D/g, '');
        if (afm.length !== 9) {
            setLinksMsg('Χρειάζεται έγκυρο 9ψήφιο ΑΦΜ.', true);
            return;
        }
        var btn = el('dr-links-shared');
        var old = btn ? btn.textContent : '';
        if (btn) { btn.disabled = true; btn.textContent = 'Έλεγχος…'; }
        setLinksMsg('', false);
        try {
            var r = await findingsFetch('/api/intel/link-hypotheses/run-shared-ownership', {
                method: 'POST', body: {afm: afm, force: false},
            });
            setLinksMsg(
                'Συνεργάτες: ' + (r.candidates || 0) + ' candidates · '
                + (r.hypotheses || 0) + ' hypotheses · LLM ' + (r.llm_used || 0) + '.',
                false);
            await loadHypotheses();
        } catch (e) {
            setLinksMsg(e.message || 'Αποτυχία ελέγχου συνεργατών', true);
        } finally {
            if (btn) { btn.disabled = false; btn.textContent = old; }
        }
    }

    async function runAuthorityRotation() {
        var input = el('dr-links-afm');
        var afm = String((input && input.value) || '').replace(/\D/g, '');
        if (afm.length !== 9) {
            setLinksMsg('Χρειάζεται έγκυρο 9ψήφιο ΑΦΜ.', true);
            return;
        }
        var btn = el('dr-links-rotation');
        var old = btn ? btn.textContent : '';
        if (btn) { btn.disabled = true; btn.textContent = 'Έλεγχος…'; }
        setLinksMsg('', false);
        try {
            var r = await findingsFetch('/api/intel/link-hypotheses/run-authority-rotation', {
                method: 'POST', body: {afm: afm, force: false},
            });
            setLinksMsg(
                'Εναλλαγή: ' + (r.authorities || 0) + ' αρχές · '
                + (r.candidates || 0) + ' candidates · '
                + (r.hypotheses || 0) + ' hypotheses · LLM ' + (r.llm_used || 0) + '.',
                false);
            await loadHypotheses();
        } catch (e) {
            setLinksMsg(e.message || 'Αποτυχία ελέγχου εναλλαγής', true);
        } finally {
            if (btn) { btn.disabled = false; btn.textContent = old; }
        }
    }

    async function reviewLink(id, decision) {
        try {
            await findingsFetch('/api/intel/link-hypotheses/' + encodeURIComponent(id) + '/review', {
                method: 'POST', body: {decision: decision, note: ''},
            });
            await loadHypotheses();
        } catch (e) {
            setLinksMsg(e.message || 'Αποτυχία review', true);
        }
    }

    async function loadCompetition() {
        var host = el('dr-competition');
        if (!host) return;
        try {
            var data = await tsApi('/api/intel/competition?limit=12');
            var groups = (data && data.groups) || [];
            if (!groups.length) {
                host.innerHTML = '<div class="text-sm text-slate-500">Δεν υπάρχουν ακόμα mapped participant groups.</div>';
                return;
            }
            host.innerHTML = groups.map(function (g) {
                var names = (g.rows || []).slice(0, 6).map(function (r) {
                    return '<span class="text-[11px]">' + esc(r.name || '—') +
                        ' <span class="text-slate-500">(' + esc(r.status || 'participant') + ')</span></span>';
                }).join(' · ');
                return '<div class="border border-slate-800 rounded-lg p-2">' +
                    '<div class="text-xs font-semibold text-slate-200">' + esc(g.authority || '—') +
                    (g.cpv2 ? ' · CPV ' + esc(g.cpv2) : '') +
                    ' · <span class="text-emerald-300">' + (g.count || 0) + ' συμμετέχοντες</span>' +
                    ' · ' + (g.winners || 0) + ' winners</div>' +
                    '<div class="mt-1">' + names + '</div>' +
                    (g.event_at ? '<div class="text-[10px] text-slate-500 mt-1">' + esc(String(g.event_at).slice(0, 10)) + '</div>' : '') +
                    '</div>';
            }).join('');
        } catch (e) {
            host.innerHTML = '<div class="text-sm text-rose-300">' + esc(e.message || 'competition error') + '</div>';
        }
    }

    async function loadIntel() {
        try {
            var results = await Promise.all([
                tsApi('/api/intel/watch/sets'),
                tsApi('/api/intel/watch/hits?limit=20'),
            ]);
            renderIntelProfiles((results[0] && results[0].items) || []);
            renderIntelHits((results[1] && results[1].items) || []);
            setIntelErr('');
        } catch (e) {
            setIntelErr(e.message || 'Αποτυχία φόρτωσης Intel Room');
        }
        await loadFindings();
        await loadHypotheses();
        await loadCompetition();
    }

    function renderIntelDraft(d) {
        intelState.draft = d;
        el('dr-intel-name').value = d.name || '';
        el('dr-intel-intent').value = d.intent || '';
        el('dr-intel-keywords').value = (d.keywords || []).join(', ');
        var cred = credNum(d.min_credibility, 0.30);
        el('dr-intel-cred').value = cred;
        el('dr-intel-cred-val').textContent = cred.toFixed(2);
        el('dr-intel-entities').innerHTML = (d.entities || []).length
            ? (d.entities || []).map(function (e) {
                return '<span class="dr-chip">' + esc(e.name) +
                    (e.afm ? ' · ' + esc(e.afm) : '') +
                    (e.role ? ' · ' + esc(e.role) : '') + '</span>';
            }).join(' ')
            : '<span class="text-slate-500">Καμία οντότητα.</span>';
        var selected = d.sources || [];
        el('dr-intel-sources').innerHTML = (d.available_sources || []).map(function (s) {
            var checked = selected.indexOf(s.key) >= 0 ? ' checked' : '';
            return '<label class="inline-flex items-center gap-1"><input type="checkbox" ' +
                'data-intel-src="' + esc(s.key) + '"' + checked + '><span>' +
                esc(s.label) + '</span></label>';
        }).join('');
        if (d.warning || d.error) setIntelErr(d.warning || d.error);
        else setIntelErr('');
        el('dr-intel-draft').classList.remove('hidden');
    }

    async function draftIntelProfile() {
        var text = (el('dr-intel-text').value || '').trim();
        if (text.length < 10) {
            setIntelErr('Γράψε τουλάχιστον 10 χαρακτήρες για το τι σε ενδιαφέρει.');
            return;
        }
        var btn = el('dr-intel-draft-btn');
        var old = btn.textContent;
        btn.disabled = true;
        btn.textContent = 'Σύνθεση…';
        setIntelErr('');
        setIntelMsg('');
        try {
            var d = await tsApi('/api/intel/watch/profile/draft', {
                method: 'POST', body: { text: text },
            });
            renderIntelDraft(d);
        } catch (e) {
            setIntelErr(e.message || 'Αποτυχία AI draft');
        } finally {
            btn.disabled = false;
            btn.textContent = old;
        }
    }

    async function saveIntelDraft() {
        if (!intelState.draft || intelState.busy) return;
        var keywords = (el('dr-intel-keywords').value || '')
            .split(',').map(function (s) { return s.trim(); })
            .filter(function (s) { return s.length >= 3; });
        var entities = intelState.draft.entities || [];
        if (!keywords.length && !entities.length) {
            setIntelErr('Χρειάζεται τουλάχιστον ένα keyword ή μία οντότητα.');
            return;
        }
        var sources = [];
        document.querySelectorAll('[data-intel-src]').forEach(function (cb) {
            if (cb.checked) sources.push(cb.getAttribute('data-intel-src'));
        });
        intelState.busy = true;
        var btn = el('dr-intel-save-btn');
        var old = btn.textContent;
        btn.disabled = true;
        btn.textContent = 'Αποθήκευση…';
        try {
            await tsApi('/api/intel/watch/sets', {
                method: 'POST',
                body: {
                    name: el('dr-intel-name').value || 'Intel profile',
                    intent: el('dr-intel-intent').value || '',
                    keywords: keywords,
                    entities: entities,
                    exclusions: intelState.draft.exclusions || [],
                    sources: sources,
                    min_credibility: credNum(el('dr-intel-cred').value, 0.30),
                },
            });
            el('dr-intel-draft').classList.add('hidden');
            intelState.draft = null;
            el('dr-intel-text').value = '';
            setIntelMsg('Αποθηκεύτηκε. Το επόμενο watch cycle θα το σκανάρει — ή πάτησε «Εκτέλεση τώρα».');
            await loadIntel();
        } catch (e) {
            setIntelErr(e.message || 'Αποτυχία αποθήκευσης');
        } finally {
            intelState.busy = false;
            btn.disabled = false;
            btn.textContent = old;
        }
    }

    async function deleteIntelProfile(id) {
        if (!id || !confirm('Διαγραφή profile και όλων των hits του;')) return;
        try {
            await tsApi('/api/intel/watch/sets/' + encodeURIComponent(id), {
                method: 'DELETE',
            });
            await loadIntel();
        } catch (e) {
            setIntelErr(e.message || 'Αποτυχία διαγραφής');
        }
    }

    async function runIntelNow() {
        if (!intelState.hasProfiles) {
            setIntelErr('Χρειάζεται πρώτα ενεργό profile — φτιάξε ένα πιο πάνω.');
            return;
        }
        var btn = el('dr-intel-run');
        var old = btn.textContent;
        btn.disabled = true;
        btn.textContent = 'Σκανάρισμα…';
        setIntelErr('');
        try {
            var r = await tsApi('/api/intel/watch/run', { method: 'POST' });
            setIntelMsg('Σκανάρισμα: ' + ((r && r.sets) || 0) + ' profiles · ' +
                ((r && r.new_hits) || 0) + ' νέα hits · ' +
                ((r && r.alerts) || 0) + ' alerts');
            await loadIntel();
        } catch (e) {
            setIntelErr(e.message || 'Αποτυχία εκτέλεσης');
        } finally {
            setIntelRunState(intelState.hasProfiles);
            btn.textContent = old;
        }
    }

    function bindIntel() {
        var b = el('dr-tab-dark');
        if (b) b.addEventListener('click', function () { setTab('dark'); });
        b = el('dr-tab-intel');
        if (b) b.addEventListener('click', function () { setTab('intel'); });
        b = el('dr-intel-draft-btn');
        if (b) b.addEventListener('click', draftIntelProfile);
        b = el('dr-intel-save-btn');
        if (b) b.addEventListener('click', saveIntelDraft);
        b = el('dr-intel-cancel-btn');
        if (b) b.addEventListener('click', function () {
            el('dr-intel-draft').classList.add('hidden');
            intelState.draft = null;
        });
        b = el('dr-intel-run');
        if (b) b.addEventListener('click', runIntelNow);
        b = el('dr-findings-run');
        if (b) b.addEventListener('click', runFinding);
        b = el('dr-findings-sweep');
        if (b) b.addEventListener('click', sweepFindings);
        b = el('dr-findings-afm');
        if (b) b.addEventListener('keydown', function (ev) {
            if (ev.key === 'Enter') runFinding();
        });
        b = el('dr-findings-list');
        if (b) b.addEventListener('click', function (ev) {
            var t = ev.target.closest('[data-finding-feedback]');
            if (!t) return;
            findingFeedback(
                t.getAttribute('data-fid'),
                t.getAttribute('data-finding-feedback') === '1');
        });
        b = el('dr-links-run');
        if (b) b.addEventListener('click', runHypotheses);
        b = el('dr-links-shared');
        if (b) b.addEventListener('click', runSharedOwnership);
        b = el('dr-links-rotation');
        if (b) b.addEventListener('click', runAuthorityRotation);
        b = el('dr-links-afm');
        if (b) b.addEventListener('keydown', function (ev) {
            if (ev.key === 'Enter') runHypotheses();
        });
        b = el('dr-links-list');
        if (b) b.addEventListener('click', function (ev) {
            var t = ev.target.closest('[data-link-review]');
            if (!t) return;
            reviewLink(
                t.getAttribute('data-lid'),
                t.getAttribute('data-link-review'));
        });
        var credEl = el('dr-intel-cred');
        if (credEl) credEl.addEventListener('input', function () {
            var n = credNum(this.value, 0.30);
            this.value = n;
            el('dr-intel-cred-val').textContent = n.toFixed(2);
        });
        b = el('dr-intel-profiles');
        if (b) b.addEventListener('click', function (ev) {
            var t = ev.target.closest('[data-intel-del]');
            if (t) deleteIntelProfile(t.getAttribute('data-intel-del'));
        });
    }

    // 🧠 AI Assessments (tender-scoped, evidence-first, default ON)
    var AI = { tender: '', poll: null };

    function aiStatusText(d) {
        var s = (d && d.status) || 'idle';
        if (s === 'queued') return 'Σε αναμονή…';
        if (s === 'running') return 'Αναλύεται…';
        if (s === 'error') return 'Σφάλμα: ' + ((d && d.error) || 'άγνωστο');
        if (s === 'done') {
            return 'Ολοκληρώθηκε · ' + ((d.relevant || 0))
                + ' σχετικά · ' + ((d.rejected || 0)) + ' απορρίφθηκαν';
        }
        return 'Δεν έχει τρέξει ακόμη.';
    }

    function aiCard(item) {
        var quotes = (item.evidence_quotes || []).map(function (q) {
            return '<div class="border-l-2 border-indigo-500 pl-2 my-1 text-xs text-slate-300 italic">«'
                + esc(q) + '»</div>';
        }).join('');
        var ents = (item.entities || []).map(function (e) {
            return '<span class="dr-chip">' + esc(e.name || e)
                + (e.role ? ' · ' + esc(e.role) : '') + '</span>';
        }).join(' ');
        var meta = [esc(item.source || ''), esc(String(item.collected_at || '').slice(0, 10))]
            .filter(Boolean).join(' · ');
        var link = item.url
            ? ' · <a href="' + esc(item.url) + '" target="_blank" rel="noopener" class="text-indigo-300 hover:underline">πηγή ↗</a>'
            : '';
        var caveats = (item.caveats || []).length
            ? '<div class="text-[11px] text-amber-300 mt-1">Επιφυλάξεις: ' + (item.caveats || []).map(esc).join(' · ') + '</div>'
            : '';
        var scenarios = (item.scenarios || []).length
            ? '<div class="text-[11px] text-slate-400 mt-2"><b>Σενάρια:</b><ul class="list-disc ml-4">'
              + (item.scenarios || []).map(function (x) { return '<li>' + esc(x) + '</li>'; }).join('')
              + '</ul></div>'
            : '';
        var questions = (item.next_questions || []).length
            ? '<div class="text-[11px] text-slate-400 mt-1"><b>Ερωτήσεις:</b><ul class="list-disc ml-4">'
              + (item.next_questions || []).map(function (x) { return '<li>' + esc(x) + '</li>'; }).join('')
              + '</ul></div>'
            : '';
        var full = item.article_text
            ? '<details class="mt-2 border-t border-slate-800 pt-2"><summary class="text-[11px] text-indigo-300 cursor-pointer">'
              + 'Πλήρες κείμενο πηγής' + (item.full_text ? '' : ' (απόσπασμα)') + '</summary>'
              + '<div class="text-xs text-slate-400 mt-1" style="white-space:pre-wrap">'
              + esc(item.article_text) + '</div></details>'
            : '';
        return '<div class="border border-slate-800 rounded-lg p-3">'
            + '<div class="flex items-start justify-between gap-2 flex-wrap">'
            + '<div class="text-sm font-semibold text-slate-100">'
            + esc(item.title || 'Πηγή χωρίς τίτλο') + '</div>'
            + '<span class="dr-chip">' + esc(item.relation || 'assessment')
            + ' · ' + Math.round((Number(item.relevance_score) || 0) * 100) + '%</span></div>'
            + '<div class="text-[11px] text-slate-500 mt-1">' + meta + link
            + ' · confidence ' + Math.round((Number(item.confidence) || 0) * 100) + '%</div>'
            + '<div class="text-xs text-slate-200 mt-2 leading-relaxed">'
            + esc(item.why_it_matters || 'Χωρίς αιτιολόγηση.') + '</div>'
            + quotes + (ents ? '<div class="mt-2">' + ents + '</div>' : '')
            + caveats + scenarios + questions + full + '</div>';
    }

    function renderAI(d) {
        var statusEl = el('dr-ai-status');
        if (statusEl) statusEl.textContent = aiStatusText(d);
        var err = el('dr-ai-err');
        if (err) {
            if (d && d.error) {
                err.textContent = d.error;
                err.classList.remove('hidden');
            } else {
                err.classList.add('hidden');
            }
        }
        var host = el('dr-ai-results');
        if (!host) return;
        if (!d) { host.innerHTML = ''; return; }
        var items = (d.items || []).filter(function (x) {
            return x.relevant === true && x.status !== 'error';
        });
        if (d.status === 'running' || d.status === 'queued') {
            host.innerHTML = '<div class="text-sm text-amber-300">Η AI ανάλυση τρέχει…</div>';
            return;
        }
        if (!items.length) {
            host.innerHTML = '<div class="text-sm text-slate-400">'
                + (d.status === 'done'
                    ? '✓ Δεν βρέθηκε υπερασπίσιμη σχέση για αυτόν τον διαγωνισμό.'
                    : 'Δεν υπάρχουν ακόμη αξιολογήσεις.')
                + '</div>';
            return;
        }
        host.innerHTML = items.map(aiCard).join('');
    }

    function aiTenderId() {
        var input = el('dr-ai-tender');
        var tid = String((input && input.value) || AI.tender || '').trim();
        return /^[a-f0-9]{24}$/i.test(tid) ? tid : '';
    }

    async function pollAI(tid) {
        try {
            var d = await tsApi('/api/intel/assessments?tender_id=' + encodeURIComponent(tid));
            renderAI(d);
            if (d.status === 'queued' || d.status === 'running') {
                AI.poll = setTimeout(function () { pollAI(tid); }, 2500);
            }
        } catch (e) {
            var err = el('dr-ai-err');
            if (err) {
                err.textContent = e.message || 'Αποτυχία φόρτωσης AI assessments';
                err.classList.remove('hidden');
            }
        }
    }

    async function loadAI(tid, auto) {
        if (!tid) return;
        AI.tender = tid;
        var input = el('dr-ai-tender');
        if (input) input.value = tid;
        if (el('dr-chain-mode')) {
            el('dr-chain-mode').value = 'tender';
            loadChain('tender', tid);
        }
        try {
            var d = await tsApi('/api/intel/assessments?tender_id=' + encodeURIComponent(tid));
            renderAI(d);
            if (auto && d.status === 'idle') {
                await runAI(tid, false);
            } else if (d.status === 'queued' || d.status === 'running') {
                pollAI(tid);
            }
        } catch (e) {
            var err = el('dr-ai-err');
            if (err) {
                err.textContent = e.message || 'Αποτυχία φόρτωσης AI assessments';
                err.classList.remove('hidden');
            }
        }
    }

    async function runAI(tid, force) {
        if (!tid) {
            var err = el('dr-ai-err');
            if (err) {
                err.textContent = 'Χρειάζεται έγκυρο 24-char tender ID.';
                err.classList.remove('hidden');
            }
            return;
        }
        if (AI.poll) { clearTimeout(AI.poll); AI.poll = null; }
        var statusEl = el('dr-ai-status');
        if (statusEl) statusEl.textContent = 'Αναλύεται…';
        try {
            await tsApi('/api/intel/assessments/run?tender_id='
                + encodeURIComponent(tid) + (force ? '&force=true' : ''),
                { method: 'POST', body: {} });
            await pollAI(tid);
        } catch (e) {
            var err = el('dr-ai-err');
            if (err) {
                err.textContent = e.message || 'Αποτυχία AI ανάλυσης';
                err.classList.remove('hidden');
            }
        }
    }

    function bindAI() {
        var btn = el('dr-ai-run');
        if (btn) btn.addEventListener('click', function () {
            runAI(aiTenderId(), true);
        });
        var input = el('dr-ai-tender');
        if (input) input.addEventListener('keydown', function (ev) {
            if (ev.key === 'Enter') runAI(aiTenderId(), true);
        });
    }

    // 🕸 Graph Chain (tender/company, exact identifiers, read-only)
    var CHAIN = { mode: 'tender', key: '' };

    function chainTypeLabel(t) {
        return ({
            tender: 'Διαγωνισμός', authority: 'Αναθέτουσα αρχή',
            cpv: 'CPV', award: 'Ανάθεση', contract: 'Σύμβαση',
            payments: 'Πληρωμές', company: 'Εταιρεία', person: 'Πρόσωπο',
            assessment: 'AI assessment', ted_notice: 'TED notice',
        })[t] || t;
    }

    function chainStepCard(s, missing) {
        var m = s.meta || {};
        var bits = [];
        var fields = [
            ['value_eur', 'Αξία', 'eur'], ['amount_eur', 'Ποσό', 'eur'],
            ['total_eur', 'Σύνολο', 'eur'], ['deadline', 'Λήξη', ''],
            ['date', 'Ημερομηνία', ''], ['signed_at', 'Υπογραφή', ''],
            ['award_ada', 'ADA', ''], ['adam', 'ADAM', ''],
            ['vat', 'ΑΦΜ', ''], ['authority', 'Αρχή', ''],
            ['count', 'Πλήθος', ''], ['last_at', 'Τελευταία', ''],
            ['role', 'Ρόλος', ''], ['pct', 'Ποσοστό', 'pct'],
        ];
        fields.forEach(function (f) {
            if (m[f[0]] == null || m[f[0]] === '') return;
            var v = m[f[0]];
            if (f[2] === 'eur' && isFinite(Number(v))) {
                v = Number(v).toLocaleString('el-GR') + '€';
            } else if (f[2] === 'pct' && isFinite(Number(v))) {
                v = Number(v) + '%';
            }
            bits.push('<span><b>' + f[1] + ':</b> ' + esc(String(v)) + '</span>');
        });
        var link = s.url
            ? ' <a href="' + esc(s.url) + '" target="_blank" rel="noopener" class="text-indigo-300 hover:underline">πηγή ↗</a>'
            : '';
        return '<div class="border ' + (missing ? 'border-amber-900 bg-amber-950/30' : 'border-slate-800')
            + ' rounded-lg p-3"><div class="text-sm text-slate-100">'
            + '<b>' + esc(missing ? 'Δεν βρέθηκε: ' : '') + esc(chainTypeLabel(s.type || ''))
            + '</b>' + (s.relation ? ' <span class="text-[10px] text-indigo-300">' + esc(s.relation) + '</span>' : '')
            + '</div><div class="text-xs text-slate-300 mt-1">' + esc(s.label || '') + '</div>'
            + (bits.length ? '<div class="text-[11px] text-slate-500 mt-1">' + bits.join(' · ') + '</div>' : '')
            + (missing || !s.url ? '' : '<div class="text-[11px] mt-1">' + link + '</div>')
            + '<div class="text-[11px] text-slate-500 mt-1">'
            + esc(missing ? (s.reason || '') : '') + '</div></div>';
    }

    function renderChain(d) {
        var status = el('dr-chain-status');
        var err = el('dr-chain-err');
        var host = el('dr-chain-results');
        if (err) err.classList.add('hidden');
        if (!d || !d.available) {
            if (status) status.textContent = 'Δεν βρέθηκε chain για αυτό το ID.';
            if (host) host.innerHTML = '';
            return;
        }
        var sum = d.summary || {};
        if (status) {
            status.textContent = (sum.nodes || 0) + ' nodes · ' + (sum.edges || 0)
                + ' edges · ' + (sum.steps || 0) + ' steps';
        }
        var rows = (d.steps || []).map(function (s) { return chainStepCard(s, false); });
        (d.missing || []).forEach(function (m) {
            rows.push(chainStepCard({
                type: m.type, label: '', relation: '',
                meta: {}, url: '',
            }, true));
        });
        if (!rows.length) {
            host.innerHTML = '<div class="text-sm text-slate-400">Δεν υπάρχουν exact links ακόμη.</div>';
            return;
        }
        host.innerHTML = rows.join('');
    }

    async function loadChain(mode, key) {
        var input = el('dr-chain-key');
        var modeEl = el('dr-chain-mode');
        mode = mode || (modeEl && modeEl.value) || CHAIN.mode;
        key = String(key || (input && input.value) || '').trim();
        if (mode === 'tender' && !/^[a-f0-9]{24}$/i.test(key)) {
            setChainError('Χρειάζεται έγκυρο 24-char tender ID.');
            return;
        }
        if (mode === 'company' && !/^\d{9}$/.test(key)) {
            setChainError('Χρειάζεται έγκυρο 9-digit VAT.');
            return;
        }
        if (mode === 'ted' && !/^\d{5,6}-\d{4}$/.test(key)) {
            setChainError('Χρειάζεται publication number, π.χ. 735034-2026.');
            return;
        }
        CHAIN.mode = mode;
        CHAIN.key = key;
        if (modeEl) modeEl.value = mode;
        if (input) input.value = key;
        var status = el('dr-chain-status');
        if (status) status.textContent = 'Φόρτωση chain…';
        var err = el('dr-chain-err');
        if (err) err.classList.add('hidden');
        try {
            var endpoint = mode === 'company'
                ? '/api/graph/company-chain/' + encodeURIComponent(key)
                : (mode === 'ted'
                    ? '/api/graph/ted-chain/' + encodeURIComponent(key)
                    : '/api/graph/tender-chain/' + encodeURIComponent(key));
            var d = await tsApi(endpoint);
            renderChain(d);
        } catch (e) {
            setChainError(e.message || 'Αποτυχία φόρτωσης chain');
        }
    }

    function setChainError(msg) {
        var err = el('dr-chain-err');
        if (!err) return;
        err.textContent = msg;
        err.classList.remove('hidden');
        var status = el('dr-chain-status');
        if (status) status.textContent = '';
    }

    function bindChain() {
        var btn = el('dr-chain-load');
        if (btn) btn.addEventListener('click', function () { loadChain(); });
        var input = el('dr-chain-key');
        if (input) input.addEventListener('keydown', function (ev) {
            if (ev.key === 'Enter') loadChain();
        });
        var mode = el('dr-chain-mode');
        if (mode) mode.addEventListener('change', function () {
            if (input) input.placeholder = this.value === 'company'
                ? '9-digit VAT' : (this.value === 'ted'
                    ? 'TED publication number (π.χ. 735034-2026)'
                    : '24-char tender id');
        });
    }

    function setBackTarget() {
        var back = el('dr-back');
        if (!back) return;
        var params = new URLSearchParams(location.search);
        var from = params.get('from');
        var target = from === 'company-bi' ? '/company-bi' : '/insights';
        if (!from && document.referrer) {
            try {
                var ref = new URL(document.referrer);
                if (ref.origin === location.origin
                        && ref.pathname.indexOf('/darkroom') !== 0) {
                    target = ref.pathname + ref.search + ref.hash;
                }
            } catch (e) {}
        }
        back.setAttribute('href', target);
    }

    document.addEventListener('DOMContentLoaded', function () {
        bindIntel();
        bindAI();
        bindChain();
        setBackTarget();
        var params = new URLSearchParams(location.search);
        setTab(params.get('tab') === 'intel' || location.hash === '#intel'
            ? 'intel' : 'dark');
        load();
        var tid = params.get('tender_id');
        if (tid) loadAI(tid, true);
    });
})();
