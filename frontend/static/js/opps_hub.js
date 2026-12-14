/* Opportunity hub tabs — Pipeline | Προτεινόμενα | Όλοι οι διαγωνισμοί.

   Εφαρμόζει την ενοποίηση που ζητά η νέα IA: το sidebar δείχνει ΕΝΑΝ
   προορισμό (Opportunities), εδώ όμως μένουν όλες οι όψεις προσβάσιμες —
   χωρίς απώλεια λειτουργίας ή deep links. */
(function () {
    'use strict';
    var TABS = [
        { path: '/cases', label: 'Cases' },
        { path: '/opportunities', label: 'Pipeline' },
        { path: '/matches', label: 'Προτεινόμενα' },
        { path: '/tenders', label: 'Όλοι οι διαγωνισμοί' }
    ];
    var path = location.pathname.replace(/\/+$/, '') || '/';
    var match = null;
    TABS.forEach(function (t) { if (t.path === path) match = t; });
    if (!match) return;
    var main = document.querySelector('main');
    if (!main) return;

    var style = document.createElement('style');
    style.textContent =
        '.ts-hub { display: flex; gap: 4px; border-bottom: 1px solid #e2e8f0; margin-bottom: 16px; }' +
        '.ts-hub a { padding: 9px 14px; font-size: 13.5px; color: #64748b; text-decoration: none;' +
        '  border-bottom: 2px solid transparent; margin-bottom: -1px; }' +
        '.ts-hub a:hover { color: #0f172a; }' +
        '.ts-hub a.on { color: #4338ca; border-bottom-color: #6366f1; font-weight: 700; }';
    document.head.appendChild(style);

    var html = '<nav class="ts-hub" aria-label="Opportunities">' + TABS.map(function (t) {
        var on = t === match ? ' class="on" aria-current="page"' : '';
        return '<a href="' + t.path + '"' + on + '>' + t.label + '</a>';
    }).join('') + '</nav>';
    main.insertAdjacentHTML('afterbegin', html);
})();
