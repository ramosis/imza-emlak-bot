// -------------------- MERKEZİ OFİS REHBERİ & KARA LİSTE --------------------
async function loadContacts() {
  const st = document.getElementById("stage");
  st.innerHTML = `<div class="empty">📇 Rehber yükleniyor...</div>`;
  const q = document.getElementById("contacts-q").value.trim();
  const filter = document.getElementById("contacts-filter").value;
  const qs = new URLSearchParams({ uid, q, filter });
  const resp = await fetch(`/api/contacts?${qs.toString()}`, { headers: apiHeaders() });
  const data = await resp.json();
  if (!data.ok) {
    st.innerHTML = `<div class="empty">❌ Rehber yüklenemedi.</div>`;
    return;
  }
  const sm = data.summary || {};
  const items = data.items || [];
  const roleLabels = { fsbo: "👤 FSBO", owner: "🏠 Portföy", buyer: "🎯 Alıcı", seller: "🤝 Satıcı", agency: "🏢 Emlakçı", builder: "🏗 Müteahhit", other: "📇 Kişi" };
  const rowsHtml = items.map(c => {
    const blBadge = c.is_blacklisted
      ? `<span class="off-tag" style="background:rgba(220,38,38,0.22);border-color:#ef4444;color:#fecaca;">🚫 KARA LİSTE</span>`
      : "";
    const multiBadge = c.fsbo_count >= 2
      ? `<span class="off-tag" style="background:rgba(245,158,11,0.18);border-color:#f59e0b;color:#fde68a;">🔗 ${c.fsbo_count} FSBO İlanı</span>`
      : (c.agency_count >= 2
          ? `<span class="off-tag" style="background:rgba(59,130,246,0.16);border-color:#60a5fa;color:#bfdbfe;">🏢 ${c.agency_count} Ofis İlanı</span>`
          : "");
    const counts = [
      c.fsbo_count ? `FSBO: ${c.fsbo_count}` : "",
      c.agency_count ? `Ofis İlanı: ${c.agency_count}` : "",
      c.prop_count ? `Portföy: ${c.prop_count}` : "",
      c.req_count ? `Talep: ${c.req_count}` : "",
    ].filter(Boolean).join(" • ");
    const telClean = (c.phone_norm || "").replace(/\D/g, "");
    const waUrl = telClean ? `https://wa.me/90${telClean}` : "";
    return `
      <div class="prop-row" style="flex-direction:column;align-items:stretch;gap:6px;${c.is_blacklisted ? "border-color:#ef4444;" : ""}">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;flex-wrap:wrap;">
          <div>
            <span class="prop-code">${esc(c.full_name || "İsimsiz Kişi")}</span>
            <span class="meta" style="margin-left:6px;">${roleLabels[c.role_tag] || "📇 Kişi"}</span>
          </div>
          <div style="display:flex;gap:4px;flex-wrap:wrap;">${blBadge}${multiBadge}</div>
        </div>
        <div class="meta">📞 <b>${esc(c.phone_display)}</b>${counts ? " • " + counts : ""}${c.sample_regions && c.sample_regions.length ? " • 📍 " + esc(c.sample_regions.join(", ")) : ""}</div>
        ${c.blacklist_reason ? `<div class="meta" style="color:#fca5a5;">🚫 Sebep: ${esc(c.blacklist_reason)}</div>` : ""}
        ${c.notes ? `<div class="meta">📝 ${esc(c.notes)}</div>` : ""}
        <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:2px;">
          ${!c.phone_masked && telClean ? `<a class="focus-btn" style="text-decoration:none;color:#86efac;border-color:#22c55e;" href="tel:0${telClean}">📞 Ara</a>` : ""}
          ${!c.phone_masked && waUrl ? `<button type="button" class="focus-btn" style="color:#86efac;border-color:#16a34a;" onclick="openExternal('${waUrl}')">💬 WA</button>` : ""}
          ${!c.phone_masked && c.phone_norm ? `<button type="button" class="focus-btn" onclick="openContactDetail('${esc(c.phone_norm)}')">🔎 İlanları Gör (${c.total_links})</button>` : ""}
          ${!c.phone_masked && c.phone_norm ? `<button type="button" class="focus-btn" style="${c.is_blacklisted ? "color:#86efac;border-color:#22c55e;" : "color:#fca5a5;border-color:#ef4444;"}" onclick="toggleContactBlacklist('${esc(c.phone_norm)}', ${c.is_blacklisted ? "true" : "false"}, '${esc(c.full_name || "").replace(/'/g, "\\'")}')">${c.is_blacklisted ? "✅ Kara Listeden Çıkar" : "🚫 Kara Listeye Al"}</button>` : ""}
        </div>
      </div>`;
  }).join("") || `<div class="empty">Kayıt bulunamadı.</div>`;

  st.innerHTML = `<div class="list-scroll">
    <div class="kpi-grid" style="grid-template-columns:repeat(3,1fr);">
      <div class="kpi"><div class="kpi-num">${sm.total_contacts || 0}</div><div class="meta">Toplam Kişi</div></div>
      <div class="kpi"><div class="kpi-num" style="color:#fde68a;">${sm.multi_listing || 0}</div><div class="meta">🔗 Çoklu FSBO (2+)</div></div>
      <div class="kpi"><div class="kpi-num" style="color:#fca5a5;">${sm.blacklisted || 0}</div><div class="meta">🚫 Kara Liste</div></div>
    </div>
    ${rowsHtml}
  </div>`;
}

async function openContactDetail(phone) {
  const st = document.getElementById("stage");
  st.innerHTML = `<div class="empty">🔎 Kişi geçmişi yükleniyor...</div>`;
  const resp = await fetch(`/api/contacts/detail?uid=${encodeURIComponent(uid)}&phone=${encodeURIComponent(phone)}`, { headers: apiHeaders() });
  const data = await resp.json();
  if (!data.ok) {
    st.innerHTML = `<div class="empty">❌ Detay alınamadı.</div>`;
    return;
  }
  const c = data.contact || {};
  const fs = data.fsbo_items || [];
  const ps = data.prop_items || [];
  const rs = data.req_items || [];
  const fsHtml = fs.map(x => {
    const isAg = (x.status || "").toLowerCase() === "emlak_ofisi";
    const kindTag = isAg ? "🏢 Ofis Arşivi" : `👤 FSBO (${esc(x.status || "-")})`;
    return `
    <div class="meta" style="padding:6px 0;border-bottom:1px solid rgba(255,255,255,0.06);">
      <b>#${x.id}</b> • ${kindTag} • ${esc(x.title || "İlan")} <br/>
      📍 ${esc(x.district || "-")} • 💰 <b>${x.price ? Number(x.price).toLocaleString("tr-TR") + " TL" : "-"}</b> • 🗓 ${esc((x.listing_date || x.created_at || "").slice(0, 10))}
      ${x.notes ? `<br/>📝 ${esc(x.notes)}` : ""}
    </div>`;
  }).join("") || `<div class="meta">Kayıtlı FSBO/Ofis ilanı yok.</div>`;
  const psHtml = ps.map(x => `<div class="meta">🏠 <b>${esc(x.code)}</b> — ${esc(x.title)} (${x.price ? Number(x.price).toLocaleString("tr-TR") + " TL" : "-"} • ${esc(x.status)})</div>`).join("") || `<div class="meta">Portföy kaydı yok.</div>`;
  const rsHtml = rs.map(x => `<div class="meta">🎯 ${esc(x.client_name)} — ${esc(x.district || "Tümü")} • ${esc(x.property_type || "Tümü")} (Max ${x.max_price ? Number(x.max_price).toLocaleString("tr-TR") + " TL" : "-"})</div>`).join("") || `<div class="meta">Müşteri talebi yok.</div>`;

  st.innerHTML = `<div class="list-scroll">
    <button type="button" class="focus-btn" onclick="loadContacts()">⬅️ Rehbere Dön</button>
    <div class="prop-row" style="flex-direction:column;align-items:stretch;gap:4px;">
      <div class="prop-code">${esc(c.full_name || "İsimsiz Kişi")} ${c.is_blacklisted ? "🚫 KARA LİSTE" : ""}</div>
      <div class="meta">📞 <b>${esc(c.phone_display || phone)}</b></div>
      ${c.blacklist_reason ? `<div class="meta" style="color:#fca5a5;">🚫 ${esc(c.blacklist_reason)}</div>` : ""}
      ${c.notes ? `<div class="meta">📝 ${esc(c.notes)}</div>` : ""}
    </div>
    <div class="prop-row" style="flex-direction:column;align-items:stretch;">
      <div class="prop-code">🔗 BAĞLI İLANLAR (${fs.length})</div>
      ${fsHtml}
    </div>
    <div class="prop-row" style="flex-direction:column;align-items:stretch;">
      <div class="prop-code">🏠 PORTFÖYLER (${ps.length})</div>
      ${psHtml}
    </div>
    <div class="prop-row" style="flex-direction:column;align-items:stretch;">
      <div class="prop-code">🎯 MÜŞTERİ TALEPLERİ (${rs.length})</div>
      ${rsHtml}
    </div>
  </div>`;
}

async function toggleContactBlacklist(phone, currentlyBl, name) {
  let reason = "";
  if (!currentlyBl) {
    const r = window.prompt(t("bl_prompt"), "");
    if (r === null) return;
    reason = r.trim();
  }
  const resp = await fetch("/api/contacts/blacklist", {
    method: "POST",
    headers: apiHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({
      phone,
      blacklisted: !currentlyBl,
      reason,
      full_name: name,
      telegram_user_id: parseInt(uid, 10) || 0,
    }),
  });
  if (resp.ok) loadContacts();
  else alert("❌ İşlem başarısız.");
}

function openNewContactForm() {
  const st = document.getElementById("stage");
  st.innerHTML = `<div class="list-scroll">
    <div class="prop-row" style="flex-direction:column;align-items:stretch;gap:8px;">
      <div class="prop-code">➕ YENİ REHBER KİŞİSİ</div>
      <input id="nc-name" type="text" placeholder="Ad Soyad..." />
      <input id="nc-phone" type="tel" placeholder="Telefon (05xx...)" />
      <select id="nc-role">
        <option value="other">📇 Genel Kişi</option>
        <option value="owner">🏠 Mal Sahibi</option>
        <option value="buyer">🎯 Alıcı / Kiracı</option>
        <option value="builder">🏗 Müteahhit</option>
        <option value="agency">🏢 Emlakçı</option>
      </select>
      <input id="nc-notes" type="text" placeholder="Not..." />
      <div style="display:flex;gap:8px;">
        <button type="button" class="focus-btn active" onclick="saveNewContact()">✅ Kaydet</button>
        <button type="button" class="focus-btn" onclick="loadContacts()">İptal</button>
      </div>
    </div>
  </div>`;
}

async function saveNewContact() {
  const phone = document.getElementById("nc-phone").value.trim();
  const full_name = document.getElementById("nc-name").value.trim();
  const role_tag = document.getElementById("nc-role").value;
  const notes = document.getElementById("nc-notes").value.trim();
  if (!phone) { alert("⚠️ Telefon numarası zorunludur."); return; }
  const resp = await fetch("/api/contacts", {
    method: "POST",
    headers: apiHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ phone, full_name, role_tag, notes, telegram_user_id: parseInt(uid, 10) || 0 }),
  });
  const data = await resp.json();
  if (resp.ok && data.ok) loadContacts();
  else alert("❌ Geçersiz telefon numarası.");
}

