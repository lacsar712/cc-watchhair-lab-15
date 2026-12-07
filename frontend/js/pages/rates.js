/* 钟表游丝校准台 · 走时走字（活表可改；放行集合只认 ship_release 正式账） */
(function () {
  const api = "/api/rates";
  const shipApi = "/api/ship";
  const title = "走时走字";

  async function refresh() {
    const [rows, sum, board] = await Promise.all([
      WH.get(api),
      WH.get(api + "/summary"),
      WH.get(shipApi + "/board"),
    ]);
    WH.renderTable(document.getElementById("data-table"), rows.items || [],
      ["id", "rate_no", "bal_no", "spd_s", "status", "actor", "note"]);
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
    renderShipSet(board);
  }

  function lampRow(label, on, text) {
    return `<span class="lamp ${on ? "on" : "off"}" title="${WH.esc(text || label)}"><i></i>${WH.esc(label)}${on ? "亮" : "红"}</span>`;
  }

  function renderShipSet(b) {
    const s = b.summary || {};
    const box = document.getElementById("rates-ship-box");
    const formal = b.sets ? b.sets.formal || [] : (b.releases || []);
    const live = b.sets ? b.sets.live_rates || [] : [];
    const arch = b.sets ? b.sets.archive_rates || [] : [];
    const shippable = b.shippable || [];

    let html = `<p class="ship-summary">
      正式放行集合 <span class="chip green">${formal.length} 单 / shippable cert_id=[${shippable.join(",")}]</span>
      ｜ 活走字 rate_run <span class="chip warn">${live.length} 行（可改，不进放行）</span>
      ｜ 归档快照 rate_archive <span class="chip ok">${arch.length} 行（冻结）</span>
      ｜ 账册汇总 released=${s.released ?? 0} blocked=${s.blocked ?? 0} intent=${s.intents ?? 0}
    </p>`;

    html += `<div class="carrier-read" style="margin-top:8px">
      <div><b>正式侧读集合（ship_release · 三捆死）</b></div>`;
    if (!formal.length) {
      html += lampRow("放行集合", false, "正式放行集合为空：rates 把活表刷成已签发/已完成也不能刷出可出厂");
      html += `<span class="miss-line">当前无任何正式放行单；走字席状态推进不会改变 released=${s.released ?? 0}。</span>`;
    } else {
      html += formal.slice(0, 20).map((r) => `<div class="intent-row">
        <span class="chip green">${WH.esc(r.release_no)}</span>
        <span>${WH.esc(r.cert_no)} / ${WH.esc(r.rate_no || "")}</span>
        <span class="muted">签章=${WH.esc(r.seal_code)} · 承运=${WH.esc(r.carrier_no)} · 指纹=${WH.esc((r.box_fingerprint || "").slice(0, 18))}…</span>
      </div>`).join("");
    }
    html += `</div>`;

    html += `<details style="margin-top:10px"><summary class="muted" style="cursor:pointer">活表 vs 归档层（乙案分叉，点击展开）</summary>
      <div class="ship-grid" style="margin-top:8px">
        <div><b>活表 rate_run（最近 10）</b>${
          live.slice(0, 10).map((r) => `<div class="intent-row"><span class="chip warn">#${r.id}</span><span>${WH.esc(r.rate_no)}</span><span>${WH.esc(r.status)}</span><span class="muted">${WH.esc(r.bal_no || "")}</span></div>`).join("") || '<span class="muted">空</span>'
        }</div>
        <div><b>归档 rate_archive（冻结快照）</b>${
          arch.slice(0, 10).map((r) => `<div class="intent-row"><span class="chip ok">#${r.id}</span><span>${WH.esc(r.rate_no)}</span><span>快照态=${WH.esc(r.status)}</span><span class="muted">intent=${r.intent_id}</span></div>`).join("") || '<span class="muted">空（尚未登记乙案物化包）</span>'
        }</div>
      </div></details>`;

    box.innerHTML = html;
    document.getElementById("rates-ship-out").textContent = JSON.stringify({
      shippable: b.shippable,
      formal_count: formal.length,
      live_rate_count: live.length,
      archive_rate_count: arch.length,
      note: "活表状态可任意按白名单推进；放行集合只由 certs 放行口/乙案升正写入 ship_release。",
    }, null, 2);
  }

  function bind() {
    WH.wireChrome();
    document.getElementById("btn-refresh").onclick = () => refresh().catch((e) => WH.flash(e, true));
    document.getElementById("btn-rates-ship-refresh").onclick = () => refresh().catch((e) => WH.flash(e, true));

    document.getElementById("action-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        await WH.post(api, body);
        WH.flash(title + "已写入活表（不直接产生放行）", false);
        e.target.reset();
        await refresh();
      } catch (ex) { WH.flash(ex, true); }
    };

    document.getElementById("btn-rate-status").onclick = async () => {
      const id = document.getElementById("rate-status-id").value.trim();
      const status = document.getElementById("rate-status-val").value.trim();
      if (!id || !status) { WH.flash("请填写活表 rate id 与目标状态", true); return; }
      try {
        const r = await WH.post(`${api}/${id}/status`, { status });
        WH.flash(`活表 #${id} 状态已刷为 ${r.item.status}（放行集合口径不变）`, false);
        document.getElementById("rate-status-id").value = "";
        document.getElementById("rate-status-val").value = "";
        await refresh();
      } catch (e) { WH.flash(e, true); }
    };

    document.getElementById("btn-cross").onclick = async () => {
      try {
        const ref = document.getElementById("cross-ref").value.trim();
        const out = await WH.get("/api/gate/snapshot?ref=" + encodeURIComponent(ref));
        document.getElementById("cross-out").textContent = JSON.stringify(out, null, 2);
        WH.renderReadiness(document.getElementById("readiness-box"), out.readiness);
      } catch (ex) { WH.flash(ex, true); }
    };
  }
  function start() {
    bind();
    setTimeout(async () => {
      try { await WH.boot(title); await refresh(); }
      catch (e) { WH.flash(e, true); }
    }, 50);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
