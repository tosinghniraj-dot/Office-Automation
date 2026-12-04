/* Sign-in page: show / hide password. */
(function () {
  var btn = document.getElementById('showPw');
  if (!btn) return;
  btn.addEventListener('click', function () {
    var p = document.getElementById('password'), show = p.type === 'password';
    p.type = show ? 'text' : 'password';
    btn.setAttribute('aria-label', show ? 'Hide password' : 'Show password');
    btn.innerHTML = show ? '<i class="bi bi-eye-slash"></i>' : '<i class="bi bi-eye"></i>';
  });
})();
