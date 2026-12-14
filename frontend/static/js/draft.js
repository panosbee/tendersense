/* TenderSense — Draft editor */
function draftPage() {
    return {
        draft: null,
        loading: true,
        busy: false,
        saving: false,
        lastSaved: false,
        error: '',
        draftId: null,

        async init() {
            const parts = window.location.pathname.split('/');
            this.draftId = parts[parts.length - 1];
            await this.load();
        },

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

        async load() {
            this.loading = true;
            this.error = '';
            try {
                this.draft = await tsApi(`/api/drafts/${this.draftId}`);
                if (!this.draft.user_edited_content) this.draft.user_edited_content = {};
            } catch (e) {
                this.error = e.message || 'Αδυναμία φόρτωσης draft';
            } finally {
                this.loading = false;
            }
        },

        async _patch(payload) {
            this.saving = true;
            this.lastSaved = false;
            try {
                const updated = await tsApi(`/api/drafts/${this.draftId}`, {
                    method: 'PATCH',
                    body: JSON.stringify(payload),
                });
                Object.assign(this.draft, updated);
                if (!this.draft.user_edited_content) this.draft.user_edited_content = {};
                this.lastSaved = true;
            } catch (e) {
                this.error = e.message || 'Σφάλμα αποθήκευσης';
            } finally {
                this.saving = false;
            }
        },

        async setSection(key, value) {
            const merged = { ...(this.draft.user_edited_content || {}), [key]: value };
            await this._patch({ user_edited_content: merged, status: 'edited' });
        },

        async setPrice(value) {
            const v = parseFloat(value);
            if (isNaN(v) || v < 0) return;
            await this._patch({ user_price_eur: v, status: 'edited' });
        },

        async saveStatus() {
            await this._patch({ status: this.draft.status });
        },

        async saveNotes() {
            await this._patch({ user_notes: this.draft.user_notes || '' });
        },

        async toggleChecklist(idx, done) {
            const list = (this.draft.checklist || []).map((c, i) =>
                i === idx ? { ...c, done } : c
            );
            this.draft.checklist = list;
            await this._patch({ checklist: list });
        },

        async regenerate() {
            if (!this.draft) return;
            if (!confirm('Re-generate draft; οι AI ενότητες θα αντικατασταθούν, οι προσωπικές σου επεξεργασίες διατηρούνται. Συνέχεια;'))
                return;
            this.busy = true;
            this.error = '';
            try {
                await tsApi('/api/drafts/generate', {
                    method: 'POST',
                    body: JSON.stringify({ match_id: this.draft.match_id, force: true }),
                });
                await this.load();
            } catch (e) {
                this.error = e.message || 'Αποτυχία re-generation';
            } finally {
                this.busy = false;
            }
        },
    };
}
