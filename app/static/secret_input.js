// Credential fields are text fields drawn as dots (see input.secret in style.css): a real
// password field makes browsers offer to generate and save a password. A browser that can't
// draw the dots gets a password field instead.
const SECRET_INPUT_TYPE = CSS.supports('-webkit-text-security', 'disc') ? 'text' : 'password';
const SECRET_INPUT_ATTRS = 'type="' + SECRET_INPUT_TYPE + '" class="secret" autocomplete="off" ' +
  'spellcheck="false" autocapitalize="off" autocorrect="off" data-1p-ignore data-lpignore="true"';
document.querySelectorAll('input.secret').forEach(i => { i.type = SECRET_INPUT_TYPE; });

// Say up front which keys a run is still waiting for. A warning, not a block: some models
// only need their key in certain modes.
(function () {
  const box = document.getElementById('keyWarning');
  if (!box) return;
  const needed = [...document.querySelectorAll('input.secret[data-needed]')];
  function check() {
    const empty = needed.filter(i => !i.value.trim());
    needed.forEach(i => i.classList.toggle('missing', empty.includes(i)));
    box.hidden = !empty.length;
    box.textContent = '⚠ Not entered yet: ' + empty.map(i => i.dataset.needed).join(', ') +
      '. Paste it above before running, unless this run does not need it.';
  }
  needed.forEach(i => i.addEventListener('input', check));
  window.addEventListener('pageshow', check);
  check();
})();
