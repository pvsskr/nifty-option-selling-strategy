with open("static/index.html", "r", encoding="utf-8") as f:
    html = f.read()

js = """<script id="personal-radar-script">
(function() {
  const CAPITAL = 50000, MAX_RISK = 1250, MAX_TRADES = 5;
  const tKey = () => "radar_trades_" + new Date().toISOString().slice(0, 10);
  const getLog = () => { try { return JSON.parse(localStorage.getItem(tKey())) || { w: 0, l: 0 }; } catch (e) { return { w: 0, l: 0 }; } };
  const saveLog = (o) => localStorage.setItem(tKey(), JSON.stringify(o));

  window.pcSwitchSym = function(sym) {
    const sel = document.querySelector("select");
    if (sel) { sel.value = sym; sel.dispatchEvent(new Event("change", { bubbles: true })); }
    fetch("/api/analyze?symbol=" + encodeURIComponent(sym)).then(r => r.json()).then(renderCockpit).catch(() => {});
  };

  window.pcAddTrade = function(type) {
    const log = getLog();
    if (log.w + log.l >= MAX_TRADES && type !== "reset") return;
    if (type === "w") log.w++; else if (type === "l") log.l++; else { log.w = 0; log.l = 0; }
    saveLog(log);
    if (window._lastRadarData) renderCockpit(window._lastRadarData);
  };

  function ensureCard() {
    let el = document.getElementById("personal-cockpit");
    if (!el) {
      const main = document.querySelector("main") || document.body;
      el = document.createElement("section");
      el.id = "personal-cockpit";
      el.innerHTML = '<div class="pc-title">⚡ Scalp Cockpit · Loading...</div>';
      main.insertBefore(el, main.firstChild);
    }
    return el;
  }

  function renderCockpit(d) {
    if (!d || !d.ok) return;
    window._lastRadarData = d;
    const el = ensureCard();
    const sym = d.symbol || "NIFTY", spot = Number(d.spot || 0), atm = Number(d.atm || 0);
    const sup = Number(d.support || 0), res = Number(d.resistance || 0), conf = Number(d.confidence || 0);
    const view = (d.view || "").toLowerCase();
    const lot = Number(d.lot || (sym === "BANKNIFTY" ? 35 : sym === "SENSEX" ? 20 : 65));
    const atmRow = (d.all_prices || []).find(r => Number(r[0]) === atm) || [atm, 0, 0];
    const cePrem = Number(atmRow[1] || 0), pePrem = Number(atmRow[2] || 0);

    const emPts = Number(d.straddle_pts || (spot * (Number(d.em_pct || 1) / 100)));
    const dayRange = Math.max(40, Math.round(emPts * 0.45));
    const goldR1 = Math.round(spot + dayRange * 0.618), goldS1 = Math.round(spot - dayRange * 0.618);

    const isBull = view.includes("bull"), isBear = view.includes("bear");
    const roomUp = res > spot ? Math.round(res - spot) : 0, roomDn = spot > sup ? Math.round(spot - sup) : 0;
    const activeRoom = isBull ? roomUp : (isBear ? roomDn : Math.min(roomUp, roomDn));
    const log = getLog(), used = log.w + log.l;

    let badgeClass = "pc-stop", badgeText = "RED · PAUSE / PAPER ONLY";
    let reason = `Confidence is low (${conf}%). High risk of 1-min fakeouts — keep Dhan bot in papertrade.sh.`;
    if (used >= MAX_TRADES) {
      badgeText = "STOP · 5/5 DAILY LIMIT HIT";
      reason = `Reached your ${MAX_TRADES}-trade cap today (${log.w}W / ${log.l}L). Protect capital.`;
    } else if (conf >= 55 && (isBull || isBear) && activeRoom >= 100) {
      badgeClass = "pc-go"; badgeText = "GREEN · RUN LIVE ALGO";
      reason = `Strong ${d.view_label} flow (${conf}% conf) with ${activeRoom} pts clear room to OI wall.`;
    } else if (conf >= 40 && (isBull || isBear)) {
      badgeClass = "pc-warn"; badgeText = "YELLOW · TIGHT WALLS / CAUTION";
      reason = `${d.view_label} bias (${conf}% conf), OI wall is ${activeRoom} pts away — trail +3→+2 fast.`;
    }

    const activePrem = isBull ? cePrem : (isBear ? pePrem : Math.max(cePrem, pePrem));
    const sideLabel = isBull ? `BUY ${atm} CE` : (isBear ? `BUY ${atm} PE` : `ATM ${atm} CE/PE`);
    const lotCost = activePrem > 0 ? Math.round(activePrem * lot) : 0;
    const maxLots = lotCost > 0 ? Math.max(1, Math.floor((CAPITAL * 0.96) / lotCost)) : 1;
    const slPts = (MAX_RISK / lot).toFixed(1);
    const net3 = Math.round((3 * lot) - 58), net5 = Math.round((5 * lot) - 58);

    el.innerHTML = `
      <div class="pc-top">
        <div class="pc-title">⚡ Scalp Cockpit · ${sym} (Lot ${lot})</div>
        <div class="pc-badge ${badgeClass}">${badgeText}</div>
      </div>
      <div class="pc-pills">
        <span class="pc-pill ${sym==='NIFTY'?'active':''}" onclick="pcSwitchSym('NIFTY')">NIFTY</span>
        <span class="pc-pill ${sym==='BANKNIFTY'?'active':''}" onclick="pcSwitchSym('BANKNIFTY')">BANKNIFTY</span>
        <span class="pc-pill ${sym==='SENSEX'?'active':''}" onclick="pcSwitchSym('SENSEX')">SENSEX</span>
      </div>
      <div class="pc-reason">${reason}</div>
      <div class="pc-grid">
        <div class="pc-box"><div class="k">ATM Scalp Bias</div><div class="v">${sideLabel}</div><div class="s">CE ₹${cePrem.toFixed(1)} · PE ₹${pePrem.toFixed(1)}</div></div>
        <div class="pc-box"><div class="k">Golden 0.618 Levels</div><div class="v">R1 ${goldR1} · S1 ${goldS1}</div><div class="s">OI Walls: ${sup} – ${res}</div></div>
        <div class="pc-box"><div class="k">3–5 Pt Net Scalp (1 Lot)</div><div class="v">+₹${net3} to +₹${net5} net</div><div class="s">After ~₹58 fees (~0.9 pt BE)</div></div>
        <div class="pc-box"><div class="k">₹50k Sizing & SL Guard</div><div class="v">SL -${slPts} pts (₹1,250)</div><div class="s">₹${lotCost.toLocaleString('en-IN')}/lot · Max ${maxLots} lots</div></div>
      </div>
      <div class="pc-tbar">
        <div><strong>Daily Cap: ${used} / ${MAX_TRADES} Trades</strong> (${log.w}W · ${log.l}L)</div>
        <div class="pc-tbtns">
          <button style="background:#16a34a;color:#fff" onclick="pcAddTrade('w')">+Win</button>
          <button style="background:#dc2626;color:#fff" onclick="pcAddTrade('l')">+Loss</button>
          <button style="background:#334155;color:#cbd5e1" onclick="pcAddTrade('reset')">Reset</button>
        </div>
      </div>`;
  }

  const origFetch = window.fetch;
  window.fetch = async function(...args) {
    const res = await origFetch.apply(this, args);
    try {
      const url = typeof args[0] === "string" ? args[0] : (args[0] && args[0].url) || "";
      if (url.includes("/api/analyze")) res.clone().json().then(renderCockpit).catch(() => {});
    } catch (e) {}
    return res;
  };

  function syncNow() {
    ensureCard();
    const sel = document.querySelector("select");
    fetch("/api/analyze?symbol=" + encodeURIComponent(sel ? sel.value : "NIFTY")).then(r => r.json()).then(renderCockpit).catch(() => {});
  }
  document.readyState === "loading" ? document.addEventListener("DOMContentLoaded", syncNow) : syncNow();
})();
</script>
"""
html = html.replace("</body>", js + "</body>")
with open("static/index.html", "w", encoding="utf-8") as f:
    f.write(html)
print("PART 2 DONE! Run: python app.py")
