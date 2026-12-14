/* TenderSense — Awards (Διαύγεια pricing intel) */
function awardsPage() {
    return {
        query: '',
        orgId: '',
        awardOnly: true,
        busy: false,
        error: '',
        result: null,

        init() {
            const params = new URLSearchParams(window.location.search);
            const q = params.get('q');
            if (q) {
                this.query = q;
                this.search();
            }
        },

        money(v) {
            if (v === null || v === undefined) return '—';
            return new Intl.NumberFormat('el-GR', {
                style: 'currency',
                currency: 'EUR',
                maximumFractionDigits: 0,
            }).format(v);
        },

        formatDate(s) {
            if (!s) return '—';
            try {
                return new Date(s).toLocaleDateString('el-GR', { day: '2-digit', month: '2-digit', year: 'numeric' });
            } catch (e) {
                return s;
            }
        },

        async search() {
            if (!this.query || this.query.length < 2) return;
            this.busy = true;
            this.error = '';
            this.result = null;
            const params = new URLSearchParams({
                q: this.query,
                page: '0',
                size: '30',
                award_only: String(this.awardOnly),
            });
            if (this.orgId) params.set('organization_id', this.orgId);
            try {
                this.result = await tsApi(`/api/awards/search?${params.toString()}`);
            } catch (e) {
                this.error = e.message || 'Αποτυχία αναζήτησης';
            } finally {
                this.busy = false;
            }
        },
    };
}
