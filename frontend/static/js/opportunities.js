/* TenderSense — Opportunity Command Center */
function opportunitiesPage() {
    return {
        items: [],
        stats: {},
        total: 0,
        floorApplied: null,
        filtersOpen: localStorage.getItem('ts_opp_filters') === '1',
        loading: false,
        error: '',
        notice: '',
        bucket: 'all',
        status: 'new',
        minScore: 0.45,
        includeExpired: false,
        refreshing: false,
        refreshPollHandle: null,
        running: {},

        // Φ0.1 — advanced φίλτρα + Φ0.2 presets
        q: '',
        authority: '',
        region: '',
        source: '',
        cpv: '',
        valueMin: null,
        valueMax: null,
        deadlineDays: null,
        sort: 'opportunity',
        presetName: '',
        presets: [],

        async init() {
            this.presets = this._loadPresets();
            await this.load();
            await this.resumeRefreshIfRunning();
        },

        query() {
            const params = new URLSearchParams({
                bucket: this.bucket,
                min_score: this.minScore || 0,
                limit: 200,
                sort: this.sort || 'opportunity',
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
            return params.toString();
        },

        async exportExcel() {
            const params = new URLSearchParams({
                format: 'xlsx',
                min_score: this.minScore || 0,
                sort: (this.sort === 'deadline' || this.sort === 'value')
                    ? this.sort : 'score',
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
                const token = localStorage.getItem('ts_token') || '';
                const res = await fetch('/api/exports/matches?' + params.toString(), {
                    headers: { 'Authorization': 'Bearer ' + token },
                });
                if (!res.ok) throw new Error('HTTP ' + res.status);
                const blob = await res.blob();
                const cd = res.headers.get('content-disposition') || '';
                const m = /filename="?([^";]+)"?/.exec(cd);
                const name = (m && m[1]) || 'tendersense_opportunities.xlsx';
                const a = document.createElement('a');
                const href = URL.createObjectURL(blob);
                a.href = href;
                a.download = name;
                document.body.appendChild(a);
                a.click();
                a.remove();
                setTimeout(function () { URL.revokeObjectURL(href); }, 1500);
                this.notice = 'Το Excel με τις φιλτραρισμένες ευκαιρίες κατέβηκε.';
            } catch (e) {
                this.error = e.message || 'Αποτυχία export';
            }
        },

        toggleFilters() {
            this.filtersOpen = !this.filtersOpen;
            localStorage.setItem('ts_opp_filters', this.filtersOpen ? '1' : '0');
        },

        clearFilters() {
            this.q = '';
            this.authority = '';
            this.region = '';
            this.source = '';
            this.cpv = '';
            this.valueMin = null;
            this.valueMax = null;
            this.deadlineDays = null;
            this.sort = 'opportunity';
            this.bucket = 'all';
            this.status = 'new';
            this.minScore = 0.45;
            this.includeExpired = false;
            this.load();
        },

        _loadPresets() {
            try {
                return JSON.parse(localStorage.getItem('ts_opp_presets') || '[]');
            } catch (e) {
                return [];
            }
        },

        savePreset() {
            const name = (this.presetName || '').trim();
            if (!name) return;
            const state = {
                bucket: this.bucket, status: this.status, minScore: this.minScore,
                q: this.q, authority: this.authority, region: this.region,
                source: this.source, cpv: this.cpv, valueMin: this.valueMin,
                valueMax: this.valueMax, deadlineDays: this.deadlineDays, sort: this.sort,
            };
            const list = this._loadPresets().filter(function (p) { return p.name !== name; });
            list.push({ name: name, state: state });
            localStorage.setItem('ts_opp_presets', JSON.stringify(list));
            this.presets = list;
            this.presetName = '';
        },

        loadPreset(name) {
            const p = this._loadPresets().find(function (x) { return x.name === name; });
            if (!p) return;
            Object.assign(this, p.state);
            this.load();
        },

        async load() {
            this.loading = true;
            this.error = '';
            try {
                const data = await tsApi(`/api/opportunities?${this.query()}`);
                this.items = data?.items || [];
                this.stats = data?.stats || {};
                this.total = data?.total || 0;
                this.floorApplied = data?.floor_value_min_eur || null;
            } catch (e) {
                this.error = e.message || 'Αποτυχία φόρτωσης opportunities';
                this.items = [];
            } finally {
                this.loading = false;
            }
        },

        refreshQuery() {
            const params = new URLSearchParams({
                min_score: this.minScore || 0.45,
                max_items: 25,
                force: false,
            });
            if (this.status) params.set('status', this.status);
            return params.toString();
        },

        async refresh() {
            this.error = '';
            this.notice = 'Ξεκινάω AI refresh στο background για τα missing opportunity reports.';
            this.refreshing = true;
            try {
                const job = await tsApi(`/api/opportunities/refresh?${this.refreshQuery()}`, { method: 'POST' });
                this.notice = job.already_running
                    ? 'Υπάρχει ήδη Opportunities refresh σε εξέλιξη. Συνεχίζω να παρακολουθώ την πρόοδο.'
                    : (job.message || 'Το Opportunities refresh ξεκίνησε στο background.');
                this.startRefreshPolling();
            } catch (e) {
                this.error = e.message || 'Αποτυχία έναρξης refresh';
                this.refreshing = false;
            }
        },

        async resumeRefreshIfRunning() {
            try {
                const job = await tsApi('/api/opportunities/refresh/status');
                if (['running', 'cancelling'].includes(job.status)) {
                    this.refreshing = true;
                    this.notice = 'Το Opportunities refresh συνεχίζει στο background.';
                    this.startRefreshPolling();
                }
            } catch (e) { /* ignore status restore failures */ }
        },

        async cancelRefresh() {
            try {
                await tsApi('/api/opportunities/refresh/cancel', { method: 'POST' });
                this.notice = 'Ζητήθηκε ακύρωση του Opportunities refresh.';
            } catch (e) {
                this.error = e.message || 'Αποτυχία ακύρωσης refresh';
            }
        },

        startRefreshPolling() {
            if (this.refreshPollHandle) clearInterval(this.refreshPollHandle);
            let polling = false;
            const poll = async () => {
                if (polling) return;
                polling = true;
                try {
                    const job = await tsApi('/api/opportunities/refresh/status');
                    if (['running', 'cancelling'].includes(job.status)) {
                        this.refreshing = true;
                        const total = Number(job.total || 0);
                        const done = Number(job.completed || 0) + Number(job.failed || 0) + Number(job.skipped || 0);
                        const current = Number(job.current_index || 0);
                        const progress = total
                            ? `δουλεύω ${Math.max(current, done)}/${total}, ολοκληρωμένα ${done}`
                            : 'προετοιμασία';
                        const step = job.current_step ? ` · ${job.current_step}` : '';
                        this.notice = job.status === 'cancelling'
                            ? 'Γίνεται ακύρωση του Opportunities refresh…'
                            : `AI refresh σε εξέλιξη (${progress}${step}). Γεμίζω missing decisions/compliance/package reports χωρίς να μπλοκάρω τη σελίδα.`;
                        await this.load();
                        return;
                    }
                    clearInterval(this.refreshPollHandle);
                    this.refreshPollHandle = null;
                    this.refreshing = false;
                    if (job.status === 'completed' || job.status === 'completed_with_errors') {
                        const result = job.result || job;
                        const completed = Number(result.completed || 0);
                        const ready = Number(result.already_ready || 0);
                        const failed = Number(result.failed || 0);
                        let text;
                        if (completed > 0) {
                            text = `${completed} ευκαιρίες ενημερώθηκαν με νέα ανάλυση` +
                                (ready ? ` · ${ready} είχαν ήδη έτοιμη ανάλυση` : '') +
                                (failed ? ` · ${failed} απέτυχαν` : '');
                        } else if (ready > 0 && failed === 0) {
                            text = `Δεν χρειάστηκε νέα ανάλυση — ${ready} ευκαιρίες είχαν ήδη πλήρη εικόνα (αποφάσεις/compliance/φάκελοι).`;
                        } else {
                            text = `κανένα προς ενημέρωση${failed ? ` · ${failed} απέτυχαν` : ''}`;
                        }
                        this.notice = `Refresh: ${text}.`;
                        await this.load();
                    } else if (job.status === 'failed') {
                        this.notice = '';
                        this.error = job.error || 'Refresh απέτυχε';
                    } else if (job.status === 'cancelled') {
                        this.notice = 'Το Opportunities refresh ακυρώθηκε.';
                        await this.load();
                    }
                } catch (e) {
                    this.error = e.message || 'Αποτυχία ελέγχου refresh status';
                } finally {
                    polling = false;
                }
            };
            poll();
            this.refreshPollHandle = setInterval(poll, 5000);
        },

        async runBidDecision(item) {
            if (!item?.tender_id) return;
            if (item.has_bid_decision) {
                window.location.href = `/tenders/${item.tender_id}?tab=bid`;
                return;
            }
            const key = item.match_id;
            this.running = { ...this.running, [key]: true };
            this.error = '';
            this.notice = '⚙ Το bid τρέχει… (analyzer → compliance → pricing → draft → decision)';
            const started = Date.now();
            const progressPoll = setInterval(async () => {
                try {
                    const p = await tsApi(`/api/agents/bid-progress/${item.tender_id}`);
                    if (p && p.percent > 0) {
                        this.notice = `⚙ ${p.step || 'Επεξεργασία'}… ${p.percent}%`;
                    } else if (Date.now() - started > 45000) {
                        clearInterval(progressPoll);
                        this.running = { ...this.running, [key]: false };
                        this.error = 'Η ανάλυση διακόπηκε — δοκίμασε ξανά.';
                    }
                } catch (e) { /* ignore */ }
            }, 2500);
            // Fire-and-forget: το POST δεν κρατά το UI δεμένο.
            tsApi(`/api/agents/bid-decision/${item.tender_id}?force=true`, { method: 'POST' })
                .catch((e) => {
                    clearInterval(progressPoll);
                    this.running = { ...this.running, [key]: false };
                    this.error = e.message || 'Αποτυχία Bid/No-Bid';
                });
            const deadline = Date.now() + 10 * 60 * 1000;
            const reportPoll = setInterval(async () => {
                if (Date.now() > deadline) {
                    clearInterval(reportPoll);
                    clearInterval(progressPoll);
                    this.running = { ...this.running, [key]: false };
                    this.error = 'Το Bid/No-Bid άργησε πολύ — δοκίμασε ξανά.';
                    return;
                }
                try {
                    const d = await tsApi(`/api/agents/reports/${item.tender_id}`);
                    const hit = (d.items || []).find((r) => {
                        if (r.kind !== 'bid_no_bid' || r.status !== 'completed') return false;
                        const ts = r.updated_at ? new Date(r.updated_at).getTime() : 0;
                        return ts >= started - 2000;
                    });
                    if (hit) {
                        clearInterval(reportPoll);
                        clearInterval(progressPoll);
                        const payload = (hit.payload) || {};
                        const decision = this.decisionLabel(payload.decision) || payload.decision || '—';
                        this.notice = `✅ Bid/No-Bid: ${decision} — άνοιγμα…`;
                        this.running = { ...this.running, [key]: false };
                        await this.load();
                        window.location.href = `/tenders/${item.tender_id}?tab=bid`;
                    }
                } catch (e) { /* ignore */ }
            }, 3000);
        },

        async createBidRoom(item) {
            if (!item?.tender_id) return;
            const key = 'br-' + item.match_id;
            this.running = { ...this.running, [key]: true };
            this.error = '';
            this.notice = '';
            try {
                await tsApi('/api/bid-rooms', {
                    method: 'POST',
                    body: JSON.stringify({ tender_id: item.tender_id }),
                });
                this.notice = 'Δημιουργήθηκε Bid Room ✓ — ανοίγω τη λίστα…';
                window.location.href = '/bid-rooms';
            } catch (e) {
                const msg = e.message || '';
                if (msg.includes('Υπάρχει')) {
                    this.notice = 'Υπάρχει ήδη Bid Room για αυτόν τον διαγωνισμό — ανοίγω τη λίστα…';
                    window.location.href = '/bid-rooms';
                } else {
                    this.error = msg || 'Αποτυχία δημιουργίας Bid Room';
                }
            } finally {
                this.running = { ...this.running, [key]: false };
            }
        },

        // «Πίσω από τις λέξεις» — έννοιες από AI gate + deterministic concept layer
        allConcepts(item) {
            const out = [];
            const seen = new Set();
            const lists = [
                ...(item.gate_matched_concepts || []),
                ...((item.score_breakdown || {}).matched_concepts || []),
                ...(item.match_concepts || []),
            ];
            lists.forEach(function (c) {
                const key = String(c || '').toLowerCase();
                if (key && !seen.has(key)) { seen.add(key); out.push(c); }
            });
            return out.slice(0, 10);
        },

        async setStatus(item, newStatus) {
            if (!item?.match_id) return;
            try {
                await tsApi(`/api/matches/${item.match_id}/feedback`, {
                    method: 'POST',
                    body: JSON.stringify({ user_status: newStatus }),
                });
                item.user_status = newStatus;
            } catch (e) {
                this.error = e.message || 'Αποτυχία ενημέρωσης status';
            }
        },

        formatEuro(value) {
            if (value == null) return '—';
            return new Intl.NumberFormat('el-GR', {
                style: 'currency', currency: 'EUR', maximumFractionDigits: 0,
            }).format(value);
        },

        formatDate(iso) {
            if (!iso) return '—';
            try {
                return new Date(iso).toLocaleString('el-GR', {
                    day: '2-digit', month: '2-digit', year: 'numeric',
                    hour: '2-digit', minute: '2-digit',
                });
            } catch { return iso; }
        },

        pct(value) {
            return `${((Number(value) || 0) * 100).toFixed(0)}%`;
        },

        // Τίμιο compliance: 0% σχεδόν πάντα σημαίνει «δεν υπήρχε διαθέσιμο
        // πλήρες κείμενο για εξαγωγή απαιτήσεων» — όχι «απέτυχες».
        // needs_review χωρίς αποδεδειγμένες ελλείψεις → «ατεκμηρίωτο».
        complianceText(item) {
            if (item && item.compliance_status === 'needs_review'
                && !(Number(item.requirements_missing) > 0)) {
                return 'ατεκμηρίωτο';
            }
            const score = Number(item?.compliance_score);
            if (!item || item.compliance_score == null || (score === 0 && !item.compliance_status)) {
                return '—';
            }
            if (score === 0) {
                return '—';
            }
            return this.pct(item.compliance_score);
        },

        complianceHint(item) {
            if (item && item.compliance_status === 'needs_review'
                && !(Number(item.requirements_missing) > 0)) {
                return 'Δεν υπάρχουν αποδεδειγμένες ελλείψεις — ο φάκελος είναι ατεκμηρίωτος, όχι απορριπτέος.';
            }
            if (!item || item.compliance_score == null || Number(item.compliance_score) === 0) {
                return 'Δεν βρέθηκαν απαιτήσεις στο διαθέσιμο κείμενο — το πλήρες κείμενο της διακήρυξης δεν ήταν διαθέσιμο.';
            }
            return '';
        },

        verdictClass(code) {
            return {
                go: 'bg-emerald-600 text-white border-emerald-700',
                no_go: 'bg-rose-600 text-white border-rose-700',
                review: 'bg-amber-500 text-white border-amber-600',
            }[code] || 'bg-slate-200 text-slate-700 border-slate-300';
        },

        bucketLabel(bucket) {
            return {
                all: 'Όλα',
                ready: 'Έτοιμο',
                action_needed: 'Χρειάζεται ενέργεια',
                blocked: 'Μπλοκαρισμένο',
                deadline_risk: 'Ρίσκο προθεσμίας',
                high_value: 'Υψηλή αξία',
                missing_decision: 'Χρειάζεται απόφαση',
            }[bucket] || bucket;
        },

        bucketClass(bucket) {
            return {
                ready: 'bg-emerald-50 text-emerald-800 border-emerald-200',
                action_needed: 'bg-amber-50 text-amber-800 border-amber-200',
                blocked: 'bg-rose-50 text-rose-800 border-rose-200',
                deadline_risk: 'bg-orange-50 text-orange-800 border-orange-200',
                high_value: 'bg-indigo-50 text-indigo-800 border-indigo-200',
                missing_decision: 'bg-sky-50 text-sky-800 border-sky-200',
            }[bucket] || 'bg-slate-50 text-slate-700 border-slate-200';
        },

        decisionLabel(decision) {
            return {
                bid: 'Κατέβα',
                bid_with_conditions: 'Υπό προϋποθέσεις',
                defer: 'Αναβολή',
                no_bid: 'Μην κατέβεις',
            }[decision] || 'Δεν έχει κριθεί';
        },

        decisionScoreText(item) {
            if (!item || !item.has_bid_decision || item.bid_decision_score == null) {
                return 'pending';
            }
            return this.pct(item.bid_decision_score);
        },

        priorityScoreText(item) {
            if (!item) return '0%';
            const suffix = item.has_bid_decision ? '' : ' est.';
            return `${this.pct(item.opportunity_score)}${suffix}`;
        },

        // Breakdown «Γιατί αυτό το score;» — κάθε συντελεστής × βάρος.
        bkd(item, key) {
            const part = (item?.score_breakdown || {})[key];
            if (!part) return '0';
            return Math.round(Number(part.contribution || 0) * 100);
        },

        bkdValue(item, key) {
            const part = (item?.score_breakdown || {})[key];
            if (!part) return '—';
            return this.pct(part.value);
        },

        pen(item) {
            const penalty = Number((item?.score_breakdown || {}).penalty || 0);
            return penalty > 0 ? Math.round(penalty * 100) : null;
        },

        missingDecisionHint(item) {
            if (!item || item.has_bid_decision) return '';
            const missing = item.missing_reports || [];
            if (!missing.length) return 'Η απόφαση χτίζεται από τα source reports.';
            return `Λείπουν: ${missing.join(', ')}`;
        },

        decisionClass(decision) {
            return {
                bid: 'bg-emerald-100 text-emerald-800',
                bid_with_conditions: 'bg-amber-100 text-amber-800',
                defer: 'bg-sky-100 text-sky-800',
                no_bid: 'bg-rose-100 text-rose-800',
            }[decision] || 'bg-slate-100 text-slate-700';
        },

        urgencyClass(bucket) {
            return {
                critical: 'text-rose-700 font-semibold',
                soon: 'text-orange-700 font-semibold',
                normal: 'text-amber-700',
                later: 'text-slate-600',
                expired: 'text-rose-800 font-semibold',
                unknown: 'text-slate-400',
            }[bucket] || 'text-slate-500';
        },

        scoreClass(score) {
            const value = Number(score) || 0;
            if (value >= 0.7) return 'text-emerald-700';
            if (value >= 0.45) return 'text-amber-700';
            return 'text-rose-700';
        },
    };
}