/* TenderSense — Overview (KPI dashboard) */
function overviewPage() {
    return {
        loading: true,
        error: '',
        pipeline: {},
        conversions: {},
        wonValue: 0,
        wonCount: 0,
        trend: [],
        authorities: [],
        hasAnyData: false,
        _pollHandle: null,
        _fetching: false,

        async init() {
            await this.load();
            // Ζωντανή ενημέρωση — τα matches γεμίζουν ενώ τρέχει rematch
            this._pollHandle = setInterval(() => { if (!this._fetching) this.load(); }, 15000);
        },

        async load() {
            this._fetching = true;
            try {
                const [pipe, trend, top] = await Promise.all([
                    tsApi('/api/analytics/pipeline'),
                    tsApi('/api/analytics/trend?months=12'),
                    tsApi('/api/analytics/top-authorities?days=90&limit=8'),
                ]);
                this.pipeline = pipe.pipeline || {};
                this.conversions = pipe.conversions || {};
                this.wonValue = pipe.total_won_value_eur || 0;
                this.wonCount = pipe.total_won_count || 0;
                this.trend = trend.months || [];
                this.authorities = top.authorities || [];
                const counts = Object.values(this.pipeline).map(p => p.count || 0);
                this.hasAnyData = counts.some(c => c > 0);
            } catch (e) {
                this.error = e.message || 'Σφάλμα φόρτωσης στατιστικών';
            } finally {
                this.loading = false;
                this._fetching = false;
            }
        },

        stageCount(key) {
            return this.pipeline[key]?.count || 0;
        },

        stageLabel(key) {
            return this.pipeline[key]?.label || key;
        },

        pct(v) {
            const n = Number(v) || 0;
            return n.toFixed(0) + '%';
        },

        formatEuro(v) {
            if (v == null) return '—';
            return new Intl.NumberFormat('el-GR', {
                style: 'currency', currency: 'EUR', maximumFractionDigits: 0,
            }).format(v);
        },

        monthLabel(m) {
            const names = ['Ιαν', 'Φεβ', 'Μάρ', 'Απρ', 'Μάι', 'Ιούν', 'Ιούλ', 'Αύγ', 'Σεπ', 'Οκτ', 'Νοέ', 'Δεκ'];
            return names[(m.month || 1) - 1];
        },

        maxTrendValue() {
            let max = 1;
            for (const m of this.trend) {
                max = Math.max(max, m.matched || 0, m.submitted || 0, m.won || 0);
            }
            return max;
        },

        barHeight(v) {
            const max = this.maxTrendValue();
            return Math.max(2, Math.round((Number(v) || 0) / max * 100));
        },

        conversionLabel(key) {
            return {
                win_rate_pct: 'Win rate (υποβλήθηκαν → κερδήθηκαν)',
                interest_rate_pct: 'Ενδιαφέρον (matches → interested)',
                draft_to_submit_rate_pct: 'Draft → υποβολή',
            }[key] || key;
        },
    };
}
