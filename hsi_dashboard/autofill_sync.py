"""Bridge browser password-manager autofill into Streamlit widget state.

Why this exists
---------------
Chromium / Edge password managers write a saved credential straight into the
DOM ``input.value``. Streamlit's ``st.text_input`` is a React *controlled*
component, so this external write fires no ``input``/``change`` event and the
widget value that the Python backend reads on the next rerun stays empty.
The user sees a correct password in the box, sign-in fails, and deleting one
character then typing it back works -- because that produces a real input
event and finally synchronises React's state.

The fix is a zero-size same-origin component iframe (the same mechanism
``auth._write_cookie`` already uses successfully) that watches the parent
document for inputs whose React value tracker is out of sync with the DOM
value, then replays the value through the prototype's native setter and a
bubbling ``input`` event. React's ``updateValueIfChanged`` then sees the
difference and fires onChange, which is what Streamlit needs.

Safety (important)
------------------
An earlier attempt replayed up to 3 times and even reset React's tracker for
``:-webkit-autofill`` fields. That broke *manual* typing: Edge keeps the
autofill pseudo-class on an edited field, so every keystroke triggered a
synthetic input event and a Streamlit rerun, corrupting the password. This
version is deliberately conservative:

* A parent-window ``WeakSet`` records elements that received a **trusted**
  (real keyboard / paste) input event. Those elements are never replayed.
  Autofill is silent, so an autofilled element is never in that set.
* No tracker manipulation, no forced replay when React already agrees with
  the DOM: one replay per element per iframe, plus a **per-element** replay
  log on the parent window (at most 2, >=300ms apart). The throttle must be
  per element: the reset-password dialog has two password fields, and a
  global throttle used to sync only the first one, so the backend saw
  ``new != new2`` and reported "passwords do not match".
* ``HSI_DISABLE_AUTOFILL_SYNC`` turns the bridge off entirely.

The Python side (``account_ui`` / ``admin_ui``) covers the remaining race:
if the click still arrives before the widget value, it waits and retries the
sign-in once automatically.
"""
from __future__ import annotations

import os

_SYNC_JS = """<script>
(function () {
  var p, d;
  try { p = window.parent; d = p.document; } catch (e) { return; }
  var desc = Object.getOwnPropertyDescriptor(p.HTMLInputElement.prototype, 'value');
  if (!desc || !desc.set) return;
  var Ev = p.Event;
  var done = new WeakSet();
  var LOG = '__hsiAutofillReplayLog';
  var TYPED = '__hsiAutofillTypedElements';
  if (!p[TYPED]) p[TYPED] = new WeakSet();
  if (!p[LOG]) p[LOG] = new WeakMap();
  var typed = p[TYPED];
  var log = p[LOG];

  // One capture-phase listener: real user input marks that element as
  // off-limits. Synthetic events dispatched below have isTrusted=false.
  if (!p.__hsiAutofillListener) {
    p.__hsiAutofillListener = 1;
    try {
      d.addEventListener('input', function (e) {
        if (e && e.isTrusted && e.target) typed.add(e.target);
      }, true);
      d.addEventListener('keydown', function (e) {
        if (e && e.isTrusted && e.target) typed.add(e.target);
      }, true);
    } catch (e) {}
  }

  function autofilled(el) {
    try { return el.matches(':-webkit-autofill'); } catch (e) { return false; }
  }
  function sync(el) {
    if (!el || !el.value || done.has(el) || typed.has(el)) return;
    var tracker = el._valueTracker;
    var stale = tracker ? (tracker.getValue() !== el.value) : autofilled(el);
    if (!stale) return;
    var now = Date.now();
    // Per-element, not global: several password fields can appear in one
    // screen (login + confirm, reset + confirm). A global throttle would
    // starve every field after the first one.
    var rec = log.get(el);
    if (rec && (rec.n >= 2 || now - rec.t < 300)) return;
    done.add(el);                                   // one shot per element
    log.set(el, { t: now, n: rec ? rec.n + 1 : 1 });
    try {
      // The prototype setter bypasses React's instance-level value tracker,
      // so dispatching 'input' makes React report a real change (onChange).
      desc.set.call(el, el.value);
      el.dispatchEvent(new Ev('input', { bubbles: true }));
    } catch (e) {}
  }
  function scan() {
    try {
      var nodes = d.querySelectorAll(
        'input[type="password"], input[autocomplete="username"],' +
        ' input[autocomplete="current-password"],' +
        ' input[aria-label*="密碼"], input[aria-label*="Password"]'
      );
      for (var i = 0; i < nodes.length; i++) sync(nodes[i]);
    } catch (e) {}
  }
  scan();
  // Timer belongs to this iframe, so it disappears with the iframe on rerun.
  setInterval(scan, 200);
})();
</script>"""


def render_autofill_sync() -> None:
    """Render the sync bridge once per full app rerun (covers every form)."""
    if os.environ.get("HSI_DISABLE_AUTOFILL_SYNC"):
        return
    try:
        from streamlit.components.v1 import html as components_html
    except Exception:
        return
    try:
        components_html(_SYNC_JS, height=0, width=0)
    except Exception:
        pass
