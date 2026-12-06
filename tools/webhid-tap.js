// webhid-tap.js: record every WebHID report a page exchanges with a device.
// Paste it into the DevTools console of a vendor web configurator (or inject it),
// then use the page normally. window.__tap.dump() returns the log as JSON,
// window.__tap.mark("label") brackets the next action for usb-rea.
(() => {
  if (window.__tap) return "already installed";
  const log = [], marks = [], hooked = new WeakSet();
  const now = () => (performance.timeOrigin + performance.now()) / 1000;
  const hex = (buf) => Array.from(new Uint8Array(buf.buffer ? buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength) : buf))
    .map((b) => b.toString(16).padStart(2, "0")).join("");
  const who = (d) => ({ vid: d.vendorId, pid: d.productId });

  function listen(dev) {
    if (hooked.has(dev)) return;
    hooked.add(dev);
    dev.addEventListener("inputreport", (e) =>
      log.push({ t: now(), dir: "in", kind: "input", id: e.reportId, data: hex(e.data), ...who(dev) }));
  }
  const P = HIDDevice.prototype;
  const wrap = (name, dir, kind, after) => {
    const orig = P[name];
    P[name] = async function (id, data) {
      listen(this);
      if (dir === "out") log.push({ t: now(), dir, kind, id, data: hex(data), ...who(this) });
      const r = await orig.apply(this, arguments);
      if (after) after.call(this, id, r);
      return r;
    };
  };
  const origOpen = P.open;
  P.open = async function () { const r = await origOpen.apply(this, arguments); listen(this); return r; };
  wrap("sendReport", "out", "output");
  wrap("sendFeatureReport", "out", "feature");
  wrap("receiveFeatureReport", "get", "feature", function (id, r) {
    log.push({ t: now(), dir: "in", kind: "feature", id, data: hex(r), ...who(this) });
  });
  navigator.hid.getDevices().then((ds) => ds.filter((d) => d.opened).forEach(listen));

  let open = null;
  window.__tap = {
    log, marks,
    mark(label) { if (open) open.end = now(); open = { label, start: now(), end: null }; marks.push(open); return marks.length; },
    stop() { if (open) { open.end = now(); open = null; } },
    dump() { this.stop(); return JSON.stringify({ log, marks }); },
    clear() { log.length = 0; marks.length = 0; open = null; },
  };
  return "webhid tap installed";
})();
