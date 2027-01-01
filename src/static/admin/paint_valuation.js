document.querySelectorAll('.mw-paint-valuation form').forEach((form) => {
  form.addEventListener('submit', (event) => {
    if (form.dataset.submitting === 'true') {
      event.preventDefault();
      return;
    }
    form.dataset.submitting = 'true';
    form.querySelector('button[type="submit"]').disabled = true;
  });
});
