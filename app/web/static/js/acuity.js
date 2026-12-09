(function () {
  const root = document.documentElement;
  const saved = localStorage.getItem("acuity-theme");
  if (saved === "dark" || saved === "light") {
    root.setAttribute("data-theme", saved);
  }

  window.toggleTheme = function () {
    const cur = root.getAttribute("data-theme") === "dark" ? "light" : "dark";
    root.setAttribute("data-theme", cur);
    localStorage.setItem("acuity-theme", cur);
  };

  window.toggleSidebar = function () {
    const sb = document.getElementById("sidebar");
    if (sb) sb.classList.toggle("open");
  };

  window.copyText = function (elementId, btn) {
    const el = document.getElementById(elementId);
    if (!el) return;
    const val = el.value !== undefined ? el.value : el.innerText;
    const onDone = function () {
      if (!btn) return;
      const orig = btn.innerText;
      btn.innerText = "Copied";
      setTimeout(function () { btn.innerText = orig; }, 1200);
    };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(val).then(onDone).catch(function () {
        fallbackCopy(val);
        onDone();
      });
    } else {
      fallbackCopy(val);
      onDone();
    }
  };

  function fallbackCopy(text) {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand("copy"); } catch (e) {}
    document.body.removeChild(ta);
  }

  window.renderBarSvg = function (containerId, items, color) {
    const host = document.getElementById(containerId);
    if (!host) return;
    if (!items || !items.length) {
      host.innerHTML = '<div class="empty-state">No chart data recorded yet.</div>';
      return;
    }
    const maxVal = Math.max(1, ...items.map(function (d) { return Number(d.value) || 0; }));
    let html = '<div style="display:flex;flex-direction:column;gap:8px;padding-top:4px;">';
    items.forEach(function (d) {
      const val = Number(d.value) || 0;
      const pct = Math.round((val / maxVal) * 100);
      const barColor = d.color || color || "#2563EB";
      html += '<div>' +
        '<div style="display:flex;justify-content:space-between;font-size:12px;margin-bottom:2px;">' +
        '<span>' + escapeHtml(String(d.label)) + '</span>' +
        '<strong>' + escapeHtml(String(val)) + '</strong>' +
        '</div>' +
        '<div style="height:9px;background:var(--surface-alt);border:1px solid var(--border);border-radius:999px;overflow:hidden;">' +
        '<div style="height:100%;width:' + pct + '%;background:' + barColor + ';"></div>' +
        '</div></div>';
    });
    html += '</div>';
    host.innerHTML = html;
  };

  function escapeHtml(s) {
    return s.replace(/[&<>"']/g, function (c) {
      return ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c];
    });
  }
})();
