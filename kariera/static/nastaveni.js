// Sekce Nastavení: formulář nad /api/nastaveni. Načítá se před hlavním skriptem,
// funkce nastaveni() se volá až po kliknutí, kdy už existují api, M, ph, esc, toast a show.
window.NAZEV_NASTAVENI = "Nastavení";
const NAST_SEKCE = [
  ["ja", "Já", "Kdo píše maily: jméno, kontakty a podpis. Podpis se doplní pod každý návrh."],
  ["hledani", "Hledání", "Jaké pozice a firmy hledat a od jaké shody s profilem připravit oslovení."],
  ["osloveni", "Oslovení", "Jak psát a kdy posílat follow-upy."],
  ["posta", "Pošta", "Schránka, ze které se maily posílají a čtou odpovědi."],
  ["modely", "Modely", "Lokální model (Ollama, LM Studio, oMLX…) nebo OpenRouter. Model jde zvolit pro každý skillset."],
  ["upozorneni", "Upozornění", "Kam hlásit, že je co revidovat."],
];
const NAST_POLE = {
  ja: {jmeno: "Jméno a příjmení", osloveni: "Jak vás má aplikace oslovovat (např. Jano)", email: "E-mail odesílatele",
       telefon: "Telefon", web: "Web", linkedin: "LinkedIn", podpis: "Vlastní podpis (prázdný = složí se z údajů výše)",
       test_email: "Testovací adresa (kam jde test návrhu)", dostupnost: "Dostupnost", forma: "Forma spolupráce (HPP, IČO, part-time…)"},
  hledani: {klicova_slova: "Klíčová slova, podle kterých hledat na portálech", lokality: "Lokality (prázdné = Praha a práce na dálku)",
            portaly: "Portály (prázdné = všechny)", pozice_ano: "Pozice beru, když název obsahuje (kořeny slov)",
            pozice_ne: "Pozice neberu, když název obsahuje", vyloucene_firmy: "Firmy, které neoslovovat",
            obory: "Obory firem z rejstříku ARES (kódy CZ-NACE, např. 6210)", prah_shody: "Práh shody s profilem (%)"},
  osloveni: {jazyk: "Jazyk mailů", rozestup_dni: "Dní mezi maily v sekvenci (první oslovení, follow-up, rozloučení)",
             pravidla_stylu: "Vlastní pravidla stylu"},
  posta: {backend: "Způsob připojení", imap_server: "IMAP server", imap_port: "IMAP port", smtp_server: "SMTP server",
          smtp_port: "SMTP port", uzivatel: "Uživatel", slozka_prijate: "Složka přijatých", slozka_odeslane: "Složka odeslaných",
          himalaya_ucet: "Účet himalaya (jen při způsobu himalaya)", interval_min: "Kontrola pošty každých (minut)",
          ulozit_do_odeslanych: "Ukládat odeslané maily do složky odeslaných (u Gmailu vypněte, ukládá je sám)"},
  modely: {poskytovatel: "Poskytovatel", lokalni_url: "Adresa lokálního API (OpenAI-kompatibilní)", openrouter_url: "Adresa OpenRouteru",
           vychozi_model: "Výchozí model", zamek: "Soubor zámku pro sdílený model (nepovinné)", skillsety: "Model pro skillset"},
  upozorneni: {kanal: "Kanál", telegram_chat_id: "Telegram chat id"},
};
const NAST_VOLBY = {
  "posta.backend": [["imap", "IMAP a SMTP"], ["himalaya", "himalaya (CLI)"]],
  "modely.poskytovatel": [["lokalni", "Lokální model"], ["openrouter", "OpenRouter"]],
  "upozorneni.kanal": [["aplikace", "Jen v aplikaci (zvonek)"], ["telegram", "Telegram"]],
  "osloveni.jazyk": [["cs", "čeština"], ["en", "angličtina"], ["sk", "slovenština"]],
};
const NAST_DLOUHE = new Set(["ja.podpis", "osloveni.pravidla_stylu"]);
const NAST_TAJNE = {
  posta: [["posta_heslo", "Heslo k poště (u Gmailu a Seznamu heslo aplikace)"]],
  modely: [["openrouter_token", "OpenRouter token"], ["lokalni_klic", "API klíč lokálního modelu (když ho vyžaduje)"]],
  upozorneni: [["telegram_token", "Token Telegram bota"]],
};
let nastSekce = "ja";

function nastPole(cesta, popis, v) {
  const id = "n-" + cesta.replace(/\./g, "-");
  const lab = `<label for="${id}"><b>${esc(popis)}</b></label>`;
  if (NAST_VOLBY[cesta]) return lab + `<select id="${id}" data-cesta="${cesta}" data-typ="text">${NAST_VOLBY[cesta].map(([k, t]) =>
    `<option value="${k}"${k === v ? " selected" : ""}>${esc(t)}</option>`).join("")}</select>`;
  if (Array.isArray(v)) return lab + `<input type="text" id="${id}" data-cesta="${cesta}" data-typ="seznam" value="${esc(v.join(", "))}"><span class="muted">oddělte čárkou</span>`;
  if (typeof v === "boolean") return `<label><input type="checkbox" id="${id}" data-cesta="${cesta}" data-typ="bool"${v ? " checked" : ""}> ${esc(popis)}</label>`;
  if (typeof v === "number") return lab + `<input type="number" id="${id}" data-cesta="${cesta}" data-typ="cislo" value="${v}">`;
  if (NAST_DLOUHE.has(cesta)) return lab + `<textarea id="${id}" data-cesta="${cesta}" data-typ="text" style="min-height:110px">${esc(v)}</textarea>`;
  return lab + `<input type="text" id="${id}" data-cesta="${cesta}" data-typ="text" value="${esc(v)}">`;
}

async function nastaveni() {
  const D = await api("/api/nastaveni");
  const [klic, nazev, popis] = NAST_SEKCE.find(s => s[0] === nastSekce) || NAST_SEKCE[0];
  const S = D.nastaveni[klic];
  const pole = Object.entries(S).map(([k, v]) => {
    const p = (NAST_POLE[klic] || {})[k] || k;
    if (v && typeof v === "object" && !Array.isArray(v))
      return Object.entries(v).map(([k2, v2]) => nastPole(`${klic}.${k}.${k2}`, `${p}: ${k2}`, v2)).join("");
    return nastPole(`${klic}.${k}`, p, v);
  }).join("");
  const tajne = (NAST_TAJNE[klic] || []).map(([k, p]) => `<label for="t-${k}"><b>${esc(p)}</b>
    <span class="muted">${D.tajne[k] ? "· nastaveno" : "· nenastaveno"}</span></label>
    <div class="bar"><input type="password" id="t-${k}" data-tajne="${k}" autocomplete="off" placeholder="${D.tajne[k] ? "ponechat beze změny" : ""}">
    ${D.tajne[k] ? `<button class="b" data-smaz="${k}">Smazat</button>` : ""}</div>`).join("");
  M.innerHTML = ph(window.NAZEV_NASTAVENI, "Vše, co aplikace potřebuje znát o vás, vaší poště a modelech. Hesla a tokeny se ukládají zvlášť a zpět se nezobrazují.") +
    `<div class="bar"><div class="seg" role="group" aria-label="Sekce nastavení">${NAST_SEKCE.map(([k, t]) =>
      `<button class="${k === klic ? "on" : ""}" data-ns="${k}">${esc(t)}</button>`).join("")}</div></div>
    <div class="box"><div class="detail"><p class="muted">${esc(popis)}</p>${pole}${tajne}
    ${klic === "posta" ? `<div class="bar"><button class="b" id="n-test-posta">Otestovat připojení</button>
      <span class="muted" id="n-test-posta-vysledek">Nejdřív uložte změny. Nic se neodešle, jen přihlášení.</span></div>` : ""}
    ${klic === "modely" ? `<div class="bar"><select id="n-test-sk"><option value="">výchozí model</option>${Object.keys(S.skillsety).map(k =>
      `<option value="${esc(k)}">${esc(k)}</option>`).join("")}</select><button class="b" id="n-test">Otestovat model</button>
      <span class="muted" id="n-test-vysledek">Nejdřív uložte změny.</span></div><datalist id="n-modely"></datalist>` : ""}
    <div class="bar"><button class="b p" id="n-ok">Uložit: ${esc(nazev)}</button></div></div></div>`;
  if (klic === "posta") M.querySelector("#n-test-posta").onclick = async e => {
    const b = e.currentTarget, out = M.querySelector("#n-test-posta-vysledek"); b.disabled = true; out.textContent = "Přihlašuji se…";
    try {
      const r = await api("/api/nastaveni/test-posty", {method: "POST"});
      out.textContent = r.ok ? `Funguje: ${r.imap}, SMTP přihlášení v pořádku` : `Nefunguje: ${r.chyba}`;
    } catch (err) { out.textContent = err.message } finally { b.disabled = false }
  };
  if (klic === "modely") {
    M.querySelectorAll('[data-cesta^="modely.skillsety."],[data-cesta="modely.vychozi_model"]').forEach(el => el.setAttribute("list", "n-modely"));
    api("/api/nastaveni/modely").then(r => { const dl = M.querySelector("#n-modely"); if (dl) dl.innerHTML = r.modely.map(m => `<option value="${esc(m)}">`).join("") }).catch(() => {});
    M.querySelector("#n-test").onclick = async e => {
      const b = e.currentTarget, out = M.querySelector("#n-test-vysledek"); b.disabled = true; out.textContent = "Volám model…";
      try {
        const r = await api("/api/nastaveni/test-modelu", {method: "POST", body: {skillset: M.querySelector("#n-test-sk").value}});
        out.textContent = r.ok ? `Funguje: ${r.model} odpověděl „${r.odpoved}“ za ${(r.ms / 1000).toFixed(1)} s` : `Nefunguje: ${r.chyba}`;
      } catch (err) { out.textContent = err.message } finally { b.disabled = false }
    };
  }
  M.querySelectorAll("[data-ns]").forEach(b => b.onclick = () => { nastSekce = b.dataset.ns; nastaveni() });
  M.querySelectorAll("[data-smaz]").forEach(b => b.onclick = async () => {
    try { await api("/api/nastaveni/tajne", {method: "PUT", body: {[b.dataset.smaz]: ""}}); toast("Smazáno"); nastaveni() }
    catch (err) { toast(err.message, true) }
  });
  M.querySelector("#n-ok").onclick = async e => {
    const b = e.currentTarget; b.disabled = true;
    try {
      const zmeny = {};
      M.querySelectorAll("[data-cesta]").forEach(el => {
        const cesta = el.dataset.cesta.split("."), typ = el.dataset.typ;
        const v = typ === "bool" ? el.checked : typ === "cislo" ? Number(el.value) : typ === "seznam" ? el.value.split(",").map(x => x.trim()).filter(Boolean) : el.value;
        let o = zmeny;
        cesta.slice(0, -1).forEach(c => o = o[c] = o[c] || {});
        o[cesta[cesta.length - 1]] = v;
      });
      await api("/api/nastaveni", {method: "PUT", body: zmeny});
      const tajne = {};
      M.querySelectorAll("[data-tajne]").forEach(el => { if (el.value) tajne[el.dataset.tajne] = el.value });
      if (Object.keys(tajne).length) await api("/api/nastaveni/tajne", {method: "PUT", body: tajne});
      nastNacti(); toast("Uloženo"); nastaveni();
    } catch (err) { toast(err.message, true) } finally { b.disabled = false }
  };
}

// Oslovení v přehledu a patička z nastavení; tlačítko v menu.
async function nastNacti() {
  try {
    const t = localStorage.getItem("kariera-token") || "";
    if (!t) return;  // před přihlášením nic, jinak 401 v konzoli
    const r = await fetch("/api/nastaveni", {headers: {"Authorization": "Bearer " + t}});
    if (!r.ok) return;
    const N = (await r.json()).nastaveni;
    window.JMENO_OSLOVENI = N.ja.osloveni || "";
    const pata = document.querySelector(".pata");
    if (pata) pata.innerHTML = [N.hledani.lokality.join(", "), N.hledani.klicova_slova.slice(0, 4).join(" · ")]
      .filter(Boolean).map(x => String(x).replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]))).join("<br>");
  } catch (e) { /* bez tokenu nic */ }
}
(function () {
  const nav = document.querySelector("nav");
  if (nav) nav.insertAdjacentHTML("beforeend", `<button data-tab="nastaveni"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0"/><circle cx="16" cy="6" r="2"/><circle cx="10" cy="12" r="2"/><circle cx="18" cy="18" r="2"/></svg>${window.NAZEV_NASTAVENI}</button>`);
  nastNacti();
})();
