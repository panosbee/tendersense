/* Kalchas — persistent graph-grounded assistant panel. */
(function () {
    'use strict';

    if (window.__TS_KALCHAS_PANEL__) return;
    window.__TS_KALCHAS_PANEL__ = true;

    function token() { return localStorage.getItem('ts_token') || ''; }
    function esc(value) {
        return String(value == null ? '' : value)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;')
            .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }

    var history = [];
    try {
        var savedHistory = sessionStorage.getItem('ts_kalchas_history');
        if (savedHistory) history = JSON.parse(savedHistory) || [];
    } catch (e) { history = []; }
    var briefing = null;
    var busy = false;
    var panel = null;
    var messages = null;
    var input = null;
    var buttonEl = null;
    var proactiveShown = false;

    function ensureStyles() {
        if (document.getElementById('ts-kalchas-style')) return;
        var style = document.createElement('style');
        style.id = 'ts-kalchas-style';
        style.textContent = [
            '.ts-k-btn{position:fixed;left:286px;right:auto;bottom:22px;z-index:55;height:52px;min-width:52px;padding:0 14px;',
            'border-radius:9999px;background:#0f172a;color:#e2e8f0;border:1px solid #1e293b;cursor:pointer;',
            'font-size:12px;font-weight:800;box-shadow:0 6px 18px rgba(15,23,42,.35)}',
            '.ts-k-btn:hover{background:#1e293b}',
            '.ts-k-badge{position:absolute;top:-4px;right:-4px;min-width:20px;height:20px;border-radius:9999px;',
            'background:#dc2626;color:#fff;font-size:11px;font-weight:800;display:none;align-items:center;',
            'justify-content:center;padding:0 5px}',
            '.ts-k-panel{position:fixed;left:286px;right:auto;bottom:84px;z-index:56;width:min(390px,calc(100vw - 24px));',
            'height:min(620px,calc(100vh - 110px));background:#fff;border:1px solid #c7d2fe;border-radius:16px;',
            'box-shadow:0 20px 50px rgba(15,23,42,.28);display:flex;flex-direction:column;overflow:hidden}',
            '.ts-k-head{padding:12px 14px;border-bottom:1px solid #e2e8f0;display:flex;justify-content:space-between;',
            'align-items:center;background:#eef2ff}',
            '.ts-k-title{font-size:14px;font-weight:800;color:#0f172a}',
            '.ts-k-sub{font-size:10.5px;color:#64748b}',
            '.ts-k-close{border:0;background:transparent;font-size:20px;color:#64748b;cursor:pointer}',
            '.ts-k-msgs{flex:1;overflow-y:auto;padding:12px;display:flex;flex-direction:column;gap:8px;background:#f8fafc}',
            '.ts-k-bubble{max-width:88%;padding:8px 10px;border-radius:12px;font-size:12.5px;line-height:1.5;white-space:pre-wrap;word-break:break-word}',
            '.ts-k-user{align-self:flex-end;background:#4338ca;color:#fff}',
            '.ts-k-bot{align-self:flex-start;background:#fff;border:1px solid #e2e8f0;color:#1e293b}',
            '.ts-k-tool{align-self:flex-start;font-size:10.5px;color:#64748b;padding:0 4px}',
            '.ts-k-quick{display:flex;gap:5px;flex-wrap:wrap;padding:8px 12px;border-top:1px solid #e2e8f0;background:#fff}',
            '.ts-k-q{font-size:10.5px;border:1px solid #cbd5e1;border-radius:9999px;padding:3px 8px;background:#fff;',
            'color:#475569;cursor:pointer}',
            '.ts-k-q:hover{background:#eef2ff;border-color:#a5b4fc}',
            '.ts-k-input{display:flex;gap:6px;padding:10px 12px;border-top:1px solid #e2e8f0;background:#fff}',
            '.ts-k-input input{flex:1;border:1px solid #cbd5e1;border-radius:9px;padding:7px 9px;font-size:12.5px}',
            '.ts-k-input button{border:0;border-radius:9px;background:#4338ca;color:#fff;font-weight:800;',
            'padding:7px 12px;font-size:12px;cursor:pointer}',
            '.ts-k-input button:disabled{opacity:.5;cursor:wait}',
            '.ts-k-hint{font-size:10px;color:#94a3b8;padding:0 12px 8px;background:#fff}',
            'body.ts-sidebar-collapsed .ts-k-btn,body.ts-sidebar-collapsed .ts-k-panel{left:22px}',
            '@media(max-width:860px){.ts-k-btn{left:12px}.ts-k-panel{left:12px;width:calc(100vw - 24px)}}',
        ].join('\n');
        document.head.appendChild(style);
    }

    function saveHistory() {
        try { sessionStorage.setItem('ts_kalchas_history', JSON.stringify(history.slice(-40))); }
        catch (e) { /* private mode */ }
    }

    function openGraphAction(action) {
        var params = new URLSearchParams();
        if (action.entity) params.set('focus', action.entity);
        if (action.mode) params.set('mode', action.mode);
        if (action.dst) params.set('dst', action.dst);
        if (action.max_hops) params.set('max_hops', action.max_hops);
        if (action.lenses && action.lenses.length) params.set('lenses', action.lenses.join(','));
        saveHistory();
        window.location.href = '/graph-workspace?' + params.toString();
    }

    function openTenderAction(action) {
        var params = new URLSearchParams();
        if (action.match_id) {
            params.set('match', action.match_id);
        } else {
            params.set('mode', 'tender');
            if (action.query || action.title) params.set('q', action.query || action.title);
        }
        saveHistory();
        window.location.href = '/graph?' + params.toString();
    }

    function quickReply(text) {
        add('bot', text);
        history.push({ role: 'assistant', content: text });
        saveHistory();
        return true;
    }

    function routeIntent(text) {
        var raw = String(text || '').trim();
        if (!raw) return false;
        var onGraph = location.pathname.indexOf('/graph') === 0;
        if (/^(πίσω|back)$/i.test(raw) && onGraph && window.tsGraph) {
            window.tsGraph.back();
            return quickReply('Πίσω.');
        }
        if (/(δ[εέ]ιξε|δ[εέ]ιξε μου|[άα]νοιξε).{0,30}match/i.test(raw) ||
            /matches\s*μου/i.test(raw)) {
            if (onGraph && window.tsGraph) {
                window.tsGraph.matches();
                return quickReply('Ανοίγω τα matches σου.');
            }
            saveHistory();
            window.location.href = '/graph?mode=matches';
            return true;
        }
        var titleMatch = raw.match(/διαγωνισμ[όο]\s*[«"']?([^»"']+)[»"']?\s*[;?.]?$/i);
        if (titleMatch && /(π[ώω]ς|π[άα]ρω|διεκδικ|κερδ)/i.test(raw)) {
            var title = titleMatch[1].replace(/[;?.]+$/, '').trim();
            if (title) {
                if (onGraph && window.tsGraph) {
                    window.tsGraph.tender(title);
                    return quickReply('Ανοίγω τον διαγωνισμό «' + title.slice(0, 80) + '».');
                }
                saveHistory();
                window.location.href = '/graph?mode=tender&q=' + encodeURIComponent(title);
                return true;
            }
        }
        if (/(χ[άα]ρτ[ηης]+ αγορ[άα]ς|overview|market map)/i.test(raw)) {
            if (onGraph && window.tsGraph) {
                window.tsGraph.overview();
                return quickReply('Ανοίγω τον χάρτη αγοράς.');
            }
            saveHistory();
            window.location.href = '/graph?mode=overview';
            return true;
        }
        if (/([άα]νοιξε|δ[εέ]ιξε).{0,20}γρ[άα]φ/i.test(raw) || /graph workspace/i.test(raw)) {
            if (onGraph) return quickReply('Είσαι ήδη στον γράφο.');
            saveHistory();
            window.location.href = '/graph';
            return true;
        }
        return false;
    }

    function add(role, text) {
        var div = document.createElement('div');
        div.className = 'ts-k-bubble ' + (role === 'user' ? 'ts-k-user' : 'ts-k-bot');
        div.textContent = text;
        messages.appendChild(div);
        messages.scrollTop = messages.scrollHeight;
        return div;
    }

    function toolNote(name) {
        var div = document.createElement('div');
        div.className = 'ts-k-tool';
        div.textContent = 'ανάκτηση: ' + name;
        messages.appendChild(div);
        messages.scrollTop = messages.scrollHeight;
        return div;
    }

    function setBadge(count) {
        if (!buttonEl) return;
        var badge = buttonEl.querySelector('.ts-k-badge');
        if (!badge) return;
        var n = Math.max(0, Number(count) || 0);
        badge.textContent = n > 9 ? '9+' : String(n);
        badge.style.display = n ? 'flex' : 'none';
    }

    function renderProactive() {
        var alerts = (briefing && briefing.proactive && briefing.proactive.alerts) || [];
        setBadge(alerts.length);
        if (!alerts.length || proactiveShown) return;
        proactiveShown = true;
        var lines = alerts.slice(0, 3).map(function (alert) {
            return '• ' + (alert.title || '') + (alert.detail ? ': ' + alert.detail : '');
        });
        add('bot', 'Έχω ' + alerts.length + ' ενεργά σήματα:\n' + lines.join('\n'));
    }

    async function loadUnread() {
        try {
            var response = await fetch('/api/agents/proactive', {
                headers: { 'Authorization': 'Bearer ' + token() },
            });
            if (!response.ok) return;
            var data = await response.json();
            if (data.unread) setBadge((data.items || []).length || 1);
        } catch (e) { /* badge is optional */ }
    }

    function quickQuestions() {
        var host = panel.querySelector('.ts-k-quick');
        if (!host) return;
        var qs = (briefing && briefing.suggested_questions) || [
            'Τι είναι έτοιμο σήμερα;',
            'Τι άλλαξε τις τελευταίες 24 ώρες;',
            'Ποια cases θέλουν προσοχή;',
        ];
        host.innerHTML = qs.slice(0, 4).map(function (q) {
            return '<button type="button" class="ts-k-q">' + esc(q) + '</button>';
        }).join('');
        host.querySelectorAll('.ts-k-q').forEach(function (button) {
            button.addEventListener('click', function () {
                input.value = button.textContent;
                send();
            });
        });
    }

    async function loadBriefing() {
        try {
            var r = await fetch('/api/agent/briefing', {
                headers: { 'Authorization': 'Bearer ' + token() },
            });
            if (r.ok) briefing = await r.json();
        } catch (e) { /* panel still works without briefing */ }
        quickQuestions();
        renderProactive();
    }

    function buildPanel() {
        ensureStyles();
        panel = document.createElement('div');
        panel.className = 'ts-k-panel';
        panel.innerHTML =
            '<div class="ts-k-head"><div><div class="ts-k-title">Κάλχας</div>'
            + '<div class="ts-k-sub">Graph-backed · ρώτα με για ό,τι βλέπεις</div></div>'
            + '<button type="button" class="ts-k-close" aria-label="Κλείσιμο">×</button></div>'
            + '<div class="ts-k-msgs"></div>'
            + '<div class="ts-k-quick"></div>'
            + '<div class="ts-k-input"><input placeholder="Ρώτα τον Κάλχα…" />'
            + '<button type="button">Αποστολή</button></div>'
            + '<div class="ts-k-hint">Οι απαντήσεις βασίζονται στον γράφο. Αν δεν υπάρχει στοιχείο, θα σου πει «δεν το ξέρω».</div>';
        document.body.appendChild(panel);
        panel.style.display = 'flex';
        messages = panel.querySelector('.ts-k-msgs');
        input = panel.querySelector('.ts-k-input input');
        panel.querySelector('.ts-k-close').addEventListener('click', function () {
            panel.style.display = 'none';
        });
        panel.querySelector('.ts-k-input button').addEventListener('click', send);
        input.addEventListener('keydown', function (event) {
            if (event.key === 'Enter' && !event.shiftKey) {
                event.preventDefault();
                send();
            }
        });
        add('bot', 'Καλημέρα. Είμαι ο Κάλχας. Μπορώ να σου δείξω reports, cases, findings, deadlines και το πού βρίσκεται το κάθε τι.');
        loadBriefing();
    }

    async function send() {
        if (busy || !input) return;
        var text = input.value.trim();
        if (!text) return;
        input.value = '';
        add('user', text);
        if (routeIntent(text)) return;
        busy = true;
        var button = panel.querySelector('.ts-k-input button');
        if (button) button.disabled = true;
        var answer = add('bot', '…');
        var body = {
            message: text,
            history: history.slice(-10),
            path: location.pathname + location.search,
            surface: location.pathname.indexOf('/investsense') === 0 ? 'invest' : 'tendersense',
        };
        try {
            var saved = sessionStorage.getItem('ts_last_entity');
            if (saved) body.entity = JSON.parse(saved);
        } catch (e) { /* ignore */ }
        var full = '';
        try {
            var response = await fetch('/api/chat/stream', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'Authorization': 'Bearer ' + token(),
                },
                body: JSON.stringify(body),
            });
            if (!response.ok) throw new Error('HTTP ' + response.status);
            var reader = response.body.getReader();
            var decoder = new TextDecoder();
            var buffer = '';
            while (true) {
                var chunk = await reader.read();
                if (chunk.done) break;
                buffer += decoder.decode(chunk.value, { stream: true });
                var lines = buffer.split('\n');
                buffer = lines.pop() || '';
                lines.forEach(function (line) {
                    if (line.indexOf('data: ') !== 0) return;
                    var event;
                    try { event = JSON.parse(line.slice(6)); } catch (e) { return; }
                    if (event.type === 'delta' && event.content) {
                        full += event.content;
                        answer.textContent = full;
                        messages.scrollTop = messages.scrollHeight;
                    } else if (event.type === 'tool_call') {
                        toolNote(event.name || 'tool');
                    } else if (event.type === 'tool_result' && event.name === 'open_graph') {
                        var action = (event.result && event.result.ui_action) || {};
                        if (action.type === 'open_graph') {
                            full += '\nΑνοίγω τον γράφο…';
                            answer.textContent = full;
                            openGraphAction(action);
                        }
                    } else if (event.type === 'tool_result' && event.name === 'open_tender') {
                        var tenderAction = (event.result && event.result.ui_action) || {};
                        if (tenderAction.type === 'open_tender') {
                            full += '\nΑνοίγω τον διαγωνισμό στον γράφο…';
                            answer.textContent = full;
                            openTenderAction(tenderAction);
                        }
                    } else if (event.type === 'error') {
                        full += '\n⚠ ' + (event.message || 'Σφάλμα');
                        answer.textContent = full;
                    }
                });
            }
            if (!full) answer.textContent = 'Δεν πήρα απάντηση. Δοκίμαξε ξανά.';
            history.push({ role: 'assistant', content: full });
            saveHistory();
        } catch (e) {
            answer.textContent = '⚠ ' + (e.message || 'Αποτυχία σύνδεσης');
        } finally {
            busy = false;
            if (button) button.disabled = false;
        }
    }

    window.tsKalchasAsk = function (text) {
        if (!token()) return;
        if (!panel) buildPanel();
        panel.style.display = 'flex';
        input.value = String(text || '');
        messages.scrollTop = messages.scrollHeight;
        send();
    };

    function boot() {
        if (!token()) return;
        ensureStyles();
        var button = document.createElement('button');
        button.type = 'button';
        button.className = 'ts-k-btn';
        button.innerHTML = 'Κάλχας<span class="ts-k-badge">0</span>';
        buttonEl = button;
        button.addEventListener('click', function () {
            if (!panel) {
                buildPanel();
                input.focus();
                return;
            }
            panel.style.display = panel.style.display === 'none' ? 'flex' : 'none';
            if (panel.style.display !== 'none') {
                input.focus();
                messages.scrollTop = messages.scrollHeight;
            }
        });
        document.body.appendChild(button);
        loadUnread();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', boot);
    } else {
        boot();
    }
})();
