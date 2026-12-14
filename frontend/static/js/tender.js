/* TenderSense — Tender detail page */
function tenderDetailPage() {
    return {
        tenderId: '',
        tender: null,
        loading: true,
        error: '',

        // Watchlist («Ακολουθώ») — follow του φορέα από τη σελίδα διαγωνισμού
        watchedAuthority: false,
        watchAuthorityId: null,
        watchBusy: false,
        watchNotice: '',

        // AI summary
        summary: null,
        summaryBusy: false,
        summaryError: '',

        // Matches for this tender (current user)
        matches: [],
        matchesLoading: false,
        draftBusy: null, // match_id currently being processed

        // Διαύγεια pricing intel
        awardsQuery: '',
        awards: null,
        awardsBusy: false,
        awardsError: '',

        // AI Agents (analyzer / pricing / drafter)
        aiTab: 'analyzer',
        analyzer: null,
        analyzerBusy: false,
        analyzerError: '',
        pricing: null,
        pricingBusy: false,
        pricingError: '',
        draft: null,
        draftFullBusy: false,
        draftError: '',
        draftPackage: null,
        draftPackageBusy: false,
        draftPackageError: '',
        bidDecision: null,
        bidDecisionBusy: false,
        bidDecisionError: '',
        // Bid Room
        brBusy: false,
        brNotice: '',
        brError: '',
        compliance: null,
        complianceBusy: false,
        complianceError: '',
        competitors: null,
        competitorsBusy: false,
        competitorsError: '',
        battlecard: null,
        battlecardBusy: false,
        battlecardError: '',
        winIntel: null,
        winIntelBusy: false,
        winIntelError: '',
        proposalQa: null,
        proposalQaBusy: false,
        proposalQaError: '',
        postMortem: null,
        postMortemBusy: false,
        postMortemError: '',
        winPlans: null,
        winPlanBusy: false,
        winPlanError: '',
        twin: null,
        twinBusy: false,

        async init() {
            // /tenders/<id>
            const parts = window.location.pathname.split('/').filter(Boolean);
            this.tenderId = parts[parts.length - 1];
            // ?tab=bid → πήγαινε απευθείας στο Bid/No-Bid tab (π.χ. από Opportunities)
            const tab = new URLSearchParams(window.location.search).get('tab');
            if (tab === 'bid') {
                this.aiTab = 'bid';
                this.runBidDecision(false);
            } else if (tab && ['analyzer', 'pricing', 'draft', 'compliance', 'package', 'qa', 'competitors', 'battlecard', 'winintel', 'winplan', 'postmortem'].includes(tab)) {
                this.aiTab = tab;
            }
            await this.loadTender();
            if (this.aiTab === 'winintel') this.loadWinIntel();
            if (this.aiTab === 'winplan') this.loadTwin();
            if (this.aiTab === 'qa') this.loadProposalQa();
            if (this.aiTab === 'postmortem') this.loadPostMortem();
            this.checkWatch();
            // pre-fill awards search with first 6 meaningful words of title
            if (this.tender?.title) {
                this.awardsQuery = this._defaultQuery(this.tender.title);
            }
            // load matches in parallel; do NOT auto-trigger AI summary or Διαύγεια (cost / external)
            this.loadMatches();
            this.loadBattlecard();
            this.loadWinPlans();
        },

        fmtMoney(v) {
            if (v === null || v === undefined || Number.isNaN(Number(v))) return '—';
            return Number(v).toLocaleString('el-GR', { maximumFractionDigits: 0 }) + ' €';
        },

        pmGapText(outcome) {
            if (!outcome || outcome.gap_pct == null) return '—';
            const pct = Number(outcome.gap_pct);
            const sign = pct > 0 ? '+' : '';
            return sign + pct.toFixed(1) + '%';
        },

        pmGateClass(correct) {
            if (correct === true) return 'bg-emerald-100 text-emerald-800';
            if (correct === false) return 'bg-rose-100 text-rose-800';
            return 'bg-slate-100 text-slate-600';
        },

        pmGateLabel(correct) {
            return correct === true ? 'ΣΩΣΤΟ' : (correct === false ? 'ΛΑΘΟΣ' : '—');
        },

        openPostMortem() {
            this.aiTab = 'postmortem';
            if (!this.postMortem && !this.postMortemBusy) this.loadPostMortem();
        },

        async loadPostMortem() {
            this.postMortemBusy = true;
            this.postMortemError = '';
            try {
                this.postMortem = await tsApi(
                    `/api/playbook/${this.tenderId}/post-mortem`);
            } catch (e) {
                this.postMortemError = e.message || 'Αποτυχία Post-mortem';
            } finally {
                this.postMortemBusy = false;
            }
        },

        openProposalQa() {
            this.aiTab = 'qa';
            if (!this.proposalQa && !this.proposalQaBusy) this.loadProposalQa();
        },

        async loadProposalQa() {
            this.proposalQaBusy = true;
            this.proposalQaError = '';
            try {
                this.proposalQa = await tsApi(
                    `/api/playbook/${this.tenderId}/proposal-qa`);
            } catch (e) {
                this.proposalQaError = e.message || 'Αποτυχία Proposal QA';
            } finally {
                this.proposalQaBusy = false;
            }
        },

        qaStatusLabel(s) {
            return ({
                ready: 'Έτοιμο', needs_work: 'Χρειάζεται δουλειά',
                blocked: 'Μπλοκαρισμένο', unavailable: 'Μη διαθέσιμο',
            })[s] || s;
        },

        qaStatusClass(s) {
            if (s === 'ready') return 'bg-emerald-100 text-emerald-800';
            if (s === 'blocked') return 'bg-rose-100 text-rose-800';
            return 'bg-amber-100 text-amber-800';
        },

        qaScoreClass(score) {
            if (score >= 80) return 'text-emerald-700';
            if (score >= 55) return 'text-amber-700';
            return 'text-rose-700';
        },

        qaCheckIcon(s) {
            return s === 'pass' ? '✓' : (s === 'warn' ? '!' : '✕');
        },

        qaCheckClass(s) {
            if (s === 'pass') return 'text-emerald-600';
            if (s === 'warn') return 'text-amber-600';
            return 'text-rose-600';
        },

        qaCheckBadge(s) {
            if (s === 'pass') return 'bg-emerald-100 text-emerald-700';
            if (s === 'warn') return 'bg-amber-100 text-amber-700';
            return 'bg-rose-100 text-rose-700';
        },

        async loadBattlecard() {
            this.battlecardBusy = true;
            this.battlecardError = '';
            try {
                this.battlecard = await tsApi(
                    `/api/playbook/${this.tenderId}/battlecard`);
            } catch (e) {
                this.battlecardError = e.message || 'Αποτυχία Battlecard';
            } finally {
                this.battlecardBusy = false;
            }
        },

        fmtDate(v) {
            if (!v) return '';
            const d = new Date(v);
            return isNaN(d.getTime()) ? '' : d.toLocaleDateString('el-GR');
        },

        get winPlanActions() {
            const out = [];
            for (const p of (this.winPlans && this.winPlans.plans) || []) {
                for (const a of p.actions || []) {
                    if (a.tender_id === this.tenderId) out.push({ ...a, plan: p.plan });
                }
            }
            return out;
        },

        get winPlansByPlan() {
            const map = new Map();
            for (const a of this.winPlanActions) {
                if (!map.has(a.plan)) map.set(a.plan, { plan: a.plan, actions: [], done: 0 });
                const g = map.get(a.plan);
                g.actions.push(a);
                if (a.status === 'done') g.done++;
            }
            return [...map.values()];
        },

        get winPlanDone() {
            return this.winPlanActions.filter((a) => a.status === 'done').length;
        },

        get readinessPct() {
            return Math.round((Number(this.twin && this.twin.readiness) || 0) * 100);
        },

        get projectedReadinessPct() {
            let r = Number(this.twin && this.twin.readiness) || 0;
            for (const a of this.winPlanActions) {
                if (a.status === 'pending' && a.effect && a.effect.kind === 'readiness_delta') {
                    r += Number(a.effect.delta) || 0;
                }
            }
            return Math.round(Math.min(1, r) * 100);
        },

        get twinBlockersText() {
            return ((this.twin && this.twin.blockers) || [])
                .map((b) => b.detail || b.kind).join(' · ');
        },

        openWinPlan() {
            this.aiTab = 'winplan';
            this.loadWinPlans();
            if (!this.twin && !this.twinBusy) this.loadTwin();
        },

        async loadWinIntel() {
            this.aiTab = 'winintel';
            if (this.winIntelBusy) return;
            this.winIntelBusy = true;
            this.winIntelError = '';
            try {
                this.winIntel = await tsApi(
                    '/api/tenders/' + encodeURIComponent(this.tenderId) + '/win-intelligence');
            } catch (e) {
                this.winIntelError = e.message || 'Αποτυχία Win Intelligence';
            } finally {
                this.winIntelBusy = false;
            }
        },

        async loadWinPlans() {
            this.winPlanBusy = true;
            this.winPlanError = '';
            try {
                this.winPlans = await tsApi('/api/agent/win-plans');
            } catch (e) {
                this.winPlanError = e.message || 'Αποτυχία φόρτωσης Win Plan';
            } finally {
                this.winPlanBusy = false;
            }
        },

        async loadTwin() {
            if (this.twinBusy) return;
            this.twinBusy = true;
            try {
                this.twin = await tsApi(
                    `/api/agent/opportunity-twin?tender_id=${encodeURIComponent(this.tenderId)}`);
            } catch (e) {
                this.twin = null;
            } finally {
                this.twinBusy = false;
            }
        },

        _setActionStatus(id, status) {
            for (const p of (this.winPlans && this.winPlans.plans) || []) {
                for (const a of p.actions || []) {
                    if (a.id === id) a.status = status;
                }
            }
        },

        async toggleWinAction(a) {
            const next = a.status === 'done' ? 'pending' : 'done';
            try {
                await tsApi(`/api/agent/win-plans/${a.id}/status`, {
                    method: 'POST', body: { status: next },
                });
                this._setActionStatus(a.id, next);
            } catch (e) {
                this.winPlanError = e.message || 'Αποτυχία ενημέρωσης ενέργειας';
            }
        },

        async createWinPlan() {
            if (this.winPlanBusy) return;
            this.winPlanBusy = true;
            this.winPlanError = '';
            try {
                const title = (this.tender && this.tender.title) || 'Διαγωνισμός';
                const actions = [
                    { title: 'Κατέβασε τη διακήρυξη και σημείωσε 5 κρίσιμα σημεία',
                      owner: 'Τμήμα Προσφορών', due_days: 2,
                      effect: { kind: 'readiness_delta', delta: 0.05, detail: 'πλήρης κατανόηση απαιτήσεων' } },
                    { title: 'Έλεγξε πιστοποιητικά/ISO που απαιτούνται',
                      owner: 'Ποιοτικός Έλεγχος', due_days: 5,
                      effect: { kind: 'clear_blocker', blocker: 'no_certifications', detail: 'συμμόρφωση πιστοποιητικών' } },
                ];
                let priceDetail = 'ανταγωνιστική τιμολόγηση';
                const prices = this.battlecard && this.battlecard.prices;
                if (prices && prices.n) {
                    priceDetail = `διάμεση ιστορική αξία €${Math.round(prices.median_eur).toLocaleString('el-GR')} (n=${prices.n})`;
                }
                actions.push({ title: 'Τιμή-στόχος με βάση ιστορικές κατακυρώσεις (Διαύγεια/ΚΗΜΔΗΣ)',
                               owner: 'Πωλήσεις', due_days: 7,
                               effect: { kind: 'readiness_delta', delta: 0.08, detail: priceDetail } });
                for (const b of ((this.twin && this.twin.blockers) || []).slice(0, 3)) {
                    actions.push({ title: `Επίλυση blocker: ${b.detail || b.kind}`,
                                   owner: 'Διοίκηση', due_days: 10,
                                   effect: { kind: 'clear_blocker', blocker: b.kind, detail: b.detail || b.kind } });
                }
                await tsApi('/api/agent/win-plans', {
                    method: 'POST',
                    body: {
                        title: `Win Plan — ${String(title).slice(0, 60)}`,
                        tender_id: this.tenderId,
                        tender_title: title,
                        actions,
                    },
                });
                await this.loadWinPlans();
            } catch (e) {
                this.winPlanError = e.message || 'Αποτυχία δημιουργίας Win Plan';
            } finally {
                this.winPlanBusy = false;
            }
        },

        async checkWatch() {
            const name = (this.tender?.authority_name || '').trim();
            if (!name) return;
            try {
                const res = await tsApi('/api/watchlist/check?kind=authority&name=' +
                    encodeURIComponent(name));
                this.watchedAuthority = !!res.watched;
                this.watchAuthorityId = res.item_id || null;
            } catch (e) { /* σιωπηλά — το κουμπί μένει «+ Ακολουθώ» */ }
        },

        async toggleWatch() {
            const name = (this.tender?.authority_name || '').trim();
            if (!name || this.watchBusy) return;
            this.watchBusy = true;
            this.watchNotice = '';
            try {
                if (this.watchedAuthority && this.watchAuthorityId) {
                    await tsApi('/api/watchlist/' + encodeURIComponent(this.watchAuthorityId),
                        { method: 'DELETE' });
                    this.watchedAuthority = false;
                    this.watchAuthorityId = null;
                    this.watchNotice = 'Σταμάτησες να ακολουθείς';
                } else {
                    const res = await tsApi('/api/watchlist', {
                        method: 'POST', body: { kind: 'authority', name },
                    });
                    this.watchedAuthority = true;
                    this.watchAuthorityId = (res.item && res.item.id) || null;
                    this.watchNotice = res.created
                        ? 'Θα ενημερώνεσαι για τις κινήσεις του φορέα'
                        : 'Το ακολουθούσες ήδη';
                }
            } catch (e) {
                this.watchNotice = e.message || 'Σφάλμα';
            } finally {
                this.watchBusy = false;
            }
        },

        async createBidRoom() {
            this.brError = '';
            this.brNotice = '';
            this.brBusy = true;
            try {
                await tsApi('/api/bid-rooms', {
                    method: 'POST',
                    body: JSON.stringify({ tender_id: this.tenderId }),
                });
                this.brNotice = 'Δημιουργήθηκε Bid Room ✓ — ανοίγω τη λίστα…';
                window.location.href = '/bid-rooms';
            } catch (e) {
                const msg = e.message || '';
                if (msg.includes('Υπάρχει')) {
                    this.brNotice = 'Υπάρχει ήδη Bid Room για αυτόν τον διαγωνισμό — ανοίγω τη λίστα…';
                    window.location.href = '/bid-rooms';
                } else {
                    this.brError = msg || 'Αποτυχία δημιουργίας Bid Room';
                }
            } finally {
                this.brBusy = false;
            }
        },

        _defaultQuery(title) {
            // strip noise + keep first 6 informative tokens
            const stop = new Set(['για', 'και', 'του', 'της', 'των', 'στο', 'στη', 'στις', 'στους',
                'με', 'σε', 'από', 'προς', 'ως', 'υπό', 'εκ', 'τη', 'τον', 'την',
                'οι', 'ο', 'η', 'το', 'τα', 'ένα', 'μια', 'ενός', 'μιας']);
            return title
                .toLowerCase()
                .replace(/[«»"().,;:\-/]/g, ' ')
                .split(/\s+/)
                .filter(w => w.length >= 3 && !stop.has(w))
                .slice(0, 6)
                .join(' ');
        },

        normalizeSummary(data) {
            const text = (data?.summary || '').trim();
            if (!text) {
                throw new Error('Η AI σύνοψη επέστρεψε κενή απάντηση. Πάτα Επανάληψη για νέα προσπάθεια.');
            }
            return { ...data, summary: text };
        },

        async loadTender() {
            this.loading = true;
            this.error = '';
            try {
                this.tender = await tsApi(`/api/tenders/${this.tenderId}`);
                // pull cached summary (if any) without triggering generation
                const extra = this.tender?.extra_metadata || {};
                const cachedSummary = typeof extra.ai_summary === 'string' ? extra.ai_summary.trim() : '';
                if (cachedSummary) {
                    this.summary = {
                        summary: cachedSummary,
                        cached: true,
                    };
                }
                // pre-load any existing agent reports (cheap GET)
                this.preloadAgentReports();
            } catch (e) {
                this.error = e.message || 'Αποτυχία φόρτωσης διαγωνισμού';
            } finally {
                this.loading = false;
            }
        },

        async preloadAgentReports() {
            try {
                const data = await tsApi(`/api/agents/reports/${this.tenderId}`);
                for (const r of (data?.items || [])) {
                    if (r.status !== 'completed') continue;
                    const enriched = { ...r, cached: true };
                    if (r.kind === 'tender_analyzer') this.analyzer = enriched;
                    else if (r.kind === 'price_intelligence') this.pricing = enriched;
                    else if (r.kind === 'proposal_drafter') this.draft = enriched;
                    else if (r.kind === 'draft_package') this.draftPackage = enriched;
                    else if (r.kind === 'bid_no_bid') this.bidDecision = enriched;
                    else if (r.kind === 'compliance_matrix') this.compliance = enriched;
                    else if (r.kind === 'competitor_intelligence') this.competitors = enriched;
                }
            } catch (e) {
                console.warn('agent reports preload failed', e);
            }
        },

        async _runAgent(opts) {
            // Fire το sync POST (μπορεί να κρατήσει 60-120s) ΚΑΙ poll
            // reports — έτσι το UI δείχνει πρόοδο αντί «δεν λειτουργεί».
            this[opts.busy] = true;
            this[opts.error] = '';
            let finished = false;
            const url = `${opts.path}/${this.tenderId}${opts.force ? '?force=true' : ''}`;
            try {
                const p = tsApi(url, { method: 'POST' }).then((out) => {
                    if (!finished && out && out.status !== 'running') {
                        this[opts.result] = out;
                        finished = true;
                    }
                }).catch((e) => {
                    if (!finished) {
                        finished = true;
                        this[opts.error] = e.message || 'Αποτυχία εκτέλεσης';
                    }
                });
                const hit = await this._pollAgent(opts.kind, 600000, 3000, () => finished);
                if (!finished) {
                    if (hit) {
                        this[opts.result] = hit;
                        finished = true;
                    } else if (!this[opts.error]) {
                        this[opts.error] = 'Δεν ολοκληρώθηκε — δοκίμασε ξανά.';
                    }
                }
                await p;
            } catch (e) {
                if (!finished) this[opts.error] = e.message || 'Αποτυχία εκτέλεσης';
            } finally {
                this[opts.busy] = false;
            }
        },

        async _pollAgent(kind, timeoutMs = 600000, intervalMs = 3000, isDone = null) {
            const started = Date.now();
            while (Date.now() - started < timeoutMs) {
                if (isDone && isDone()) return null;
                await new Promise((r) => setTimeout(r, intervalMs));
                if (isDone && isDone()) return null;
                try {
                    const d = await tsApi(`/api/agents/reports/${this.tenderId}`);
                    // ΜΟΝΟ φρέσκο report (όχι παλιό cached από προηγούμενη εκτέλεση)
                    const hit = (d.items || []).find((r) => {
                        if (r.kind !== kind || r.status !== 'completed') return false;
                        const ts = r.updated_at ? new Date(r.updated_at).getTime() : 0;
                        return ts >= started - 2000;
                    });
                    if (hit) return { ...hit, cached: true };
                } catch (e) { /* continue */ }
            }
            return null;
        },

        async runCompliance(force = false) {
            return this._runAgent({
                kind: 'compliance_matrix',
                path: '/api/agents/compliance-matrix',
                busy: 'complianceBusy', result: 'compliance',
                error: 'complianceError', force: force,
            });
        },

        async runDraftPackage(force = false) {
            return this._runAgent({
                kind: 'draft_package',
                path: '/api/agents/draft-package',
                busy: 'draftPackageBusy', result: 'draftPackage',
                error: 'draftPackageError', force: force,
            });
        },

        async runBidDecision(force = false) {
            return this._runAgent({
                kind: 'bid_no_bid',
                path: '/api/agents/bid-decision',
                busy: 'bidDecisionBusy', result: 'bidDecision',
                error: 'bidDecisionError', force: force,
            });
        },

        async runAnalyzer(force = false) {
            return this._runAgent({
                kind: 'tender_analyzer',
                path: '/api/agents/analyze',
                busy: 'analyzerBusy', result: 'analyzer',
                error: 'analyzerError', force: force,
            });
        },

        async runPricing(force = false) {
            return this._runAgent({
                kind: 'price_intelligence',
                path: '/api/agents/pricing',
                busy: 'pricingBusy', result: 'pricing',
                error: 'pricingError', force: force,
            });
        },

        async runDraft(force = false) {
            return this._runAgent({
                kind: 'proposal_drafter',
                path: '/api/agents/draft',
                busy: 'draftFullBusy', result: 'draft',
                error: 'draftError', force: force,
            });
        },

        async runCompetitors(force = false) {
            return this._runAgent({
                kind: 'competitor_intelligence',
                path: '/api/agents/competitors',
                busy: 'competitorsBusy', result: 'competitors',
                error: 'competitorsError', force: force,
            });
        },

        async copySection(section) {
            try {
                await navigator.clipboard.writeText(section.body_md);
                alert(`Αντιγράφηκε: ${section.title}`);
            } catch (e) {
                alert('Αποτυχία αντιγραφής');
            }
        },

        async loadSummary(force = false) {
            this.summaryBusy = true;
            this.summaryError = '';
            try {
                const url = `/api/tenders/${this.tenderId}/summary${force ? '?force=true' : ''}`;
                const data = await tsApi(url, { method: 'POST' });
                this.summary = this.normalizeSummary(data);
            } catch (e) {
                this.summaryError = e.message || 'Σφάλμα AI σύνοψης';
            } finally {
                this.summaryBusy = false;
            }
        },

        async loadMatches() {
            this.matchesLoading = true;
            try {
                const data = await tsApi(`/api/matches?tender_id=${this.tenderId}&limit=50`);
                this.matches = data?.items || [];
            } catch (e) {
                // non-fatal
                console.warn('matches load failed', e);
                this.matches = [];
            } finally {
                this.matchesLoading = false;
            }
        },

        async generateDraft(match) {
            this.draftBusy = match.id;
            try {
                const draft = await tsApi('/api/drafts/generate', {
                    method: 'POST',
                    body: JSON.stringify({ match_id: match.id }),
                });
                if (draft?.id) {
                    window.location.href = `/drafts/${draft.id}`;
                }
            } catch (e) {
                alert('Αποτυχία draft: ' + (e.message || 'άγνωστο σφάλμα'));
            } finally {
                this.draftBusy = null;
            }
        },

        async loadAwards() {
            const q = (this.awardsQuery || '').trim();
            if (q.length < 2) {
                this.awardsError = 'Δώσε τουλάχιστον 2 χαρακτήρες αναζήτησης';
                return;
            }
            this.awardsBusy = true;
            this.awardsError = '';
            try {
                this.awards = await tsApi(`/api/awards/search?q=${encodeURIComponent(q)}&size=20`);
                // Fallback: αν το ακριβές query δεν βρήκε τίποτα, δοκίμασε πιο
                // γενικό (πρώτες 2 λέξεις) — η Διαύγεια είναι ευαίσθητη στους όρους.
                if ((this.awards?.decisions?.length ?? 0) === 0) {
                    const words = q.split(/\s+/).slice(0, 2).join(' ');
                    if (words && words !== q) {
                        const alt = await tsApi(`/api/awards/search?q=${encodeURIComponent(words)}&size=20`);
                        if ((alt?.decisions?.length ?? 0) > 0) {
                            this.awards = alt;
                            this.awardsError = `Δεν βρέθηκαν αποτελέσματα για «${q}» — δείχνονται αποτελέσματα για «${words}».`;
                        }
                    }
                }
            } catch (e) {
                this.awardsError = e.message || 'Σφάλμα Διαύγειας';
            } finally {
                this.awardsBusy = false;
            }
        },

        formatDate(s) {
            if (!s) return '';
            try {
                return new Date(s).toLocaleString('el-GR', {
                    year: 'numeric', month: '2-digit', day: '2-digit',
                    hour: '2-digit', minute: '2-digit',
                });
            } catch {
                return s;
            }
        },

        complianceStatusLabel(status) {
            return {
                met: 'Καλύπτεται',
                partial: 'Μερικώς',
                missing: 'Κενό',
                needs_review: 'Έλεγχος',
                not_applicable: 'N/A',
            }[status] || status || '—';
        },

        complianceStatusClass(status) {
            return {
                met: 'bg-emerald-100 text-emerald-800 border-emerald-200',
                partial: 'bg-amber-100 text-amber-800 border-amber-200',
                missing: 'bg-rose-100 text-rose-800 border-rose-200',
                needs_review: 'bg-sky-100 text-sky-800 border-sky-200',
                not_applicable: 'bg-slate-100 text-slate-700 border-slate-200',
            }[status] || 'bg-slate-100 text-slate-700 border-slate-200';
        },

        complianceOverallClass(status) {
            return {
                ready: 'bg-emerald-50 border-emerald-200 text-emerald-900',
                needs_review: 'bg-amber-50 border-amber-200 text-amber-900',
                blocked: 'bg-rose-50 border-rose-200 text-rose-900',
            }[status] || 'bg-slate-50 border-slate-200 text-slate-900';
        },

        packageStatusClass(status) {
            return {
                ready: 'bg-emerald-50 border-emerald-200 text-emerald-900',
                needs_work: 'bg-amber-50 border-amber-200 text-amber-900',
                blocked: 'bg-rose-50 border-rose-200 text-rose-900',
            }[status] || 'bg-slate-50 border-slate-200 text-slate-900';
        },

        bidDecisionLabel(decision) {
            return {
                bid: 'Συμμετοχή',
                bid_with_conditions: 'Υπό προϋποθέσεις',
                defer: 'Αναβολή απόφασης',
                no_bid: 'Μη συμμετοχή',
            }[decision] || decision || '—';
        },

        bidDecisionClass(decision) {
            return {
                bid: 'bg-emerald-50 border-emerald-200 text-emerald-900',
                bid_with_conditions: 'bg-amber-50 border-amber-200 text-amber-900',
                defer: 'bg-sky-50 border-sky-200 text-sky-900',
                no_bid: 'bg-rose-50 border-rose-200 text-rose-900',
            }[decision] || 'bg-slate-50 border-slate-200 text-slate-900';
        },

        factorBarClass(score) {
            const value = Number(score) || 0;
            if (value >= 0.65) return 'bg-emerald-600';
            if (value >= 0.4) return 'bg-amber-500';
            return 'bg-rose-600';
        },

        async copyText(text) {
            try {
                await navigator.clipboard.writeText(text || '');
                alert('Αντιγράφηκε.');
            } catch (e) {
                alert('Αποτυχία αντιγραφής');
            }
        },
    };
}
