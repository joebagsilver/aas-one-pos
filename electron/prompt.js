'use strict';
(async () => {
  const { message, defaultValue } = await window.aasPrompt.init();
  const val = document.getElementById('val');
  document.getElementById('msg').textContent = message;
  val.value = defaultValue;
  val.select();
  document.getElementById('f').onsubmit = (ev) => { ev.preventDefault(); window.aasPrompt.done(val.value); };
  document.getElementById('cancel').onclick = () => window.aasPrompt.done(null);
  document.addEventListener('keydown', (ev) => { if (ev.key === 'Escape') window.aasPrompt.done(null); });
})();
