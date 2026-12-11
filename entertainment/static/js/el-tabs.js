/* Win98 tab strips: [role=tablist][data-tabs] > [role=tab][aria-controls] buttons, each showing
   its [role=tabpanel] and hiding the others. Arrow keys, Home and End move between tabs.
   Used by the profile (Top rated) and statistics (people, IMDb, keywords) pages.
   Styles: .el-tabs / .el-tab / .el-tab-panel in static/css/el/components.css. */
(() => {
  'use strict';

  // Tabs: [role=tablist][data-tabs] > [role=tab][aria-controls]
  document.querySelectorAll('[role=tablist][data-tabs]').forEach((list) => {
    const tabs = [...list.querySelectorAll('[role=tab]')];
    const pick = (tab, focus) => {
      tabs.forEach((t) => {
        const on = t === tab;
        t.setAttribute('aria-selected', on);
        t.tabIndex = on ? 0 : -1;
        document.getElementById(t.getAttribute('aria-controls')).hidden = !on;
      });
      if (focus) tab.focus();
    };
    tabs.forEach((t, i) => {
      t.addEventListener('click', () => pick(t));
      t.addEventListener('keydown', (e) => {
        const to = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: tabs.length - 1 }[e.key];
        if (to === undefined) return;
        e.preventDefault();
        pick(tabs[(to + tabs.length) % tabs.length], true);
      });
    });
  });
})();
