(function () {
    'use strict';
    function el(id) { return document.getElementById(id); }
    function esc(v) { return String(v == null ? '' : v).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;'); }
    function msg(t, error) { const b=el('org-team-msg'); if(!b)return; b.textContent=t||''; b.className='text-xs mt-2 '+(error?'text-rose-700':'text-emerald-700'); }
    const ROLE_LABELS = {
        owner: 'owner', bid: 'bid_manager', technical: 'reviewer (technical)',
        commercial: 'reviewer (commercial)', analyst: 'reviewer (analyst)',
        executive: 'observer (executive)', viewer: 'observer (viewer)'
    };
    async function load() {
        const card=el('org-team-card'); const box=el('org-team-list');
        if(!card||!box) return;
        try {
            const data=await tsApi('/api/org/members');
            card.classList.remove('hidden');
            const rows=(data.members||[]).map(function (m) {
                const options=Object.keys(ROLE_LABELS).map(function (role) {
                    return '<option value="'+role+'" '+(role===m.role?'selected':'')+'>'+esc(ROLE_LABELS[role])+'</option>';
                }).join('');
                return '<div class="flex flex-wrap items-center gap-2 border border-slate-200 rounded-lg p-2">'+
                    '<div class="min-w-[180px]"><div class="font-semibold text-slate-800">'+esc(m.email||m.user_id)+'</div>'+
                    '<div class="text-[10px] text-slate-400">'+esc(m.user_id)+'</div></div>'+
                    '<select data-member-role="'+esc(m.user_id)+'" class="border border-slate-300 rounded-lg px-2 py-1 text-xs">'+options+'</select>'+
                    (m.is_self?'<span class="text-[10px] text-slate-400">???</span>':'<button data-member-remove="'+esc(m.user_id)+'" class="text-xs text-rose-600">????????</button>')+
                    '</div>';
            }).join('');
            box.innerHTML = rows || '<span class="text-slate-400">?????? ?????.</span>';
            box.querySelectorAll('[data-member-role]').forEach(function (select) {
                select.addEventListener('change', async function () {
                    try { await tsApi('/api/org/members/'+select.getAttribute('data-member-role'), {method:'PATCH', body:JSON.stringify({role:select.value})}); msg('? ????? ???????????.'); await load(); }
                    catch(e){ msg(e.message||'?????? ?????', true); }
                });
            });
            box.querySelectorAll('[data-member-remove]').forEach(function (button) {
                button.addEventListener('click', async function () {
                    if(!confirm('???????? ??????;')) return;
                    try { await tsApi('/api/org/members/'+button.getAttribute('data-member-remove'), {method:'DELETE'}); msg('?? ????? ??????????.'); await load(); }
                    catch(e){ msg(e.message||'?????? ?????????', true); }
                });
            });
        } catch (e) {
            if (e && e.message && e.message.indexOf('org context') === -1) msg(e.message, true);
            card.classList.add('hidden');
        }
    }
    async function add() {
        const email=(el('org-team-email').value||'').trim(); const role=el('org-team-role').value;
        if(!email) { msg('????? email.', true); return; }
        try { await tsApi('/api/org/members', {method:'POST', body:JSON.stringify({email:email, role:role})}); el('org-team-email').value=''; msg('?? ????? ??????????.'); await load(); }
        catch(e){ msg(e.message||'?????? ?????????', true); }
    }
    document.addEventListener('DOMContentLoaded', function () {
        const b=el('org-team-add'); if(b) b.addEventListener('click', add);
        load();
    });
})();
