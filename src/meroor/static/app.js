"use strict";
const $ = (id) => document.getElementById(id);
const STATUS = { queued: "várakozik", processing: "feldolgozás alatt", completed: "kész", rejected: "hibás fájl", failed: "meghiúsult" };
const KIND = { spike: "kiugró fogyasztás", gap: "adathiány", counter_decrease: "csökkenő mérőállás" };

// Minden szerverről érkező szöveg textContent-be kerül, így a fájlnév sem tud HTML-t beszúrni.
function el(tag, text, attrs = {}) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, value);
  return node;
}

function row(cells) {
  const tr = el("tr");
  for (const cell of cells) {
    const td = el("td");
    td.append(cell instanceof Node ? cell : String(cell ?? ""));
    tr.append(td);
  }
  return tr;
}

function button(label, action) {
  const node = el("button", label, { type: "button" });
  node.addEventListener("click", () => action().catch(notify));
  return node;
}

function notify(message) {
  $("notice").textContent = message instanceof Error ? message.message : message;
  $("notice").className = message instanceof Error ? "bad" : "";
}

async function api(path, options) {
  const response = await fetch(path, options);
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(typeof body.detail === "string" ? body.detail : `HTTP ${response.status}`);
  }
  return body;
}

async function showErrors(id) {
  const detail = await api(`/api/imports/${id}`);
  const table = el("table");
  table.append(row(["Sor", "Hiba"]));
  for (const e of detail.errors) table.append(row([e.line, e.message]));
  $("errors").replaceChildren(el("h3", `Hibák: ${detail.filename}`), table);
}

async function showReport(meter) {
  const report = await api(`/api/meters/${meter}/report`);
  const spikes = new Set(report.anomalies.filter((a) => a.kind === "spike").map((a) => a.day));
  const max = Math.max(...report.daily.map((d) => d.kwh), 0.001);
  const svgNs = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(svgNs, "svg");
  svg.setAttribute("viewBox", `0 0 ${Math.max(report.daily.length, 1) * 10} 100`);
  svg.setAttribute("preserveAspectRatio", "none");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", `Napi fogyasztás, legnagyobb érték ${max} kWh`);
  report.daily.forEach((d, i) => {
    const bar = document.createElementNS(svgNs, "rect");
    const height = (d.kwh / max) * 96;
    for (const [k, v] of Object.entries({ x: i * 10 + 1, y: 100 - height, width: 8, height })) bar.setAttribute(k, v);
    if (spikes.has(d.day)) bar.setAttribute("class", "spike");
    const title = document.createElementNS(svgNs, "title");
    title.textContent = `${d.day}: ${d.kwh} kWh`;
    bar.append(title);
    svg.append(bar);
  });
  const list = el("ul");
  for (const a of report.anomalies) list.append(el("li", `${a.day}: ${KIND[a.kind] ?? a.kind} (${a.detail})`));
  const days = report.daily;
  const range = days.length ? `${days[0].day} – ${days.at(-1).day}, legfeljebb ${max} kWh/nap` : "Nincs számítható fogyasztás.";
  $("report").replaceChildren(el("h3", `${meter}: napi fogyasztás`), svg, el("p", range, { class: "muted" }), list);
}

async function refresh() {
  const [imports, meters] = await Promise.all([api("/api/imports"), api("/api/meters")]);
  $("imports").replaceChildren(...imports.map((i) => row([
    i.filename, STATUS[i.status] ?? i.status, i.row_count, i.attempts,
    i.status === "rejected" ? button("Hibák", () => showErrors(i.id))
      : i.status === "failed" ? button("Újrapróbálás", async () => { await api(`/api/imports/${i.id}/retry`, { method: "POST" }); await refresh(); })
      : "",
  ])));
  $("meters").replaceChildren(...meters.map((m) => row([
    m.meter_id, m.readings, new Date(m.last_reading).toLocaleString("hu-HU"), m.anomalies,
    button("Jelentés", () => showReport(m.meter_id)),
  ])));
}

$("upload").addEventListener("submit", async (event) => {
  event.preventDefault();
  const body = new FormData();
  body.append("file", $("file").files[0]);
  try {
    const result = await api("/api/imports", { method: "POST", body });
    notify(result.duplicate ? "Ezt a fájlt már feltöltötted, nem dolgozzuk fel újra." : "Feltöltve, a feldolgozás elindult.");
    await refresh();
  } catch (error) { notify(error); }
});

api("/version").then((v) => { $("version").textContent = `${v.environment} · ${v.version}`; }).catch(notify);
refresh().catch(notify);
setInterval(() => refresh().catch(notify), 3000);
