(function () {
  "use strict";

  var token = document.querySelector('meta[name="admin-csrf-token"]').content;
  if (!token) return;

  document.addEventListener('submit', function (event) {
    var form = event.target;
    if (form.method.toUpperCase() !== 'POST' ||
        !form.action.startsWith(window.location.origin + '/admin/')) return;
    if (!form.querySelector('[name="csrf_token"]')) {
      var input = document.createElement('input');
      input.type = 'hidden';
      input.name = 'csrf_token';
      input.value = token;
      form.appendChild(input);
    }
  }, true);

  jQuery.ajaxPrefilter(function (options, originalOptions, xhr) {
    var url = new URL(options.url, window.location.href);
    if (url.origin === window.location.origin && url.pathname.startsWith('/admin/') &&
        !/^(GET|HEAD|OPTIONS)$/i.test(options.type || 'GET')) {
      xhr.setRequestHeader('X-CSRF-Token', token);
    }
  });
}());
