/* TenderSense — Matches inbox */
function matchesPage() {
    return {
        items: [],
        total: 0,
        floorApplied: null,
        catalogCount: null,
        stats: {},
        skip: 0,
        limit: 25,
        status: 'new',
        minScore: 0.45,
        includeExpired: false,
        persistThreshold: 0.45,
        sortBy: 'score',
        // Φ0.1 — advanced φίλτρα
        q: '',
        authority: '',
        region: '',
        source: '',
        cpv: '',
        valueMin: null,
        valueMax: null,
        deadlineDays: null,
        loading: false,
        busy: false,
        error: '',
        notice: '',
        rematchPollHandle: null,
        catalogScanPollHandle: null,
        generating: {},
        draftErrors: {},
        expandedId: null,
        whyId: null,
        thumbBusy: {},
        intelligence: {},
        intelligenceLoading: {},
        related: {}, relatedLoading: {}, relatedErrors: {},
        intelligenceErrors: {},
        agentRunning: {},
        outcomeModal: { open: false, match: null, won: null, our_price: null, winner_price: null, busy: false, error: '' },

        async init() {
            await this.loadMatchSettings();
            await Promise.all([this.load(), this.loadStats()]);
            await this.resumeRematchIfRunning();
            this.startCatalogScanPolling();
        },

        async loadMatchSettings() {
            try {
                const data = await tsApi('/api/settings/match');
                if (data && data.settings) {
                    if (typeof data.settings.display_threshold === 'number') {
                        this.minScore = data.settings.display_threshold;
                    }
                    if (typeof data.settings.persist_threshold === 'number') {
                        this.persistThreshold = data.settings.persist_threshold;
                    }
                }
            } catch (e) {
                /* defaults preserved */
            }
        },

        async persistDisplayThreshold() {
            try {
                await tsApi('/api/settings/match', {
                    method: 'PATCH',
                    body: JSON.stringify({ display_threshold: this.minScore }),
                });
            } catch (e) { /* silent */ }
        },

        async persistThresholdSave() {
            try {
                await tsApi('/api/settings/match', {
                    method: 'PATCH',
                    body: JSON.stringify({ persist_threshold: this.persistThreshold }),
                });
                this.notice = `Persist threshold αποθηκεύτηκε: ${(this.persistThreshold*100).toFixed(0)}%. Θα εφαρμοστεί στο επόμενο re-match.`;
            } catch (e) {
                this.error = e.message || 'Αποτυχία αποθήκευσης threshold';
            }
        },

        formatDate(iso) {
            if (!iso) return null;
            try {
                const d = new Date(iso);
                return d.toLocaleString('el-GR', {
                    day: '2-digit', month: '2-digit', year: 'numeric',
                    hour: '2-digit', minute: '2-digit',
                });
            } catch (e) { return iso; }
        },

        formatEuro(v) {
            if (v == null) return '—';
            return new Intl.NumberFormat('el-GR', {
                style: 'currency', currency: 'EUR', maximumFractionDigits: 0,
            }).format(v);
        },

        gateLabel(match) {
            if (match.gate_status === 'candidate') {
                return 'Πιθανό — εκτός AI top-40';
            }
            const decision = match.ai_gate_decision;
            if (!decision) return null;
            // Δείξε το CALIBRATED confidence (score_breakdown.ai_confidence) όταν
            // υπάρχει — ίδιο νούμερο με το score card, όχι το ακαλιμπράριστο gate.
            const conf = match.score_breakdown?.ai_confidence ?? match.ai_gate_confidence;
            const pct = conf == null ? '' : ` ${(conf * 100).toFixed(0)}%`;
            if (decision === 'compatible') return `AI συμβατό${pct}`;
            if (decision === 'possible_equivalent') return `AI πιθανό ισοδύναμο${pct}`;
            return `AI απόρριψη${pct}`;
        },

        gateBadgeClass(match) {
            if (match.gate_status === 'candidate') return 'bg-indigo-50 text-indigo-700 border-indigo-200';
            if (match.ai_gate_decision === 'compatible') return 'bg-emerald-50 text-emerald-700 border-emerald-200';
            if (match.ai_gate_decision === 'possible_equivalent') return 'bg-amber-50 text-amber-700 border-amber-200';
            return 'bg-rose-50 text-rose-700 border-rose-200';
        },

        scoreColorClass(score) {
            const s = Number(score) || 0;
            if (s >= 0.75) return 'text-emerald-700';
            if (s >= 0.6) return 'text-indigo-700';
            if (s >= 0.45) return 'text-amber-700';
            return 'text-rose-700';
        },

        scoreBgClass(score) {
            const s = Number(score) || 0;
            if (s >= 0.75) return 'bg-emerald-50 border-emerald-200';
            if (s >= 0.6) return 'bg-indigo-50 border-indigo-200';
            if (s >= 0.45) return 'bg-amber-50 border-amber-200';
            return 'bg-rose-50 border-rose-200';
        },

        confidenceBadgeClass(conf) {
            const c = Number(conf) || 0;
            if (c >= 0.75) return 'bg-emerald-100 text-emerald-800 border-emerald-300';
            if (c >= 0.5) return 'bg-amber-100 text-amber-800 border-amber-300';
            return 'bg-rose-100 text-rose-800 border-rose-300';
        },

        pct(value) {
            return ((Number(value) || 0) * 100).toFixed(0);
        },

        signalWarning(match) {
            const b = match.score_breakdown || {};
            const ai = Number(match.ai_gate_confidence ?? b.ai_confidence ?? 0) || 0;
            const retrieval = ((Number(b.embed) || 0) + (Number(b.rerank) || 0)) / 2;
            const deterministic = Math.max(
                retrieval,
                0.55 * (Number(b.cpv) || 0) + 0.45 * (Number(b.keyword) || 0),
            );
            if (ai >= 0.85 && deterministic < 0.55) return 'Χαμηλή συμφωνία σημάτων';
            return '';
        },

        deadlineUrgencyClass(deadline) {
            if (!deadline) return '';
            const d = new Date(deadline);
            if (Number.isNaN(d.getTime())) return '';
            const days = (d.getTime() - Date.now()) / 86400000;
            if (days < 0) return 'text-rose-600 font-semibold';
            if (days < 3) return 'text-rose-600 font-semibold';
            if (days < 7) return 'text-amber-700 font-semibold';
            return 'text-slate-600';
        },

        isGenerating(match) {
            return Boolean(match && match.id && this.generating[match.id]);
        },

        hasItems(value) {
            return Array.isArray(value) && value.length > 0;
        },

        agentLabel(kind) {
            return {
                tender_analyzer: 'Analyzer',
                price_intelligence: 'Pricing',
                proposal_drafter: 'Proposal agent',
                compliance_matrix: 'Compliance Matrix',
                draft_package: 'Draft Package',
                bid_no_bid: 'Bid/No-Bid',
                competitor_intelligence: 'Competitors',
                deep_competitor_research: 'Deep Research',
            }[kind] || kind;
        },

        reportSummary(report) {
            if (!report) return '—';
            if (report.status === 'failed') return report.error || report.summary || 'Η ανάλυση απέτυχε.';
            if (report.status === 'running') return report.summary || 'Η ανάλυση βρίσκεται σε εξέλιξη.';
            const bits = report.highlights && report.highlights.length ? report.highlights.join(' · ') : '';
            if (report.summary && bits) return `${bits} — ${report.summary}`;
            return report.summary || bits || report.status || '—';
        },

        riskBadgeClass(match) {
            if (match.ai_gate_risk_level === 'low') return 'bg-emerald-50 text-emerald-700 border-emerald-200';
            if (match.ai_gate_risk_level === 'high') return 'bg-rose-50 text-rose-700 border-rose-200';
            return 'bg-amber-50 text-amber-700 border-amber-200';
        },

        async showGraphEvidence(match) {
            if (!match || !match.id) return;
            const esc = (v) => String(v == null ? '' : v)
                .replace(/&/g, '&amp;').replace(/</g, '&lt;')
                .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
            try {
                const data = await tsApi('/api/matches/' + match.id +
                    '/intelligence?run_missing=false');
                const g = data.graph_evidence || {};
                if (!g.available) {
                    this.notice = 'Δεν βρέθηκε ακριβές graph evidence για αυτό το match.';
                    return;
                }
                const incumbents = (g.incumbents || []).slice(0, 6).map(function (c) {
                    return '<div class="border-b border-slate-100 py-2 flex justify-between gap-2 flex-wrap">' +
                        '<div class="font-mono text-xs">' + esc(c.company) + '</div>' +
                        '<div class="text-[11px] text-slate-500">' + esc(c.contracts) +
                        ' ? ' + formatEuro(c.value_eur) +
                        (c.last_contract ? ' ? ' + esc(String(c.last_contract).slice(0, 10)) : '') +
                        '</div></div>';
                }).join('');
                const body = document.getElementById('graph-evidence-modal-body');
                body.innerHTML =
                    '<div class="grid grid-cols-2 md:grid-cols-4 gap-2 text-center text-xs">' +
                    '<div class="bg-slate-50 rounded p-2"><div class="text-slate-500">Προηγούμενες συμβάσεις</div><div class="font-bold">' + esc(g.prior_contracts || 0) + '</div></div>' +
                    '<div class="bg-slate-50 rounded p-2"><div class="text-slate-500">Ίδιο CPV</div><div class="font-bold">' + esc(g.same_cpv_contracts || 0) + '</div></div>' +
                    '<div class="bg-slate-50 rounded p-2"><div class="text-slate-500">Προηγούμενη αξία</div><div class="font-bold">' + formatEuro(g.prior_value_eur) + '</div></div>' +
                    '<div class="bg-slate-50 rounded p-2"><div class="text-slate-500">Αξία CPV</div><div class="font-bold">' + formatEuro(g.same_cpv_value_eur) + '</div></div>' +
                    '</div><div class="mt-4 text-xs uppercase text-slate-400 mb-2">Προηγούμενοι ανάδοχοι</div>' +
                    (incumbents || '<div class="text-xs text-slate-500">Κανένας.</div>') +
                    '<div class="mt-3 text-[10px] text-slate-500">' + esc(g.note || '') + '</div>';
                const modal = document.getElementById('graph-evidence-modal');
                modal.classList.remove('hidden');
                modal.classList.add('flex');
            } catch (e) {
                this.error = e.message || 'Graph evidence error';
            }
        },

        async toggleIntelligence(match) {
            if (!match || !match.id) return;
            this.whyId = null;
            if (this.expandedId === match.id) {
                this.expandedId = null;
                return;
            }
            this.expandedId = match.id;
            if (!this.related[match.id] && !this.relatedLoading[match.id]) {
                this.loadRelated(match);
            }
            if (!this.intelligence[match.id]) {
                await this.loadIntelligence(match, false);
            }
            if (!this.intelligenceLoading[match.id]) {
                this.runFullIntelligence(match);
            }
        },

        async loadRelated(match) {
            if (!match || !match.tender_source || !match.tender_source_id) return;
            this.relatedLoading[match.id] = true;
            this.relatedErrors[match.id] = '';
            try {
                const d = await tsApi(
                    '/api/graph/tenders/' +
                    encodeURIComponent(match.tender_source) + '/' +
                    encodeURIComponent(match.tender_source_id) + '/related');
                this.related[match.id] = d;
            } catch (e) {
                this.relatedErrors[match.id] = e.message || 'Αποτυχία φόρτωσης';
            } finally {
                this.relatedLoading[match.id] = false;
            }
        },

        relatedFor(match) {
            return this.related[match.id] || null;
        },

        async toggleWhy(match) {
            if (!match || !match.id) return;
            this.expandedId = null;
            if (this.whyId === match.id) {
                this.whyId = null;
                return;
            }
            this.whyId = match.id;
            if (!this.intelligence[match.id]) {
                await this.loadIntelligence(match, false);
            }
        },

        async setThumb(match, thumb) {
            if (!match || !match.id || this.thumbBusy[match.id]) return;
            const target = thumb === 'up' ? 'interested' : 'dismissed';
            const active = match.user_status === target;
            this.thumbBusy = { ...this.thumbBusy, [match.id]: true };
            try {
                await this.setStatus(match, active ? 'new' : target);
            } finally {
                this.thumbBusy = { ...this.thumbBusy, [match.id]: false };
            }
        },

        async loadIntelligence(match, runMissing = false) {
            if (!match || !match.id) return;
            if (runMissing) this.intelligenceLoading = { ...this.intelligenceLoading, [match.id]: true };
            this.intelligenceErrors = { ...this.intelligenceErrors, [match.id]: null };
            try {
                const data = await tsApi(`/api/matches/${match.id}/intelligence?run_missing=${runMissing ? 'true' : 'false'}`);
                this.setIntelligence(match, data);
                if (data.intel_running) {
                    this.notice = 'Η πλήρης ανάλυση τρέχει στο background — η λίστα ενημερώνεται μόνη της.';
                    this.pollIntelligence(match);
                }
            } catch (e) {
                this.intelligenceErrors = { ...this.intelligenceErrors, [match.id]: e.message || 'Σφάλμα ανάλυσης' };
            } finally {
                if (runMissing) this.intelligenceLoading = { ...this.intelligenceLoading, [match.id]: false };
            }
        },

        setIntelligence(match, data) {
            this.intelligence = { ...this.intelligence, [match.id]: data };
            if (data.agent_errors && data.agent_errors.length) {
                this.intelligenceErrors = {
                    ...this.intelligenceErrors,
                    [match.id]: data.agent_errors.map(e => `${this.agentLabel(e.kind)}: ${e.error}`).join(' | '),
                };
            }
        },

        async runFullIntelligence(match) {
            if (!match || !match.id) return;
            if (!match.tender_id) {
                this.intelligenceErrors = { ...this.intelligenceErrors, [match.id]: 'Δεν βρέθηκε tender id για πλήρη ανάλυση.' };
                return;
            }
            if (this.intelligenceLoading[match.id]) return;
            this.intelligenceLoading = { ...this.intelligenceLoading, [match.id]: true };
            this.intelligenceErrors = { ...this.intelligenceErrors, [match.id]: null };
            try {
                // Το pipeline τρέχει πλέον background — το response επιστρέφει
                // άμεσα και poll-άρουμε μέχρι intel_running=false.
                const data = await tsApi(`/api/matches/${match.id}/intelligence?run_missing=true`);
                this.setIntelligence(match, data);
                if (data.intel_running) {
                    this.notice = 'Η πλήρης ανάλυση τρέχει στο background — η λίστα ενημερώνεται μόνη της.';
                    this.pollIntelligence(match);
                } else if (data.agent_errors && data.agent_errors.length) {
                    this.intelligenceErrors = {
                        ...this.intelligenceErrors,
                        [match.id]: data.agent_errors.map(e => `${this.agentLabel(e.kind)}: ${e.error}`).join(' | '),
                    };
                } else {
                    this.notice = 'Η πλήρης ανάλυση ολοκληρώθηκε.';
                }
            } catch (e) {
                this.intelligenceErrors = { ...this.intelligenceErrors, [match.id]: e.message || 'Σφάλμα ανάλυσης' };
            } finally {
                this.intelligenceLoading = { ...this.intelligenceLoading, [match.id]: false };
            }
        },

        async pollIntelligence(match) {
            if (!match || !match.id) return;
            const MAX_POLLS = 90;  // 90 × 5s = 7.5 λεπτά max
            let polls = 0;
            const poll = async () => {
                if (polls++ >= MAX_POLLS) {
                    this.intelligenceErrors = { ...this.intelligenceErrors, [match.id]: 'Η ανάλυση αργεί — δοκίμασε refresh.' };
                    return;
                }
                try {
                    const data = await tsApi(`/api/matches/${match.id}/intelligence?run_missing=false`);
                    this.setIntelligence(match, data);
                    if (data.intel_running) {
                        setTimeout(poll, 5000);
                        return;
                    }
                    if (data.agent_errors && data.agent_errors.length) {
                        this.intelligenceErrors = {
                            ...this.intelligenceErrors,
                            [match.id]: data.agent_errors.map(e => `${this.agentLabel(e.kind)}: ${e.error}`).join(' | '),
                        };
                    } else {
                        this.notice = 'Η πλήρης ανάλυση ολοκληρώθηκε.';
                    }
                } catch (e) {
                    this.intelligenceErrors = { ...this.intelligenceErrors, [match.id]: e.message || 'Σφάλμα polling' };
                }
            };
            poll();
        },

        reportsFor(match) {
            return this.intelligence[match.id]?.agent_reports || [];
        },

        tenderQuality(match) {
            const flags = [];
            if (!match.tender_deadline) flags.push('deadline');
            if (!match.tender_estimated_value_eur) flags.push('value');
            if (!match.tender_authority_name) flags.push('authority');
            return flags;
        },

        tenderContextFor(match) {
            return this.intelligence[match.id]?.tender_context || null;
        },

        graphEvidenceFor(match) {
            return this.intelligence[match.id]?.graph_evidence || null;
        },

        graphEvidenceIncumbentText(match) {
            const g = this.graphEvidenceFor(match);
            const rows = (g && g.incumbents) || [];
            if (!rows.length) return 'Δεν βρέθηκαν προηγούμενοι ανάδοχοι για αυτό το CPV.';
            return rows.slice(0, 6).map(function (c) {
                return c.company + ' · ' + c.contracts + ' συμβάσεις · ' +
                    Number(c.value_eur || 0).toLocaleString('el-GR') + ' €' +
                    (c.last_contract ? ' · τελευταία ' + String(c.last_contract).slice(0, 10) : '');
            }).join('\n');
        },

        evidenceFor(match) {
            const evidence = this.intelligence[match.id]?.evidence || {};
            const tender = (evidence.tender_evidence || []).map(item => ({ ...item, group: 'Tender' }));
            const product = (evidence.product_evidence || []).map(item => ({ ...item, group: 'Product KB' }));
            const chunks = (evidence.catalog_source_evidence || []).map(item => ({ ...item, group: 'Catalog source' }));
            return [...tender, ...product, ...chunks];
        },

        evidenceLabel(ev) {
            if (!ev) return 'Evidence';
            const bits = [ev.group || ev.source_type || 'Evidence', ev.label].filter(Boolean);
            if (ev.page_number) bits.push(`σελ. ${ev.page_number}`);
            if (ev.chunk_index) bits.push(`chunk ${ev.chunk_index}`);
            return bits.join(' · ');
        },

        evidenceMeta(ev) {
            if (!ev) return '';
            const bits = [];
            if (ev.fact_key) bits.push(ev.fact_value ? `${ev.fact_key}: ${ev.fact_value}` : ev.fact_key);
            if (typeof ev.score === 'number') bits.push(`rerank ${(ev.score * 100).toFixed(0)}%`);
            if (typeof ev.embedding_score === 'number') bits.push(`embed ${(ev.embedding_score * 100).toFixed(0)}%`);
            return bits.join(' · ');
        },

        draftFor(match) {
            return this.intelligence[match.id]?.draft || null;
        },

        agentBusy(match, kind) {
            return Boolean(this.agentRunning[`${match.id}:${kind}`]);
        },

        async runAgent(match, kind, force = false) {
            if (!match || !match.tender_id) return;
            const paths = {
                tender_analyzer: `/api/agents/analyze/${match.tender_id}`,
                price_intelligence: `/api/agents/pricing/${match.tender_id}`,
                proposal_drafter: `/api/agents/draft/${match.tender_id}`,
                compliance_matrix: `/api/agents/compliance-matrix/${match.tender_id}`,
                draft_package: `/api/agents/draft-package/${match.tender_id}`,
                bid_no_bid: `/api/agents/bid-decision/${match.tender_id}`,
                competitor_intelligence: `/api/agents/competitors/${match.tender_id}`,
                deep_competitor_research: `/api/agents/deep-research/${match.tender_id}`,
            };
            const path = paths[kind];
            if (!path) return;
            const key = `${match.id}:${kind}`;
            this.agentRunning = { ...this.agentRunning, [key]: true };
            this.intelligenceErrors = { ...this.intelligenceErrors, [match.id]: null };
            try {
                const result = await tsApi(force ? `${path}?force=true` : path, { method: 'POST' });
                await this.loadIntelligence(match);
                if (result && result.status === 'failed') {
                    this.intelligenceErrors = {
                        ...this.intelligenceErrors,
                        [match.id]: result.error || 'Η ανάλυση απέτυχε.',
                    };
                    return;
                }
                this.notice = `${this.agentLabel(kind)} ολοκληρώθηκε για το match.`;
            } catch (e) {
                this.intelligenceErrors = { ...this.intelligenceErrors, [match.id]: e.message || 'Agent error' };
            } finally {
                this.agentRunning = { ...this.agentRunning, [key]: false };
            }
        },

        async refreshFullIntelligence(match) {
            if (!match || !match.id) return;
            delete this.intelligence[match.id];
            await this.runFullIntelligence(match);
        },

        async downloadExport(url, fallbackName) {
            const token = localStorage.getItem('ts_token') || '';
            const res = await fetch(url, {
                headers: { 'Authorization': 'Bearer ' + token },
            });
            if (!res.ok) {
                let detail = 'HTTP ' + res.status;
                try {
                    const body = await res.json();
                    detail = body.detail || detail;
                } catch (e) { /* ignore */ }
                throw new Error(detail);
            }
            const blob = await res.blob();
            const cd = res.headers.get('content-disposition') || '';
            const m = /filename="?([^";]+)"?/.exec(cd);
            const name = (m && m[1]) || fallbackName;
            const a = document.createElement('a');
            const href = URL.createObjectURL(blob);
            a.href = href;
            a.download = name;
            document.body.appendChild(a);
            a.click();
            a.remove();
            setTimeout(function () { URL.revokeObjectURL(href); }, 1500);
        },

        async exportMatches() {
            const params = new URLSearchParams({
                format: 'xlsx',
                min_score: this.minScore || 0,
                sort: this.sortBy || 'score',
            });
            if (this.status) params.set('status', this.status);
            if (this.q) params.set('q', this.q);
            if (this.authority) params.set('authority', this.authority);
            if (this.region) params.set('region', this.region);
            if (this.source) params.set('source', this.source);
            if (this.cpv) params.set('cpv_prefix', this.cpv);
            if (this.valueMin !== null && this.valueMin !== '') params.set('value_min', this.valueMin);
            if (this.valueMax !== null && this.valueMax !== '') params.set('value_max', this.valueMax);
            if (this.deadlineDays !== null && this.deadlineDays !== '') params.set('deadline_days', this.deadlineDays);
            if (this.includeExpired) params.set('include_expired', 'true');
            try {
                await this.downloadExport(
                    '/api/exports/matches?' + params.toString(),
                    'tendersense_matches.xlsx');
                this.notice = 'Το Excel με όλα τα φιλτραρισμένα matches κατέβηκε.';
            } catch (e) {
                this.error = e.message || 'Αποτυχία export';
            }
        },

        async load() {
            this.loading = true;
            this.error = '';
            try {
                const params = new URLSearchParams({
                    limit: this.limit,
                    skip: this.skip,
                    min_score: this.minScore || 0,
                });
                if (this.status) params.append('status', this.status);
                if (this.sortBy) params.append('sort', this.sortBy);
                if (this.q) params.append('q', this.q);
                if (this.authority) params.append('authority', this.authority);
                if (this.region) params.append('region', this.region);
                if (this.source) params.append('source', this.source);
                if (this.cpv) params.append('cpv_prefix', this.cpv);
                if (this.valueMin !== null && this.valueMin !== '') params.append('value_min', this.valueMin);
                if (this.valueMax !== null && this.valueMax !== '') params.append('value_max', this.valueMax);
                if (this.deadlineDays !== null && this.deadlineDays !== '') params.append('deadline_days', this.deadlineDays);
                if (this.includeExpired) params.append('include_expired', 'true');
                const data = await tsApi('/api/matches?' + params.toString());
                this.items = data.items || [];
                this.total = data.total || 0;
                this.floorApplied = data.floor_value_min_eur || null;
                    if (!this.items.length) {
                        // Για να ξέρει το empty state αν φταίει ο κατάλογος ή το matching
                        try {
                            const cat = await tsApi('/api/catalogs?limit=2000');
                            // Το /api/catalogs γυρνάει ΛΙΣΤΑ (όχι {total})
                            this.catalogCount = Array.isArray(cat)
                                ? cat.length
                                : (cat && (cat.total ?? cat.products?.length)) || 0;
                        } catch (e) { this.catalogCount = null; }
                    }
            } catch (e) {
                this.error = e.message || 'Σφάλμα φόρτωσης';
            } finally {
                this.loading = false;
            }
        },

        async loadStats() {
            try { this.stats = await tsApi('/api/matches/stats'); }
            catch (e) { /* ignore */ }
        },

        async setStatus(match, newStatus) {
            try {
                const updated = await tsApi(`/api/matches/${match.id}/feedback`, {
                    method: 'POST',
                    body: JSON.stringify({ user_status: newStatus }),
                });
                // In-place reactive update στο ίδιο scope object (το `m`
                // του x-for). Αντικατάσταση array με ίδιο key δεν κάνει
                // re-bind το scope — η αλλαγή πρέπει να γίνει στο object.
                match.user_status = updated.user_status ?? newStatus;
                match.user_feedback_at = updated.user_feedback_at || new Date().toISOString();
                if (updated.user_notes !== undefined) {
                    match.user_notes = updated.user_notes;
                }
                await this.loadStats();
            } catch (e) {
                this.error = e.message || 'Αποτυχία καταγραφής';
            }
        },

        next() { if (this.skip + this.limit < this.total) { this.skip += this.limit; this.load(); } },
        prev() { if (this.skip > 0) { this.skip = Math.max(0, this.skip - this.limit); this.load(); } },

        async rematch() {
            if (this.busy) return;
            this.busy = true;
            this.error = '';
            this.notice = 'Quick match: σαρώνω ΟΛΗ την CPV οικογένεια των προϊόντων σου…';
            try {
                await tsApi('/api/matches/rematch', { method: 'POST' });
                await Promise.all([this.load(), this.loadStats()]);
                this.startRematchPolling();
            } catch (e) {
                this.error = e.message || 'Re-match απέτυχε';
                this.busy = false;
                this.notice = '';
            }
        },

        async resumeRematchIfRunning() {
            try {
                const job = await tsApi('/api/matches/rematch/status');
                if (['running', 'cancelling'].includes(job.status)) {
                    this.busy = true;
                    this.notice = 'Το AI re-match συνεχίζει στο background. Η λίστα μένει διαθέσιμη όσο τρέχουν retrieval, φίλτρα και AI batches.';
                    this.startRematchPolling();
                }
            } catch (e) { /* ignore */ }
        },

        async cancelRematch() {
            try {
                await tsApi('/api/matches/rematch/cancel', { method: 'POST' });
                this.notice = 'Ζητήθηκε ακύρωση του AI re-match. Θα σταματήσει στο επόμενο cancellable βήμα.';
            } catch (e) {
                this.error = e.message || 'Αποτυχία ακύρωσης re-match';
            }
        },

        startRematchPolling() {
            if (this.rematchPollHandle) clearInterval(this.rematchPollHandle);
            let polling = false;
            let ticks = 0;
            const poll = async () => {
                if (polling) return;
                polling = true;
                try {
                    const job = await tsApi('/api/matches/rematch/status');
                    if (job.status === 'idle') {
                        clearInterval(this.rematchPollHandle);
                        this.rematchPollHandle = null;
                        this.busy = false;
                        this.notice = 'Δεν υπάρχει ενεργό re-match. Πάτησε «Re-match catalog» για να ξεκινήσει.';
                    } else if (job.status === 'interrupted') {
                        clearInterval(this.rematchPollHandle);
                        this.rematchPollHandle = null;
                        this.busy = false;
                        this.notice = job.error || 'Το re-match διακόπηκε (επανεκκίνηση υπηρεσίας). Πάτησε ξανά «Re-match catalog».';
                    } else if (job.status === 'completed') {
                        clearInterval(this.rematchPollHandle);
                        this.rematchPollHandle = null;
                        this.busy = false;
                        const persisted = job.result?.matches_persisted ?? 0;
                        const scored = job.result?.candidates_scored ?? 0;
                        const verified = job.result?.verified ?? persisted;
                        const rejected = job.result?.rejected ?? 0;
                        this.notice = `Ολοκληρώθηκε: ${scored} candidates στην οικογένεια · AI verified ${verified} · rejected ${rejected}.`;
                        this.skip = 0;
                        await Promise.all([this.load(), this.loadStats()]);
                    } else if (job.status === 'failed' || job.status === 'cancelled') {
                        clearInterval(this.rematchPollHandle);
                        this.rematchPollHandle = null;
                        this.busy = false;
                        this.notice = '';
                        this.error = job.status === 'cancelled' ? 'Το AI re-match ακυρώθηκε.' : (job.error || 'Re-match απέτυχε');
                    } else if (job.status === 'cancelling') {
                        this.notice = 'Γίνεται ακύρωση του AI re-match. Τα ενεργά request θα κλείσουν μόλις επιστρέψουν ή ακυρωθούν.';
                    } else {
                        const p = job.progress;
                        if (p && p.current_product) {
                            const stages = { discovered: 'ανακάλυψη υποψηφίων', gate: 'AI έλεγχος συμβατότητας', persisted: 'αποθήκευση matches', verified: 'AI επαλήθευση' };
                            const matchesNote = p.matches_persisted ? ` — ${p.matches_persisted} matches μέχρι στιγμής` : '';
                            this.notice = `AI re-match σε εξέλιξη: προϊόν ${p.current_product} (${stages[p.stage] || p.stage})${matchesNote}. Η λίστα ενημερώνεται ζωντανά.`;
                            // Ζωντανή λίστα: refresh κάθε ~15s όσο τρέχει
                            ticks++;
                            if (ticks % 3 === 0) {
                                this.loading = true;
                                try { await this.load(); } finally { this.loading = false; }
                            }
                        } else {
                            this.notice = job.message || 'Το AI re-match τρέχει στο background. Μπορείς να συνεχίσεις να βλέπεις τη σελίδα ή να αλλάξεις σελίδα.';
                        }
                    }
                } catch (e) {
                    this.error = e.message || 'Αποτυχία ελέγχου re-match status';
                } finally {
                    polling = false;
                }
            };
            poll();
            this.rematchPollHandle = setInterval(poll, 5000);
        },

        startCatalogScanPolling() {
            if (this.catalogScanPollHandle) clearInterval(this.catalogScanPollHandle);
            let polling = false;
            const poll = async () => {
                if (polling) return;
                polling = true;
                try {
                    const job = await tsApi('/api/crawler/catalog-scan/status');
                    if (job.status === 'running') {
                        const sources = job.sources || {};
                        const runningSources = Object.entries(sources)
                            .filter(([_, state]) => ['queued', 'running'].includes(state.status))
                            .map(([source]) => source);
                        const suffix = runningSources.length ? ` (${runningSources.join(', ')})` : '';
                        if (job.phase === 'rematch_existing') {
                            this.busy = true;
                            this.notice = 'Γίνεται AI re-match του καταλόγου με τους υπάρχοντες διαγωνισμούς…';
                        } else if (job.rematch && job.rematch.status === 'completed') {
                            this.busy = false;
                            this.notice = 'Το AI re-match ολοκληρώθηκε — η λίστα ενημερώθηκε.';
                        } else {
                            this.notice = `Σάρωση πηγών σε εξέλιξη${suffix}…`;
                        }
                        await Promise.all([this.load(), this.loadStats()]);
                        return;
                    }
                    if (job.status === 'completed' || job.status === 'completed_with_errors') {
                        this.busy = false;
                        if (!this.notice || this.notice.includes('Σάρωση πηγών') || this.notice.includes('AI re-match')) {
                            this.notice = job.status === 'completed'
                                ? 'Η αυτόματη σάρωση πηγών ολοκληρώθηκε.'
                                : 'Η αυτόματη σάρωση πηγών ολοκληρώθηκε με επιμέρους σφάλματα.';
                        }
                        await Promise.all([this.load(), this.loadStats()]);
                        clearInterval(this.catalogScanPollHandle);
                        this.catalogScanPollHandle = null;
                    }
                } catch (e) {
                    // Ignore transient status polling failures.
                } finally {
                    polling = false;
                }
            };
            poll();
            this.catalogScanPollHandle = setInterval(poll, 4000);
        },

        openOutcomeModal(match) {
            this.outcomeModal = {
                open: true, match, won: null, our_price: null,
                winner_price: null, busy: false, error: '',
            };
        },

        async submitOutcome() {
            const m = this.outcomeModal.match;
            if (!m || this.outcomeModal.won === null) {
                this.outcomeModal.error = 'Διάλεξε «Κερδήθηκε» ή «Χάθηκε».';
                return;
            }
            this.outcomeModal.busy = true;
            this.outcomeModal.error = '';
            try {
                const data = await tsApi(`/api/matches/${m.id}/outcome`, {
                    method: 'POST',
                    body: JSON.stringify({
                        won: this.outcomeModal.won,
                        our_price: this.outcomeModal.our_price || null,
                        winner_price: this.outcomeModal.winner_price || null,
                    }),
                });
                this.outcomeModal.open = false;
                this.notice = `Καταχωρήθηκε ✓ (σύνολο: ${data.outcomes_recorded}). Το benchmark της κατηγορίας ξεκλειδώθηκε.`;
                if (this.outcomeModal.won) this.setStatus(m, 'won');
                else this.setStatus(m, 'lost');
            } catch (e) {
                this.outcomeModal.error = e.message || 'Αποτυχία καταχώρισης';
            } finally {
                this.outcomeModal.busy = false;
            }
        },

        async generateDraft(match) {            if (!match || !match.id) {
                this.error = 'Δεν βρέθηκε match id για σύνταξη draft';
                return;
            }
            this.generating = { ...this.generating, [match.id]: true };
            this.draftErrors = { ...this.draftErrors, [match.id]: null };
            try {
                const draft = await tsApi('/api/drafts/generate', {
                    method: 'POST',
                    body: JSON.stringify({ match_id: match.id }),
                });
                window.location = `/drafts/${draft.id}`;
            } catch (e) {
                const msg = e.message || 'Αποτυχία δημιουργίας draft';
                this.draftErrors = { ...this.draftErrors, [match.id]: msg };
                this.generating = { ...this.generating, [match.id]: false };
            }
        },
    };
}


window.tsShowGraphEvidence = async function (matchId) {
    const modal = document.getElementById('graph-evidence-modal');
    const body = document.getElementById('graph-evidence-modal-body');
    if (!modal || !body || !matchId) return;
    const money = function (v) {
        return v == null ? '—' : new Intl.NumberFormat('el-GR', {
            style: 'currency', currency: 'EUR', maximumFractionDigits: 0
        }).format(Number(v) || 0);
    };
    try {
        const token = localStorage.getItem('ts_token') || '';
        const response = await fetch('/api/matches/' + matchId +
            '/intelligence?run_missing=false', {
            headers: { Authorization: 'Bearer ' + token }
        });
        if (!response.ok) throw new Error('Graph evidence ' + response.status);
        const data = await response.json();
        const g = data.graph_evidence || {};
        if (!g.available) {
            body.textContent = 'Δεν υπάρχει ακόμα exact graph evidence για αυτό το match.';
        } else {
            const lines = [];
            lines.push('Συμβάσεις φορέα: ' + (g.prior_contracts || 0));
            lines.push('Σχετικό CPV: ' + (g.same_cpv_contracts || 0));
            lines.push('Αξία φορέα: ' + money(g.prior_value_eur));
            lines.push('Αξία CPV: ' + money(g.same_cpv_value_eur));
            lines.push('');
            lines.push('Προηγούμενοι ανάδοχοι:');
            (g.incumbents || []).slice(0, 6).forEach(function (c) {
                lines.push('• ' + c.company + ' · ' + c.contracts +
                    ' συμβάσεις · ' + money(c.value_eur));
            });
            lines.push('');
            lines.push(g.note || '');
            body.textContent = lines.join('\n');
        }
        modal.classList.remove('hidden');
        modal.classList.add('flex');
    } catch (error) {
        body.textContent = 'Graph evidence error: ' + (error.message || 'unknown');
        modal.classList.remove('hidden');
        modal.classList.add('flex');
    }
};

document.addEventListener('click', async function (event) {
    const button = event.target.closest('[data-graph-evidence]');
    if (!button) return;
    event.preventDefault();
    const matchId = button.getAttribute('data-graph-evidence');
    const modal = document.getElementById('graph-evidence-modal');
    const body = document.getElementById('graph-evidence-modal-body');
    if (!matchId || !modal || !body) return;
    const esc = function (v) {
        return String(v == null ? '' : v)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;')
            .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    };
    const money = function (v) {
        return v == null ? '—' : new Intl.NumberFormat('el-GR', {
            style: 'currency', currency: 'EUR', maximumFractionDigits: 0
        }).format(Number(v) || 0);
    };
    try {
        const token = localStorage.getItem('ts_token') || '';
        const response = await fetch('/api/matches/' + matchId +
            '/intelligence?run_missing=false', {
            headers: { Authorization: 'Bearer ' + token }
        });
        if (!response.ok) throw new Error('Graph evidence ' + response.status);
        const data = await response.json();
        const g = data.graph_evidence || {};
        if (!g.available) {
            body.innerHTML = '<p class="text-sm text-slate-500">Δεν βρέθηκε ακριβές graph evidence για αυτό το match.</p>';
        } else {
            const incumbents = (g.incumbents || []).slice(0, 6).map(function (c) {
                return '<div class="border-b border-slate-100 py-2 flex justify-between gap-2 flex-wrap">' +
                    '<div class="font-mono text-xs">' + esc(c.company) + '</div>' +
                    '<div class="text-[11px] text-slate-500">' + esc(c.contracts) +
                    ' · ' + money(c.value_eur) +
                    (c.last_contract ? ' ? ' + esc(String(c.last_contract).slice(0, 10)) : '') +
                    '</div></div>';
            }).join('');
            body.innerHTML =
                '<div class="grid grid-cols-2 md:grid-cols-4 gap-2 text-center text-xs">' +
                '<div class="bg-slate-50 rounded p-2"><div class="text-slate-500">Προηγούμενες συμβάσεις</div><div class="font-bold">' + esc(g.prior_contracts || 0) + '</div></div>' +
                '<div class="bg-slate-50 rounded p-2"><div class="text-slate-500">Ίδιο CPV</div><div class="font-bold">' + esc(g.same_cpv_contracts || 0) + '</div></div>' +
                '<div class="bg-slate-50 rounded p-2"><div class="text-slate-500">Προηγούμενη αξία</div><div class="font-bold">' + money(g.prior_value_eur) + '</div></div>' +
                '<div class="bg-slate-50 rounded p-2"><div class="text-slate-500">Αξία CPV</div><div class="font-bold">' + money(g.same_cpv_value_eur) + '</div></div>' +
                '</div><div class="mt-4 text-xs uppercase text-slate-400 mb-2">Προηγούμενοι ανάδοχοι</div>' +
                (incumbents || '<div class="text-xs text-slate-500">Κανένας.</div>') +
                '<div class="mt-3 text-[10px] text-slate-500">' + esc(g.note || '') + '</div>';
        }
        modal.classList.remove('hidden');
        modal.classList.add('flex');
    } catch (error) {
        body.textContent = 'Graph evidence error: ' + (error.message || 'unknown');
        modal.classList.remove('hidden');
        modal.classList.add('flex');
    }
});
