/* TenderSense — Insights (BI: ΚΗΜΔΗΣ ραντάρ, τιμές, μερίδια, ανταγωνιστές) */

// Ασφαλή «άδεια σχήματα» — τα Alpine bindings (compProfile.x.y) ΔΕΝ σπάνε
// πριν φορτωθούν τα δεδομένα (null → TypeError που έσπαγε όλο το component).
function _emptyCompProfile() {
    return {
        company: '', vat_number: '', gemi: {},
        contracts: { total_cost_eur: null },
        organizations: [], top_cpvs: [],
        first_signed: null, last_signed: null,
    };
}

function _emptyRestResult() {
    return {
        title: '', authority: '', restrictiveness_score: null,
        cpv_stats: [], has_full_text: false,
        brand_references: [], sole_supplier_signals: [],
    };
}

function insightsPage() {
    return {
        tab: 'radar',
        loading: false,
        error: '',

        // radar
        radarQuery: '',
        radarAuthority: '',
        radarMinDays: 0,
        radarMaxDays: 365,
        radarItems: [],

        // prices
        priceQuery: '',
        priceAuthority: '',
        priceItems: [],

        // share
        shareCpv: '',
        shareAuthority: '',
        shareYear: null,
        shareItems: [],

        // competitor
        compQuery: '',
        compProfile: _emptyCompProfile(),

        // recurring (περιοδικές προμήθειες)
        recQuery: '',
        recItems: [],
        recMinAppearances: 3,
        recPattern: 'all',

        // 💸 payments
        payQuery: '',
        payItems: [],
        payNarrative: null,
        payNarrativeMiss: false,
        payNarrating: false,

        // 🎯 discounts
        discCpv: '',
        discAuthority: '',
        discBudget: null,
        discItems: [],
        discTarget: null,
        discSummary: null,

        // 🏰 incumbency
        incCpv: '',
        incAuthority: '',
        incItems: [],
        incNarrative: null,
        incNarrativeMiss: false,
        incNarrating: false,

        // 🎯 whitespots
        wsItems: [],
        wsMessage: '',
        wsNarrative: null,

        // 🕸 network
        netQuery: '',
        netCompany: null,
        netVat: null,
        netContracts: 0,
        netPartners: [],
        netNarrative: null,

        // 🔬 restrictiveness
        restAdam: '',
        restLoading: false,
        restResult: _emptyRestResult(),
        restNarrative: null,

        // ✨ AI modal (κοινό για payments/incumbency)
        aiModal: { open: false, title: '', loading: false, text: '', miss: false },

        // 🔭 Semantic Market Graph
        market: null,

        init() {
            const m = location.search.match(/[?&]tab=([a-z]+)/);
            if (m && m[1]) {
                this.tab = m[1];
                this.switchTab(m[1]);
            } else {
                this.loadRadar();
            }
        },

        switchTab(t) {
            this.tab = t;
            this.error = '';
            if (history.replaceState) {
                history.replaceState(null, '', '/insights?tab=' + t);
            }
            if (t === 'radar') this.loadRadar();
            if (t === 'share') this.loadShare();
            if (t === 'recurring') this.loadRecurring();
            if (t === 'payments') this.loadPayments();
            if (t === 'discounts') this.loadDiscounts();
            if (t === 'incumbency') this.loadIncumbency();
            if (t === 'whitespots') this.loadWhitespots();
            if (t === 'network') this.loadNetwork();
            // Αυτά δεν είχαν loader — το tab φαινόταν κενό. Δείχνουμε τον
            // αντίστοιχο loader χωρίς φίλτρα (κενό query = οδηγίες UI).
            if (t === 'prices') this.loadPrices();
            if (t === 'competitor') this.loadCompetitor();
            if (t === 'restrictiveness') this.loadRestrictiveness();
            if (t === 'market') this.loadMarket();
        },

        async loadMarket() {
            this.loading = true;
            this.error = '';
            try {
                this.market = await tsApi('/api/semantic/summary');
            } catch (e) {
                this.error = e.message || 'Αποτυχία φόρτωσης αγοράς';
            } finally {
                this.loading = false;
            }
        },

        async payRowAi(p) {
            this.aiModal = {
                open: true,
                title: p.authority,
                loading: true,
                text: '',
                miss: false,
            };
            try {
                const d = await tsApi('/api/bi/payments/narrate?org_key=' + encodeURIComponent(p.organization_key));
                if (d.narrative) {
                    this.aiModal.text = d.narrative;
                } else {
                    this.aiModal.miss = true;
                }
            } catch (e) {
                this.aiModal.miss = true;
            }
            this.aiModal.loading = false;
        },

        async incRowAi(i) {
            this.aiModal = {
                open: true,
                title: i.authority + (i.cpv_description ? ' — ' + i.cpv_description : ''),
                loading: true,
                text: '',
                miss: false,
            };
            try {
                const d = await tsApi('/api/bi/incumbency/narrate?org_key=' + encodeURIComponent(i.organization_key) + '&cpv=' + encodeURIComponent(i.cpv));
                if (d.narrative) {
                    this.aiModal.text = d.narrative;
                } else {
                    this.aiModal.miss = true;
                }
            } catch (e) {
                this.aiModal.miss = true;
            }
            this.aiModal.loading = false;
        },

        closeAiModal() {
            if (this.aiModal) this.aiModal.open = false;
        },

        async loadPayments(withNarrative = false) {
            if (!withNarrative) this.loading = true;
            this.error = '';
            if (!withNarrative) this.payNarrative = null;
            const params = new URLSearchParams({ limit: '25', narrate_top: withNarrative ? 'true' : 'false' });
            if (this.payQuery) params.set('authority', this.payQuery);
            try {
                const data = await tsApi('/api/bi/payments?' + params.toString());
                this.payItems = data.items || [];
                if (data.narrative) {
                    this.payNarrative = data.narrative;
                    this.payNarrativeMiss = false;
                } else if (withNarrative) {
                    this.payNarrativeMiss = true;
                }
            } catch (e) {
                this.error = e.message || 'Σφάλμα φόρτωσης πληρωμών';
            } finally {
                if (!withNarrative) this.loading = false;
                this.payNarrating = false;
            }
        },

        async loadDiscounts() {
            this.loading = true;
            this.error = '';
            const params = new URLSearchParams({ limit: '25' });
            if (this.discCpv) params.set('cpv', this.discCpv);
            if (this.discAuthority) params.set('authority', this.discAuthority);
            if (this.discBudget) params.set('budget', String(this.discBudget));
            try {
                const data = await tsApi('/api/bi/discounts?' + params.toString());
                this.discItems = data.items || [];
                this.discTarget = data.target_price_narrative || null;
                this.discSummary = data.market_summary || null;
            } catch (e) {
                this.error = e.message || 'Σφάλμα φόρτωσης εκπτώσεων';
            } finally {
                this.loading = false;
            }
        },

        async loadIncumbency(withNarrative = false) {
            if (!withNarrative) this.loading = true;
            this.error = '';
            if (!withNarrative) this.incNarrative = null;
            const params = new URLSearchParams({ limit: '25', narrate_top: withNarrative ? 'true' : 'false' });
            if (this.incCpv) params.set('cpv', this.incCpv);
            if (this.incAuthority) params.set('authority', this.incAuthority);
            try {
                const data = await tsApi('/api/bi/incumbency?' + params.toString());
                this.incItems = data.items || [];
                if (data.narrative) {
                    this.incNarrative = data.narrative;
                    this.incNarrativeMiss = false;
                } else if (withNarrative) {
                    this.incNarrativeMiss = true;
                }
            } catch (e) {
                this.error = e.message || 'Σφάλμα φόρτωσης ισχύος κατόχου';
            } finally {
                if (!withNarrative) this.loading = false;
                this.incNarrating = false;
            }
        },

        async loadWhitespots() {
            this.loading = true;
            this.error = '';
            this.wsMessage = '';
            this.wsNarrative = null;
            try {
                const data = await tsApi('/api/bi/whitespots?limit=25&months=24');
                if (data.requires_vat || data.requires_catalog) {
                    this.wsMessage = data.message || '';
                    this.wsItems = [];
                } else {
                    this.wsItems = data.items || [];
                    this.wsNarrative = data.narrative || null;
                }
            } catch (e) {
                this.error = e.message || 'Σφάλμα λευκών σημείων';
            } finally {
                this.loading = false;
            }
        },

        async loadNetwork() {
            if (!this.netQuery || this.netQuery.trim().length < 2) {
                this.error = 'Γράψε επωνυμία ή ΑΦΜ εταιρείας';
                return;
            }
            this.loading = true;
            this.error = '';
            try {
                const data = await tsApi('/api/bi/network?company=' + encodeURIComponent(this.netQuery.trim()));
                if (data.error) {
                    this.error = data.error;
                    this.netCompany = null;
                    this.netPartners = [];
                } else {
                    this.netCompany = data.company;
                    this.netVat = data.vat;
                    this.netContracts = data.contract_count;
                    this.netPartners = data.partners || [];
                    this.netNarrative = data.narrative || null;
                }
            } catch (e) {
                this.error = e.message || 'Σφάλμα δικτύου';
            } finally {
                this.loading = false;
            }
        },

        async loadRestrictiveness() {
            if (!this.restAdam || this.restAdam.trim().length < 5) {
                this.error = 'Γράψε το ΑΔΑΜ της σύμβασης';
                return;
            }
            this.restLoading = true;
            this.error = '';
            this.restResult = _emptyRestResult();
            this.restNarrative = null;
            try {
                const data = await tsApi('/api/bi/restrictiveness?adam=' + encodeURIComponent(this.restAdam.trim()), { signal: AbortSignal.timeout(300000) });
                if (data.error) {
                    this.error = data.error;
                } else {
                    this.restResult = data;
                    this.restNarrative = data.narrative || null;
                }
            } catch (e) {
                this.error = e.message || 'Σφάλμα ανάλυσης';
            } finally {
                this.restLoading = false;
            }
        },

        async loadRecurring() {
            this.loading = true;
            this.error = '';
            const params = new URLSearchParams({ limit: '50' });
            if (this.recQuery) params.set('query', this.recQuery);
            try {
                const data = await tsApi('/api/bi/recurring?' + params.toString());
                this.recItems = data.items || [];
                this.recMinAppearances = data.min_appearances || 3;
            } catch (e) {
                this.error = e.message || 'Σφάλμα φόρτωσης περιοδικών προμηθειών';
            } finally {
                this.loading = false;
            }
        },

        timeUntil(iso) {
            if (!iso) return '—';
            try {
                const d = new Date(iso);
                if (Number.isNaN(d.getTime())) return '—';
                const days = Math.round((d - new Date()) / 86400000);
                if (days < 0) return 'άμεσα';
                if (days === 0) return 'σήμερα';
                if (days === 1) return 'αύριο';
                if (days < 60) return 'σε ' + days + ' ημέρες';
                const months = Math.round(days / 30.44);
                return 'σε ~' + months + ' μήνες';
            } catch (e) { return '—'; }
        },

        expiryLabel(days) {
            if (days == null) return '—';
            if (days <= 0) return 'Λήγει σήμερα';
            if (days === 1) return 'Λήγει αύριο';
            if (days < 60) return 'Λήγει σε ' + days + ' ημέρες';
            const months = Math.round(days / 30.44);
            return 'Λήγει σε ~' + months + ' μήνες';
        },

        formatDate(iso) {
            if (!iso) return '—';
            try {
                const d = new Date(iso);
                if (Number.isNaN(d.getTime())) return iso;
                return d.toLocaleDateString('el-GR', { day: '2-digit', month: '2-digit', year: 'numeric' });
            } catch (e) { return iso; }
        },

        money(v) {
            if (v == null) return '—';
            return new Intl.NumberFormat('el-GR', {
                style: 'currency', currency: 'EUR', maximumFractionDigits: 0,
            }).format(v);
        },

        expiryBadge(days) {
            if (days == null) return 'bg-slate-100 text-slate-600';
            if (days <= 30) return 'bg-rose-100 text-rose-700';
            if (days <= 90) return 'bg-amber-100 text-amber-700';
            if (days <= 180) return 'bg-indigo-100 text-indigo-700';
            return 'bg-slate-100 text-slate-600';
        },

        async loadRadar() {
            this.loading = true;
            this.error = '';
            const buckets = [30, 90, 180, 365];
            const idx = buckets.indexOf(this.radarMaxDays);
            const minDays = idx > 0 ? buckets[idx - 1] + 1 : 0;
            const params = new URLSearchParams({ limit: '50', min_days: String(minDays), max_days: String(this.radarMaxDays) });
            if (this.radarQuery) params.set('query', this.radarQuery);
            if (this.radarAuthority) params.set('authority', this.radarAuthority);
            try {
                const data = await tsApi('/api/bi/expiries?' + params.toString());
                this.radarItems = data.items || [];
            } catch (e) {
                this.error = e.message || 'Σφάλμα φόρτωσης ραντάρ';
            } finally {
                this.loading = false;
            }
        },

        async loadPrices() {
            if (!this.priceQuery || this.priceQuery.trim().length < 2) {
                this.error = 'Γράψε ένα είδος π.χ. «γάντια», «επίδεσμος», «εξυπηρετητής»';
                return;
            }
            this.loading = true;
            this.error = '';
            const params = new URLSearchParams({ query: this.priceQuery.trim(), limit: '20' });
            if (this.priceAuthority) params.set('authority', this.priceAuthority);
            try {
                const data = await tsApi('/api/bi/benchmarks?' + params.toString());
                this.priceItems = data.items || [];
                if (!this.priceItems.length) this.error = 'Δεν βρέθηκαν συμβάσεις με μοναδιαία τιμή για αυτό το είδος.';
            } catch (e) {
                this.error = e.message || 'Σφάλμα αναζήτησης τιμών';
            } finally {
                this.loading = false;
            }
        },

        async loadShare() {
            this.loading = true;
            this.error = '';
            const params = new URLSearchParams({ limit: '25' });
            if (this.shareCpv) params.set('cpv', this.shareCpv);
            if (this.shareAuthority) params.set('authority', this.shareAuthority);
            if (this.shareYear) params.set('year', String(this.shareYear));
            try {
                const data = await tsApi('/api/bi/market-share?' + params.toString());
                this.shareItems = data.items || [];
            } catch (e) {
                this.error = e.message || 'Σφάλμα φόρτωσης μεριδίων';
            } finally {
                this.loading = false;
            }
        },

        async loadCompetitor() {
            if (!this.compQuery || this.compQuery.trim().length < 2) {
                this.error = 'Γράψε επωνυμία ή ΑΦΜ ανταγωνιστή';
                return;
            }
            this.loading = true;
            this.error = '';
            try {
                const data = await tsApi('/api/bi/competitor?company=' + encodeURIComponent(this.compQuery.trim()));
                if (data.error) {
                    this.error = data.error;
                    this.compProfile = _emptyCompProfile();
                } else {
                    this.compProfile = data;
                }
            } catch (e) {
                this.error = e.message || 'Σφάλμα προφίλ';
            } finally {
                this.loading = false;
            }
        },
    };
}
