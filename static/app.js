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

  // Menus and Manage dropdowns: one open at a time, closed by clicking elsewhere or Escape.
  const menus = () => document.querySelectorAll("details.menu[open], details.dd[open]");
  document.addEventListener("click", (e) => {
    menus().forEach((m) => { if (!m.contains(e.target)) m.open = false; });
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") menus().forEach((m) => { m.open = false; m.querySelector("summary")?.focus(); });
  });
  document.querySelectorAll("details.dd").forEach((d) => d.addEventListener("toggle", () => {
    if (!d.open) return;
    d.classList.remove("up");
    const pop = d.querySelector(".menu-pop");
    if (pop && pop.getBoundingClientRect().bottom > window.innerHeight - 8) d.classList.add("up");
  }));

  // Username suggestions from Wikimedia global accounts (fetched through xwiki, never directly).
  document.querySelectorAll("input[data-suggest]").forEach((input, n) => {
    const wrap = document.createElement("div");
    wrap.className = "suggest-wrap";
    input.parentNode.insertBefore(wrap, input);
    wrap.appendChild(input);
    const list = document.createElement("ul");
    list.className = "suggest";
    list.id = "suggest-" + n;
    list.setAttribute("role", "listbox");
    list.hidden = true;
    wrap.appendChild(list);
    input.setAttribute("role", "combobox");
    input.setAttribute("aria-autocomplete", "list");
    input.setAttribute("aria-controls", list.id);
    input.setAttribute("aria-expanded", "false");

    let timer, active = -1, seq = 0, items = [];
    const canon = (v) => { v = v.replace(/[\s_]+/g, " ").trimStart(); return v.charAt(0).toUpperCase() + v.slice(1); };
    const close = () => {
      list.hidden = true; active = -1;
      input.setAttribute("aria-expanded", "false");
      input.removeAttribute("aria-activedescendant");
    };
    const choose = (name) => { input.value = name; close(); input.focus(); };
    const highlight = (i) => {
      const lis = list.querySelectorAll("li[role=option]");
      lis.forEach((li, j) => li.setAttribute("aria-selected", String(j === i)));
      active = i;
      if (lis[i]) { input.setAttribute("aria-activedescendant", lis[i].id); lis[i].scrollIntoView({ block: "nearest" }); }
    };
    const render = (q) => {
      list.replaceChildren();
      if (!items.length) {
        const li = document.createElement("li");
        li.className = "hint";
        li.textContent = "No global account starts with that";
        list.appendChild(li);
      }
      items.forEach((u, i) => {
        const li = document.createElement("li");
        li.setAttribute("role", "option");
        li.id = list.id + "-" + i;
        const name = document.createElement("span");
        const m = document.createElement("mark");
        m.textContent = u.name.slice(0, q.length);
        name.append(m, u.name.slice(q.length));
        li.appendChild(name);
        if (u.locked) {
          const t = document.createElement("span");
          t.className = "locked";
          t.textContent = "Locked";
          li.appendChild(t);
        }
        li.addEventListener("mousedown", (e) => { e.preventDefault(); choose(u.name); });
        list.appendChild(li);
      });
      list.hidden = false;
      input.setAttribute("aria-expanded", "true");
      active = -1;
    };
    const fetchNames = async () => {
      const q = canon(input.value);
      if (!q) { close(); return; }
      const mine = ++seq;
      try {
        const r = await fetch("/api/users?q=" + encodeURIComponent(q), { credentials: "same-origin" });
        if (!r.ok || mine !== seq) return;
        items = await r.json();
        if (document.activeElement === input) render(q);
      } catch (err) { /* suggestions are optional */ }
    };
    input.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(fetchNames, 180); });
    input.addEventListener("keydown", (e) => {
      if (list.hidden) { if (e.key === "ArrowDown" && input.value) fetchNames(); return; }
      if (e.key === "ArrowDown") { e.preventDefault(); highlight(Math.min(active + 1, items.length - 1)); }
      else if (e.key === "ArrowUp") { e.preventDefault(); highlight(Math.max(active - 1, 0)); }
      else if (e.key === "Enter" && active >= 0) { e.preventDefault(); choose(items[active].name); }
      else if (e.key === "Escape") { e.stopPropagation(); close(); }
      else if (e.key === "Tab" && active >= 0) { choose(items[active].name); }
    });
    input.addEventListener("blur", () => setTimeout(close, 100));
  });
})();
