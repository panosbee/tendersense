/* Home hub tabs — Σήμερα | Overview | Command Center | Cockpit.

   Phase 2 της νέας IA: μία «αρχική επιφάνεια» με 4 όψεις, αντί για 4
   ανεξάρτητους προορισμούς στο sidebar. Καμία σελίδα δεν χάνεται και
   τα deep links παραμένουν ζωντανά. */
(function () {
    'use strict';
    var TABS = [
        { path: '/today', label: 'Σήμερα' },
        { path: '/overview', label: 'Overview' },
        { path: '/command', label: 'Κάλχας' },
        { path: '/cockpit', label: 'Cockpit' }
    ];
    var path = location.pathname.replace(/\/+$/, '') || '/';
    var match = null;
    TABS.forEach(function (t) { if (t.path === path) match = t; });
    if (!match) return;
    var main = document.querySelector('main');
    if (!main) return;

    var style = document.createElement('style');
    style.textContent =
        '.ts-hub { display: flex; gap: 4px; border-bottom: 1px solid #e2e8f0; margin-bottom: 16px;' +
        '  overflow-x: auto; }' +
        '.ts-hub a { padding: 9px 14px; font-size: 13.5px; color: #64748b; text-decoration: none;' +
        '  border-bottom: 2px solid transparent; margin-bottom: -1px; white-space: nowrap; }' +
        '.ts-hub a:hover { color: #0f172a; }' +
        '.ts-hub a.on { color: #4338ca; border-bottom-color: #6366f1; font-weight: 700; }';
    document.head.appendChild(style);

    var html = '<nav class="ts-hub" aria-label="Αρχική">' + TABS.map(function (t) {
        var on = t === match ? ' class="on" aria-current="page"' : '';
        return '<a href="' + t.path + '"' + on + '>' + t.label + '</a>';
    }).join('') + '</nav>';
    main.insertAdjacentHTML('afterbegin', html);
})();
