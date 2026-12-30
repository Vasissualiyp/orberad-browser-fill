/* Runs in every frame before the page's own scripts, in the helper's world. While the lock is on,
   no submit event reaches the page. Only the server takes the lock off. */
(function () {
  'use strict';
  if (window.__orberadLock) {
    window.__orberadLock.on = true;
    return;
  }
  const lock = { on: true };
  window.__orberadLock = lock;
  window.addEventListener(
    'submit',
    (event) => {
      if (!lock.on) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      try {
        window.__orberadBlocked('submit');
      } catch (err) {
        console.debug('the lock could not report', err);
      }
    },
    true,
  );
})();
