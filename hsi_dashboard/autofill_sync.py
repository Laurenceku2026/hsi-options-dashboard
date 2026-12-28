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
document for autofilled inputs and replays the value through the prototype's
native setter and a bubbling ``input`` event. React's ``updateValueIfChanged``
then sees the difference and fires onChange, which is what Streamlit needs.

Two cases the first version missed
----------------------------------
* React's ``_valueTracker`` can already hold the autofilled value while the
  Streamlit backend still has ``""`` (the browser fires a ``change`` event,
  or React reads the DOM value on mount). Comparing tracker vs DOM is not
  enough: for a genuinely autofilled field we reset the tracker and replay
  anyway, so React reports a change.
* ``st.rerun()`` rebuilds this iframe, so an element-level ``WeakSet`` living
  inside the iframe plus a 2s global throttle could permanently skip the
  password field if the first replay happened on the username field. The
  replay ledger therefore lives on the parent window as a ``WeakMap`` keyed by
  element, and records the value + attempt count.

Safety
------
Each (element, value) pair is replayed at most 3 times, >=600ms apart, with a
250ms global throttle, so a failure can never turn into a rerun storm.
``HSI_DISABLE_AUTOFILL_SYNC`` turns the bridge off entirely. Even if the
bridge misses, the login forms do one automatic retry after the widget state
catches up (see ``account_ui`` / ``admin_ui``).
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
  var KEY = '__hsiAutofillSynced';
  if (!p[KEY]) p[KEY] = new WeakMap();
  var synced = p[KEY];              // element -> {v: value, n: attempts, t: ms}
  var LAST = '__hsiAutofillSyncAt';
  var MAX = 3;

  function autofilled(el) {
    try { return el.matches(':-webkit-autofill'); } catch (e) { return false; }
  }
  function sync(el) {
    if (!el || !el.value) return;
    var v = el.value;
    var now = Date.now();
    var rec = synced.get(el);
    if (rec && rec.v === v && (rec.n >= MAX || now - rec.t < 600)) return;
    if (p[LAST] && now - p[LAST] < 250) return;   // gentle global throttle
    var tracker = el._valueTracker;
    var stale = tracker ? (tracker.getValue() !== v) : autofilled(el);
    var isAutofill = autofilled(el);
    if (!stale && !isAutofill) {
      // Ordinary typing already reached React; nothing to replay.
      synced.set(el, { v: v, n: MAX, t: now });
      return;
    }
    p[LAST] = now;
    synced.set(el, { v: v, n: (rec && rec.v === v ? rec.n : 0) + 1, t: now });
    try {
      // If React's tracker already equals the DOM value, make it report the
      // change without ever clearing what the user sees in the box.
      if (!stale && tracker && tracker.setValue) tracker.setValue('');
      desc.set.call(el, v);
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
