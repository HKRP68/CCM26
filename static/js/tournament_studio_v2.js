/* Progressive enhancement only. All forms keep their existing POST endpoints. */
(() => {
  'use strict';
  const workspace = document.querySelector('[data-studio-workspace]');
  if (!workspace) return;
  const panels = [...workspace.querySelectorAll('[data-studio-panel]')];
  const links = [...workspace.querySelectorAll('[data-studio-link], .studio-library-nav a')];
  const getHash = () => { try { return decodeURIComponent(location.hash.slice(1)); } catch (_) { return ''; } };
  const defaultPanel = workspace.dataset.studioDefault || (panels.find(p => p.id === 'settings') || panels[0])?.id;
  // Restore the section after a successful same-page POST redirect, once.
  const resumeKey = 'cmu-studio-return:' + location.pathname;
  let resume = '';
  try {
    resume = sessionStorage.getItem(resumeKey) || '';
    sessionStorage.removeItem(resumeKey);
  } catch (_) { /* storage may be disabled */ }
  function showPanel() {
    if (!panels.length) return;
    const hash = getHash() || resume;
    resume = '';
    const target = hash && document.getElementById(hash);
    const chosen = target?.closest('[data-studio-panel]') || panels.find(p => p.id === defaultPanel) || panels[0];
    for (const p of panels) p.hidden = p !== chosen;
    for (const link of links) {
      if (link.hash === '#' + chosen.id) link.setAttribute('aria-current','page'); else link.removeAttribute('aria-current');
    }
    if (target && target !== chosen && chosen.contains(target)) requestAnimationFrame(() => target.scrollIntoView({block:'start'}));
    if (hash && !getHash() && target && chosen) history.replaceState(null, '', '#' + encodeURIComponent(hash));
  }
  showPanel(); window.addEventListener('hashchange', showPanel);
  const mobile = workspace.querySelector('.studio-mobile-menu');
  if (mobile && matchMedia('(max-width:900px)').matches) mobile.open = false;
  const dialog = workspace.querySelector('[data-studio-command]');
  const commandOpen = workspace.querySelector('[data-studio-command-open]');
  if (dialog && commandOpen && typeof dialog.showModal === 'function') {
    commandOpen.hidden = false;
    const search = dialog.querySelector('[data-studio-command-search]');
    const results = dialog.querySelector('[data-studio-command-results]');
    const nav = [...workspace.querySelectorAll('.studio-nav-link')];
    const render = () => {
      results.replaceChildren();
      for (const link of nav.filter(l => l.textContent.toLowerCase().includes(search.value.trim().toLowerCase()))) {
        const a = link.cloneNode(true); a.removeAttribute('aria-current'); a.addEventListener('click', () => dialog.close()); results.append(a);
      }
    };
    const open = () => { if (!dialog.open) { search.value=''; render(); dialog.showModal(); search.focus(); } };
    commandOpen.addEventListener('click',open); search.addEventListener('input',render);
    search.addEventListener('keydown', e => { if (e.key==='Enter' && results.firstElementChild) { e.preventDefault(); results.firstElementChild.click(); } });
    document.addEventListener('keydown', e => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase()==='k') { e.preventDefault(); open(); } });
  }
  const fixtureSearch = workspace.querySelector('[data-studio-fixture-search]');
  const fixtureStatus = workspace.querySelector('[data-studio-fixture-status]');
  const fixtureCount = workspace.querySelector('[data-studio-fixture-count]');
  const fixtures = [...workspace.querySelectorAll('[data-studio-fixture]')];
  function filterFixtures() {
    const q = fixtureSearch?.value.trim().toLowerCase() || '', status = fixtureStatus?.value || '';
    let count = 0;
    for (const fx of fixtures) { fx.hidden = !(fx.dataset.search.toLowerCase().includes(q) && (!status || fx.dataset.status===status)); if (!fx.hidden) count++; }
    if (fixtureCount) fixtureCount.textContent = count + ' of ' + fixtures.length + ' league fixtures';
  }
  fixtureSearch?.addEventListener('input',filterFixtures); fixtureStatus?.addEventListener('change',filterFixtures); filterFixtures();
  const teamSearch = workspace.querySelector('[data-studio-team-search]');
  teamSearch?.addEventListener('input', () => { for (const team of workspace.querySelectorAll('[data-studio-team]')) team.hidden = !team.dataset.studioTeam.toLowerCase().includes(teamSearch.value.trim().toLowerCase()); });
  const form = workspace.querySelector('#createForm');
  if (form) {
    const steps = [...form.querySelectorAll('[data-wizard-step]')], controls = form.querySelector('[data-wizard-controls]'), nav = form.querySelector('[data-wizard-nav]');
    if (steps.length && controls && nav) {
      let index=0;
      const back=controls.querySelector('[data-wizard-prev]'), next=controls.querySelector('[data-wizard-next]');
      function renderStep(i) {
        index=i; steps.forEach((s,j)=>s.hidden=j!==i); back.disabled=i===0; next.hidden=i===steps.length-1;
        nav.querySelector('[data-wizard-step-label]').textContent='Step '+(i+1)+' of '+steps.length;
        nav.querySelector('progress').value=i+1;
        if(i===steps.length-1) {
          const name=form.elements.namedItem('name')?.value || 'Untitled';
          const selected=form.querySelectorAll('[name=team_ids]:checked').length;
          const format=form.querySelector('[name=tf]:checked')?.value || '';
          form.querySelector('[data-wizard-review]').textContent=name+' · '+selected+' franchises · '+format.replaceAll('_',' ')+' · '+form.elements.namedItem('overs').value+' overs';
        }
      }
      function advance() {
        for(const input of steps[index].querySelectorAll('input,select,textarea')) {
          if(input.willValidate && !input.checkValidity()) { input.reportValidity(); return; }
        }
        if(index===1 && form.querySelectorAll('[name=team_ids]:checked').length<2) { alert('Select at least two franchises.'); return; }
        if(index<steps.length-1) renderStep(index+1);
      }
      nav.hidden=false; controls.hidden=false; renderStep(0);
      back.addEventListener('click',()=>renderStep(Math.max(0,index-1)));next.addEventListener('click',advance);
      form.addEventListener('submit',e=>{if(index!==steps.length-1){e.preventDefault();advance();}});
      form.addEventListener('invalid',e=>{ const step=e.target.closest('[data-wizard-step]'); if(step) renderStep(steps.indexOf(step)); },true);
    }
  }
  workspace.addEventListener('invalid',e=>{let p=e.target.parentElement;while(p&&p!==workspace){if(p.tagName==='DETAILS')p.open=true;p=p.parentElement;}},true);
  // Warn only for edited text/select fields. Immediate-submit controls clear on submit.
  const dirtyForms = new Set();
  workspace.addEventListener('input', e => {
    const field = e.target;
    if (field.form && !field.closest('[data-studio-command]') && !/\.submit\s*\(/.test(field.getAttribute('onchange') || '')) dirtyForms.add(field.form);
  });
  workspace.addEventListener('reset', e => dirtyForms.delete(e.target));
  workspace.addEventListener('submit', e => {
    if (e.defaultPrevented) return;
    dirtyForms.delete(e.target);
    const section = e.target.closest('[data-studio-panel]');
    if (section && e.target.method.toLowerCase() === 'post') {
      try { sessionStorage.setItem(resumeKey, section.id); } catch (_) {}
    }
  });
  window.addEventListener('beforeunload',e=>{if(dirtyForms.size){e.preventDefault();e.returnValue='';}});
})();
