window.CR = {
  tokenKey: "canretort_token",
  currentUser: null,
  getToken() {
    try { return sessionStorage.getItem(this.tokenKey) || ""; } catch (_) { return ""; }
  },
  setToken(token) {
    try {
      if (token) sessionStorage.setItem(this.tokenKey, token);
      else sessionStorage.removeItem(this.tokenKey);
    } catch (_) {}
  },
  headers(extra) {
    const h = Object.assign({}, extra || {});
    const token = this.getToken();
    if (token) h["X-Canretort-Token"] = token;
    return h;
  },
  wireChrome() {
    const btn = document.getElementById("btn-logout");
    if (btn && !btn.dataset.bound) {
      btn.dataset.bound = "1";
      btn.onclick = async () => {
        try { await this.post("/api/logout", {}); } catch (_) {}
        this.setToken("");
        location.href = "/login";
      };
    }
  },
  async boot(title) {
    this.wireChrome();
    let me = null;
    try {
      me = await this.get("/api/me");
    } catch (_) {
      me = null;
    }
    if (!me || !me.user) {
      location.href = "/login";
      return;
    }
    const banner = document.getElementById("session-banner");
    if (banner) banner.textContent = me.user.username + " · " + me.user.role + (title ? " · " + title : "");
    this.currentUser = me.user;
    if (me.user.role !== "dispatcher") {
      document.querySelectorAll("[data-write-only]").forEach((el) => {
        el.style.opacity = .5;
        el.querySelectorAll("input,button,select").forEach(i => i.disabled = true);
      });
    }
    this.renderChainHint();
  },
  renderChainHint() {
    const box = document.getElementById("triage-hint");
    if (!box) return;
    this.get("/api/gate/triage").then((data) => {
      if (!data.items || !data.items.length) {
        box.innerHTML = '<span class="chip ok">当前无阻断提示</span>';
        return;
      }
      box.innerHTML = `<p class="muted">共 ${data.count} 条</p><ul class="hint-list">` +
        data.items.slice(0, 12).map(i => `<li><span class="chip warn">${i.kind}</span> ${i.ref} · ${i.text}</li>`).join("") +
        "</ul>";
    }).catch((e) => { box.textContent = e.message || String(e); });
  },
  renderReadiness(el, readiness) {
    if (!el || !readiness) return;
    const cards = (readiness.checks || []).map(c =>
      `<div class="readiness-card ${c.ok ? "" : "blocked"}"><div class="status-pill">${c.title}</div>` +
      `<div class="chip ${c.ok ? "ok" : "warn"}">${c.ok ? "可继续" : "阻断"}</div><p class="muted">${c.detail}</p></div>`
    ).join("");
    el.innerHTML = `<p>${readiness.summary_zh || ""}</p><div class="readiness-grid">${cards}</div>`;
  },
  async get(url) {
    const r = await fetch(url, { credentials: "same-origin", headers: this.headers() });
    if (r.status === 401) { this.setToken(""); location.href = "/login"; throw new Error("未登录"); }
    return r.json();
  },
  async post(url, body) {
    const r = await fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: this.headers({ "Content-Type": "application/json" }),
      body: JSON.stringify(body || {})
    });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.error || ("HTTP " + r.status));
    return data;
  },
  esc(s) {
    return String(s === null || s === undefined ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  },
  /* 行级纹章：色调权威来自服务端行内 badge（cert_svc.badge_of）。
     草稿恒为 seal-draft 银灰，任何批次/邻表状态都不得把它改成签绿。 */
  sealHTML(row) {
    const b = (row && row.badge) || { tone: "draft", label: (row && row.status) || "草稿纹章", cls: "seal-draft" };
    const arch = row && Number(row.archived) === 1 ? " 归档只读" : "";
    return `<span class="seal ${this.esc(b.cls || "seal-draft")}" data-tone="${this.esc(b.tone || "draft")}">` +
      `❖ ${this.esc(b.label || "纹章")}${this.esc(arch)}</span>`;
  },
  statusChip(status) {
    const s = String(status || "");
    const good = ["已签发", "已通过", "已过", "已达标", "已闭档", "已稳温", "正式排气", "齐套", "已出库"];
    const bad = ["草稿", "失败", "未过", "未达", "试排", "作废", "待抽", "进行中", "杀菌中", "降压中", "待开", "未计"];
    let cls = "chip";
    if (good.includes(s)) cls += " ok";
    else if (bad.includes(s)) cls += " warn";
    return `<span class="${cls}">${this.esc(s || "未知")}</span>`;
  },
  renderTable(el, rows, prefer) {
    if (!el) return;
    if (!rows || !rows.length) { el.innerHTML = "<p class=\"muted\">暂无数据</p>"; return; }
    const keys = prefer && prefer.length ? [...new Set([...prefer, ...Object.keys(rows[0])])] : Object.keys(rows[0]);
    el.innerHTML = "<table><thead><tr>" + keys.map(k => `<th>${k}</th>`).join("") + "</tr></thead><tbody>" +
      rows.map(r => "<tr>" + keys.map(k => `<td>${r[k] ?? ""}</td>`).join("") + "</tr>").join("") + "</tbody></table>";
  },
  flash(msg, err) {
    const bar = document.getElementById("flash-bar");
    if (!bar) { alert(msg); return; }
    bar.classList.remove("hidden");
    bar.classList.toggle("err", !!err);
    bar.textContent = String(msg && msg.message ? msg.message : msg);
  }
};
CR.wireChrome();
