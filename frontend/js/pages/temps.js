/* 钟表游丝校准台 · 温度补偿（温补联读承运集合：空则红，不自行造承运） */
(function () {
  const api = "/api/temps";
  const carrierApi = "/api/ship/carrier-set";
  const title = "温度补偿";

  async function refresh() {
    const rows = await WH.get(api);
    WH.renderTable(document.getElementById("data-table"), rows.items || [],
      ["id", "temp_no", "bal_no", "comp_ppm", "status", "actor", "note"]);
    const sum = await WH.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
    await renderCarrierRead();
  }

  function lamp(label, on, text) {
    return `<span class="lamp ${on ? "on" : "off"}" title="${WH.esc(text || label)}"><i></i>${WH.esc(label)}${on ? "亮" : "红"}</span>`;
  }

  async function renderCarrierRead() {
    const box = document.getElementById("temp-carrier-box");
    let data;
    try {
      data = await WH.get(carrierApi);
    } catch (e) {
      box.innerHTML = `<div class="miss-line">承运读数取数失败：${WH.esc(e.message || String(e))}</div>`;
      return;
    }
    const items = data.items || [];
    // 温补只认真正钉上的承运读数：单号与指纹至少各有值才算一条可读承运；
    // 半截绑定（只存了空串/单字段）照样挂红，不允许半修冒充。
    const complete = items.filter((c) => (c.carrier_no || "").trim() && (c.box_fingerprint || "").trim());

    if (!items.length) {
      box.innerHTML =
        `<p class="ship-summary">${lamp("温补读承运", false, "承运集合为空：温度补偿联读取不到任何承运单号/封箱指纹")}
         <span class="miss-line">温补读承运：空 —— 南糯出厂放行三捆死中承运链路未立，温补席不得据此放行。</span></p>`;
      return;
    }
    if (!complete.length) {
      box.innerHTML =
        `<p class="ship-summary">${lamp("温补读承运", false, "承运附页只有半截记录，单号/指纹未齐")}
         <span class="miss-line">温补读承运：半截（${items.length} 条绑定均缺单号或指纹），仍按空集处理。</span></p>` +
        items.map((c) => carrierRowHtml(c)).join("");
      return;
    }
    box.innerHTML =
      `<p class="ship-summary">${lamp("温补读承运", true, `读到 ${complete.length} 条完整承运读数`)}
       <span class="chip green">温补联读承运集合 ${complete.length} 条</span></p>` +
      items.map((c) => carrierRowHtml(c)).join("");
  }

  function carrierRowHtml(c) {
    const noOn = !!(c.carrier_no || "").trim();
    const fpOn = !!(c.box_fingerprint || "").trim();
    return `<div class="intent-row">
      <span class="chip ${noOn && fpOn ? "green" : "red"}">${WH.esc(c.cert_no || ("cert#" + c.cert_id))}</span>
      ${lamp("承运单号", noOn, c.carrier_no || "缺承运单号")}
      ${lamp("封箱指纹", fpOn, c.box_fingerprint || "缺封箱指纹")}
      <span class="muted">${WH.esc(c.carrier_name || "")} · 更新 ${WH.esc(c.updated_at || "")}</span>
    </div>`;
  }

  function bind() {
    WH.wireChrome();
    document.getElementById("btn-refresh").onclick = () => refresh().catch((e) => WH.flash(e, true));
    document.getElementById("btn-temp-carrier-refresh").onclick = () =>
      renderCarrierRead().catch((e) => WH.flash(e, true));

    document.getElementById("action-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        await WH.post(api, body);
        WH.flash(title + "已写入（温补参数仅本工序账，承运读数走上方联读）", false);
        e.target.reset();
        await refresh();
      } catch (ex) { WH.flash(ex, true); }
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
