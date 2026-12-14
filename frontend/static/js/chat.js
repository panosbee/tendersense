/* TenderSense — Agent Chat (SSE streaming) */

function escapeHtml(s) {
    if (s == null) return '';
    return String(s)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
}

/** Minimal markdown renderer: headings, bold, italic, code, links, lists, line breaks. */
function renderMarkdown(text) {
    if (!text) return '';
    let s = escapeHtml(text);
    // code blocks ```...```
    s = s.replace(/```([\s\S]*?)```/g, (_, code) =>
        `<pre class="bg-slate-100 rounded p-2 my-2 overflow-x-auto text-xs"><code>${code}</code></pre>`);
    // inline code
    s = s.replace(/`([^`]+)`/g, '<code class="bg-slate-100 px-1 rounded text-xs">$1</code>');
    // bold
    s = s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    // italic
    s = s.replace(/(^|\W)\*([^*\n]+)\*(?=\W|$)/g, '$1<em>$2</em>');
    // links [text](url) — ΜΟΝΟ http/https/#/σχετικά — αλλιώς απλό κείμενο
    // (μπλοκάρει javascript:/data: XSS από AI output)
    s = s.replace(/\[([^\]]+)\]\(([^)]+)\)/g, (_, label, url) => {
        const clean = String(url || '').trim();
        if (/^(https?:\/\/|#|\/)/i.test(clean)) {
            const safe = clean.replace(/"/g, '&quot;');
            return `<a href="${safe}" class="text-indigo-600 hover:underline" target="_blank" rel="noopener">${label}</a>`;
        }
        return label;
    });
    // headings
    s = s.replace(/^### (.+)$/gm, '<h3 class="font-semibold text-base mt-2">$1</h3>');
    s = s.replace(/^## (.+)$/gm, '<h2 class="font-bold text-lg mt-2">$1</h2>');
    // bullet lists
    s = s.replace(/(^|\n)([-*] .+(?:\n[-*] .+)*)/g, (_, lead, block) => {
        const items = block.split(/\n/).map(l => l.replace(/^[-*]\s+/, '')).map(li => `<li>${li}</li>`).join('');
        return `${lead}<ul class="list-disc ml-5 my-1">${items}</ul>`;
    });
    // line breaks
    s = s.replace(/\n/g, '<br>');
    return s;
}

function chatPage() {
    return {
        input: '',
        helpOpen: false,
        usePrompt(p) { this.input = p; this.helpOpen = false; },
        messages: [],     // {role: 'user'|'assistant'|'tool', content, html, name, args, resultText}
        history: [],      // OpenAI-format history sent to backend (user/assistant only)
        expandedTools: {},
        busy: false,
        error: '',
        sessionId: null,
        _autoSent: false,
        context: null,
        proactiveUnread: false,
        surface: 'tendersense',
        chatPath: '',
        entity: null,

        async init() {
            this.sessionId = localStorage.getItem('ts_chat_session') || null;
            // Surface-aware context: από ποια σελίδα ήρθε + τυχόν entity.
            this.surface = new URLSearchParams(location.search).get('surface')
                || sessionStorage.getItem('ts_last_surface') || 'tendersense';
            this.chatPath = sessionStorage.getItem('ts_last_path')
                || document.referrer || location.pathname;
            try {
                this.entity = JSON.parse(sessionStorage.getItem('ts_last_entity') || 'null');
                sessionStorage.removeItem('ts_last_entity');
            } catch (e) { this.entity = null; }
            this.loadContext();
            if (this.sessionId) {
                try { await this.restoreSession(this.sessionId); } catch (e) { /* fresh start */ }
            }
            // Deep link: /chat?q=<ερώτηση> — αυτόματη αποστολή
            const q = new URLSearchParams(window.location.search).get('q');
            if (q && q.trim() && !this._autoSent) {
                this._autoSent = true;
                this.input = q.trim();
                this.$nextTick(() => this.send());
            }
            // Command Center: «Συζήτησέ το» → prompt στην ενσωματωμένη συνομιλία
            document.addEventListener('ts-command-prompt', (e) => {
                this.input = String(e.detail || '');
                if (!this.busy) this.$nextTick(() => this.send());
            });
            // 🤖 Ο Κάλχας έψαξε για σένα — greeting + badge + mark seen!
            this._proactiveGreeting();
        },

        async _proactiveGreeting() {
            try {
                const tok = localStorage.getItem('ts_token') || '';
                const r = await fetch('/api/agents/proactive', {
                    headers: { 'Authorization': 'Bearer ' + tok } });
                if (!r.ok) return;
                const d = await r.json();
                const dot = document.getElementById('kalchas-dot');
                this.proactiveUnread = !!d.unread;
                if (dot) dot.style.display = d.unread ? 'inline' : 'none';
                if (!d.unread || !(d.items || []).length) return;
                const lines = (d.items || []).map(function (it, i) {
                    return (i + 1) + ') ' + (it.story || '');
                });
                const text = '👋 Γεια σου! Στην έρευνα που κάνω για σένα βρήκα:'
                    + '\n\n' + lines.join('\n\n')
                    + '\n\nΡώτα με για όποιο θέλεις — ή γράψε «τι βρήκες;»!';
                // Πάντα εμφάνισε το proactive greeting (και σε restored session)
                this.messages.push({
                    role: 'assistant', content: text,
                    html: renderMarkdown(text),
                });
                this.history.push({ role: 'assistant', content: text });
                this.$nextTick(() => this.scrollDown());
                if (dot) dot.style.display = 'none';
                await fetch('/api/agents/proactive/seen', {
                    method: 'POST',
                    headers: { 'Authorization': 'Bearer ' + tok } });
            } catch (e) { /* σιωπηλά — ποτέ δεν σπάει το chat! */ }
        },

        suggest(text, sendNow = true) {
            this.input = text;
            if (sendNow && !this.busy) {
                this.$nextTick(() => this.send());
            } else {
                this.$nextTick(() => {
                    const inp = this.$root?.querySelector?.('input[x-model="input"]');
                    if (inp) inp.focus();
                });
            }
        },

        toggleTool(i) {
            this.expandedTools = { ...this.expandedTools, [i]: !this.expandedTools[i] };
        },

        toolSummary(m) {
            if (!m) return '';
            if (m.args && typeof m.args === 'object') {
                const q = m.args.query || m.args.source_id || m.args.authority_name || m.args.tender_id || '';
                if (q) return String(q).slice(0, 60);
            }
            return '';
        },

        drawChart(el, spec) {
            if (!el || typeof Chart === 'undefined' || !spec) return;
            if (spec.kind === 'bar' && spec.series && spec.series.length === 1) {
                // ok
            }
            const palette = ['#4f46e5', '#059669', '#d97706', '#dc2626', '#7c3aed', '#0891b2'];
            const datasets = (spec.series || []).map((s, i) => ({
                label: s.name || ('Σειρά ' + (i + 1)),
                data: s.values || [],
                backgroundColor: (spec.kind === 'pie' || spec.kind === 'doughnut')
                    ? palette.map(c => c + 'cc')
                    : palette[i % palette.length] + (spec.kind === 'bar' ? 'cc' : '33'),
                borderColor: palette[i % palette.length],
                borderWidth: 2,
                fill: spec.kind === 'line' || spec.kind === 'radar',
                tension: 0.3,
            }));
            try {
                new Chart(el, {
                    type: spec.kind || 'bar',
                    data: { labels: spec.labels || [], datasets: datasets },
                    options: {
                        responsive: true, maintainAspectRatio: false,
                        plugins: {
                            title: spec.title ? { display: true, text: spec.title, color: '#0f172a', font: { size: 13, weight: 'bold' } } : { display: false },
                            legend: { labels: { font: { size: 11 } } },
                        },
                        scales: (spec.kind === 'pie' || spec.kind === 'doughnut' || spec.kind === 'radar') ? {} : {
                            x: { title: spec.x_label ? { display: true, text: spec.x_label } : undefined, ticks: { font: { size: 10 }, maxRotation: 45 } },
                            y: { title: spec.y_label ? { display: true, text: spec.y_label } : undefined, ticks: { font: { size: 10 } } },
                        },
                    },
                });
            } catch (e) { /* ποτέ δεν σπάει το chat */ }
        },
        async drawFlow(el, code) {
            if (!el || typeof mermaid === 'undefined' || !code) return;
            try {
                if (!window._tsMermaidReady) {
                    mermaid.initialize({ startOnLoad: false, theme: 'neutral', securityLevel: 'loose' });
                    window._tsMermaidReady = true;
                }
                const id = 'mmd-' + Math.random().toString(36).slice(2, 9);
                const { svg } = await mermaid.render(id, code);
                el.innerHTML = svg;
            } catch (e) {
                el.innerHTML = '<pre class="text-xs text-rose-600">Σφάλμα διαγράμματος: ' + escapeHtml(String((e && e.message) || e)) + '</pre>';
            }
        },

        async restoreSession(sessionId) {
            const doc = await tsApi(`/api/chat/sessions/${sessionId}`);
            const events = doc.events || [];
            this.messages = [];
            this.history = [];
            for (const turn of events) {
                if (!turn.user_message) continue;
                this.messages.push({ role: 'user', content: turn.user_message, html: escapeHtml(turn.user_message) });
                for (const t of turn.tools || []) {
                    let res = null;
                    try { res = t.result ? JSON.parse(t.result) : null; } catch (e) { res = null; }
                    const msg = {
                        role: 'tool',
                        name: t.name,
                        args: t.args,
                        resultText: t.error ? `⚠️ ${t.error}` : 'ολοκληρώθηκε',
                    };
                    if (res && res.render === 'chart') msg.chart = res;
                    if (res && res.render === 'flow') msg.flow = res;
                    if (res && res.render === 'card') msg.card = res;
                    this.messages.push(msg);
                }
                if (turn.assistant_text) {
                    this.messages.push({ role: 'assistant', content: turn.assistant_text, html: renderMarkdown(turn.assistant_text) });
                    this.history.push({ role: 'user', content: turn.user_message });
                    this.history.push({ role: 'assistant', content: turn.assistant_text });
                }
            }
            if (this.history.length > 20) this.history = this.history.slice(-20);
            this.scrollDown();
        },

        escapeHtml,

        scrollDown() {
            this.$nextTick(() => {
                const el = this.$refs.scroll;
                if (el) el.scrollTop = el.scrollHeight;
            });
        },

        async reset() {
            if (this.busy) return;
            this.messages = [];
            this.history = [];
            this.error = '';
            this.sessionId = null;
            localStorage.removeItem('ts_chat_session');
        },

        async send() {
            const text = this.input.trim();
            if (!text || this.busy) return;
            this.input = '';
            this.error = '';

            this.messages.push({ role: 'user', content: text, html: escapeHtml(text) });
            this.scrollDown();

            const messageHistorySnapshot = [...this.history];
            const sessionSnapshot = this.sessionId;

            // Push initial assistant bubble; remember its index for streaming target.
            this.messages.push({ role: 'assistant', content: '', html: '' });
            this._currentIdx = this.messages.length - 1;
            let finalAssistantText = '';

            this.busy = true;
            try {
                const token = localStorage.getItem('ts_token');
                if (!token) { window.location.href = '/'; return; }

                const res = await fetch('/api/chat/stream', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'Authorization': `Bearer ${token}`,
                    },
                    body: JSON.stringify({
                        message: text,
                        history: messageHistorySnapshot,
                        session_id: sessionSnapshot,
                        surface: this.surface,
                        path: this.chatPath,
                        entity: this.entity,
                    }),
                });
                if (res.status === 401) {
                    localStorage.removeItem('ts_token');
                    window.location.href = '/';
                    return;
                }
                if (!res.ok || !res.body) {
                    let detail = `HTTP ${res.status}`;
                    try { detail = (await res.json()).detail || detail; } catch {}
                    throw new Error(detail);
                }

                const reader = res.body.getReader();
                const decoder = new TextDecoder('utf-8');
                let buffer = '';

                while (true) {
                    const { value, done } = await reader.read();
                    if (done) break;
                    buffer += decoder.decode(value, { stream: true });
                    let idx;
                    while ((idx = buffer.indexOf('\n\n')) !== -1) {
                        const raw = buffer.slice(0, idx);
                        buffer = buffer.slice(idx + 2);
                        const line = raw.split('\n').find(l => l.startsWith('data:'));
                        if (!line) continue;
                        const payload = line.slice(5).trim();
                        if (!payload) continue;
                        let ev;
                        try { ev = JSON.parse(payload); } catch (e) { continue; }
                        finalAssistantText = this._handleEvent(ev, finalAssistantText);
                    }
                }

                // Drop empty trailing assistant bubble (e.g. only tool calls then done)
                const last = this.messages[this._currentIdx];
                if (last && last.role === 'assistant' && !last.content) {
                    this.messages.splice(this._currentIdx, 1);
                }

                // Persist this turn into history for the next call
                if (finalAssistantText) {
                    this.history.push({ role: 'user', content: text });
                    this.history.push({ role: 'assistant', content: finalAssistantText });
                    if (this.history.length > 20) this.history = this.history.slice(-20);
                }
            } catch (e) {
                this.error = e.message || 'Σφάλμα επικοινωνίας με agent';
            } finally {
                this.busy = false;
                this.scrollDown();
            }
        },

        switchSurface() {
            // Μην καθαρίζεις entity/history εδώ: το x-model μπορεί να κάνει
            // change και στο initial bind — θα έσβηνε το drawer context.
            this.context = null;
            this.loadContext();
        },

        async loadContext() {
            try {
                var qs = new URLSearchParams({
                    surface: this.surface || 'tendersense',
                    path: this.chatPath || location.pathname,
                });
                if (this.entity) qs.set('entity', JSON.stringify(this.entity));
                var d = await tsApi('/api/chat/context?' + qs.toString());
                if (d && d.context) this.context = d.context;
            } catch (e) { /* το badge μένει κενό — δεν σπάει το chat */ }
        },

        _handleEvent(ev, finalText) {
            if (ev.type === 'context') {
                if (ev.context) this.context = ev.context;
            } else if (ev.type === 'session') {
                if (ev.session_id) {
                    this.sessionId = ev.session_id;
                    localStorage.setItem('ts_chat_session', ev.session_id);
                }
            } else if (ev.type === 'delta') {
                const m = this.messages[this._currentIdx];
                if (m && m.role === 'assistant') {
                    m.content += ev.content || '';
                    m.html = renderMarkdown(m.content);
                    finalText = m.content;
                }
                this.scrollDown();
            } else if (ev.type === 'tool_call') {
                // If current assistant bubble has content, "freeze" it and start a new one after the tool.
                this.messages.push({
                    role: 'tool',
                    name: ev.name,
                    args: ev.arguments,
                    resultText: '⏳ εκτελείται…',
                });
                this.scrollDown();
            } else if (ev.type === 'tool_result') {
                for (let i = this.messages.length - 1; i >= 0; i--) {
                    const m = this.messages[i];
                    if (m.role === 'tool' && m.name === ev.name && m.resultText === '⏳ εκτελείται…') {
                        const r = ev.result;
                        m.resultText = JSON.stringify(r, null, 2).slice(0, 1500);
                        if (r && r.render === 'chart') m.chart = r;
                        if (r && r.render === 'flow') m.flow = r;
                        if (r && r.render === 'card') m.card = r;
                        break;
                    }
                }
                // Open a fresh assistant bubble for the next narration
                this.messages.push({ role: 'assistant', content: '', html: '' });
                this._currentIdx = this.messages.length - 1;
                this.scrollDown();
            } else if (ev.type === 'error') {
                this.error = ev.message;
            }
            return finalText;
        },
    };
}
