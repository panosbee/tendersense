/* ✨ Tender Ask — AI ανάλυση προκήρυξης σε popup.
 *
 * Κάθε <button class="ts-ask-btn" data-tender-id data-title>✨</button>
 * ανοίγει popup συνομιλίας που στέλνει στον πράκτορα: «Ανάλυσέ μου τον
 * διαγωνισμό X — τι σημαίνει για μένα». Ο πράκτορας καλεί lookup_tender /
 * run_tender_agent και απαντά με το δικό μας context.
 */
(function () {
    'use strict';

    if (window.__tsTenderAsk) return;
    window.__tsTenderAsk = true;

    var css = [
        '#ts-ask-modal{position:fixed;inset:0;z-index:70;background:rgba(15,23,42,.5);display:flex;align-items:center;justify-content:center;padding:16px}',
        '#ts-ask-panel{background:#fff;border-radius:16px;max-width:640px;width:100%;max-height:82vh;display:flex;flex-direction:column;box-shadow:0 20px 50px rgba(0,0,0,.3)}',
        '#ts-ask-msgs{flex:1;overflow-y:auto;padding:16px;display:flex;flex-direction:column;gap:10px}',
        '.ts-ask-bubble{max-width:85%;padding:10px 14px;border-radius:12px;font-size:14px;line-height:1.5;white-space:pre-wrap}',
        '.ts-ask-user{align-self:flex-end;background:#4f46e5;color:#fff}',
        '.ts-ask-assistant{align-self:flex-start;background:#f1f5f9;color:#0f172a}',
        '.ts-ask-tool{align-self:flex-start;background:#fffbeb;border:1px solid #fde68a;color:#92400e;font-size:11px;font-family:monospace}',
        '#ts-ask-row{display:flex;gap:8px;padding:12px;border-top:1px solid #e2e8f0}',
        '#ts-ask-input{flex:1;border:1px solid #cbd5e1;border-radius:10px;padding:10px 12px;font-size:14px}',
        '#ts-ask-send{background:#4f46e5;color:#fff;border:none;border-radius:10px;padding:0 16px;font-weight:700;cursor:pointer}',
        '.ts-ask-btn{background:none;border:none;font-size:16px;cursor:pointer;line-height:1;padding:2px}',
        '.ts-ask-btn:hover{transform:scale(1.25);transition:transform .12s}',
    ].join('\n');
    var styleEl = document.createElement('style');
    styleEl.textContent = css;
    document.head.appendChild(styleEl);

    var busy = false;

    function addBubble(role, text) {
        var msgs = document.getElementById('ts-ask-msgs');
        var d = document.createElement('div');
        d.className = 'ts-ask-bubble ' + (role === 'user' ? 'ts-ask-user' : (role === 'tool' ? 'ts-ask-tool' : 'ts-ask-assistant'));
        d.textContent = text;
        msgs.appendChild(d);
        msgs.scrollTop = msgs.scrollHeight;
        return d;
    }

    function open(tenderId, title) {
        var existing = document.getElementById('ts-ask-modal');
        if (existing) existing.remove();
        var modal = document.createElement('div');
        modal.id = 'ts-ask-modal';
        modal.innerHTML =
            '<div id="ts-ask-panel">'
            + '<div style="display:flex;justify-content:space-between;align-items:center;padding:14px 18px;border-bottom:1px solid #e2e8f0">'
            + '<div><div style="font-weight:800;color:#0f172a;font-size:15px">✨ Πράκτορας — Ανάλυση προκήρυξης</div>'
            + '<div id="ts-ask-title" style="font-size:11px;color:#94a3b8;max-width:440px"></div></div>'
            + '<button id="ts-ask-close" style="border:none;background:none;font-size:20px;cursor:pointer;color:#64748b">✕</button></div>'
            + '<div id="ts-ask-msgs"></div>'
            + '<div id="ts-ask-row"><input id="ts-ask-input" type="text" placeholder="Ρώτα για αυτή την προκήρυξη…" />'
            + '<button id="ts-ask-send">➤</button></div>'
            + '</div>';
        document.body.appendChild(modal);
        document.getElementById('ts-ask-title').textContent = title || '';
        modal.addEventListener('click', function (e) { if (e.target === modal) close(); });
        document.getElementById('ts-ask-close').addEventListener('click', close);
        document.getElementById('ts-ask-input').focus();
        addBubble('assistant', 'Αναλύω την προκήρυξη με τα δεδομένα σου…');
        send('Ανάλυσέ μου τον διαγωνισμό με tender_id "' + tenderId + '" (lookup_tender + run_tender_agent) και πες μου: τι είναι, αν ταιριάζει στον κατάλογό μου, και τι πρέπει να κάνω. Σύντομα και με πηγές.');
    }

    function close() {
        var modal = document.getElementById('ts-ask-modal');
        if (modal) modal.remove();
    }

    function addCardBubble(card) {
        var msgs = document.getElementById('ts-ask-msgs');
        if (!msgs) return;
        var d = document.createElement('div');
        d.className = 'ts-ask-card';
        var h = '<div style="font-weight:800;color:#0f172a">' + escapeHtml(card.title || '') + '</div>';
        if (card.subtitle) h += '<div style="color:#64748b;font-size:12px;margin-top:2px">' + escapeHtml(card.subtitle) + '</div>';
        if ((card.metrics || []).length) {
            h += '<div style="display:flex;flex-wrap:wrap;gap:10px;margin-top:8px">';
            card.metrics.slice(0, 6).forEach(function (m) {
                h += '<div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:6px 10px">'
                    + '<div style="font-size:10px;color:#94a3b8;text-transform:uppercase">' + escapeHtml(m.label || '') + '</div>'
                    + '<div style="font-weight:700;color:#0f172a;font-size:13px">' + escapeHtml(m.value || '') + '</div></div>';
            });
            h += '</div>';
        }
        if ((card.bullets || []).length) {
            h += '<ul style="margin:8px 0 0 16px;color:#334155;font-size:13px">';
            card.bullets.forEach(function (b) { h += '<li style="margin:2px 0">' + escapeHtml(b) + '</li>'; });
            h += '</ul>';
        }
        if (card.footer) h += '<div style="color:#94a3b8;font-size:11px;margin-top:8px">' + escapeHtml(card.footer) + '</div>';
        d.innerHTML = h;
        msgs.appendChild(d);
        msgs.scrollTop = msgs.scrollHeight;
    }

    function renderMarkdown(text) {
        if (!text) return '';
        var s = escapeHtml(text);
        s = s.replace(/```([\s\S]*?)```/g, '<pre class="bg-slate-100 rounded p-2 my-2 overflow-x-auto text-xs"><code>$1</code></pre>');
        s = s.replace(/`([^`]+)`/g, '<code class="bg-slate-100 px-1 rounded text-xs">$1</code>');
        s = s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
        s = s.replace(/(^|\W)\*([^*\n]+)\*(?=\W|$)/g, '$1<em>$2</em>');
        s = s.replace(/\[([^\]]+)\]\(([^)]+)\)/g, function (_, label, url) {
            var clean = String(url || '').trim();
            if (/^(https?:\/\/|#|\/)/i.test(clean)) {
                return '<a href="' + clean.replace(/"/g, '&quot;') + '" class="text-indigo-600 hover:underline" target="_blank" rel="noopener">' + label + '</a>';
            }
            return label;
        });
        s = s.replace(/^### (.+)$/gm, '<h3 class="font-semibold text-base mt-2">$1</h3>');
        s = s.replace(/^## (.+)$/gm, '<h2 class="font-bold text-lg mt-2">$1</h2>');
        s = s.replace(/(^|\n)([-*] .+(?:\n[-*] .+)*)/g, function (_, lead, block) {
            var items = block.split(/\n/).map(function (l) { return l.replace(/^[-*]\s+/, ''); }).map(function (li) { return '<li>' + li + '</li>'; }).join('');
            return lead + '<ul class="list-disc ml-5 my-1">' + items + '</ul>';
        });
        s = s.replace(/\n/g, '<br>');
        return s;
    }

    function escapeHtml(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;')
            .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }

    async function send(text) {
        if (busy) return;
        busy = true;
        var sendBtn = document.getElementById('ts-ask-send');
        if (sendBtn) sendBtn.disabled = true;
        var assistant = addBubble('assistant', '');
        var finalText = '';
        try {
            var token = localStorage.getItem('ts_token');
            var res = await fetch('/api/chat/stream', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + token },
                body: JSON.stringify({
                    message: text,
                    session_id: null,
                    surface: 'tendersense',
                    path: location.pathname,
                    entity: (function () {
                        var m = location.pathname.match(/\/tenders\/([a-f0-9]{24})/);
                        if (!m) return null;
                        var h = document.querySelector('h1');
                        return { type: 'tender', id: m[1],
                                 name: h ? h.innerText.slice(0, 160) : '' };
                    })(),
                }),
            });
            if (!res.ok) throw new Error('HTTP ' + res.status);
            var reader = res.body.getReader();
            var decoder = new TextDecoder('utf-8');
            var buffer = '';
            while (true) {
                var chunk = await reader.read();
                if (chunk.done) break;
                buffer += decoder.decode(chunk.value, { stream: true });
                var idx;
                while ((idx = buffer.indexOf('\n\n')) !== -1) {
                    var raw = buffer.slice(0, idx);
                    buffer = buffer.slice(idx + 2);
                    var line = raw.split('\n').find(function (l) { return l.startsWith('data:'); });
                    if (!line) continue;
                    var payload = line.slice(5).trim();
                    if (!payload) continue;
                    var ev;
                    try { ev = JSON.parse(payload); } catch (e) { continue; }
                    if (ev.type === 'delta') {
                        finalText += ev.content || '';
                        if (typeof renderMarkdown === 'function') {
                            assistant.innerHTML = renderMarkdown(finalText);
                        } else {
                            assistant.textContent = finalText;
                        }
                    } else if (ev.type === 'tool_call') {
                        addBubble('tool', '🔧 ' + (ev.name || 'tool'));
                    } else if (ev.type === 'tool_result') {
                        var r = ev.result;
                        if (r && r.render === 'card') addCardBubble(r);
                    } else if (ev.type === 'error') {
                        finalText += '\n⚠️ ' + (ev.message || 'Σφάλμα');
                        if (typeof renderMarkdown === 'function') {
                            assistant.innerHTML = renderMarkdown(finalText);
                        } else {
                            assistant.textContent = finalText;
                        }
                    }
                    var msgs = document.getElementById('ts-ask-msgs');
                    if (msgs) msgs.scrollTop = msgs.scrollHeight;
                }
            }
            if (!finalText) assistant.textContent = '—';
        } catch (e) {
            assistant.textContent = 'Σφάλμα: ' + e.message;
        } finally {
            busy = false;
            if (sendBtn) sendBtn.disabled = false;
        }
    }

    function sendFromInput() {
        var input = document.getElementById('ts-ask-input');
        if (!input) return;
        var v = input.value.trim();
        if (!v || busy) return;
        input.value = '';
        addBubble('user', v);
        send(v);
    }

    document.addEventListener('click', function (e) {
        var btn = e.target.closest ? e.target.closest('.ts-ask-btn') : null;
        if (!btn) return;
        e.preventDefault();
        var tenderId = btn.getAttribute('data-tender-id');
        var title = btn.getAttribute('data-title');
        if (!tenderId) return;
        open(tenderId, title);
    });

    document.addEventListener('DOMContentLoaded', function () {
        document.addEventListener('click', function (e) {
            if (e.target && e.target.id === 'ts-ask-send') sendFromInput();
        });
        document.addEventListener('keydown', function (e) {
            if (e.key === 'Enter' && e.target && e.target.id === 'ts-ask-input') sendFromInput();
        });
    });
})();
