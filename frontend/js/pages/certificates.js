/* 罐头杀菌釜台 · 出库合格单（CR-F08：草稿合格单禁冒充已签发） */
(function () {
  const api = "/api/certificates";
  const title = "出库合格单";
  let rows = [];
  let filter = "all";
  let selectedId = null;

  const isDispatcher = () => !!(CR.currentUser && CR.currentUser.role === "dispatcher");

  async function refreshSummary() {
    try {
      const sum = await CR.get(api + "/summary");
      document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
    } catch (e) {
      document.getElementById("summary-box").textContent = "汇总读取失败：" + (e.message || e);
    }
  }

  async function refreshArchive() {
    const box = document.getElementById("archive-table");
    try {
      const data = await CR.get(api + "/archive");
      renderArchive(data.items || []);
    } catch (e) {
      box.innerHTML = '<p class="muted">归档屉读取失败：' + CR.esc(e.message || e) + "</p>";
    }
  }

  function renderArchive(items) {
    const box = document.getElementById("archive-table");
    if (!items.length) {
      box.innerHTML = '<p class="muted">归档屉为空：尚无草稿影沉轨。</p>';
      return;
    }
    box.innerHTML =
      '<table><thead><tr><th>纹章（保持草稿色）</th><th>合格单号</th><th>批号</th>' +
      "<th>状态</th><th>沉轨原因</th><th>归档时间</th></tr></thead><tbody>" +
      items.map((r) =>
        "<tr>" +
        "<td>" + CR.sealHTML(r) + "</td>" +
        "<td>" + CR.esc(r.cert_no) + "</td>" +
        "<td>" + CR.esc(r.batch_no) + "</td>" +
        "<td>" + CR.statusChip(r.status) + "</td>" +
        '<td class="reject-cell">' + CR.esc(r.reject_reason || r.note || "") + "</td>" +
        "<td>" + CR.esc(r.updated_at || "") + "</td>" +
        "</tr>").join("") +
      "</tbody></table>";
  }

  function actionCell(r) {
    const detail = '<button type="button" class="btn-mini" data-act="detail" data-id="' + r.id + '">详情</button>';
    if (!isDispatcher() || r.status !== "草稿") return detail;
    return (
      detail +
      ' <button type="button" class="btn-mini btn-issue" data-act="issue" data-id="' + r.id + '">联读抬签</button>' +
      ' <button type="button" class="btn-mini btn-archive" data-act="archive" data-id="' + r.id + '">沉归档</button>'
    );
  }

  function renderMain() {
    const el = document.getElementById("data-table");
    const visible = rows.filter((r) => {
      const tone = r.badge ? r.badge.tone : (r.status === "已签发" ? "issued" : "draft");
      if (filter === "draft") return tone === "draft";
      if (filter === "issued") return tone === "issued";
      return true;
    });
    if (!visible.length) {
      el.innerHTML = '<p class="muted">该轨暂无合格单。</p>';
      return;
    }
    el.innerHTML =
      "<table><thead><tr>" +
      "<th>纹章</th><th>合格单号</th><th>装罐批号</th><th>F0引用</th><th>状态</th>" +
      "<th>拒因（留在合格单条）</th><th>草稿角标绑定</th><th>更新时间</th><th>操作</th>" +
      "</tr></thead><tbody>" +
      visible.map((r) =>
        "<tr" + (r.id === selectedId ? ' class="row-selected"' : "") + ">" +
        "<td>" + CR.sealHTML(r) + "</td>" +
        "<td><strong>" + CR.esc(r.cert_no) + "</strong></td>" +
        "<td>" + CR.esc(r.batch_no) + "</td>" +
        "<td>" + CR.esc(r.f0_ref) + "</td>" +
        "<td>" + CR.statusChip(r.status) + "</td>" +
        '<td class="reject-cell">' + (r.reject_reason
          ? '<span class="reject-text">' + CR.esc(r.reject_reason) + "</span>"
          : '<span class="muted">—</span>') + "</td>" +
        "<td>" + CR.esc(r.corner_ref || "—") + "</td>" +
        "<td>" + CR.esc(r.updated_at || "") + "</td>" +
        "<td class='row-actions'>" + actionCell(r) + "</td>" +
        "</tr>").join("") +
      "</tbody></table>";
  }

  function renderDetail(r) {
    const box = document.getElementById("cert-detail");
    if (!r) {
      box.innerHTML = '<p class="muted">未选择合格单。</p>';
      return;
    }
    const isDraft = r.status === "草稿";
    box.innerHTML =
      '<div class="detail-head">' + CR.sealHTML(r) +
      CR.statusChip(r.status) +
      "<h3>" + CR.esc(r.cert_no) + "</h3></div>" +
      '<dl class="detail-grid">' +
      "<dt>装罐批号</dt><dd>" + CR.esc(r.batch_no) + "</dd>" +
      "<dt>F0引用</dt><dd>" + CR.esc(r.f0_ref) + "</dd>" +
      "<dt>状态</dt><dd>" + CR.esc(r.status) + "</dd>" +
      "<dt>纹章键</dt><dd class='mono'>" + CR.esc(r.emblem_key || (r.badge && r.badge.key) || "") + "</dd>" +
      "<dt>草稿角标绑定</dt><dd class='mono'>" + CR.esc(r.corner_ref || "—") + "</dd>" +
      "<dt>签发时间</dt><dd>" + CR.esc(r.issued_at || "—") + "</dd>" +
      "<dt>经办人</dt><dd>" + CR.esc(r.actor || "—") + "</dd>" +
      "<dt>备注</dt><dd>" + CR.esc(r.note || "—") + "</dd>" +
      "<dt>拒因</dt><dd>" + (r.reject_reason
        ? '<span class="reject-text">' + CR.esc(r.reject_reason) + "</span>"
        : '<span class="muted">无</span>') + "</dd>" +
      "</dl>" +
      (isDraft
        ? '<p class="detail-guard">草稿态详情：纹章为银灰草稿纹章，保持不改色；须经联读席七闸齐套后拍板方可挂签发纹章。</p>'
        : '<p class="detail-guard ok">已签发轨：纹章为签发绿；已签发禁回改草稿，分轨只读。</p>');
  }

  async function refresh() {
    const data = await CR.get(api);
    rows = data.items || [];
    renderMain();
    await refreshSummary();
    await refreshArchive();
    if (selectedId) {
      const cur = rows.find((r) => r.id === selectedId) || (await CR.get(api + "/archive").then((d) => (d.items || []).find((r) => r.id === selectedId)));
      if (cur) renderDetail(cur);
    }
  }

  async function issueRow(id, btn) {
    if (btn) btn.disabled = true;
    try {
      const r = await CR.post(api + "/" + id + "/issue", {});
      selectedId = r.item.id;
      CR.flash("联读席签发成功：" + r.item.cert_no + " 已挂「" + (r.item.badge && r.item.badge.label) + "」", false);
      await refresh();
      renderDetail(r.item);
    } catch (ex) {
      CR.flash(ex, true);
      await refresh(); // 拒回刷：列表重读，拒因落到合格单条、草稿纹章保持
      const fresh = rows.find((r) => r.id === id);
      if (fresh) renderDetail(fresh);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function archiveRow(id, btn) {
    if (!window.confirm("确认将该草稿影沉入只读归档屉？其状态与草稿纹章保持不变。")) return;
    if (btn) btn.disabled = true;
    try {
      const r = await CR.post(api + "/" + id + "/archive", {});
      CR.flash("已沉归档屉：" + r.item.cert_no + "（草稿纹章保持，只读）", false);
      if (selectedId === id) selectedId = null;
      await refresh();
    } catch (ex) {
      CR.flash(ex, true);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function bind() {
    CR.wireChrome();
    document.getElementById("btn-refresh").onclick = () => refresh().catch((e) => CR.flash(e, true));

    document.getElementById("action-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        body.status = "草稿"; // 新建口强制草稿，前端不提供已签发选项
        await CR.post(api, body);
        CR.flash(title + "草稿已写入（纹章：草稿）", false);
        e.target.reset();
        await refresh();
      } catch (ex) {
        CR.flash(ex, true);
      }
    };

    document.getElementById("btn-cross").onclick = async () => {
      try {
        const pile = document.getElementById("cross-batch").value.trim();
        const out = await CR.get("/api/gate/snapshot?batch_no=" + encodeURIComponent(pile));
        document.getElementById("cross-out").textContent = JSON.stringify(out, null, 2);
        const readyBox = document.getElementById("readiness-box");
        if (readyBox) CR.renderReadiness(readyBox, out.readiness);
      } catch (ex) {
        CR.flash(ex, true);
      }
    };

    document.getElementById("track-filters").addEventListener("click", (e) => {
      const tab = e.target.closest(".tab");
      if (!tab) return;
      filter = tab.dataset.filter;
      document.querySelectorAll("#track-filters .tab").forEach((t) => t.classList.toggle("active", t === tab));
      renderMain();
    });

    document.getElementById("data-table").addEventListener("click", (e) => {
      const btn = e.target.closest("button[data-act]");
      if (!btn) return;
      const id = Number(btn.dataset.id);
      const act = btn.dataset.act;
      if (act === "detail") {
        const r = rows.find((x) => x.id === id);
        selectedId = id;
        renderMain();
        if (r) renderDetail(r);
        document.getElementById("cert-detail").scrollIntoView({ behavior: "smooth", block: "nearest" });
      } else if (act === "issue") {
        issueRow(id, btn).catch((ex) => CR.flash(ex, true));
      } else if (act === "archive") {
        archiveRow(id, btn).catch((ex) => CR.flash(ex, true));
      }
    });

    const jingmaiBtn = document.getElementById("btn-issue-jingmai");
    jingmaiBtn.onclick = async () => {
      const draft = rows.find((r) => r.cert_no === "CERT-景迈03" && r.status === "草稿");
      if (!draft) {
        CR.flash("未找到现行「CERT-景迈03」草稿：它可能已签发或已沉入归档屉，请在列表核对。", true);
        return;
      }
      await issueRow(draft.id, jingmaiBtn);
    };
    if (!isDispatcher()) jingmaiBtn.disabled = true;
  }

  function start() {
    bind();
    setTimeout(async () => {
      try {
        await CR.boot(title);
        if (!isDispatcher()) {
          const jb = document.getElementById("btn-issue-jingmai");
          if (jb) jb.disabled = true;
        }
        await refresh();
      } catch (e) {
        CR.flash(e, true);
      }
    }, 50);
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
