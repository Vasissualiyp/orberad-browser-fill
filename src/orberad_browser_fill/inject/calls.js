/* Runs in the page's own world and in every worker, before their first script. A call set up by a
   page passes no request interception, so a page has none: the constructors are taken away. */
for (const name of ['WebTransport', 'RTCPeerConnection', 'webkitRTCPeerConnection']) {
  delete globalThis[name];
  // a worker gets some of its constructors only after this script: their names are held for good
  if (typeof document === 'undefined')
    Object.defineProperty(globalThis, name, { value: undefined });
}
