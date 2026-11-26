(function () {
  'use strict';
  const body = document.body;
  const sidebar = document.getElementById('client-sidebar');
  if (!sidebar) return;
  const mobileToggle = document.getElementById('mobile-nav-toggle');
  const collapseToggle = document.getElementById('sidebar-collapse');
  const scrim = document.getElementById('nav-scrim');
  const items = Array.from(sidebar.querySelectorAll('[data-nav-item]'));
  const desktop = () => matchMedia('(min-width: 761px)').matches;
  const desktopHover = () => matchMedia('(min-width: 761px) and (hover: hover) and (pointer: fine)').matches;
  let openItem = null;
  let hoverCloseTimer = 0;

  function closeFlyout(returnFocus) {
    if (!openItem) return;
    const trigger = openItem.querySelector('.nav-main');
    openItem.classList.remove('open');
    trigger.setAttribute('aria-expanded', 'false');
    openItem = null;
    body.classList.remove('flyout-open');
    if (returnFocus) trigger.focus();
  }
  function placeFlyout(item) {
    const flyout = item.querySelector('.nav-flyout');
    flyout.style.removeProperty('top'); flyout.style.removeProperty('left'); flyout.style.removeProperty('right');
    if (!desktop()) return;
    const triggerBox = item.querySelector('.nav-main').getBoundingClientRect();
    const sidebarBox = sidebar.getBoundingClientRect();
    const margin = 12;
    const available = innerHeight - margin * 2;
    flyout.style.maxHeight = available + 'px';
    const height = Math.min(flyout.scrollHeight, available);
    flyout.style.top = Math.max(margin, Math.min(triggerBox.top, innerHeight - height - margin)) + 'px';
    if (document.documentElement.dir === 'rtl') flyout.style.right = (innerWidth - sidebarBox.left) + 'px';
    else flyout.style.left = sidebarBox.right + 'px';
  }
  function openFlyout(item) {
    clearTimeout(hoverCloseTimer);
    if (openItem && openItem !== item) closeFlyout(false);
    openItem = item; item.classList.add('open');
    item.querySelector('.nav-main').setAttribute('aria-expanded', 'true');
    body.classList.add('flyout-open'); placeFlyout(item);
  }
  items.forEach((item) => {
    const trigger = item.querySelector('.nav-main');
    const links = Array.from(item.querySelectorAll('.nav-flyout a'));
    trigger.addEventListener('click', () => {
      if (desktopHover()) openFlyout(item);
      else if (item === openItem) closeFlyout(false);
      else openFlyout(item);
    });
    item.addEventListener('pointerenter', () => {
      if (desktopHover()) openFlyout(item);
    });
    item.addEventListener('pointerleave', () => {
      if (!desktopHover()) return;
      clearTimeout(hoverCloseTimer);
      hoverCloseTimer = setTimeout(() => {
        if (openItem === item && !item.matches(':hover')) closeFlyout(false);
      }, 90);
    });
    trigger.addEventListener('keydown', (event) => {
      if (event.key === 'ArrowRight' || event.key === 'ArrowDown') { event.preventDefault(); openFlyout(item); if (links[0]) links[0].focus(); }
    });
    links.forEach((link, index) => link.addEventListener('keydown', (event) => {
      if (event.key === 'ArrowDown') { event.preventDefault(); links[(index + 1) % links.length].focus(); }
      if (event.key === 'ArrowUp') { event.preventDefault(); links[(index - 1 + links.length) % links.length].focus(); }
      if (event.key === 'ArrowLeft') { event.preventDefault(); closeFlyout(true); }
    }));
  });
  function closeMobile() {
    body.classList.remove('nav-open');
    if (mobileToggle) mobileToggle.setAttribute('aria-expanded', 'false');
    closeFlyout(false);
  }
  if (mobileToggle) mobileToggle.addEventListener('click', () => {
    const opening = !body.classList.contains('nav-open');
    body.classList.toggle('nav-open', opening); mobileToggle.setAttribute('aria-expanded', String(opening));
  });
  if (scrim) scrim.addEventListener('click', closeMobile);
  sidebar.querySelectorAll('a').forEach((link) => link.addEventListener('click', () => { closeFlyout(false); if (!desktop()) closeMobile(); }));
  if (collapseToggle) collapseToggle.addEventListener('click', () => {
    const collapsed = !body.classList.contains('nav-collapsed');
    body.classList.toggle('nav-collapsed', collapsed);
    collapseToggle.setAttribute('aria-expanded', String(!collapsed));
    collapseToggle.setAttribute('aria-label', collapsed ? 'Expand sidebar' : 'Collapse sidebar');
    collapseToggle.firstElementChild.textContent = collapsed ? '»' : '«';
    try { localStorage.setItem('kaanixNavCollapsed', collapsed ? '1' : '0'); } catch (_) {}
    if (openItem) placeFlyout(openItem);
  });
  try {
    if (desktop() && localStorage.getItem('kaanixNavCollapsed') === '1') {
      body.classList.add('nav-collapsed'); collapseToggle.setAttribute('aria-expanded', 'false');
      collapseToggle.setAttribute('aria-label', 'Expand sidebar'); collapseToggle.firstElementChild.textContent = '»';
    }
  } catch (_) {}
  document.addEventListener('click', (event) => { if (openItem && !openItem.contains(event.target)) closeFlyout(false); });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') {
      if (body.classList.contains('nav-open')) { closeMobile(); if (mobileToggle) mobileToggle.focus(); }
      else closeFlyout(true);
    }
  });
  addEventListener('resize', () => { closeFlyout(false); if (desktop()) closeMobile(); });
})();
