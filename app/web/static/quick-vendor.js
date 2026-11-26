(function () {
  var button = document.getElementById("quick-vendor-save");
  var form = document.getElementById("quick-vendor-form");
  var modal = document.getElementById("quick-vendor-modal");
  var input = document.getElementById("purchase-vendor-search");
  if (!button || !form || !modal || !input) return;

  function selectVendor(item) {
    var hidden = input.parentElement.querySelector('[name="vendor_global_id"]');
    input.value = item.name;
    input.defaultValue = item.name;
    hidden.value = item.id;
    hidden.defaultValue = item.id;
    input.parentElement.querySelector(".lookup-results").innerHTML = "";
  }

  input.parentElement.querySelector(".lookup-results").addEventListener("mousedown", function (event) {
    var resultButton = event.target.closest("button");
    var resultName = resultButton && resultButton.querySelector("b");
    if (!resultName) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    var name = resultName.textContent;
    window.setTimeout(function () {
      fetch(input.dataset.url + "?q=" + encodeURIComponent(name))
        .then(function (response) { return response.json(); })
        .then(function (data) {
          var match = data.items.find(function (item) { return item.name === name; });
          if (match) selectVendor(match);
        });
    }, 0);
  }, true);

  button.addEventListener("click", function (event) {
    event.preventDefault();
    event.stopImmediatePropagation();
    if (!form.reportValidity()) return;
    var error = document.getElementById("quick-vendor-error");
    form.elements.branch_id.value = document.getElementById("purchase-form").elements.branch_id.value;
    error.hidden = true;
    button.disabled = true;
    fetch("/api/purchases/vendors/quick-add", {
      method: "POST",
      headers: { "X-CSRF-Token": window.kaanixCsrf },
      body: new FormData(form),
    })
      .then(function (response) {
        return response.json().then(function (data) {
          if (!response.ok) throw Error(data.error || "Unable to create vendor");
          return data;
        });
      })
      .then(function (data) {
        selectVendor(data.item);
        modal.hidden = true;
      })
      .catch(function (failure) {
        error.textContent = failure.message;
        error.hidden = false;
      })
      .finally(function () {
        button.disabled = false;
      });
  });
})();
