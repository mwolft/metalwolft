document.addEventListener("DOMContentLoaded", function () {
  const filters = document.querySelector(".paint-work__filters");
  if (!filters) return;

  filters.querySelectorAll("select").forEach(function (select) {
    select.addEventListener("change", function () {
      filters.requestSubmit();
    });
  });

  const selectAll = document.getElementById("paint-work-select-all");
  if (selectAll) {
    selectAll.addEventListener("click", function () {
      document.querySelectorAll(".paint-work__row input[data-pending]").forEach(function (input) {
        input.value = input.dataset.pending;
      });
    });
  }
});
