// xwiki — small progressive enhancements; every page works without JavaScript.
(() => {
  // Relative times ("3 min ago"), refreshed every 30 s.
  const rtf = new Intl.RelativeTimeFormat(undefined, { numeric: "auto" });
  const units = [["year", 31557600], ["month", 2629800], ["week", 604800], ["day", 86400], ["hour", 3600], ["minute", 60]];
  const rel = (date) => {
    const s = (date - Date.now()) / 1000;
    if (Math.abs(s) < 45) return "just now";
    const [unit, size] = units.find(([, size]) => Math.abs(s) >= size) || units[units.length - 1];
    return rtf.format(Math.round(s / size), unit);
  };
  const renderTimes = () => document.querySelectorAll("time[data-rel]").forEach((el) => {
    const d = new Date(el.getAttribute("datetime"));
    if (!isNaN(d)) el.textContent = rel(d);
  });
  renderTimes();
  setInterval(renderTimes, 30000);

  // Filters submit themselves; the search box waits for a pause in typing.
  document.querySelectorAll("form[data-autosubmit]").forEach((form) => {
    let timer;
    const submit = () => {
      [...form.elements].forEach((el) => { if (el.name && !el.value && el.type !== "radio") el.disabled = true; });
      form.submit();
    };
    form.addEventListener("change", (e) => { if (e.target.type !== "search") submit(); });
    form.addEventListener("input", (e) => {
      if (e.target.type === "search") { clearTimeout(timer); timer = setTimeout(submit, 450); }
    });
    form.addEventListener("submit", (e) => { e.preventDefault(); submit(); });
  });

  // Confirm destructive actions.
  document.querySelectorAll("form[data-confirm]").forEach((form) => {
    form.addEventListener("submit", (e) => { if (!confirm(form.dataset.confirm)) e.preventDefault(); });
  });

  // Toasts dismiss on click or after 5 s.
  document.querySelectorAll(".toast").forEach((t) => {
    const close = () => t.remove();
    t.querySelector(".toast-close")?.addEventListener("click", close);
    setTimeout(close, 5000);
  });

  // Close the account menu when clicking elsewhere.
  document.addEventListener("click", (e) => {
    document.querySelectorAll("details.menu[open]").forEach((m) => { if (!m.contains(e.target)) m.open = false; });
  });
})();
