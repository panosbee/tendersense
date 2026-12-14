/* TenderSense — Drafts list */
function draftsListPage() {
    return {
        items: [],
        total: 0,
        status: '',
        skip: 0,
        limit: 25,
        loading: false,
        error: '',

        async init() { await this.load(); },

        formatDate(iso) {
            if (!iso) return '—';
            try {
                return new Date(iso).toLocaleString('el-GR', {
                    day: '2-digit', month: '2-digit', year: 'numeric',
                    hour: '2-digit', minute: '2-digit',
                });
            } catch (e) { return iso; }
        },

        formatEuro(v) {
            if (v == null) return '—';
            return new Intl.NumberFormat('el-GR', {
                style: 'currency', currency: 'EUR', maximumFractionDigits: 2,
            }).format(v);
        },

        statusClass(s) {
            return {
                'draft': 'bg-slate-100 text-slate-700',
                'edited': 'bg-amber-100 text-amber-800',
                'approved': 'bg-emerald-100 text-emerald-800',
                'submitted': 'bg-indigo-100 text-indigo-800',
                'discarded': 'bg-rose-100 text-rose-800',
            }[s] || 'bg-slate-100 text-slate-700';
        },

        async load() {
            this.loading = true;
            this.error = '';
            try {
                const params = new URLSearchParams({ limit: this.limit, skip: this.skip });
                if (this.status) params.set('status', this.status);
                const data = await tsApi(`/api/drafts?${params}`);
                this.items = data.items || [];
                this.total = data.total || 0;
            } catch (e) {
                this.error = e.message || 'Αδυναμία φόρτωσης drafts';
            } finally {
                this.loading = false;
            }
        },

        async reload() { this.skip = 0; await this.load(); },
        async next() { if (this.skip + this.limit < this.total) { this.skip += this.limit; await this.load(); } },
        async prev() { if (this.skip > 0) { this.skip = Math.max(0, this.skip - this.limit); await this.load(); } },

        async discard(d) {
            if (!confirm(`Διαγραφή draft για «${d.tender_title || d.id}»;`)) return;
            try {
                await tsApi(`/api/drafts/${d.id}`, { method: 'DELETE' });
                await this.load();
            } catch (e) {
                this.error = e.message || 'Αποτυχία διαγραφής';
            }
        },
    };
}
