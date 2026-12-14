/* TenderSense — CPV categories & unified cases */
function casesPage() {
    return {
        profiles: [],
        selectedId: null,
        report: null,
        tab: 'all',
        query: '',
        loading: false,
        busy: false,
        saving: false,
        error: '',
        notice: '',
        showForm: false,
        form: {
            name: '',
            cpvs: '',
            keywords: '',
            min_value_eur: 100000,
            recent_days: 30,
        },

        async init() {
            await this.loadProfiles();
        },

        splitList(value) {
            return String(value || '').split(/[,;\n]+/)
                .map(function (x) { return x.trim(); })
                .filter(Boolean);
        },

        async loadProfiles() {
            this.loading = true;
            this.error = '';
            try {
                const data = await tsApi('/api/reports/profiles?counts=1');
                this.profiles = data.items || [];
                if (this.profiles.length) {
                    const current = this.profiles.find(
                        p => p.id === this.selectedId);
                    await this.selectProfile(current || this.profiles[0]);
                } else {
                    this.report = null;
                    this.selectedId = null;
                }
            } catch (e) {
                if (e && e.upgradeRequired) {
                    this.error = 'Τα CPV Reports είναι διαθέσιμα στο Enterprise.';
                } else {
                    this.error = e.message || 'Αποτυχία φόρτωσης κατηγοριών';
                }
            } finally {
                this.loading = false;
            }
        },

        async selectProfile(profile) {
            if (!profile) return;
            this.selectedId = profile.id;
            this.report = null;
            this.tab = 'all';
            this.query = '';
            this.busy = true;
            this.error = '';
            try {
                this.report = await tsApi(
                    '/api/reports/profiles/' + encodeURIComponent(profile.id)
                    + '/preview');
            } catch (e) {
                this.error = e.message || 'Αποτυχία φόρτωσης cases';
            } finally {
                this.busy = false;
            }
        },

        selectedProfile() {
            return this.profiles.find(p => p.id === this.selectedId) || null;
        },

        sectionRows(name, includeNoValue) {
            const sec = (this.report && this.report.sections
                && this.report.sections[name]) || {};
            const out = [];
            (sec.with_value || []).forEach(c => {
                out.push(Object.assign({}, c, { _group: name, _no: false }));
            });
            if (includeNoValue) {
                (sec.no_value || []).forEach(c => {
                    out.push(Object.assign({}, c, { _group: name, _no: true }));
                });
            }
            return out;
        },

        baseCases() {
            if (this.tab === 'tenders') return this.sectionRows('tenders', false);
            if (this.tab === 'ted') return this.sectionRows('ted', false);
            if (this.tab === 'deliberations') {
                return this.sectionRows('deliberations', false);
            }
            if (this.tab === 'no_value') {
                return [
                    ...this.sectionRows('tenders', true).filter(c => c._no),
                    ...this.sectionRows('ted', true).filter(c => c._no),
                    ...this.sectionRows('deliberations', true).filter(c => c._no),
                ];
            }
            return [
                ...this.sectionRows('tenders', false),
                ...this.sectionRows('ted', false),
                ...this.sectionRows('deliberations', false),
            ];
        },

        visibleCases() {
            const q = this.query.trim().toLowerCase();
            return this.baseCases()
                .filter(c => !q || [
                    c.title, c.authority, (c.cpv_codes || []).join(' '),
                    c.source_label,
                ].join(' ').toLowerCase().includes(q))
                .sort((a, b) => String(a.deadline || '9999')
                    .localeCompare(String(b.deadline || '9999')));
        },

        setTab(tab) {
            this.tab = tab;
        },

        counts() {
            return (this.report && this.report.counts) || {};
        },

        fmtEur(value) {
            if (value == null || !isFinite(Number(value))) return '—';
            return '€' + Number(value).toLocaleString('el-GR',
                { maximumFractionDigits: 0 });
        },

        fmtDate(value) {
            if (!value) return '—';
            try {
                return new Date(value).toLocaleString('el-GR', {
                    day: '2-digit', month: '2-digit', year: 'numeric',
                });
            } catch (e) { return value; }
        },

        sourceClass(label) {
            const x = String(label || '').toLowerCase();
            if (x.includes('ted')) return 'bg-indigo-50 text-indigo-700 border-indigo-200';
            if (x.includes('πρόσκλη') || x.includes('call')) {
                return 'bg-emerald-50 text-emerald-700 border-emerald-200';
            }
            return 'bg-slate-50 text-slate-700 border-slate-200';
        },

        async downloadWord(kind) {
            if (!this.selectedId) return;
            this.error = '';
            try {
                const token = localStorage.getItem('ts_token') || '';
                const res = await fetch(
                    '/api/reports/profiles/' + encodeURIComponent(this.selectedId)
                    + '/docx?kind=' + encodeURIComponent(kind || 'tenders'),
                    { headers: { 'Authorization': 'Bearer ' + token } });
                if (!res.ok) {
                    let detail = 'HTTP ' + res.status;
                    try { detail = (await res.json()).detail || detail; }
                    catch (e) { /* ignore */ }
                    throw new Error(detail);
                }
                const blob = await res.blob();
                const cd = res.headers.get('content-disposition') || '';
                const m = /filename="?([^";]+)"?/.exec(cd);
                const name = (m && m[1]) || 'tendersense_report.docx';
                const a = document.createElement('a');
                const href = URL.createObjectURL(blob);
                a.href = href;
                a.download = name;
                document.body.appendChild(a);
                a.click();
                a.remove();
                setTimeout(function () { URL.revokeObjectURL(href); }, 1500);
                this.notice = 'Το Word report κατέβηκε.';
            } catch (e) {
                this.error = e.message || 'Αποτυχία Word export';
            }
        },

        async saveProfile() {
            const name = (this.form.name || '').trim();
            const cpvs = this.splitList(this.form.cpvs);
            if (!name || !cpvs.length) {
                this.error = 'Χρειάζεται όνομα και τουλάχιστον ένα CPV.';
                return;
            }
            this.saving = true;
            this.error = '';
            try {
                await tsApi('/api/reports/profiles', {
                    method: 'POST',
                    body: JSON.stringify({
                        name: name,
                        cpv_prefixes: cpvs,
                        keywords: this.splitList(this.form.keywords),
                        min_value_eur: Number(this.form.min_value_eur) || 100000,
                        recent_days: Number(this.form.recent_days) || 30,
                    }),
                });
                this.showForm = false;
                this.form = { name: '', cpvs: '', keywords: '', min_value_eur: 100000, recent_days: 30 };
                this.notice = 'Η κατηγορία δημιουργήθηκε.';
                await this.loadProfiles();
            } catch (e) {
                this.error = e.message || 'Αποτυχία δημιουργίας';
            } finally {
                this.saving = false;
            }
        },

        async deleteProfile(profile) {
            if (!profile || !confirm('Διαγραφή κατηγορίας «' + profile.name + '»;')) return;
            try {
                await tsApi('/api/reports/profiles/' + encodeURIComponent(profile.id), {
                    method: 'DELETE',
                });
                this.selectedId = null;
                await this.loadProfiles();
            } catch (e) {
                this.error = e.message || 'Αποτυχία διαγραφής';
            }
        },

        openCase(item) {
            if (!item) return;
            if (item.kind === 'tender' && item.tender_id
                    && typeof window.tsOpenEntityDrawer === 'function') {
                window.tsOpenEntityDrawer('tender', item.tender_id, item.title);
                return;
            }
            if (item.url) window.open(item.url, '_blank', 'noopener');
        },
    };
}
