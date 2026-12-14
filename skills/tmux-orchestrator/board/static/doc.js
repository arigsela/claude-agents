// A document window: load the file again when it changes, so a report an agent is still writing stays current.
(() => {
  "use strict";
  const path = document.body.dataset.path;
  let stamp = document.body.dataset.stamp;
  if (!path) return;
  const when = document.getElementById("when");
  const kept = when.textContent;
  const key = "board.docScroll:" + path;
  const saved = parseInt(sessionStorage.getItem(key) || "", 10);
  if (saved > 0 && !location.hash) window.scrollTo(0, saved);  // where the reader was before the reload
  sessionStorage.removeItem(key);

  async function check() {
    if (document.visibilityState !== "visible") return;
    let res;
    try {
      res = await fetch("/api/doc/stat?path=" + encodeURIComponent(path), { cache: "no-store" });
    } catch (e) {
      return;  // the board is restarting: keep what is shown
    }
    if (res.status === 404) {
      when.textContent = "file no longer there";
      when.classList.add("gone");
      return;
    }
    if (!res.ok) return;
    const now = (await res.json()).stamp;
    when.textContent = kept;
    when.classList.remove("gone");
    if (now && now !== stamp) {
      stamp = now;
      sessionStorage.setItem(key, String(Math.round(window.scrollY)));
      location.reload();
    }
  }
  setInterval(check, 2000);
  document.addEventListener("visibilitychange", check);
})();
