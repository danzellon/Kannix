/* Adds a printer icon to every Print button/link and a download icon to every
   CSV / Excel button/link. Also makes "Print all" links (…format=print) open the
   browser print dialog in place, via a hidden iframe, instead of navigating away. */
(function () {
  var SVG = 'xmlns="http://www.w3.org/2000/svg" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"';
  var ICONS = {
    print: '<svg ' + SVG + '><path d="M6 9V2h12v7"/><path d="M6 18H4a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2"/><rect x="6" y="14" width="12" height="8"/></svg>',
    download: '<svg ' + SVG + '><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="M7 10l5 5 5-5"/><path d="M12 15V3"/></svg>'
  };

  function kindOf(el) {
    var text = (el.textContent || '').trim().toLowerCase();
    if (!text || text.length > 40) return null;
    if (/\bprint\b/.test(text)) return 'print';
    if (/\b(csv|excel|xlsx)\b/.test(text)) return 'download';
    return null;
  }

  function decorate(root) {
    (root || document).querySelectorAll('a, button').forEach(function (el) {
      if (el.dataset.actionIcon || el.querySelector('svg, img')) return;
      var kind = kindOf(el);
      if (!kind) return;
      el.dataset.actionIcon = kind;
      el.classList.add('has-action-icon');
      el.insertAdjacentHTML('afterbegin', ICONS[kind]);
      el.firstElementChild.style.cssText = 'vertical-align:-0.15em;margin-right:6px;flex:none';
    });
  }

  /* "Print all" → load print version in a hidden iframe; that page auto-prints itself. */
  function printInPlace(url) {
    var old = document.getElementById('kaanix-print-frame');
    if (old) old.remove();
    var frame = document.createElement('iframe');
    frame.id = 'kaanix-print-frame';
    frame.setAttribute('aria-hidden', 'true');
    frame.style.cssText = 'position:fixed;right:0;bottom:0;width:0;height:0;border:0;visibility:hidden';
    frame.src = url;
    document.body.appendChild(frame);
  }

  document.addEventListener('click', function (e) {
    var link = e.target.closest && e.target.closest('a[href*="format=print"]');
    if (!link || e.ctrlKey || e.metaKey || e.shiftKey || e.button !== 0) return;
    e.preventDefault();
    printInPlace(link.href);
  });

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', function () { decorate(); });
  else decorate();
})();
