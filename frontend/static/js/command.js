/* TenderSense — Command Center (Προτεραιότητες | Live Twin | Win Plan) */

function commandCenter() {
    return {
        matches: [],
        matchesBusy: false,
        leftOpen: true,
        rightOpen: true,
        future: [],
        futureBusy: false,
        selected: null,
        twin: null,
        twinBusy: false,
        intelFlags: null,
        intelFlagsBusy: false,
        plans: null,
        planBusy: false,
        error: '',
        econModal: false,
        econForm: { margin_pct: 10, bid_cost_pct: 2, financing_rate_pct: 8, execution_risk_pct: 2 },
        econBusy: false,
        econMsg: '',
        econMsgOk: true,
        simForm: { price_discount_pct: 5, add_certification: false, partner: false, delivery_days: null },
        simResults: [],
        simBusy: false,
        simPwinNote: '',
        simCommentary: '',
        profileModal: false,
        profileForm: { kad_codes: '', cpv_roots: '', staff_count: null, years_in_public_procurement: null, capacity_note: '', financing_note: '', regions: [] },
        profileBusy: false,
        profileMsg: '',
        profileMsgOk: true,
        allRegions: [
            'Ανατολική Μακεδονία & Θράκη', 'Κεντρική Μακεδονία', 'Δυτική Μακεδονία',
            'Ήπειρος', 'Θεσσαλία', 'Ιόνια Νησιά', 'Δυτική Ελλάδα', 'Στερεά Ελλάδα',
            'Πελοπόννησος', 'Αττική', 'Βόρειο Αιγαίο', 'Νότιο Αιγαίο', 'Κρήτη',
        ],
        _pollTimer: null,

        async init() {
            window.__tsCmd = this;
            await Promise.all([this.load(), this.loadFuture()]);
            // Ήπιο poll: τα Win Plans μπορεί να αλλάξουν από το chat ή από αλλού
            this._pollTimer = setInterval(() => {
                if (this.selected && !this.twinBusy) this.refreshPlans();
            }, 20000);
        },

        futureHtml() {
            if (!this.future || !this.future.length) return '';
            const esc = (s) => String(s == null ? '' : s)
                .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
            return this.future.map((f, i) => {
                const title = f.kind === 'recurrence'
                    ? 'CPV ' + esc(f.cpv6) + ' — ' + esc(f.authority || '')
                    : esc((f.title || '').slice(0, 60));
                const line = f.kind === 'recurrence'
                    ? 'ξαναβγαίνει σε ~' + esc(f.expected_in_months) + ' μήνες · κύκλος ' + esc(f.cycle_months) + ' μήνες · n=' + esc(f.n)
                    : 'λήγει σε ~' + esc(f.expires_in_months) + ' μήνες · ' + esc(f.authority || '');
                const val = (f.avg_value_eur || f.contract_budget_eur)
                    ? '<div class="text-[11px] text-slate-700 mt-1">€ ' + this.fmtMoney(f.avg_value_eur || f.contract_budget_eur) + ' (μέση/προϋπ. αξία)</div>'
                    : '';
                return '<div class="mt-2 bg-white rounded-xl border border-slate-200 p-3">'
                    + '<div class="flex items-start justify-between gap-2"><div class="min-w-0">'
                    + '<div class="text-xs font-semibold text-slate-900 leading-snug">' + title + '</div>'
                    + '<div class="text-[11px] text-slate-500 mt-1">' + line + '</div>'
                    + '<div class="text-[10px] text-slate-400 mt-0.5">' + esc(f.p_publication_basis || '') + '</div>'
                    + val
                    + '</div>'
                    + '<button type="button" data-ts-future="' + i + '" class="shrink-0 text-[11px] px-2 py-1 rounded-md border border-slate-300 text-slate-600 hover:bg-slate-50">💬</button>'
                    + '</div></div>';
            }).join('');
        },

        futureClick(e) {
            const btn = e.target.closest('[data-ts-future]');
            if (!btn) return;
            const i = parseInt(btn.getAttribute('data-ts-future'), 10);
            const f = (this.future || [])[i];
            if (f) this.askFuture(f);
        },

        async loadFuture() {
            this.futureBusy = true;
            try {
                const res = await tsApi('/api/agent/future-opportunities?months=12');
                this.future = res.items || [];
            } catch (e) {
                this.future = [];
            } finally {
                this.futureBusy = false;
            }
        },

        askFuture(f) {
            let prompt;
            if (f.kind === 'recurrence') {
                prompt = `Πες μου για την οικογένεια CPV ${f.cpv6} του φορέα ${f.authority}: ξαναβγαίνει σε ~${f.expected_in_months} μήνες (n=${f.n} εμφανίσεις). Τι να προετοιμάσω;`;
            } else {
                prompt = `Η σύμβαση «${(f.title || '').slice(0, 80)}» (${f.authority}) λήγει σε ~${f.expires_in_months} μήνες. Τι να προετοιμάσω για την επαναπροκήρυξη;`;
            }
            document.dispatchEvent(new CustomEvent('ts-command-prompt', {
                detail: prompt,
                bubbles: true,
            }));
        },

        async load() {
            this.matchesBusy = true;
            this.error = '';
            try {
                const res = await tsApi('/api/matches?limit=6&sort=score');
                this.matches = (res.items || []).filter(m => m.tender_id);
            } catch (e) {
                this.error = e.message;
            } finally {
                this.matchesBusy = false;
            }
        },

        async select(m) {
            this.selected = m;
            this.twin = null;
            this.intelFlags = null;
            this.twinBusy = true;
            this.error = '';
            try {
                this.twin = await tsApi(`/api/agent/opportunity-twin?tender_id=${encodeURIComponent(m.tender_id)}`);
                this.loadIntelFlags(m.tender_id);
                await this.refreshPlans();
            } catch (e) {
                this.error = e.message;
                this.twin = null;
            } finally {
                this.twinBusy = false;
            }
        },

        async loadIntelFlags(tenderId) {
            if (!tenderId) return;
            this.intelFlagsBusy = true;
            try {
                this.intelFlags = await tsApi(
                    '/api/intel/watch/flags?tender_id=' + encodeURIComponent(tenderId));
            } catch (e) {
                this.intelFlags = null;
            } finally {
                this.intelFlagsBusy = false;
            }
        },

        get currentActions() {
            if (!this.plans || !this.selected) return [];
            const out = [];
            for (const p of this.plans.plans || []) {
                for (const a of p.actions || []) {
                    if (a.tender_id === this.selected.tender_id) out.push({ ...a, plan: p.plan });
                }
            }
            return out;
        },

        projectedReadiness() {
            if (!this.twin || this.twin.readiness == null) return 0;
            let r = Number(this.twin.readiness) || 0;
            for (const a of this.currentActions) {
                if (a.status === 'pending' && a.effect && a.effect.kind === 'readiness_delta') {
                    r += Number(a.effect.delta) || 0;
                }
            }
            return Math.min(1, Math.round(r * 100) / 100);
        },

        async refreshPlans() {
            if (!this.selected) return;
            try {
                this.plans = await tsApi('/api/agent/win-plans');
            } catch (e) { /* σιωπηλό — μη κρίσιμο */ }
        },

        async toggleAction(a) {
            const next = a.status === 'done' ? 'pending' : 'done';
            try {
                await tsApi(`/api/agent/win-plans/${a.id}/status`, {
                    method: 'POST',
                    body: { status: next },
                });
                a.status = next;
            } catch (e) {
                this.error = e.message;
            }
        },

        async createPlan() {
            if (!this.selected || this.planBusy) return;
            this.planBusy = true;
            try {
                await tsApi('/api/agent/win-plans', {
                    method: 'POST',
                    body: {
                        title: `Win Plan — ${(this.selected.tender_title || '').slice(0, 60)}`,
                        tender_id: this.selected.tender_id,
                        tender_title: this.selected.tender_title,
                        actions: [
                            { title: 'Κατέβασε τη διακήρυξη και σημείωσε 5 κρίσιμα σημεία', owner: 'Τμήμα Προσφορών', due_days: 2, effect: { kind: 'readiness_delta', delta: 0.05, detail: 'πλήρης κατανόηση απαιτήσεων' } },
                            { title: 'Έλεγξε πιστοποιητικά/ISO που απαιτούνται', owner: 'Ποιοτικός Έλεγχος', due_days: 5, effect: { kind: 'clear_blocker', blocker: 'no_certifications', detail: 'συμμόρφωση πιστοποιητικών' } },
                            { title: 'Τιμή-στόχος με βάση ιστορικές κατακυρώσεις (Διαύγεια)', owner: 'Πωλήσεις', due_days: 7, effect: { kind: 'readiness_delta', delta: 0.08, detail: 'ανταγωνιστική τιμολόγηση' } },
                        ],
                    },
                });
                await this.refreshPlans();
            } catch (e) {
                this.error = e.message;
            } finally {
                this.planBusy = false;
            }
        },

        async openEconomics() {
            this.econModal = true;
            this.econMsg = '';
            try {
                const e = await tsApi('/api/agent/economics');
                this.econForm = {
                    margin_pct: e.margin_pct,
                    bid_cost_pct: e.bid_cost_pct,
                    financing_rate_pct: e.financing_rate_pct,
                    execution_risk_pct: e.execution_risk_pct,
                };
            } catch (err) {
                this.econMsg = err.message;
                this.econMsgOk = false;
            }
        },

        async saveEconomics() {
            if (this.econBusy) return;
            this.econBusy = true;
            this.econMsg = '';
            try {
                await tsApi('/api/agent/economics', {
                    method: 'PUT',
                    body: this.econForm,
                });
                this.econMsg = 'Αποθηκεύτηκε ✓';
                this.econMsgOk = true;
                if (this.selected) await this.select(this.selected);
                setTimeout(() => { this.econModal = false; }, 900);
            } catch (err) {
                this.econMsg = err.message;
                this.econMsgOk = false;
            } finally {
                this.econBusy = false;
            }
        },

        async runSim() {
            if (!this.selected || this.simBusy) return;
            this.simBusy = true;
            this.simResults = [];
            this.simPwinNote = '';
            this.simCommentary = '';
            this.error = '';
            try {
                const res = await tsApi('/api/agent/simulate', {
                    method: 'POST',
                    body: {
                        tender_id: this.selected.tender_id,
                        price_discount_pct: Number(this.simForm.price_discount_pct) || 0,
                        add_certification: !!this.simForm.add_certification,
                        partner: !!this.simForm.partner,
                        delivery_days: this.simForm.delivery_days ? Number(this.simForm.delivery_days) : null,
                    },
                });
                this.simResults = res.scenarios || [];
                this.simPwinNote = res.p_win_unchanged_note || '';
                this.simCommentary = res.commentary || '';
            } catch (err) {
                this.error = err.message;
            } finally {
                this.simBusy = false;
            }
        },

        async openProfile() {
            this.profileModal = true;
            this.profileMsg = '';
            try {
                const [p, r] = await Promise.all([
                    tsApi('/api/agent/supplier-profile'),
                    tsApi('/api/catalogs/profile/roots'),
                ]);
                this.profileForm = {
                    kad_codes: (p.kad_codes || []).join(', '),
                    cpv_roots: (r.manual || r.effective || []).join(', '),
                    staff_count: p.staff_count ?? null,
                    years_in_public_procurement: p.years_in_public_procurement ?? null,
                    capacity_note: p.capacity_note || '',
                    financing_note: p.financing_note || '',
                    regions: p.regions || [],
                };
            } catch (err) {
                this.profileMsg = err.message;
                this.profileMsgOk = false;
            }
        },

        toggleRegion(r) {
            if (this.profileForm.regions.includes(r)) {
                this.profileForm.regions = this.profileForm.regions.filter(x => x !== r);
            } else {
                this.profileForm.regions = [...this.profileForm.regions, r];
            }
        },

        async saveProfile() {
            if (this.profileBusy) return;
            this.profileBusy = true;
            this.profileMsg = '';
            try {
                const roots = (this.profileForm.cpv_roots || '').split(',').map(s => s.trim()).filter(Boolean);
                const kads = (this.profileForm.kad_codes || '').split(',').map(s => s.trim()).filter(Boolean);
                await Promise.all([
                    tsApi('/api/catalogs/profile/roots', { method: 'PUT', body: { roots } }),
                    tsApi('/api/agent/supplier-profile', {
                        method: 'PUT',
                        body: {
                            kad_codes: kads,
                            staff_count: this.profileForm.staff_count != null ? Number(this.profileForm.staff_count) : null,
                            years_in_public_procurement: this.profileForm.years_in_public_procurement != null ? Number(this.profileForm.years_in_public_procurement) : null,
                            capacity_note: this.profileForm.capacity_note,
                            financing_note: this.profileForm.financing_note,
                            regions: this.profileForm.regions,
                        },
                    }),
                ]);
                this.profileMsg = 'Αποθηκεύτηκε ✓ ' + (roots.length ? '— re-match ξεκίνησε για τις νέες ομάδες.' : '');
                this.profileMsgOk = true;
                if (this.selected) await this.select(this.selected);
                setTimeout(() => { this.profileModal = false; }, 1200);
            } catch (err) {
                this.profileMsg = err.message;
                this.profileMsgOk = false;
            } finally {
                this.profileBusy = false;
            }
        },

        chatPrompt(m) {
            const id = m.tender_id || '';
            return `Ανάλυσέ μου τον διαγωνισμό με tender_id ${id} — σύνοψη, readiness, blockers και τα επόμενα βήματα.`;
        },

        ask(m) {
            this.select(m);
            document.dispatchEvent(new CustomEvent('ts-command-prompt', {
                detail: this.chatPrompt(m),
                bubbles: true,
            }));
        },

        fmtMoney(v) {
            if (v == null) return '';
            return Number(v).toLocaleString('el-GR');
        },

        fmtAuthority(m) {
            return (m.authority_name || '') + (m.source ? ` · ${m.source}` : '');
        },

        fmtDeadline(d) {
            if (!d) return '';
            try {
                return new Date(d).toLocaleDateString('el-GR', { day: '2-digit', month: '2-digit', year: '2-digit' });
            } catch (e) { return ''; }
        },

        fmtDate(d) {
            if (!d) return '';
            try {
                return new Date(d).toLocaleDateString('el-GR', { day: '2-digit', month: '2-digit' });
            } catch (e) { return ''; }
        },

        isSoon(d) {
            if (!d) return false;
            const days = (new Date(d) - Date.now()) / 86400000;
            return days >= 0 && days <= 14;
        },
    };
}
