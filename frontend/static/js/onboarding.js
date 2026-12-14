// Onboarding wizard logic — drives the 3-mode ingestion flow.
function onboarding() {
    return {
        step: 1,
        mode: null,
        gemiAfm: '',
        files: [],
        websiteUrl: '',
        chatText: '',
        busy: false,
        error: '',

        sessionId: null,
        drafts: [],
        approvals: {},
        rawChars: 0,
        sourceChunkCount: 0,
        sourceEmbeddingCount: 0,
        savedCount: 0,
        pollHandle: null,
        // Live progress
        progressPhase: null,
        progressDone: 0,
        progressTotal: 0,
        progressUrl: null,
        progressMessage: null,
        pagesCrawled: 0,
        startedAt: null,
        elapsedSec: 0,
        elapsedTimer: null,
        cachedSession: false,
        // Συνέντευξη (clarifying questions)
        clarifyingQuestions: [],
        interviewAnswers: '',
        awaitingInterview: false,

        // Portfolio of previous ingestion sessions
        portfolio: [],
        portfolioLoading: false,
        portfolioError: '',
        portfolioAutoTimer: null,
        showFailed: false,

        init() {
            if (!localStorage.getItem('ts_token')) {
                window.location.href = '/';
                return;
            }
            this.loadPortfolio();
        },

        get visiblePortfolio() {
            if (this.showFailed) return this.portfolio;
            return this.portfolio.filter(s => s.status !== 'failed');
        },

        get failedCount() {
            return this.portfolio.filter(s => s.status === 'failed').length;
        },

        get hasInProgress() {
            return this.portfolio.some(s =>
                ['normalizing', 'extracting', 'uploading'].includes(s.status)
            );
        },

        async loadPortfolio() {
            this.portfolioLoading = true; this.portfolioError = '';
            try {
                const r = await tsApi('/api/ingestion/sessions?limit=30');
                // Force Alpine reactivity by replacing the array reference
                this.portfolio = (r.sessions || []).slice();
            } catch (e) {
                this.portfolioError = e.message;
            } finally {
                this.portfolioLoading = false;
            }
            this._scheduleAutoRefresh();
        },

        _scheduleAutoRefresh() {
            if (this.portfolioAutoTimer) {
                clearTimeout(this.portfolioAutoTimer);
                this.portfolioAutoTimer = null;
            }
            // Auto-refresh while there's an in-progress session AND the user is on step 1
            if (this.hasInProgress && this.step === 1) {
                this.portfolioAutoTimer = setTimeout(() => this.loadPortfolio(), 5000);
            }
        },

        async deleteSession(s, ev) {
            if (ev) { ev.stopPropagation(); }
            if (!confirm(`Διαγραφή της συνόδου; Αυτή η ενέργεια δεν αναιρείται.`)) return;
            try {
                await tsApi(`/api/ingestion/sessions/${s.session_id}`, { method: 'DELETE' });
                this.portfolio = this.portfolio.filter(x => x.session_id !== s.session_id);
            } catch (e) {
                this.portfolioError = e.message;
            }
        },

        async cleanupFailed() {
            if (!confirm(`Διαγραφή όλων των ${this.failedCount} αποτυχημένων συνόδων;`)) return;
            try {
                const r = await tsApi('/api/ingestion/sessions/cleanup-failed', { method: 'POST' });
                await this.loadPortfolio();
            } catch (e) {
                this.portfolioError = e.message;
            }
        },

        portfolioLabel(s) {
            if (s.mode === 'website' && s.source_url) {
                try { return new URL(s.source_url).hostname.replace(/^www\./,''); }
                catch (_) { return s.source_url; }
            }
            if (s.mode === 'pdf') {
                if (s.file_names && s.file_names.length) {
                    const first = s.file_names[0];
                    return s.file_names.length > 1 ? `${first} (+${s.file_names.length-1})` : first;
                }
                return 'PDF upload';
            }
            if (s.mode === 'chat') return 'Συνομιλία';
            return s.mode;
        },

        portfolioStatusBadge(s) {
            const map = {
                review:      { txt: 'Έτοιμο για έλεγχο', cls: 'bg-amber-100 text-amber-800' },
                approved:    { txt: 'Εγκεκριμένο',       cls: 'bg-emerald-100 text-emerald-800' },
                normalizing: { txt: 'Σε εξέλιξη…',       cls: 'bg-indigo-100 text-indigo-800' },
                extracting:  { txt: 'Σε εξέλιξη…',       cls: 'bg-indigo-100 text-indigo-800' },
                uploading:   { txt: 'Σε εξέλιξη…',       cls: 'bg-indigo-100 text-indigo-800' },
                failed:      { txt: 'Αποτυχία',          cls: 'bg-rose-100 text-rose-800' },
            };
            return map[s.status] || { txt: s.status, cls: 'bg-slate-100 text-slate-700' };
        },

        portfolioWhen(s) {
            const iso = s.progress_updated_at || s.created_at;
            if (!iso) return '';
            const d = new Date(iso);
            const diff = (Date.now() - d.getTime()) / 1000;
            if (diff < 60)        return 'μόλις τώρα';
            if (diff < 3600)      return `${Math.floor(diff/60)} λεπτά πριν`;
            if (diff < 86400)     return `${Math.floor(diff/3600)} ώρες πριν`;
            if (diff < 86400 * 7) return `${Math.floor(diff/86400)} ημέρες πριν`;
            return d.toLocaleDateString('el-GR');
        },

        async openPortfolioSession(s) {
            // Jump straight into the wizard at the right step for this session
            this.error = '';
            this.mode = s.mode;
            this.cachedSession = true;
            this.busy = true;
            await this.startPolling(s.session_id);
        },

        startNewScan(targetMode) {
            // User explicitly wants a brand-new ingestion of a given mode
            this.cachedSession = false;
            this.mode = targetMode;
            this.step = 2;
        },

        get approvedCount() {
            return Object.values(this.approvals).filter(Boolean).length;
        },

        filesPicked(e) { this.files = Array.from(e.target.files || []); },

        toggleAll(val) {
            for (const d of this.drafts) this.approvals[d.sku] = val;
        },

        async submitPdf() {
            this.error = ''; this.busy = true;
            try {
                const fd = new FormData();
                for (const f of this.files) fd.append('files', f);
                const r = await tsApi('/api/ingestion/pdf', { method: 'POST', body: fd });
                await this.startPolling(r.session_id);
            } catch (e) { this.error = e.message; this.busy = false; }
        },

        async submitWebsite(force = false) {
            this.error = ''; this.busy = true;
            this.cachedSession = false;
            try {
                const url = force
                    ? '/api/ingestion/website?force=true'
                    : '/api/ingestion/website';
                const r = await tsApi(url, {
                    method: 'POST', body: { url: this.websiteUrl },
                });
                if (!force && (r.status === 'review' || r.status === 'approved')) {
                    // Re-using a previous result — jump straight to review
                    this.cachedSession = true;
                }
                await this.startPolling(r.session_id);
            } catch (e) { this.error = e.message; this.busy = false; }
        },

        async submitChat() {
            this.error = ''; this.busy = true;
            this.awaitingInterview = false;
            try {
                const r = await tsApi('/api/ingestion/chat', {
                    method: 'POST',
                    body: { turns: [{ role: 'user', content: this.chatText }] },
                });
                await this.startPolling(r.session_id);
            } catch (e) { this.error = e.message; this.busy = false; }
        },

        async submitGemi() {
            this.error = ''; this.busy = true;
            try {
                const r = await tsApi('/api/ingestion/gemi', {
                    method: 'POST',
                    body: { afm: String(this.gemiAfm || '').trim() },
                });
                await this.startPolling(r.session_id);
            } catch (e) { this.error = e.message; this.busy = false; }
        },

        async submitInterview() {
            this.error = ''; this.busy = true;
            this.awaitingInterview = false;
            try {
                const turns = [
                    { role: 'user', content: this.chatText },
                    { role: 'assistant', content: this.clarifyingQuestions.join('\n') },
                    { role: 'user', content: this.interviewAnswers },
                ];
                const r = await tsApi('/api/ingestion/chat', {
                    method: 'POST',
                    body: { turns },
                });
                await this.startPolling(r.session_id);
            } catch (e) { this.error = e.message; this.busy = false; }
        },

        async startPolling(sessionId) {
            this.sessionId = sessionId;
            this.step = 2;
            this.startedAt = Date.now();
            this.elapsedSec = 0;
            if (this.elapsedTimer) clearInterval(this.elapsedTimer);
            this.elapsedTimer = setInterval(() => {
                this.elapsedSec = Math.floor((Date.now() - this.startedAt) / 1000);
            }, 1000);
            const stopTimer = () => {
                if (this.elapsedTimer) { clearInterval(this.elapsedTimer); this.elapsedTimer = null; }
            };
            const poll = async () => {
                try {
                    const data = await tsApi(`/api/ingestion/sessions/${sessionId}`);
                    this.rawChars = data.raw_text_chars;
                    this.sourceChunkCount = data.source_chunk_count || 0;
                    this.sourceEmbeddingCount = data.source_embedding_count || 0;
                    this.progressPhase = data.progress_phase;
                    this.progressDone = data.progress_pages_done || 0;
                    this.progressTotal = data.progress_pages_total || 0;
                    this.progressUrl = data.progress_current_url;
                    this.progressMessage = data.progress_message;
                    this.pagesCrawled = data.pages_crawled || 0;
                    if (data.status === 'awaiting_answers') {
                        this.clarifyingQuestions = data.clarifying_questions || [];
                        this.awaitingInterview = true;
                        this.busy = false;
                        this.progressPhase = 'clarifying';
                        stopTimer();
                        return; // stop polling — περιμένει απαντήσεις
                    }
                    if (data.status === 'review') {
                        this.drafts = data.drafts || [];
                        this.approvals = {};
                        for (const d of this.drafts) this.approvals[d.sku] = !d.needs_review;
                        this.busy = false;
                        this.step = 3;
                        stopTimer();
                        return; // stop polling
                    }
                    if (data.status === 'failed') {
                        this.error = data.error_message || 'Αποτυχία επεξεργασίας';
                        this.busy = false;
                        stopTimer();
                        return;
                    }
                    pollFailures = 0;
                    this.pollHandle = setTimeout(poll, 1200);
                } catch (e) {
                    // Resilient polling: don't bail on the first transient failure
                    // (server restart, brief network hiccup, 502 etc).
                    pollFailures += 1;
                    if (pollFailures >= 10) {
                        this.error = `Διακοπή polling: ${e.message}`;
                        this.busy = false;
                        stopTimer();
                        return;
                    }
                    // Exponential-ish backoff up to 5s
                    const delay = Math.min(5000, 1200 + pollFailures * 600);
                    this.pollHandle = setTimeout(poll, delay);
                }
            };
            let pollFailures = 0;
            poll();
        },

        async approve() {
            this.busy = true; this.error = '';
            try {
                const approved_skus = Object.entries(this.approvals).filter(([_, v]) => v).map(([k]) => k);
                const edits = {};
                for (const d of this.drafts) {
                    if (approved_skus.includes(d.sku)) edits[d.sku] = d;
                }
                const r = await tsApi(`/api/ingestion/sessions/${this.sessionId}/approve`, {
                    method: 'POST', body: { approved_skus, edits },
                });
                this.savedCount = r.saved_products;
                this.step = 4;
            } catch (e) {
                this.error = e.message;
            } finally {
                this.busy = false;
            }
        }
    };
}
window.onboarding = onboarding;
