/* 钟表游丝校准台 · 出厂检定签 / 南糯出厂放行台 */
(function () {
  const api = "/api/certs";
  const shipApi = "/api/ship";
  const title = "出厂检定签";

  function writable() { return WH.role === "dispatcher"; }

  async function refresh() {
    const [rows, sum, board] = await Promise.all([
      WH.get(api),
      WH.get(api + "/summary"),
      WH.get(shipApi + "/board"),
    ]);
    WH.renderTable(document.getElementById("data-table"), rows.items || [],
      ["id", "cert_no", "rate_no", "seal_code", "status", "actor", "note"]);
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
    renderShip(board);
    renderIntents(board);
    renderReview(board);
  }

  function renderShip(b) {
    const s = b.summary || {};
    document.getElementById("ship-summary").innerHTML =
      `检定签 <b>${s.certs ?? 0}</b> ｜ 签章亮 <span class="chip ${s.signature_lit ? "green" : "red"}">${s.signature_lit ?? 0}</span>` +
      ` ｜ 承运单号齐 <span class="chip ${s.carrier_bound === s.certs && s.certs ? "green" : "red"}">${s.carrier_bound ?? 0}/${s.certs ?? 0}</span>` +
      ` ｜ 封箱指纹齐 <span class="chip ${s.fingerprint_bound === s.certs && s.certs ? "green" : "red"}">${s.fingerprint_bound ?? 0}/${s.certs ?? 0}</span>` +
      ` ｜ 正式放行条数 <span class="chip green">${s.released ?? 0}</span>` +
      ` ｜ 未齐阻断 <span class="chip ${s.blocked ? "red" : "ok"}">${s.blocked ?? 0}</span>` +
      ` ｜ 物化意图 ${s.intents ?? 0}（活表 ${s.rate_live ?? 0} / 归档 ${s.rate_archived ?? 0}）`;

    const box = document.getElementById("ship-cards");
    if (!b.items || !b.items.length) {
      box.innerHTML = '<p class="muted">暂无检定签，请先在「本工序写入」创建 cert_no / rate_no / seal_code。</p>';
      return;
    }
    const dis = writable() ? "" : "disabled";
    box.innerHTML = b.items.map((it) => {
      const c = it.carrier || {};
      const lamps = ["signature", "carrier_no", "box_fingerprint", "release"]
        .map((k) => WH.shipLamp(it.lamps[k])).join("");
      const headChip = it.release
        ? `<span class="chip green">已放行 ${WH.esc(it.release.release_no)}</span>`
        : `<span class="chip warn">当前态 ${WH.esc(it.status || "")}</span>`;
      const gap = it.missing && it.missing.length
        ? `<div class="miss-line">缺项：${it.missing.map((m) => WH.esc(m.label)).join("、")} —— 放行正式不立，点放行将整笔回滚</div>`
        : `<div class="ok-line">三要素齐：可点「点放行」正式落账（一签一单）</div>`;
      return `<div class="ship-card" data-cert="${it.cert_id}">
        <h3><span>${WH.esc(it.cert_no)} <span class="muted">/ rate=${WH.esc(it.rate_no || "")}</span> ${headChip}</span>
        <span>${lamps}</span></h3>
        <div class="ship-grid">
          <label>承运单号（承运附页）<input data-field="carrier_no" ${dis} value="${WH.esc(c.carrier_no || "")}" placeholder="如 YN-CARRIER-20261207-01" /></label>
          <label>封箱指纹（封箱校验）<input data-field="box_fingerprint" ${dis} value="${WH.esc(c.box_fingerprint || "")}" placeholder="如 sha256:…" /></label>
        </div>
        ${gap}
        <div class="ship-actions">
          <button type="button" class="btn-mini btn-ghost" data-act="bind" ${dis}>保存承运附页</button>
          <button type="button" class="btn-mini btn-ghost" data-act="sign" ${dis}>签章落亮（置已签发）</button>
          <button type="button" class="btn-mini" data-act="release" ${dis}>点放行（甲·三捆死）</button>
          <button type="button" class="btn-mini btn-ghost" data-act="intent" ${dis}>登记意图（乙·物化包）</button>
          <button type="button" class="btn-mini btn-ghost" data-act="detail">详情/复核</button>
        </div>
      </div>`;
    }).join("");
  }

  function renderIntents(b) {
    const box = document.getElementById("intent-list");
    const intents = b.intents || [];
    if (!intents.length) {
      box.innerHTML = '<span class="muted">尚无放行意图物化包。</span>';
      return;
    }
    const dis = writable() ? "" : "disabled";
    box.innerHTML = intents.map((it) => {
      const stateChip = it.state === "已升正" ? "green" : (it.state === "已撤回" ? "red" : "warn");
      const ops = it.state === "物化"
        ? `<button type="button" class="btn-mini" data-intent-act="promote" data-id="${it.id}" ${dis}>升正落账</button>
           <button type="button" class="btn-mini btn-red" data-intent-act="withdraw" data-id="${it.id}" ${dis}>整笔撤回</button>`
        : `<span class="muted">${it.release_id ? "已并正式放行账" : ""}</span>`;
      return `<div class="intent-row">
        <span class="chip ${stateChip}">${WH.esc(it.state)}</span>
        <b>${WH.esc(it.intent_no)}</b>
        <span>${WH.esc(it.cert_no)}</span>
        <span class="muted">承运=${WH.esc(it.carrier_no || "空")} · 指纹=${it.box_fingerprint ? "已录" : "空"} · 包完整=${it.complete ? "是" : "否"}</span>
        ${ops}
      </div>`;
    }).join("");
  }

  function renderReview(b) {
    const box = document.getElementById("review-box");
    const items = (b.review && b.review.items) || [];
    if (!items.length) {
      box.innerHTML = '<span class="chip green">复核无红项：三席同齐，可放行。</span>';
      return;
    }
    box.innerHTML = `<p class="muted">共 ${items.length} 条红项（列表灯态 / 详情 / 复核同一读模型）</p>` +
      items.slice(0, 30).map((i) => `<div class="review-item">
        <span class="chip red">${WH.esc(i.seat)}</span>
        <span><b>${WH.esc(i.ref)}</b> · ${WH.esc(i.text)}</span>
      </div>`).join("");
  }

  async function onShipClick(btn) {
    const card = btn.closest(".ship-card");
    if (!card) return;
    const id = card.dataset.cert;
    const act = btn.dataset.act;
    const field = (name) => {
      const el = card.querySelector(`[data-field="${name}"]`);
      return el ? el.value.trim() : "";
    };
    try {
      if (act === "bind") {
        const r = await WH.post(`${api}/${id}/carrier`, {
          carrier_no: field("carrier_no"), box_fingerprint: field("box_fingerprint"),
        });
        WH.flash(`承运附页已保存：单号=${r.item.carrier_no || "空"}，指纹=${r.item.box_fingerprint ? "已录" : "空"}`, false);
        await refresh();
      } else if (act === "sign") {
        await WH.post(`${api}/${id}/status`, { status: "已签发" });
        WH.flash("签章已落亮（final_cert → 已签发）", false);
        await refresh();
      } else if (act === "release") {
        const r = await WH.post(`${api}/${id}/release`, {
          carrier_no: field("carrier_no"), box_fingerprint: field("box_fingerprint"),
        });
        WH.flash(`放行落账成功：${r.item.release_no}（一签一单，重复请求幂等）`, false);
        await refresh();
      } else if (act === "intent") {
        const r = await WH.post(`${api}/${id}/intent`, {
          carrier_no: field("carrier_no"), box_fingerprint: field("box_fingerprint"),
        });
        WH.flash(`放行意图已沉入物化包 ${r.item.intent_no}（正式侧未落，活走字已归档）`, false);
        await refresh();
      } else if (act === "detail") {
        const r = await WH.get(`${api}/${id}`);
        document.getElementById("cert-detail-out").textContent = JSON.stringify(r.item, null, 2);
      }
    } catch (e) {
      WH.flash(e, true);
    }
  }

  async function onIntentClick(btn) {
    const id = btn.dataset.id;
    const act = btn.dataset.intentAct;
    try {
      const r = await WH.post(`${shipApi}/intents/${id}/${act}`, {});
      if (act === "promote") WH.flash(`物化包升正完成：${r.item.release_no}`, false);
      else WH.flash(`意图 ${id} 已整笔撤回`, false);
      await refresh();
    } catch (e) {
      WH.flash(e, true);
      await refresh();
    }
  }

  function bind() {
    WH.wireChrome();
    document.getElementById("btn-refresh").onclick = () => refresh().catch((e) => WH.flash(e, true));
    document.getElementById("btn-ship-refresh").onclick = () => refresh().catch((e) => WH.flash(e, true));

    document.getElementById("ship-cards").addEventListener("click", (e) => {
      const btn = e.target.closest("button[data-act]");
      if (btn) onShipClick(btn);
    });
    document.getElementById("intent-list").addEventListener("click", (e) => {
      const btn = e.target.closest("button[data-intent-act]");
      if (btn) onIntentClick(btn);
    });

    document.getElementById("action-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        await WH.post(api, body);
        WH.flash(title + "已写入（草稿签），请到放行台落签章/钉承运/放行", false);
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
