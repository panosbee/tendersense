/* Tenders dashboard logic */
function tendersPage() {
    return {
        items: [],
        total: 0,
        skip: 0,
        limit: 25,
        q: '',
        status: 'active',
        source: '',
        loading: false,
        error: '',
        notice: '',
        crawling: false,
        crawlPollHandle: null,
        isAdmin: false,

        init() {
            this.load();
            this.loadProfile();
            this.resumeCrawlerIfRunning();
        },

        async loadProfile() {
            try {
                const me = await tsApi('/api/auth/me');
                this.isAdmin = !!me.is_admin;
            } catch (_) {
                this.isAdmin = false;
            }
        },

        formatDate(iso) {
            if (!iso) return '—';
            try {
                const d = new Date(iso);
                if (isNaN(d.getTime())) return iso;
                return d.toLocaleString('el-GR', {
                    day: '2-digit', month: '2-digit', year: 'numeric',
                    hour: '2-digit', minute: '2-digit',
                });
            } catch (_) {
                return iso;
            }
        },

        daysLeft(iso) {
            if (!iso) return null;
            try {
                const d = new Date(iso);
                if (isNaN(d.getTime())) return null;
                const days = Math.ceil((d - Date.now()) / 86400000);
                return days >= 0 ? days : null;
            } catch (_) {
                return null;
            }
        },

        async load() {
            this.loading = true;
            this.error = '';
            const params = new URLSearchParams({
                limit: String(this.limit),
                skip: String(this.skip),
            });
            if (this.q) params.set('q', this.q);
            if (this.status) params.set('status', this.status);
            if (this.source) params.set('source', this.source);
            try {
                const data = await tsApi(`/api/tenders?${params.toString()}`);
                this.items = data.items || [];
                this.total = data.total || 0;
            } catch (e) {
                this.error = e.message || 'Σφάλμα φόρτωσης';
            } finally {
                this.loading = false;
            }
        },

        async exportTenders() {
            const params = new URLSearchParams({ format: 'xlsx' });
            if (this.q) params.set('q', this.q);
            if (this.status) params.set('status', this.status);
            if (this.source) params.set('source', this.source);
            try {
                const token = localStorage.getItem('ts_token') || '';
                const res = await fetch('/api/exports/tenders?' + params.toString(), {
                    headers: { 'Authorization': 'Bearer ' + token },
                });
                if (!res.ok) throw new Error('HTTP ' + res.status);
                const blob = await res.blob();
                const cd = res.headers.get('content-disposition') || '';
                const m = /filename="?([^";]+)"?/.exec(cd);
                const name = (m && m[1]) || 'tendersense_tenders.xlsx';
                const a = document.createElement('a');
                const href = URL.createObjectURL(blob);
                a.href = href;
                a.download = name;
                document.body.appendChild(a);
                a.click();
                a.remove();
                setTimeout(function () { URL.revokeObjectURL(href); }, 1500);
                this.notice = 'Το Excel με όλους τους φιλτραρισμένους διαγωνισμούς κατέβηκε.';
            } catch (e) {
                this.error = e.message || 'Αποτυχία export';
            }
        },

        next() {
            if (this.skip + this.limit >= this.total) return;
            this.skip += this.limit;
            this.load();
        },
        prev() {
            this.skip = Math.max(0, this.skip - this.limit);
            this.load();
        },

        async triggerCrawl() {
            this.crawling = true;
            this.error = '';
            this.notice = 'Ξεκινάω iSupplies crawl στο background. Η σελίδα μένει διαθέσιμη όσο γίνεται scraping, indexing και matching.';
            try {
                const res = await tsApi('/api/crawler/run/isupplies?listing=active', { method: 'POST' });
                this.notice = res.already_running
                    ? 'Υπάρχει ήδη iSupplies crawl στο background. Θα ανανεώνω τη λίστα χωρίς να μπλοκάρω την πλοήγηση.'
                    : (res.message || 'Το crawl μπήκε σε background job.');
                this.startCrawlerPolling();
            } catch (e) {
                this.error = e.message || 'Crawl απέτυχε';
                this.crawling = false;
            }
        },

        async resumeCrawlerIfRunning() {
            if (!this.isAdmin) return;
            try {
                const job = await tsApi('/api/crawler/run/status?source=isupplies');
                if (['running', 'cancelling'].includes(job.status)) {
                    this.crawling = true;
                    this.notice = 'Το iSupplies crawl συνεχίζει στο background. Μπορείς να αλλάξεις σελίδες όσο τρέχει.';
                    this.startCrawlerPolling();
                }
            } catch (e) { /* ignore status restore failures */ }
        },

        async cancelCrawl() {
            try {
                await tsApi('/api/crawler/run/isupplies/cancel', { method: 'POST' });
                this.notice = 'Ζητήθηκε ακύρωση του iSupplies crawl. Θα σταματήσει στο επόμενο cancellable βήμα.';
            } catch (e) {
                this.error = e.message || 'Αποτυχία ακύρωσης crawl';
            }
        },

        startCrawlerPolling() {
            if (this.crawlPollHandle) clearInterval(this.crawlPollHandle);
            let polling = false;
            const poll = async () => {
                if (polling) return;
                polling = true;
                try {
                    const job = await tsApi('/api/crawler/run/status?source=isupplies');
                    if (['running', 'cancelling'].includes(job.status)) {
                        this.crawling = true;
                        this.notice = job.status === 'cancelling'
                            ? 'Γίνεται ακύρωση του crawl…'
                            : 'Το iSupplies crawl τρέχει στο background: scraping, αποθήκευση, indexing και matching. Η πλοήγηση παραμένει διαθέσιμη.';
                        this.skip = 0;
                        await this.load();
                        return;
                    }
                    clearInterval(this.crawlPollHandle);
                    this.crawlPollHandle = null;
                    this.crawling = false;
                    if (job.status === 'completed') {
                        const total = job.result?.total_discovered ?? job.result?.discovered ?? 0;
                        this.notice = `Το crawl ολοκληρώθηκε. Βρέθηκαν/ενημερώθηκαν ${total} εγγραφές.`;
                        this.skip = 0;
                        await this.load();
                    } else if (job.status === 'failed') {
                        this.notice = '';
                        this.error = job.error || 'Crawl απέτυχε';
                    } else if (job.status === 'cancelled') {
                        this.notice = 'Το crawl ακυρώθηκε.';
                    }
                } catch (e) {
                    this.error = e.message || 'Αποτυχία ελέγχου crawl status';
                } finally {
                    polling = false;
                }
            };
            poll();
            this.crawlPollHandle = setInterval(poll, 5000);
        },
    };
}
