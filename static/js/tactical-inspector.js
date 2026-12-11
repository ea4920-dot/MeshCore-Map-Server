
/* Tactical Workbench inspector: presentation-only state; planner and RF logic unchanged. */
(() => {
  'use strict';
  const sidebar = document.getElementById('plannerSidebar');
  const tabs = Array.from(sidebar.querySelectorAll('[data-inspector-tab]'));
  const panels = Array.from(sidebar.querySelectorAll('[data-inspector-panel]'));
  const setTab = (name, focus = false) => {
    for (const tab of tabs) {
      const active = tab.dataset.inspectorTab === name;
      tab.setAttribute('aria-selected', String(active));
      tab.tabIndex = active ? 0 : -1;
      if (active && focus) tab.focus();
    }
    for (const panel of panels) panel.hidden = panel.dataset.inspectorPanel !== name;
    sidebar.scrollTop = 0;
  };
  tabs.forEach((tab, index) => {
    tab.addEventListener('click', () => setTab(tab.dataset.inspectorTab));
    tab.addEventListener('keydown', (event) => {
      const next = event.key === 'ArrowRight' ? (index + 1) % tabs.length :
        event.key === 'ArrowLeft' ? (index + tabs.length - 1) % tabs.length : -1;
      if (next >= 0) { event.preventDefault(); setTab(tabs[next].dataset.inspectorTab, true); }
    });
  });
  document.getElementById('planButton').addEventListener('click', () => setTab('candidates'));
  document.getElementById('c3PlannerSites').addEventListener('click', event => {
    if (event.target.closest('.c3-site')) setTab('coverage');
  });
  /* A ranked map-pin click also reveals its RF inspection in the inspector. */
  new MutationObserver(() => {
    if (document.getElementById('siteAssessmentMessage').textContent.startsWith('Assessing conditional RF coverage')) setTab('coverage');
  }).observe(document.getElementById('siteAssessmentMessage'), { childList: true, characterData: true, subtree: true });
  const readout = (id, value) => { document.getElementById(id).textContent = value; };
  const update = () => {
    readout('metricSites', String(document.querySelectorAll('#c3PlannerSites .c3-site').length));
    readout('metricGain', document.getElementById('candidateGain').value + ' dBi');
    readout('metricHeight', document.getElementById('maxCandidateHeight').value + ' m');
    readout('metricPaths', String(document.querySelectorAll('#siteBackhaulResults .c3-path').length));
  };
  new MutationObserver(update).observe(document.getElementById('c3PlannerSites'), {childList: true});
  new MutationObserver(update).observe(document.getElementById('siteBackhaulResults'), {childList: true, subtree: true});
  document.getElementById('candidateGain').addEventListener('change', update);
  document.getElementById('maxCandidateHeight').addEventListener('change', update);
  update();
  setTab('parameters');
  /* Leaflet needs an explicit size refresh after a CSS Grid / viewport transition. */
  if ('ResizeObserver' in window) {
    let frame = 0;
    const resize = new ResizeObserver(() => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        if (!document.getElementById('mapView').hidden) map.invalidateSize({pan:false});
        if (!document.getElementById('labView').hidden) window.meshcorePlannerMap.invalidateSize({pan:false});
      });
    });
    resize.observe(document.querySelector('.reception-canvas'));
    resize.observe(document.getElementById('plannerMapPanel'));
  }
})();
