/* TenderSense — Authority Command Center (δημόσιοι φορείς) */
function authorityPage() {
    return {
        overview: null,
        overviewBusy: false,
        intel: null,
        exportBusy: false,
        exportMsg: '',
        exportOk: true,
        fbBusy: {},
        graphOpen: false,
        graphStats: '',
        twinOpen: false,
        twin: null,
        twinBusy: {},
        welcomeOpen: false,
        error: '',

        async init() {
            const token = localStorage.getItem('ts_token');
            if (!token) { window.location.href = '/login'; return; }
            try {
                const me = await tsApi('/api/auth/me');
                if (me.role !== 'public_authority' && !me.is_admin) {
                    window.location.href = '/app';
                    return;
                }
            } catch (e) {
                localStorage.removeItem('ts_token');
                window.location.href = '/login';
                return;
            }
            await this.loadOverview();
            await this.loadIntel();
        },

        // 🔎 Ο ΣΥΝΔΕΤΗΡΑΣ: verified σήματα/συνθέσεις για τον φορέα (name!).
        // Μόνο επιμελημένο — «προς διερεύνηση», με πηγή πάντα!
        async loadIntel() {
            try {
                const name = this.overview?.authority || '';
                if (!name || name === '—') return;
                this.intel = await tsApi(
                    '/api/intel/tender-intel?name=' + encodeURIComponent(name));
            } catch (e) { this.intel = null; }
        },

        async loadOverview() {
            this.overviewBusy = true;
            this.error = '';
            try {
                this.overview = await tsApi('/api/authority/overview');
                // WOW πρώτης εισόδου — μόνο όταν υπάρχει portfolio και δεν
                // το έχει κλείσει ο χρήστης.
                if (this.overview?.portfolio?.stats?.contracts_total
                        && !localStorage.getItem('ts_auth_welcome_dismissed')) {
                    this.welcomeOpen = true;
                }
            } catch (e) {
                this.error = e.message || 'Αποτυχία φόρτωσης εικόνας φορέα';
            } finally {
                this.overviewBusy = false;
            }
        },

        dismissWelcome() {
            localStorage.setItem('ts_auth_welcome_dismissed', '1');
            this.welcomeOpen = false;
        },

        s(key) {
            const stats = this.overview?.stats || {};
            return stats[key] != null ? stats[key] : '—';
        },

        fmtEuro(v) {
            if (v == null || typeof v !== 'number' || Number.isNaN(v)) return '—';
            return new Intl.NumberFormat('el-GR', {
                style: 'currency', currency: 'EUR', maximumFractionDigits: 0,
            }).format(v);
        },

        fmtDate(iso) {
            if (!iso) return '—';
            try {
                return new Date(iso).toLocaleDateString('el-GR', {
                    day: '2-digit', month: '2-digit', year: 'numeric',
                });
            } catch { return iso; }
        },

        ask(question) {
            document.dispatchEvent(new CustomEvent('ts-command-prompt', { detail: question }));
        },

        stageLabel(stage) {
            return {
                funding_call: 'Πρόσκληση/χρηματοδότηση', included: 'Ένταξη',
                tendered: 'Προκήρυξη/Σύμβαση', paid: 'Πληρωμές',
                contracted: 'Σύμβαση', commitment: 'Δέσμευση',
            }[stage] || stage || '—';
        },

        diavgeiaUrl(ada) {
            if (!ada) return '#';
            return 'https://diavgeia.gov.gr/decision/view/' + encodeURIComponent(String(ada).trim());
        },

        async openTwin(projectKey) {
            this.twinBusy = { ...this.twinBusy, [projectKey]: true };
            this.twin = null;
            this.twinOpen = true;
            try {
                this.twin = await tsApi('/api/authority/projects/' + encodeURIComponent(projectKey) + '/twin');
            } catch (e) {
                this.error = e.message || 'Αποτυχία φόρτωσης Twin';
            } finally {
                this.twinBusy = { ...this.twinBusy, [projectKey]: false };
            }
        },

        async openGraph() {
            const name = this.overview?.authority || '';
            this.graphOpen = true;
            this.graphStats = 'Φόρτωση…';
            const container = document.getElementById('authority-graph-canvas');
            if (!container) return;
            container.innerHTML = '';
            try {
                const data = await tsApi('/api/graph?authority_name=' + encodeURIComponent(name) + '&include_authorities=true&view=all');
                const s = data.stats || {};
                this.graphStats = s.projects + ' έργα · ' + s.authorities + ' φορείς · ' + s.edges + ' συνδέσεις';
                if (!s.projects) {
                    container.innerHTML =
                        '<div class="h-full flex items-center justify-center text-slate-400 text-sm">' +
                        'Ο γράφος δεν έχει ακόμα έργα για τον φορέα αυτόν — γεμίζει καθώς τα σήματα εισέρχονται.</div>';
                    return;
                }
                const nodes = new vis.DataSet((data.nodes || []).map(n => ({
                    id: n.id, label: n.label, group: n.group,
                    color: { background: n.color, border: '#ffffff' },
                    size: n.size,
                    title: n.label + (n.value_eur ? '\n' + this.fmtEuro(n.value_eur) : ''),
                    raw: n,
                })));
                const edges = new vis.DataSet((data.edges || []).map(e => ({
                    from: e.from, to: e.to,
                    color: { color: '#cbd5e1', highlight: '#059669', opacity: 0.55 },
                    smooth: { enabled: true, type: 'continuous' },
                })));
                new vis.Network(container, { nodes, edges }, {
                    nodes: { shape: 'dot', font: { size: 11, color: '#334155' }, borderWidth: 2 },
                    physics: {
                        solver: 'forceAtlas2Based',
                        forceAtlas2Based: { gravitationalConstant: -70, springLength: 130, damping: 0.4 },
                        stabilization: { iterations: 180 },
                    },
                    interaction: { hover: true, tooltipDelay: 120 },
                });
            } catch (e) {
                this.graphStats = '';
                container.innerHTML =
                    '<div class="h-full flex items-center justify-center text-rose-600 text-sm">' +
                    (e.message || 'Αποτυχία φόρτωσης γράφου') + '</div>';
            }
        },

        async sendFeedback(alert, action) {
            if (!alert?.key) return;
            this.fbBusy = { ...this.fbBusy, [alert.key]: true };
            this.error = '';
            try {
                const adam = action === 'confirm_tendered'
                    ? (prompt('ΑΔΑΜ της προκήρυξης (προαιρετικό):') || '').trim()
                    : '';
                await tsApi('/api/authority/graph-feedback', {
                    method: 'POST',
                    body: JSON.stringify({
                        project_key: alert.key,
                        action: action,
                        adam: adam || null,
                    }),
                });
                await this.loadOverview();
            } catch (e) {
                this.error = e.message || 'Αποτυχία καταγραφής διόρθωσης';
            } finally {
                this.fbBusy = { ...this.fbBusy, [alert.key]: false };
            }
        },

        async exportDoc(type, format) {
            this.exportBusy = true;
            this.exportMsg = '';
            this.exportOk = true;
            try {
                const token = localStorage.getItem('ts_token');
                const res = await fetch(`/api/authority/export?type=${type}&format=${format}`, {
                    headers: { 'Authorization': `Bearer ${token}` },
                });
                if (!res.ok) {
                    const j = await res.json().catch(() => ({}));
                    throw new Error(j.detail || 'Αποτυχία εξαγωγής');
                }
                const blob = await res.blob();
                const cd = res.headers.get('Content-Disposition') || '';
                const match = cd.match(/filename="?([^"]+)"?/);
                const filename = match ? match[1] : `authority_${type}.${format}`;
                const url = URL.createObjectURL(blob);
                const a = document.createElement('a');
                a.href = url;
                a.download = filename;
                document.body.appendChild(a);
                a.click();
                a.remove();
                URL.revokeObjectURL(url);
                this.exportMsg = `Το αρχείο «${filename}» κατέβηκε.`;
            } catch (e) {
                this.exportOk = false;
                this.exportMsg = e.message;
            } finally {
                this.exportBusy = false;
            }
        },
    };
}
