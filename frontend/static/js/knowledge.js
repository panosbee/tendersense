function knowledgePage() {
    return {
        files: [],
        documents: [],
        products: [],
        stats: {},
        statusFilter: '',
        error: '',
        notice: '',
        uploading: false,
        pollHandle: null,
        linkSelection: {},
        linking: {},
        reprocessing: {},
        kbReady: false,
        autoRematchDone: false,
        hadProcessing: false,
        panoptisFiles: [],
        panoptisBusy: false,
        panoptisQuery: '',
        panoptisSearchBusy: false,
        panoptisHits: [],
        askQuery: '', askBusy: false, askAnswer: '', askCitations: [],
        askNote: '', askError: '',
        panoptisNotice: '',
        panoptisError: '',

        async init() {
            await this.refresh();
        },

        get allSettled() {
            return !this.hasProcessing() && this.documents.length > 0;
        },

        async triggerAutoRematch() {
            if (this.autoRematchDone) return;
            this.autoRematchDone = true;
            try {
                await tsApi('/api/matches/rematch', { method: 'POST' });
                this.notice = 'Το re-match του καταλόγου ξεκίνησε αυτόματα.';
            } catch (e) {
                this.notice = 'Το re-match δεν ξεκίνησε: ' + (e.message || 'σφάλμα');
            }
        },

        filesPicked(event) {
            this.files = Array.from(event.target.files || []);
        },

        panoptisFilesPicked(event) {
            this.panoptisFiles = Array.from(event.target.files || []);
        },

        async panoptisUpload() {
            if (!this.panoptisFiles.length || this.panoptisBusy) return;
            this.panoptisBusy = true;
            this.panoptisError = '';
            this.panoptisNotice = '';
            try {
                const formData = new FormData();
                for (const file of this.panoptisFiles) formData.append('files', file);
                const data = await tsApi('/api/knowledge/panoptis', { method: 'POST', body: formData });
                const ok = (data.uploaded || []).filter(u => !u.error).length;
                const bad = (data.uploaded || []).filter(u => u.error).length;
                this.panoptisNotice = `${ok} αρχείο(α) μπήκαν στη βάση ΠΑΝΟΠΤΗ` + (bad ? `, ${bad} απέτυχαν` : '') + '.';
                this.panoptisFiles = [];
            } catch (e) {
                this.panoptisError = e.message || 'Αποτυχία upload ΠΑΝΟΠΤΗΣ';
            } finally {
                this.panoptisBusy = false;
            }
        },

        async panoptisAsk() {
            const q = (this.askQuery || '').trim();
            if (q.length < 3 || this.askBusy) return;
            this.askBusy = true; this.askError = '';
            this.askAnswer = ''; this.askCitations = []; this.askNote = '';
            try {
                const d = await tsApi('/api/knowledge/panoptis/ask', {
                    method: 'POST',
                    body: JSON.stringify({ question: q, k: 6 }),
                });
                if (d.abstained) {
                    this.askAnswer = d.reason || 'Δεν βρέθηκε στα έγγραφα.';
                    this.askNote = d.disclaimer || '';
                } else {
                    this.askAnswer = d.answer || '';
                    this.askCitations = d.citations || [];
                    this.askNote = (d.note || '') +
                        (d.disclaimer ? ' ' + d.disclaimer : '');
                }
            } catch (e) {
                this.askError = e.message || 'Αποτυχία ερώτησης.';
            } finally {
                this.askBusy = false;
            }
        },

        async panoptisSearch() {
            const q = (this.panoptisQuery || '').trim();
            if (q.length < 2 || this.panoptisSearchBusy) return;
            this.panoptisSearchBusy = true;
            this.panoptisError = '';
            try {
                const data = await tsApi('/api/knowledge/panoptis/search?q=' + encodeURIComponent(q));
                this.panoptisHits = data.hits || [];
                if (!this.panoptisHits.length) this.panoptisNotice = 'Κανένα αποτέλεσμα στα αρχεία ΠΑΝΟΠΤΗ.';
            } catch (e) {
                this.panoptisError = e.message || 'Αποτυχία αναζήτησης ΠΑΝΟΠΤΗΣ';
            } finally {
                this.panoptisSearchBusy = false;
            }
        },

        statusCount(status) {
            return (this.stats.status_counts || {})[status] || 0;
        },

        pct(value) {
            return `${((Number(value) || 0) * 100).toFixed(0)}%`;
        },

        get reviewDocuments() {
            return this.documents.filter(doc => ['review', 'failed'].includes(doc.status));
        },

        hasProcessing() {
            return this.documents.some(doc => ['uploaded', 'extracting', 'analyzing', 'matching'].includes(doc.status));
        },

        async refresh() {
            this.error = '';
            try {
                await Promise.all([this.loadStats(), this.loadProducts(), this.loadDocuments()]);
            } catch (e) {
                // Σιωπηλή αποτυχία άφηνε κενά panels χωρίς polling — τώρα ο
                // χρήστης βλέπει σφάλμα και το polling συνεχίζεται.
                this.error = e.message || 'Σφάλμα φόρτωσης — δοκιμάστε ξανά.';
            }
            const processing = this.hasProcessing();
            if (processing) {
                this.hadProcessing = true;
                this.kbReady = false;
            } else if (this.documents.length > 0) {
                // «Έτοιμο» = κανένα document σε processing/review/failed
                const pending = this.documents.filter(d =>
                    ['uploaded', 'extracting', 'analyzing', 'matching', 'review', 'failed'].includes(d.status)
                ).length;
                if (pending === 0 && !this.kbReady) {
                    this.kbReady = true;
                    // Τα catalogs ενημερώνονται μετά το status=linked (rebuild
                    // ανά SKU). 3 σταδιακά refreshes ώστε να προλάβουμε όλα.
                    [1500, 4000, 8000, 15000].forEach(
                        (ms) => setTimeout(() => this.refresh(), ms));
                    this.triggerAutoRematch();
                }
            }
            this.schedulePolling();
        },

        async loadStats() {
            this.stats = await tsApi('/api/knowledge/stats');
        },

        async loadProducts() {
            const data = await tsApi('/api/knowledge/products?active_only=true&limit=5000');
            this.products = data.products || [];
        },

        async loadDocuments() {
            const suffix = this.statusFilter ? `?status=${encodeURIComponent(this.statusFilter)}` : '';
            const data = await tsApi(`/api/knowledge/documents${suffix}`);
            this.documents = data.documents || [];
            for (const doc of this.documents) {
                if (doc.matched_sku && !this.linkSelection[doc.id]) {
                    this.linkSelection = { ...this.linkSelection, [doc.id]: doc.matched_sku };
                }
            }
        },

        async upload() {
            if (!this.files.length || this.uploading) return;
            this.uploading = true;
            this.error = '';
            this.notice = '';
            try {
                const formData = new FormData();
                for (const file of this.files) formData.append('files', file);
                const data = await tsApi('/api/knowledge/documents', { method: 'POST', body: formData });
                const count = (data.documents || []).length;
                this.notice = `${count} PDF μπήκαν για ανάλυση.`;
                this.files = [];
                await this.refresh();
            } catch (e) {
                this.error = e.message || 'Αποτυχία upload';
            } finally {
                this.uploading = false;
            }
        },

        schedulePolling() {
            if (this.pollHandle) {
                clearInterval(this.pollHandle);
                this.pollHandle = null;
            }
            if (this.hasProcessing()) {
                this.pollHandle = setInterval(() => this.refresh(), 5000);
            }
        },

        async link(doc) {
            const sku = this.linkSelection[doc.id];
            if (!sku) return;
            this.linking = { ...this.linking, [doc.id]: true };
            this.error = '';
            try {
                await tsApi(`/api/knowledge/documents/${doc.id}/link`, {
                    method: 'PATCH',
                    body: { sku },
                });
                this.notice = `Το ${doc.filename} συνδέθηκε με SKU ${sku}.`;
                await this.refresh();
                if (!this.hasProcessing()) this.triggerAutoRematch();
            } catch (e) {
                this.error = e.message || 'Αποτυχία σύνδεσης document';
            } finally {
                this.linking = { ...this.linking, [doc.id]: false };
            }
        },

        async markCompanyWide(doc) {
            this.linking = { ...this.linking, [doc.id]: true };
            this.error = '';
            try {
                await tsApi(`/api/knowledge/documents/${doc.id}/company-wide`, { method: 'PATCH' });
                this.notice = `Το ${doc.filename} σημειώθηκε ως ΕΤΑΙΡΙΚΟ — ισχύει για όλα τα SKU.`;
                await this.refresh();
            } catch (e) {
                this.error = e.message || 'Αποτυχία σήμανσης εταιρικού εγγράφου';
            } finally {
                this.linking = { ...this.linking, [doc.id]: false };
            }
        },

        async reprocess(doc) {
            this.reprocessing = { ...this.reprocessing, [doc.id]: true };
            this.error = '';
            try {
                await tsApi(`/api/knowledge/documents/${doc.id}/reprocess`, { method: 'POST' });
                this.notice = `${doc.filename} ξαναμπήκε για ανάλυση.`;
                await this.refresh();
            } catch (e) {
                this.error = e.message || 'Αποτυχία retry';
            } finally {
                this.reprocessing = { ...this.reprocessing, [doc.id]: false };
            }
        },

        statusLabel(status) {
            return {
                uploaded: 'Queued',
                extracting: 'Extracting',
                analyzing: 'Analyzing',
                matching: 'Matching',
                review: 'Review',
                linked: 'Linked',
                failed: 'Failed',
            }[status] || status;
        },

        statusClass(status) {
            if (status === 'linked') return 'bg-emerald-50 text-emerald-700 border-emerald-200';
            if (status === 'review') return 'bg-amber-50 text-amber-700 border-amber-200';
            if (status === 'failed') return 'bg-rose-50 text-rose-700 border-rose-200';
            return 'bg-indigo-50 text-indigo-700 border-indigo-200';
        },

        coverageClass(value) {
            const score = Number(value) || 0;
            if (score >= 0.75) return 'text-emerald-700';
            if (score >= 0.45) return 'text-amber-700';
            return 'text-slate-500';
        },

        formatDate(iso) {
            if (!iso) return '—';
            try {
                return new Date(iso).toLocaleString('el-GR', {
                    day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit',
                });
            } catch (_) {
                return iso;
            }
        },
    };
}
