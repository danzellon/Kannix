(function () {
  'use strict';

  function wire(root) {
    root.querySelectorAll('[data-kaanix-autocomplete]').forEach(function (input) {
      if (input.dataset.autocompleteWired) return;
      input.dataset.autocompleteWired = '1';

      var hidden = document.getElementById(input.dataset.hiddenId);
      var results = document.getElementById(input.dataset.resultsId);
      var status = document.getElementById(input.dataset.statusId);
      var warehouse = input.dataset.warehouseId ? document.getElementById(input.dataset.warehouseId) : null;
      var timer = null;
      var controller = null;
      var requestNumber = 0;

      function clearSelection() {
        hidden.value = '';
        status.textContent = input.dataset.prompt || 'Select a result from the list.';
      }

      function closeResults() {
        results.replaceChildren();
        results.hidden = true;
      }

      function showMessage(message, className) {
        results.replaceChildren();
        var messageRow = document.createElement('div');
        messageRow.className = className || 'lookup-message';
        messageRow.textContent = message;
        results.appendChild(messageRow);
        results.hidden = false;
      }

      function render(items, sequence) {
        if (sequence !== requestNumber) return;
        results.replaceChildren();
        if (!items.length) {
          showMessage('No matching results found.');
          return;
        }
        items.forEach(function (item) {
          var button = document.createElement('button');
          button.type = 'button';
          button.className = 'lookup-result';
          var name = document.createElement('b');
          var detail = document.createElement('small');
          name.textContent = item.name;
          detail.textContent = item.detail || '';
          button.append(name, detail);
          button.addEventListener('mousedown', function (event) {
            event.preventDefault();
            hidden.value = String(item.id || item.global_id || '');
            input.value = item.name;
            status.textContent = item.name + (item.detail ? ' · ' + item.detail : '') + ' selected.';
            closeResults();
            input.dispatchEvent(new CustomEvent('kaanix:selected', {detail: item}));
          });
          results.appendChild(button);
        });
        results.hidden = false;
      }

      function searchNow() {
        window.clearTimeout(timer);
        if (controller) controller.abort();
        var query = input.value.trim();
        if (query.length < Number(input.dataset.minLength || 2)) {
          closeResults();
          return;
        }
        var sequence = ++requestNumber;
        controller = new AbortController();
        var url = new URL(input.dataset.lookupUrl, window.location.origin);
        url.searchParams.set('q', query);
        if (warehouse) url.searchParams.set('warehouse_id', warehouse.value);
        showMessage('Searching…', 'lookup-message loading');
        fetch(url.toString(), {
          credentials: 'same-origin',
          cache: 'no-store',
          headers: {'Accept': 'application/json'},
          signal: controller.signal
        }).then(function (response) {
          if (!response.ok) throw new Error('Lookup failed (' + response.status + ')');
          return response.json();
        }).then(function (data) {
          render(Array.isArray(data.items) ? data.items : [], sequence);
        }).catch(function (error) {
          if (error.name !== 'AbortError' && sequence === requestNumber) {
            showMessage('Search is temporarily unavailable. Please try again.', 'lookup-message error');
          }
        });
      }

      function queueSearch() {
        window.clearTimeout(timer);
        timer = window.setTimeout(searchNow, Number(input.dataset.delay || 160));
      }

      input.addEventListener('input', function () {
        clearSelection();
        queueSearch();
      });
      input.addEventListener('keydown', function (event) {
        if (event.key === 'Enter') {
          event.preventDefault();
          if (results.firstElementChild && results.firstElementChild.tagName === 'BUTTON') {
            results.firstElementChild.dispatchEvent(new MouseEvent('mousedown', {bubbles: true}));
          } else {
            searchNow();
          }
        } else if (event.key === 'Escape') {
          closeResults();
        } else if (event.key === 'ArrowDown' && results.querySelector('button')) {
          event.preventDefault();
          results.querySelector('button').focus();
        }
      });
      if (warehouse) warehouse.addEventListener('change', function () {
        clearSelection();
        queueSearch();
      });
      input.form.addEventListener('submit', function (event) {
        if (!hidden.value) {
          event.preventDefault();
          status.textContent = input.dataset.invalidMessage || 'Select a result from the search list before continuing.';
          input.focus();
        }
      });
      closeResults();
    });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', function () { wire(document); });
  else wire(document);
})();
