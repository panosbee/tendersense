/* TenderSense — Settings page */
function settingsPage() {
    return {
        prefs: null,
        platform: {},
        loading: true,
        busy: false,
        error: '',
        success: '',
        lastRun: null,
        _saveTimer: null,
        company: { vat_number: '', max_contract_eur: null, declared_wins: null, declared_bids: null, min_contract_value_eur: null },
        companyMsg: '',
        me: null,
        authority: { authority_name: '', authority_afm: '', authority_cpv_roots: '', authority_unit: '', alternate_names: '' },
        authorityMsg: '',

        get isAuthority() {
            return this.me && this.me.role === 'public_authority';
        },

        async init() {
            try {
                this.me = await tsApi('/api/auth/me');
                if (this.isAuthority) {
                    this.authority.authority_name = this.me.authority_name || '';
                    this.authority.authority_afm = this.me.authority_afm || '';
                    this.authority.authority_cpv_roots = (this.me.authority_cpv_roots || []).join(', ');
                    this.authority.authority_unit = this.me.authority_unit || '';
                    try {
                        const profile = await tsApi('/api/authority/profile');
                        this.authority.alternate_names = (profile.alternate_names || []).join(', ');
                    } catch (e) { /* profile optional */ }
                }
            } catch (e) { /* ανεπιτυχής φόρτωση me — μένει supplier view */ }
            await this.load();
            if (!this.isAuthority) await this.loadCompany();
        },

        async saveAuthority() {
            try {
                const body = {
                    authority_name: this.authority.authority_name || null,
                    authority_afm: this.authority.authority_afm || null,
                    authority_cpv_roots: (this.authority.authority_cpv_roots || '')
                        .split(',').map(s => s.trim()).filter(Boolean),
                    authority_unit: this.authority.authority_unit || null,
                };
                const updated = await tsApi('/api/auth/me', { method: 'PATCH', body: JSON.stringify(body) });
                this.me = updated;
                try {
                    await tsApi('/api/authority/profile', {
                        method: 'PATCH',
                        body: JSON.stringify({
                            alternate_names: (this.authority.alternate_names || '')
                                .split(',').map(s => s.trim()).filter(Boolean),
                        }),
                    });
                } catch (e) { /* profile optional */ }
                this.authorityMsg = 'Αποθηκεύτηκε ✓ — η εικόνα του φορέα θα ξαναχτιστεί με αυτά τα στοιχεία.';
                setTimeout(() => { this.authorityMsg = ''; }, 3000);
            } catch (e) {
                this._flash(e.message || 'Αποτυχία αποθήκευσης στοιχείων φορέα', 'error');
            }
        },

        async loadCompany() {
            try {
                const data = await tsApi('/api/agent/supplier-profile');
                this.company.vat_number = data.vat_number || '';
                this.company.max_contract_eur = data.max_contract_eur;
                this.company.declared_wins = data.declared_wins;
                this.company.declared_bids = data.declared_bids;
            } catch (e) { /* προαιρετικό — δεν μπλοκάρει τις ρυθμίσεις */ }
            this.company.min_contract_value_eur = (this.me && this.me.min_contract_value_eur) || null;
        },

        async saveCompany() {
            try {
                const body = {
                    vat_number: this.company.vat_number || null,
                    max_contract_eur: this.company.max_contract_eur
                        ? Number(this.company.max_contract_eur) : null,
                    declared_wins: this.company.declared_wins != null
                        ? Number(this.company.declared_wins) : null,
                    declared_bids: this.company.declared_bids != null
                        ? Number(this.company.declared_bids) : null,
                };
                await tsApi('/api/agent/supplier-profile', { method: 'PUT', body: JSON.stringify(body) });
                // Enterprise floor — ξεχωριστό endpoint (users doc).
                await tsApi('/api/settings/bid-floor', {
                    method: 'PATCH',
                    body: JSON.stringify({
                        min_contract_value_eur: this.company.min_contract_value_eur != null
                            ? Number(this.company.min_contract_value_eur) : null,
                    }),
                });
                this.companyMsg = 'Αποθηκεύτηκε ✓ — η ανάλυση ετοιμότητας θα το χρησιμοποιεί πλέον.';
                setTimeout(() => { this.companyMsg = ''; }, 3000);
            } catch (e) {
                this._flash(e.message || 'Αποτυχία αποθήκευσης στοιχείων', 'error');
            }
        },

        async load() {
            this.loading = true;
            this.error = '';
            try {
                const data = await tsApi('/api/settings/notifications');
                this.prefs = data.prefs;
                this.platform = data.platform || {};
            } catch (e) {
                this.error = e.message || 'Αποτυχία φόρτωσης ρυθμίσεων';
            } finally {
                this.loading = false;
            }
        },

        _flash(msg, kind = 'success') {
            if (kind === 'success') {
                this.success = msg;
                this.error = '';
                setTimeout(() => { this.success = ''; }, 2500);
            } else {
                this.error = msg;
                this.success = '';
            }
        },

        async save() {
            // Debounce so range/select rapid changes don't spam server
            if (this._saveTimer) clearTimeout(this._saveTimer);
            this._saveTimer = setTimeout(async () => {
                if (this.busy || !this.prefs) return;
                this.busy = true;
                try {
                    const res = await tsApi('/api/settings/notifications', {
                        method: 'PATCH',
                        body: JSON.stringify(this.prefs),
                    });
                    if (res?.prefs) this.prefs = res.prefs;
                    this._flash('Αποθηκεύτηκε ✓');
                } catch (e) {
                    this._flash(e.message || 'Αποτυχία αποθήκευσης', 'error');
                } finally {
                    this.busy = false;
                }
            }, 400);
        },

        async testChannel(channel) {
            this.busy = true;
            this.error = ''; this.success = '';
            try {
                // Save first so backend has latest chat_id / email
                await tsApi('/api/settings/notifications', {
                    method: 'PATCH', body: JSON.stringify(this.prefs),
                });
                await tsApi('/api/settings/notifications/test', {
                    method: 'POST', body: JSON.stringify({ channel }),
                });
                this._flash(`Δοκιμαστικό μήνυμα στάλθηκε μέσω ${channel} ✓`);
            } catch (e) {
                this._flash(e.message || `Δοκιμή ${channel} απέτυχε`, 'error');
            } finally {
                this.busy = false;
            }
        },

        async runNow() {
            this.busy = true;
            this.error = ''; this.success = '';
            try {
                this.lastRun = await tsApi('/api/settings/notifications/run-now', { method: 'POST' });
                this._flash('Sweep ολοκληρώθηκε ✓');
            } catch (e) {
                this._flash(e.message || 'Sweep απέτυχε', 'error');
            } finally {
                this.busy = false;
            }
        },
    };
}
