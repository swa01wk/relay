"""The operator's admin dashboard: one self-contained page served at ``GET /admin``.

Overview (totals and dithered charts), sessions (search, filters, pagination), one session in
full (who and where, step-by-step data flow) and the approvals audit. No external scripts or
styles. Everything is rendered with ``textContent`` — conversation text, tool data and client
details (IP, location, user agent, origin) are never inserted as HTML.
"""

INSPECTOR_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>Relay admin</title>
<style>
  :root { --bg:#f6f6f7; --panel:#fff; --line:#e4e4e7; --text:#18181b; --muted:#71717a; --accent:#2563eb; --bad:#b91c1c; --ok:#15803d; --warn:#b45309; --c1:#2563eb; --c2:#d97706; --c3:#059669; --c4:#7c3aed; }
  @media (prefers-color-scheme: dark) { :root { --bg:#09090b; --panel:#141417; --line:#27272a; --text:#fafafa; --muted:#a1a1aa; --accent:#60a5fa; --bad:#f87171; --ok:#4ade80; --warn:#fbbf24; --c1:#60a5fa; --c2:#fbbf24; --c3:#34d399; --c4:#a78bfa; } }
  * { box-sizing: border-box; }
  body { margin:0; background:var(--bg); color:var(--text); font:14px/1.5 system-ui, sans-serif; }
  header { display:flex; gap:8px; align-items:center; padding:10px 20px; border-bottom:1px solid var(--line); background:var(--panel); flex-wrap:wrap; position:sticky; top:0; z-index:5; }
  header h1 { font-size:15px; margin:0 16px 0 0; letter-spacing:.02em; }
  button, input, select { font:inherit; color:inherit; background:var(--panel); border:1px solid var(--line); border-radius:6px; padding:5px 10px; }
  button { cursor:pointer; } button:hover:not(:disabled) { border-color:var(--muted); } button:disabled { opacity:.4; cursor:default; }
  button.on { border-color:var(--accent); color:var(--accent); }
  main { padding:20px; max-width:1360px; margin:0 auto; }
  table { width:100%; border-collapse:collapse; }
  th, td { text-align:left; padding:8px 10px; border-bottom:1px solid var(--line); vertical-align:top; white-space:nowrap; }
  th { color:var(--muted); font-weight:500; font-size:12px; } td.num, th.num { text-align:right; font-variant-numeric:tabular-nums; }
  tr.row { cursor:pointer; } tr.row:hover { background:var(--bg); }
  .scroll { overflow-x:auto; }
  .muted { color:var(--muted); } .bad { color:var(--bad); } .ok { color:var(--ok); } .warn { color:var(--warn); }
  .mono { font-family:ui-monospace, monospace; font-size:12px; word-break:break-all; }
  .card { background:var(--panel); border:1px solid var(--line); border-radius:8px; padding:14px; }
  .card h3 { margin:0 0 10px; font-size:12px; font-weight:600; color:var(--muted); text-transform:uppercase; letter-spacing:.06em; }
  .grid { display:grid; gap:14px; margin:14px 0; } .g2 { grid-template-columns:repeat(auto-fit,minmax(420px,1fr)); } .g3 { grid-template-columns:repeat(auto-fit,minmax(300px,1fr)); }
  .kpis { display:grid; gap:12px; grid-template-columns:repeat(4,1fr); } @media (max-width:900px) { .kpis { grid-template-columns:repeat(2,1fr); } }
  .kpi b { display:block; font-size:24px; font-variant-numeric:tabular-nums; line-height:1.2; } .kpi span { font-size:12px; color:var(--muted); }
  .kpi small { display:block; font-size:11px; color:var(--muted); }
  .toolbar { display:flex; gap:8px; align-items:center; flex-wrap:wrap; margin-bottom:12px; }
  .pager { display:flex; gap:6px; align-items:center; justify-content:space-between; flex-wrap:wrap; padding:10px 4px 0; color:var(--muted); font-size:13px; }
  .pager .pages { display:flex; gap:4px; }
  .chart .plot { position:relative; } .chart canvas { width:100%; display:block; image-rendering:pixelated; }
  .chart .ymax { position:absolute; top:0; left:2px; font-size:10px; color:var(--muted); background:var(--panel); padding:0 3px; }
  .chart .xs { display:flex; justify-content:space-between; font-size:10px; color:var(--muted); margin-top:3px; }
  .tip { position:absolute; pointer-events:none; background:var(--text); color:var(--bg); font-size:11px; padding:4px 7px; border-radius:4px; white-space:nowrap; z-index:4; display:none; }
  .legend { display:flex; gap:12px; font-size:11px; color:var(--muted); margin-bottom:6px; } .legend i { display:inline-block; width:9px; height:9px; margin-right:4px; vertical-align:-1px; }
  .bl { display:grid; gap:7px; } .bl .it { display:grid; grid-template-columns:minmax(80px,38%) 1fr auto; gap:8px; align-items:center; font-size:13px; }
  .bl .mono { white-space:nowrap; } .bl .nm { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; } .bl .bar { height:11px; image-rendering:pixelated; min-width:2px; }
  .kv { display:grid; grid-template-columns:130px 1fr; gap:4px 12px; font-size:13px; } .kv dt { color:var(--muted); } .kv dd { margin:0; word-break:break-all; }
  .flow { position:relative; margin-left:6px; border-left:2px solid var(--line); }
  .step { position:relative; padding:6px 0 10px 18px; } .step::before { content:""; position:absolute; left:-6px; top:12px; width:10px; height:10px; border-radius:2px; background:var(--k,var(--muted)); }
  .step .hd { display:flex; gap:10px; align-items:baseline; flex-wrap:wrap; } .step .t { font-size:11px; color:var(--muted); font-variant-numeric:tabular-nums; }
  .step pre { margin:4px 0 0; padding:6px 8px; background:var(--bg); border-radius:4px; max-height:160px; overflow:auto; font-size:12px; white-space:pre-wrap; word-break:break-word; }
  .tag { font-size:10px; text-transform:uppercase; letter-spacing:.05em; padding:1px 6px; border-radius:3px; border:1px solid var(--line); color:var(--muted); }
  .chip.on { background:var(--accent); color:var(--bg); border-color:var(--accent); } .chip { font-size:12px; padding:2px 9px; border-radius:999px; }
  .turn p { margin:4px 0; white-space:pre-wrap; } h2 { font-size:14px; margin:22px 0 8px; }
  .note { font-size:12px; color:var(--warn); margin:8px 0; }
</style>
</head>
<body>
<header>
  <h1>Relay admin</h1>
  <button id="tab-overview">Overview</button>
  <button id="tab-sessions">Sessions</button>
  <button id="tab-approvals">Approvals &amp; saves</button>
  <span style="flex:1"></span>
  <select id="range" title="Time range"><option value="1h">Last hour</option><option value="24h" selected>Last 24 hours</option><option value="7d">Last 7 days</option><option value="30d">Last 30 days</option></select>
  <button id="auto" title="Reload every 30 seconds">Auto-refresh: off</button>
  <button id="refresh">Refresh</button>
  <input id="token" type="password" placeholder="Admin token" autocomplete="off">
  <button id="save-token">Use token</button>
</header>
<main id="main"><p class="muted">Enter the admin token (RELAY_ADMIN_TOKEN) to begin.</p></main>
<script>
(() => {
  const main = document.getElementById("main");
  let token = "", timer = null;
  try { token = sessionStorage.getItem("relay-admin-token") || ""; } catch (_) {}
  const S = { range: "24h", size: 25, offset: 0, q: "", agent: "", state: "", auditOffset: 0 };

  // ---- helpers (text is only ever set with textContent) ------------------------------------
  const el = (tag, text, cls) => { const n = document.createElement(tag); if (text != null) n.textContent = String(text); if (cls) n.className = cls; return n; };
  const kids = (n, ...c) => { c.flat().forEach((x) => x != null && n.append(x)); return n; };
  const when = (iso) => iso ? new Date(iso).toLocaleString() : "—";
  const num = (n) => (n ?? 0).toLocaleString();
  const compact = (n) => Intl.NumberFormat([], { notation: "compact", maximumFractionDigits: 1 }).format(n ?? 0);
  const usd = (n) => n == null ? "—" : "$" + (n < 1 ? n.toFixed(4) : n.toFixed(2));
  const pct = (n) => ((n || 0) * 100).toFixed(1) + "%";
  const dur = (s) => s < 60 ? Math.round(s) + "s" : s < 3600 ? Math.round(s / 60) + "m" : (s / 3600).toFixed(1) + "h";
  const ms = (v) => v == null ? "" : v < 1000 ? v + " ms" : (v / 1000).toFixed(2) + " s";
  const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
  const short = (id) => id ? String(id).slice(0, 8) : "—";

  async function api(path) {
    const res = await fetch("/admin" + path, { headers: { Authorization: "Bearer " + token } });
    if (res.status === 401) throw new Error("That token was not accepted.");
    if (!res.ok) throw new Error("Request failed (" + res.status + ").");
    return res.json();
  }
  const qs = (o) => Object.entries(o).filter(([, v]) => v !== "" && v != null).map(([k, v]) => k + "=" + encodeURIComponent(v)).join("&");

  // ---- dithered drawing --------------------------------------------------------------------
  const BAYER = [[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]];
  const rgb = (hex) => { const c = document.createElement("canvas").getContext("2d"); c.fillStyle = hex; c.fillRect(0, 0, 1, 1); const d = c.getImageData(0, 0, 1, 1).data; return [d[0], d[1], d[2]]; };
  const tiles = {};
  function tile(color, density) {   // a 4x4 ordered-dither pattern as a CSS background
    const key = color + density; if (tiles[key]) return tiles[key];
    const c = document.createElement("canvas"); c.width = c.height = 4; const x = c.getContext("2d"); x.fillStyle = color;
    for (let j = 0; j < 4; j++) for (let i = 0; i < 4; i++) if (density * 16 > BAYER[j][i]) x.fillRect(i, j, 1, 1);
    return (tiles[key] = "url(" + c.toDataURL() + ")");
  }
  const when_axis = (iso, bucket) => new Date(iso).toLocaleString([], bucket >= 86400 ? { month: "short", day: "numeric" } : bucket >= 21600 ? { month: "short", day: "numeric", hour: "2-digit" } : { hour: "2-digit", minute: "2-digit" });

  // opts: labels[] (iso), bucket, series[{name,color,values}], type "bars"|"area", height, mini, fmt
  function chart(o) {
    const PX = o.mini ? 2 : 3, n = o.labels.length, fmt = o.fmt || compact;
    const lab = (i) => o.axisLabel ? o.axisLabel(i) : when_axis(o.labels[i], o.bucket);
    const wrap = el("div", null, "chart"), plot = el("div", null, "plot"), canvas = el("canvas"), tip = el("div", null, "tip");
    canvas.style.height = o.height + "px";
    if (!o.mini && o.series.length > 1) wrap.append(kids(el("div", null, "legend"), o.series.map((s) => { const l = el("span", s.name); const i = el("i"); i.style.background = s.color; l.prepend(i); return l; })));
    plot.append(canvas, tip); wrap.append(plot);
    const totals = o.labels.map((_, i) => o.type === "bars" ? o.series.reduce((a, s) => a + (s.values[i] || 0), 0) : Math.max(...o.series.map((s) => s.values[i] || 0)));
    const max = Math.max(...totals) || 1;
    if (!o.mini) { plot.append(el("span", fmt(max), "ymax")); wrap.append(kids(el("div", null, "xs"), [0, Math.floor((n - 1) / 2), n - 1].map((i) => el("span", lab(i))))); }
    function draw() {
      const W = Math.max(30, Math.floor(wrap.clientWidth / PX)), H = Math.max(10, Math.floor(o.height / PX));
      canvas.width = W; canvas.height = H;
      const ctx = canvas.getContext("2d"), img = ctx.createImageData(W, H), px = img.data, muted = rgb(css("--line"));
      const put = (x, y, c) => { const k = (y * W + x) * 4; px[k] = c[0]; px[k + 1] = c[1]; px[k + 2] = c[2]; px[k + 3] = 255; };
      if (!o.mini) for (const f of [0.25, 0.5, 0.75]) { const y = Math.round(H - 1 - f * (H - 2)); for (let x = 0; x < W; x += 2) put(x, y, muted); }
      const hOf = (v) => Math.round((v / max) * (H - 2));
      const cols = o.series.map((s) => rgb(s.color));
      const fillCol = (x, y0, y1, c, off) => {   // dither a vertical run: dense at the top, sparse at the bottom
        const hh = Math.max(1, y1 - y0);
        for (let y = y0; y < y1; y++) { const d = (y - y0) / hh, inten = 0.95 - 0.7 * d; if (inten * 16 > BAYER[(y + off) & 3][(x + off) & 3] || y === y0) put(x, y, c); }
      };
      if (o.type === "bars") {
        const slot = W / n, bw = Math.max(1, Math.floor(slot) - (slot > 3 ? 1 : 0));
        for (let i = 0; i < n; i++) {
          let base = H; const x0 = Math.floor(i * slot);
          o.series.forEach((s, si) => {
            const h = hOf(s.values[i] || 0); if (!h) return;
            for (let x = x0; x < Math.min(W, x0 + bw); x++) fillCol(x, base - h, base, cols[si], si);
            base -= h;
          });
        }
      } else {
        o.series.forEach((s, si) => {
          let prevTop = null;
          for (let x = 0; x < W; x++) {
            const f = n > 1 ? (x / (W - 1)) * (n - 1) : 0, i = Math.min(n - 2, Math.floor(f)), t = f - i;
            const v = n > 1 ? s.values[i] * (1 - t) + s.values[i + 1] * t : s.values[0];
            const top = H - Math.max(1, hOf(v));
            fillCol(x, top, H, cols[si], si * 2);
            if (prevTop != null) for (let y = Math.min(top, prevTop); y <= Math.max(top, prevTop); y++) put(x, y, cols[si]);   // connect the edge
            prevTop = top;
          }
        });
      }
      ctx.putImageData(img, 0, 0);
    }
    new ResizeObserver(draw).observe(wrap);
    canvas.addEventListener("mousemove", (e) => {
      const r = canvas.getBoundingClientRect(), i = Math.max(0, Math.min(n - 1, o.type === "bars" ? Math.floor(((e.clientX - r.left) / r.width) * n) : Math.round(((e.clientX - r.left) / r.width) * (n - 1))));
      tip.textContent = lab(i) + " — " + o.series.map((s) => (o.series.length > 1 ? s.name + " " : "") + fmt(s.values[i] || 0)).join(", ");
      tip.style.display = "block"; tip.style.left = Math.min(e.clientX - r.left + 10, r.width - 160) + "px"; tip.style.top = (e.clientY - r.top + 6) + "px";
    });
    canvas.addEventListener("mouseleave", () => { tip.style.display = "none"; });
    return wrap;
  }

  function barList(items, { color = "--c1", value = (x) => x.count, label = (x) => num(value(x)), onClick } = {}) {
    const box = el("div", null, "bl");
    if (!items.length) return kids(box, el("span", "No data in this period.", "muted"));
    const max = Math.max(1, ...items.map(value));
    items.forEach((it) => {
      const row = el("div", null, "it"), bar = el("div", null, "bar");
      bar.style.width = Math.max(2, (value(it) / max) * 100) + "%"; bar.style.backgroundImage = tile(css(color), 0.55); bar.style.backgroundSize = "6px 6px"; bar.style.borderRight = "2px solid " + css(color);
      const nm = el("span", it.name.replace(/^https?:\/\//, ""), "nm"); nm.title = it.name;
      kids(row, nm, bar, el("span", label(it), "mono"));
      if (onClick) { row.style.cursor = "pointer"; row.onclick = () => onClick(it); }
      box.append(row);
    });
    return box;
  }
  const card = (title, ...body) => kids(el("div", null, "card"), el("h3", title), body);

  // ---- tables & paging ---------------------------------------------------------------------
  function table(headers, rows) {
    const wrap = el("div", null, "scroll card"), t = el("table"), head = el("tr");
    wrap.style.padding = "4px 8px";
    headers.forEach((h) => { const th = el("th", Array.isArray(h) ? h[0] : h); if (Array.isArray(h)) th.className = "num"; head.append(th); });
    t.append(head); rows.forEach((r) => t.append(r)); wrap.append(t); return wrap;
  }
  const row = (cells, onClick) => {
    const tr = el("tr", null, onClick ? "row" : "");
    cells.forEach((c) => { const num_ = c && c.num; const v = num_ ? c.v : c; const td = el("td"); if (num_) td.className = "num"; if (v instanceof Node) td.append(v); else td.textContent = v == null || v === "" ? "—" : String(v); tr.append(td); });
    if (onClick) tr.addEventListener("click", onClick); return tr;
  };
  const N = (v) => ({ num: true, v });
  const span = (text, cls) => el("span", text, cls);

  function pager({ total, offset, limit, hasMore, onOffset, onSize }) {
    const bar = el("div", null, "pager"), pages = el("div", null, "pages");
    const known = total != null, last = known ? Math.max(0, Math.ceil(total / limit) - 1) : null, cur = Math.floor(offset / limit);
    const btn = (label, off, on, disabled) => { const b = el("button", label, on ? "on" : ""); b.disabled = !!disabled; b.onclick = () => onOffset(off); return b; };
    kids(pages, btn("‹ Prev", Math.max(0, offset - limit), false, offset === 0));
    if (known) {
      const from = Math.max(0, cur - 2), to = Math.min(last, cur + 2);
      if (from > 0) pages.append(btn("1", 0), from > 1 ? span("…", "muted") : null);
      for (let p = from; p <= to; p++) pages.append(btn(p + 1, p * limit, p === cur));
      if (to < last) pages.append(to < last - 1 ? span("…", "muted") : null, btn(last + 1, last * limit));
    }
    pages.append(btn("Next ›", offset + limit, false, known ? offset + limit >= total : !hasMore));
    const info = known ? (total ? `Showing ${offset + 1}–${Math.min(total, offset + limit)} of ${num(total)}` : "No results") : `Page ${cur + 1}`;
    const size = el("select"); [10, 25, 50, 100].forEach((s) => { const o = el("option", s + " per page"); o.value = s; if (s === limit) o.selected = true; size.append(o); });
    size.onchange = () => onSize(+size.value);
    return kids(bar, el("span", info), pages, size);
  }

  // ---- overview ----------------------------------------------------------------------------
  async function showOverview() {
    const d = await api("/overview?range=" + S.range), t = d.totals, s = d.series, labels = s.map((p) => p.t), b = d.breakdowns;
    const col = (k) => s.map((p) => p[k]);
    const kpi = (label, value, key, color, sub) => { const c = el("div", null, "card kpi"); kids(c, el("b", value), el("span", label), sub ? el("small", sub) : null, chart({ labels, bucket: d.bucket_seconds, type: "area", height: 34, mini: true, series: [{ name: label, color: css(color), values: col(key) }] })); return c; };
    const live = el("div", null, "card kpi"); kids(live, el("b", num(d.live_sessions)), el("span", "Live sessions now"), el("small", "held by this gateway process"));
    const cost = t.cost_usd == null ? "—" : usd(t.cost_usd);
    main.replaceChildren(
      d.truncated ? el("p", "This period has more events than the dashboard reads; the oldest were left out. Pick a shorter range for exact numbers.", "note") : el("span"),
      kids(el("div", null, "kpis"),
        kpi("Sessions", num(t.sessions), "sessions", "--c1", `${num(t.unique_users)} users · ${num(t.unique_ips)} IPs`),
        kpi("Turns", num(t.turns), "turns", "--c4", `${t.turns_per_session} per session`),
        kpi("Tokens", compact(t.total_tokens), "input_tokens", "--c2", `${compact(t.input_tokens)} in · ${compact(t.output_tokens)} out`),
        kpi("Cost", cost, "cost_usd", "--c3", t.cost_usd == null ? "set RELAY_MODEL_PRICES" : `${num(t.model_calls)} model calls`),
        kpi("Tool calls", num(t.tool_calls), "tool_calls", "--c1", `${num(t.tool_failures)} failed`),
        kpi("UI actions", num(t.ui_actions), "ui_actions", "--c4", "shown or driven in the app"),
        kpi("Errors", num(t.errors), "errors", "--bad", `${pct(t.error_rate)} of sessions`), live),
      kids(el("div", null, "grid g2"),
        card("Sessions over time", chart({ labels, bucket: d.bucket_seconds, type: "area", height: 150, series: [{ name: "Sessions", color: css("--c1"), values: col("sessions") }, { name: "Turns", color: css("--c4"), values: col("turns") }] })),
        card("Token consumption", chart({ labels, bucket: d.bucket_seconds, type: "bars", height: 150, series: [{ name: "Input", color: css("--c2"), values: col("input_tokens") }, { name: "Output", color: css("--c3"), values: col("output_tokens") }] })),
        card("Cost (USD)", chart({ labels, bucket: d.bucket_seconds, type: "bars", height: 120, fmt: usd, series: [{ name: "Cost", color: css("--c3"), values: col("cost_usd") }] })),
        card("Tool calls & UI actions", chart({ labels, bucket: d.bucket_seconds, type: "bars", height: 120, series: [{ name: "Tool calls", color: css("--c1"), values: col("tool_calls") }, { name: "UI actions", color: css("--c4"), values: col("ui_actions") }] })),
        card("Errors", chart({ labels, bucket: d.bucket_seconds, type: "bars", height: 100, series: [{ name: "Errors", color: css("--bad"), values: col("errors") }] }))),
      kids(el("div", null, "grid g3"),
        card("Agents", barList(b.agents, { onClick: (i) => { S.agent = i.name; S.offset = 0; go("sessions"); } })),
        card("Models by tokens", barList(b.models, { color: "--c2", value: (m) => m.input_tokens + m.output_tokens, label: (m) => compact(m.input_tokens + m.output_tokens) + (m.cost_usd ? " · " + usd(m.cost_usd) : "") })),
        card("Tools", barList(b.tools, { value: (x) => x.calls, label: (x) => num(x.calls) + (x.failures ? " · " + x.failures + " failed" : "") })),
        card("UI actions", barList(b.ui_actions, { color: "--c4" })),
        card("Top users", barList(b.top_users, { color: "--c3", value: (u) => u.sessions, label: (u) => `${u.sessions} · ${compact(u.tokens)} tok`, onClick: (i) => { S.q = i.name; S.offset = 0; go("sessions"); } })),
        card("Top IP addresses", barList(b.top_ips, { color: "--c2", onClick: (i) => { S.q = i.name; S.offset = 0; go("sessions"); } })),
        card("Countries (approximate)", barList(b.countries), Object.assign(el("a", "IP geolocation by DB-IP", "muted"), { href: "https://db-ip.com", target: "_blank", rel: "noreferrer" })),
        card("Regions", barList(b.regions, { color: "--c4" })),
        card("Origins (calling site)", barList(b.origins)),
        card("Devices", barList(b.devices, { color: "--c4" })),
        card("Key type", barList(b.auth, { color: "--c1" })), card("Error codes", barList(b.errors, { color: "--bad" }))));
  }

  // ---- sessions ----------------------------------------------------------------------------
  async function showSessions() {
    const d = await api("/sessions?" + qs({ limit: S.size, offset: S.offset, range: S.range === "1h" || S.range === "24h" ? "30d" : S.range, q: S.q, agent: S.agent, state: S.state }));
    const q = el("input"); q.placeholder = "Search session, user, IP, location, origin…"; q.value = S.q; q.style.minWidth = "280px";
    q.onkeydown = (e) => { if (e.key === "Enter") { S.q = q.value.trim(); S.offset = 0; render(); } };
    const agent = el("select"); [["", "All agents"], ...d.agents.map((a) => [a, a])].forEach(([v, l]) => { const o = el("option", l); o.value = v; if (v === S.agent) o.selected = true; agent.append(o); });
    agent.onchange = () => { S.agent = agent.value; S.offset = 0; render(); };
    const state = el("select"); [["", "Any state"], ["live", "Live"], ["ended", "Ended"], ["errors", "With errors"]].forEach(([v, l]) => { const o = el("option", l); o.value = v; if (v === S.state) o.selected = true; state.append(o); });
    state.onchange = () => { S.state = state.value; S.offset = 0; render(); };
    const clear = el("button", "Clear"); clear.onclick = () => { S.q = S.agent = S.state = ""; S.offset = 0; render(); };
    const rows = d.sessions.map((s) => row([
      when(s.started_at), span(short(s.session_id), "mono"), s.agent_id, s.end_user_id, span((s.client || {}).ip || "—", "mono"), s.location, s.device, (s.client || {}).origin,
      N(s.turns), N(compact(s.total_tokens)), N(usd(s.cost_usd)), N(s.tool_calls), N(s.ui_actions), N(s.errors ? span(s.errors, "bad") : 0), N(dur(s.duration_s)),
      s.live ? span("live", "ok") : s.ended ? "ended" : span("inactive", "muted"),
    ], () => go("session/" + s.session_id)));
    main.replaceChildren(
      d.truncated ? el("p", "Only the newest events are read; older sessions in this period may be missing.", "note") : el("span"),
      kids(el("div", null, "toolbar"), q, agent, state, clear),
      d.total ? table(["Started", "Session", "Agent", "User", "IP", "Location", "Device", "Origin", ["Turns"], ["Tokens"], ["Cost"], ["Tools"], ["UI"], ["Errors"], ["Duration"], "State"], rows) : el("p", "No sessions match.", "muted"),
      pager({ total: d.total, offset: S.offset, limit: S.size, onOffset: (o) => { S.offset = o; render(); }, onSize: (n) => { S.size = n; S.offset = 0; render(); } }));
  }

  // ---- one session -------------------------------------------------------------------------
  const KIND = { session: "--c1", input: "--c2", model: "--c4", tool: "--c3", ui: "--c1", state: "--muted", approval: "--warn", response: "--ok", error: "--bad" };
  async function showSession(id) {
    const t = await api("/sessions/" + encodeURIComponent(id)), s = t.session, u = t.usage || {}, c = s.client || {}, user = s.end_user || {};
    const back = el("button", "‹ All sessions"); back.onclick = () => go("sessions");
    const dl = (pairs) => { const d = el("dl", null, "kv"); pairs.forEach(([k, v]) => { if (v == null || v === "") return; d.append(el("dt", k), el("dd", v)); }); return d; };
    const who = card("Who & where",
      dl([["End user", user.id || "not identified (browser-started session)"], ...Object.entries(user.attributes || {}).map(([k, v]) => ["  " + k, v]),
        ["IP address", c.ip], ["Location", s.location ? s.location + " (approximate)" : null], ["App server", c.server_ip], ["Device", s.device], ["User agent", c.user_agent], ["Origin", c.origin], ["Started with", { secret_key: "secret key (server)", publishable_key: "publishable key (browser)", dev: "dev session" }[c.auth] || c.auth]]));
    const ids = card("Session",
      dl([["Session id", id], ["Project", s.project_id], ["Agent", s.agent_id], ["Trace", t.trace_id], ["Started", when(s.started_at)], ["Last event", when(s.last_event_at)], ["Duration", dur(s.duration_s)], ["State", s.live ? "live" : s.ended ? "ended" : "inactive"], ["Models", (s.models || []).join(", ")]]));
    const stat = (label, value) => kids(el("div", null, "card kpi"), el("b", value), el("span", label));
    const tu = t.turn_usage || [];
    const kpis = kids(el("div", null, "kpis"), stat("Turns", num(t.turns.length)), stat("Events", num(t.event_count)), stat("Model calls", num(u.model_calls)), stat("Input tokens", num(u.input_tokens)), stat("Output tokens", num(u.output_tokens)), stat("Cost", usd(u.cost_usd)), stat("Tool calls", num(s.tool_calls)), stat("UI actions", num(s.ui_actions)), stat("Errors", num(s.errors)));

    const flowBox = el("div"), kinds = [...new Set(t.flow.map((f) => f.kind))], shown = new Set(kinds), chips = el("div", null, "toolbar");
    const drawFlow = () => {
      const list = el("div", null, "flow");
      t.flow.filter((f) => shown.has(f.kind)).forEach((f) => {
        const st = el("div", null, "step"); st.style.setProperty("--k", css(f.status === "failed" ? "--bad" : KIND[f.kind] || "--muted"));
        const hd = kids(el("div", null, "hd"), el("b", f.title), el("span", "+" + ms(f.t_ms), "t"), f.duration_ms != null ? el("span", "took " + ms(f.duration_ms), "t") : null, f.status === "failed" ? el("span", "failed", "tag bad") : f.status === "pending" ? el("span", "no result", "tag warn") : null, f.channel ? el("span", f.channel, "tag") : null, el("span", f.source, "t"));
        st.append(hd); if (f.detail) st.append(el("pre", f.detail)); list.append(st);
      });
      flowBox.replaceChildren(list.children.length ? list : el("p", "No steps.", "muted"));
    };
    kinds.forEach((k) => { const b = el("button", k, "chip on"); b.onclick = () => { shown.has(k) ? shown.delete(k) : shown.add(k); b.className = "chip" + (shown.has(k) ? " on" : ""); drawFlow(); }; chips.append(b); });
    drawFlow();

    const turns = t.turns.map((turn) => {
      const cd = el("div", null, "card turn"), failed = turn.event_types.includes("SESSION_ERROR");
      cd.append(el("p", "User: " + (turn.user_text || "—")), el("p", "Assistant: " + (turn.assistant_text || "—")));
      if (turn.tool_names.length) cd.append(el("p", "Tools: " + [...new Set(turn.tool_names)].join(", "), "muted"));
      if (failed) cd.append(el("p", "This turn failed.", "bad")); cd.append(el("p", turn.turn_id, "mono muted")); cd.style.marginBottom = "10px"; return cd;
    });
    const timing = Object.entries(t.waterfall_ms || {}).map(([k, v]) => row([k, N(Math.round(v) + " ms")]));
    main.replaceChildren(back, el("h2", "Session " + short(id)),
      kids(el("div", null, "grid g2"), who, ids), kpis,
      tu.length ? kids(el("div", null, "grid"), card("Tokens per turn", chart({ labels: tu.map((x) => x.turn_id), bucket: 0, type: "bars", height: 110, series: [{ name: "Input", color: css("--c2"), values: tu.map((x) => x.input_tokens) }, { name: "Output", color: css("--c3"), values: tu.map((x) => x.output_tokens) }], axisLabel: (i) => "turn " + (i + 1) }))) : el("span"),
      el("h2", "Data flow — what happened, in order"), chips, flowBox,
      el("h2", "Conversation"), ...(turns.length ? turns : [el("p", "No turns.", "muted")]),
      el("h2", "Approvals & saves"), auditTable(t.audit || []),
      ...(timing.length ? [el("h2", "Timing"), table(["Measure", ["Value"]], timing)] : []));
  }

  function auditTable(entries) {
    if (!entries.length) return el("p", "No approvals or saves yet.", "muted");
    return table(["When", "Tool", "User", "Decision", "Result", "Details", "Session"], entries.map((e) => {
      const details = el("div"); details.style.whiteSpace = "normal";
      if (e.summary) details.append(el("div", e.summary));
      if (e.arguments) details.append(el("pre", JSON.stringify(e.arguments, null, 1), "mono"));
      if (e.error) details.append(el("div", e.error, "bad"));
      const result = e.outcome === "saved" ? span("saved", "ok") : e.outcome ? span(e.outcome, "bad") : span("—", "muted");
      const decision = e.decision === "rejected" ? span("rejected", "bad") : span(e.decision + (e.via === "form_submit" ? " (form)" : ""));
      return row([when(e.completed_at || e.decided_at || e.requested_at), e.tool_name, e.end_user_id, decision, result, details, span(short(e.session_id), "mono")], () => go("session/" + e.session_id));
    }));
  }
  async function showAudit() {
    const d = await api("/audit?" + qs({ limit: S.size, offset: S.auditOffset }));
    main.replaceChildren(auditTable(d.entries), pager({ total: null, hasMore: d.has_more, offset: S.auditOffset, limit: S.size, onOffset: (o) => { S.auditOffset = o; render(); }, onSize: (n) => { S.size = n; S.auditOffset = 0; render(); } }));
  }

  // ---- routing -----------------------------------------------------------------------------
  const go = (h) => { if (location.hash === "#" + h) render(); else location.hash = h; };
  async function render() {
    const [view, arg] = (location.hash.slice(1) || "overview").split("/");
    ["overview", "sessions", "approvals"].forEach((v) => { document.getElementById("tab-" + v).className = (view === v || (view === "session" && v === "sessions")) ? "on" : ""; });
    document.getElementById("range").value = S.range;
    if (!token) return;
    try {
      if (view === "session" && arg) await showSession(arg);
      else if (view === "sessions") await showSessions();
      else if (view === "approvals") await showAudit();
      else await showOverview();
    } catch (err) { main.replaceChildren(el("p", err.message, "bad")); }
  }
  ["overview", "sessions", "approvals"].forEach((v) => { document.getElementById("tab-" + v).onclick = () => go(v); });
  window.addEventListener("hashchange", render);
  document.getElementById("range").onchange = (e) => { S.range = e.target.value; S.offset = 0; render(); };
  document.getElementById("refresh").onclick = render;
  document.getElementById("auto").onclick = (e) => {
    if (timer) { clearInterval(timer); timer = null; } else timer = setInterval(() => { if (!location.hash.startsWith("#session/")) render(); }, 30000);
    e.target.textContent = "Auto-refresh: " + (timer ? "on" : "off");
  };
  document.getElementById("save-token").onclick = () => {
    token = document.getElementById("token").value.trim();
    try { sessionStorage.setItem("relay-admin-token", token); } catch (_) {}
    document.getElementById("token").value = ""; render();
  };
  render();
})();
</script>
</body>
</html>
"""
