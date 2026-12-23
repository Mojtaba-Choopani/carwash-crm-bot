const reports = [...document.querySelectorAll("[data-wash-status-ms]")].map(block => ({
  remaining: Number(block.dataset.washStatusMs),
  age: block.querySelector("[data-wash-status-age]"),
}));
const started = performance.now();

function refreshVisible() {
  if (!document.hidden) location.reload();
}

function updateReports() {
  const elapsed = performance.now() - started;
  let next = Infinity;
  for (const report of reports) {
    const remaining = report.remaining - elapsed;
    if (remaining <= 0) {
      refreshVisible();
      return;
    }
    const age = 3600000 - remaining;
    report.age.textContent = Math.floor(age / 60000).toLocaleString("fa-IR") + " دقیقه پیش";
    next = Math.min(next, remaining, 60000 - age % 60000);
  }
  if (Number.isFinite(next)) setTimeout(updateReports, next);
}

updateReports();
document.addEventListener("visibilitychange", refreshVisible);
window.addEventListener("pageshow", event => {
  if (event.persisted) refreshVisible();
});
