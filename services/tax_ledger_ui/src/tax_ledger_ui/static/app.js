// Ruft die tax_ledger-API relativ auf (NGINX leitet ./api/ an tax-ledger weiter).
const API = "api";
const msg = (t) => { const m = document.getElementById("msg"); m.textContent = t; m.style.display = "block"; setTimeout(() => m.style.display = "none", 4000); };
const utc = (v) => v ? new Date(v + "Z").toISOString() : null;

function formData(form) {
  const out = {};
  for (const [k, v] of new FormData(form).entries()) { if (v !== "") out[k] = v; }
  return out;
}

async function post(path, body) {
  const r = await fetch(`${API}${path}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.detail || j.error || r.status);
  return j;
}

document.getElementById("movement").addEventListener("submit", async (e) => {
  e.preventDefault();
  const b = formData(e.target);
  b.occurred_at = utc(b.occurred_at);
  if (b.acquired_at) b.acquired_at = utc(b.acquired_at);
  try { await post("/v1/movements", b); msg("Gebucht"); e.target.reset(); loadMovements(); } catch (err) { msg("Fehler: " + err.message); }
});

document.getElementById("execution").addEventListener("submit", async (e) => {
  e.preventDefault();
  const b = formData(e.target);
  b.executed_at = utc(b.executed_at);
  b.exchange = "binance"; b.source = "MANUAL";
  b.symbol = b.base_asset + b.quote_asset;
  b.execution_price = (Number(b.quote_quantity) / Number(b.base_quantity)).toString();
  try { const r = await post("/v1/executions", b); msg(r.status === "DUPLICATE" ? "Bereits vorhanden" : "Gebucht"); } catch (err) { msg("Fehler: " + err.message); }
});

document.getElementById("load").addEventListener("click", async () => {
  const y = document.getElementById("year").value;
  const r = await fetch(`${API}/v1/reports/${y}/summary`);
  document.getElementById("summary").textContent = JSON.stringify(await r.json(), null, 2);
  document.getElementById("export").href = `${API}/v1/reports/${y}/export`;
});

async function loadMovements() {
  const r = await fetch(`${API}/v1/movements`);
  if (!r.ok) return;
  const tb = document.querySelector("#movements tbody");
  tb.innerHTML = "";
  for (const m of (await r.json()).movements.slice(0, 50)) {
    const tr = document.createElement("tr");
    for (const [v, num] of [[m.occurred_at], [m.movement_type], [m.asset], [m.quantity, 1], [m.account_id], [m.value_eur ?? "", 1]]) {
      const td = document.createElement("td"); td.textContent = v; if (num) td.className = "num"; tr.appendChild(td);
    }
    tb.appendChild(tr);
  }
}
loadMovements();
