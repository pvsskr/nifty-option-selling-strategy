const BASE_LOT = 65, SL_PTS = 10, TG_PTS = 999, MIN_TRADES = 2, MAX_TRADES = 5;
let latestData = null;
let liveStream = null;
let streamConnected = false;
let preAlertPlayed = false;

function getCountdownText(d) {
  const now = new Date();
  const ist = new Date(now.toLocaleString("en-US", { timeZone: "Asia/Kolkata" }));
  const day = ist.getDay();
  const secsNow = ist.getHours() * 3600 + ist.getMinutes() * 60 + ist.getSeconds();
  const startSecs = 9 * 3600 + 25 * 60; // 09:25:00 IST
  const endSecs = 15 * 3600 + 10 * 60;  // 15:10:00 IST
  const clockStr = ist.toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: true });

  if (day >= 1 && day <= 5 && secsNow < startSecs) {
    const rem = startSecs - secsNow;
    const h = Math.floor(rem / 3600);
    const m = Math.floor((rem % 3600) / 60);
    const s = rem % 60;
    return `🟢 <b>LIVE STREAM (${clockStr} IST)</b> · Market window opens in <b>${h}h ${String(m).padStart(2,"0")}m ${String(s).padStart(2,"0")}s</b>`;
  }
  if (day >= 1 && day <= 5 && secsNow >= startSecs && secsNow <= endSecs) {
    const conf = d ? Number(d.confidence || 0) : 0;
    const stDot = streamConnected ? "🟢 <b>LIVE TICK FEED</b>" : "🟡 <b>CONNECTING FEED…</b>";
    if (conf >= 35 && conf < 40) {
      return `${stDot} (${clockStr} IST) · ⚡ <b>WARMING UP (${conf}% / 40%):</b> Signal triggers automatically at ≥40%!`;
    }
    return `${stDot} (${clockStr} IST) · Momentum: <b>${conf}%</b> (Auto-triggers at ≥40%)`;
  }
  let nextOpen = new Date(ist.getTime());
  nextOpen.setHours(9, 25, 0, 0);
  if (secsNow >= startSecs) nextOpen.setDate(nextOpen.getDate() + 1);
  while (nextOpen.getDay() === 0 || nextOpen.getDay() === 6) nextOpen.setDate(nextOpen.getDate() + 1);
  const diffS = Math.max(1, Math.floor((nextOpen - ist) / 1000));
  const dh = Math.floor(diffS / 3600), dm = Math.floor((diffS % 3600) / 60), ds = diffS % 60;
  return `🟢 <b>LIVE FEED (${clockStr} IST)</b> · Next session opens in <b>${dh}h ${String(dm).padStart(2,"0")}m ${String(ds).padStart(2,"0")}s</b>`;
}

setInterval(() => {
  const el = document.getElementById("live-cd");
  if (el) el.innerHTML = getCountdownText(latestData);
}, 1000);


const getLots = () => Number(localStorage.getItem("n50_lots") || 1);
const getQty = () => getLots() * BASE_LOT;
const calcFees = (lots) => 48 + (lots * 10);
const dayKey = () => "n50_log_" + new Date(new Date().toLocaleString("en-US", { timeZone: "Asia/Kolkata" })).toLocaleDateString("en-CA");
const loadTrades = () => { try { return JSON.parse(localStorage.getItem(dayKey())) || []; } catch (e) { return []; } };
const saveTrades = (arr) => localStorage.setItem(dayKey(), JSON.stringify(arr));
const nowTime = () => new Date().toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: true });

function istMinutes() {
  const ist = new Date(new Date().toLocaleString("en-US", { timeZone: "Asia/Kolkata" }));
  const day = ist.getDay();
  return (day === 0 || day === 6) ? -1 : (ist.getHours() * 60 + ist.getMinutes());
}

function beepAlert() {
  try {
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    const osc = ctx.createOscillator();
    osc.type = "sine"; osc.frequency.setValueAtTime(880, ctx.currentTime);
    osc.connect(ctx.destination); osc.start(); osc.stop(ctx.currentTime + 0.25);
  } catch (e) {}
}

function getOptPrice(d, strike, side) {
  const row = (d.all_prices || []).find(r => Number(r[0]) === Number(strike));
  return row ? (side === "CE" ? Number(row[1] || 0) : Number(row[2] || 0)) : 0;
}

window.changeLots = (val) => {
  localStorage.setItem("n50_lots", String(val));
  const lots = getLots(), qty = getQty();
  const trades = loadTrades().map(t => {
    if (t.status !== "OPEN") {
      const exitP = t.exitPrice || t.ltp;
      t.pnl = Math.round((exitP - t.entry) * qty - calcFees(lots));
      t.lots = lots;
    }
    return t;
  });
  saveTrades(trades);
  if (latestData) renderUI(latestData, trades);
};

function evaluateEngine(d, forceSim = false) {
  const trades = loadTrades();
  const active = trades.find(t => t.status === "OPEN");
  const mins = istMinutes();
  const lots = getLots(), qty = getQty();

  if (active) {
    const ltp = getOptPrice(d, active.strike, active.side);
    if (ltp > 0) active.ltp = ltp;
    const gain = active.ltp - active.entry;
    if (gain >= 3.0 && !active.beLocked) {
      active.sl = Number((active.entry + 1.0).toFixed(1));
      active.beLocked = true;
      active.trailPts = 1;
      saveTrades(trades);
    }
    if (gain >= 6.0) {
      const stepPts = Math.floor(gain / 3.0);
      const newSl = Number((active.entry + stepPts).toFixed(1));
      if (newSl > active.sl) {
        active.sl = newSl;
        active.trailPts = stepPts;
        saveTrades(trades);
      }
    }
    if (active.ltp >= active.tg) {
      active.status = "TARGET HIT"; active.exitPrice = active.ltp; active.outTime = nowTime();
      active.pnl = Math.round((active.ltp - active.entry) * qty - calcFees(lots));
      saveTrades(trades);
    } else if (active.ltp <= active.sl) {
      active.status = active.beLocked ? `TRAIL EXIT (+${active.trailPts || 1}pt)` : "SL HIT";
      active.exitPrice = active.ltp; active.outTime = nowTime();
      active.pnl = Math.round((active.ltp - active.entry) * qty - calcFees(lots));
      saveTrades(trades);
    } else if (!forceSim && mins >= 915) {
      active.status = "TIME EXIT (3:15)"; active.exitPrice = active.ltp; active.outTime = nowTime();
      active.pnl = Math.round((active.ltp - active.entry) * qty - calcFees(lots));
      saveTrades(trades);
    }
    return trades;
  }

  if (trades.length >= MAX_TRADES) return trades;
  const inWindow = mins >= 565 && mins <= 910;
  if (!forceSim && !inWindow) return trades;

  const conf = Number(d.confidence || 0);
  const view = (d.view || "").toLowerCase();
  const isBull = view.includes("bull"), isBear = view.includes("bear");
  if (forceSim || (conf >= 40 && (isBull || isBear))) {
    const side = isBull ? "CE" : "PE";
    const strike = Number(d.atm || Math.round(Number(d.spot || 25700) / 50) * 50);
    const entry = getOptPrice(d, strike, side);
    if (entry > 25) {
      trades.unshift({
        id: Date.now(), side, strike, lots,
        entry: Number(entry.toFixed(1)), ltp: Number(entry.toFixed(1)),
        sl: Number((entry - SL_PTS).toFixed(1)), tg: Number((entry + TG_PTS).toFixed(1)),
        inTime: nowTime(), outTime: "--", status: "OPEN", pnl: 0, beLocked: false
      });
      saveTrades(trades);
      beepAlert();
    }
  }
  return trades;
}

function renderUI(d, trades) {
  const badge = document.getElementById("regime-badge");
  const sigArea = document.getElementById("signal-area");
  const active = trades.find(t => t.status === "OPEN");
  const closed = trades.filter(t => t.status !== "OPEN");
  const totalPnl = closed.reduce((acc, t) => acc + (t.pnl || 0), 0);
  const wins = closed.filter(t => t.pnl > 0).length;
  const mins = istMinutes();
  const inWindow = mins >= 565 && mins <= 910;
  const lots = getLots(), qty = getQty();

  const sel = document.getElementById("lot-sel");
  if (sel && sel.value !== String(lots)) sel.value = String(lots);

  document.getElementById("upd").textContent = `LIVE ${nowTime()} IST · ${lots} Lot${lots>1?"s":""} (${qty} Qty)`;
  document.getElementById("spot-atm").textContent = `${d.spot} (ATM ${d.atm})`;
  document.getElementById("oi-walls").textContent = `${d.support} / ${d.resistance}`;
  document.getElementById("pcr-conf").textContent = `${d.pcr} · ${d.confidence}% (${d.view_label})`;

  const minStatus = closed.length >= MIN_TRADES ? "Min 2 Met ✓" : `Need ${MIN_TRADES - closed.length} more`;
  document.getElementById("quota-txt").textContent = `${trades.length}/${MAX_TRADES} (${minStatus})`;

  if (active) {
    badge.className = "badge b-go"; badge.textContent = "ACTIVE SIGNAL LIVE";
    const livePts = (active.ltp - active.entry).toFixed(1);
    const capReq = Math.round(active.entry * qty).toLocaleString("en-IN");
    sigArea.innerHTML = `
      <div style="font-size:11px;color:#93c5fd;font-weight:700">SIGNAL TRIGGERED · IN TIME: ${active.inTime} · CAP: ₹${capReq}</div>
      <div class="sig-cmd">BUY NIFTY ${active.strike} ${active.side} @ ₹${active.entry}</div>
      <div style="font-size:12px;color:#cbd5e1">Live LTP: <b>₹${active.ltp}</b> (${livePts >= 0 ? "+" + livePts : livePts} pts)</div>
      <div class="sig-lvl">
        <div class="lvl"><span>Entry</span><b>₹${active.entry}</b></div>
        <div class="lvl"><span style="color:#f87171">${active.beLocked ? `Trail SL (+${active.trailPts || 1})` : "Init SL (-10)"}</span><b style="color:#f87171">₹${active.sl}</b></div>
        <div class="lvl"><span style="color:#4ade80">Uncapped Trail</span><b style="color:#4ade80">₹${active.tg}</b></div>
      </div>`;
  } else if (trades.length >= MAX_TRADES) {
    badge.className = "badge b-stop"; badge.textContent = "MAX 5 TRADES DONE";
    sigArea.innerHTML = `<div class="sig-cmd" style="font-size:15px">Daily limit of 5 trades completed.</div><div class="tmeta">Trading locked for today to protect capital.</div>`;
  } else if (!inWindow) {
    badge.className = "badge b-wait"; badge.textContent = "OUTSIDE 9:25–3:10 WINDOW";
    sigArea.innerHTML = `<div class="sig-cmd" style="font-size:15px">Auto-signals active 9:25 AM – 3:10 PM IST</div><div class="tmeta">SL -${SL_PTS} pts · BE Lock +3→+1 pt · Target +${TG_PTS} pts (${lots} Lot = ${qty} Qty)</div>`;
  } else {
    badge.className = "badge b-wait"; badge.textContent = `LIVE STREAM (${d.confidence}% CONF)`;
    sigArea.innerHTML = `<div class="sig-cmd" style="font-size:15px">Streaming NIFTY 50 ticks for ≥40% Momentum...</div><div class="tmeta">SL -${SL_PTS} pts · BE Lock +3→+1 pt · Target +${TG_PTS} pts (${lots} Lot = ${qty} Qty)</div>`;
  }

  const logEl = document.getElementById("trade-log");
  if (!trades.length) {
    logEl.innerHTML = `<div class="tmeta" style="margin-top:8px">No trades triggered yet today (Target: ${MIN_TRADES} to ${MAX_TRADES} trades).</div>`;
    return;
  }
  const pnlColor = totalPnl >= 0 ? "#4ade80" : "#f87171";
  const summaryHtml = `<div class="stat" style="margin-top:8px;display:flex;justify-content:space-between;align-items:center">
    <span>Day Net P&L (${wins}W / ${closed.length - wins}L · ${lots} Lot${lots>1?"s":""})</span>
    <b style="color:${pnlColor}">${totalPnl >= 0 ? "+₹" + totalPnl.toLocaleString("en-IN") : "-₹" + Math.abs(totalPnl).toLocaleString("en-IN")}</b>
  </div>`;

  logEl.innerHTML = summaryHtml + trades.map((t, i) => {
    const col = t.status === "TARGET HIT" ? "#4ade80" : t.status === "SL HIT" ? "#f87171" : "#fbbf24";
    const pnlTxt = t.status === "OPEN" ? "Running..." : `${t.pnl >= 0 ? "+₹" + t.pnl.toLocaleString("en-IN") : "-₹" + Math.abs(t.pnl).toLocaleString("en-IN")} net`;
    return `<div class="titem">
      <div class="titem-top">
        <span>#${trades.length - i} BUY NIFTY ${t.strike} ${t.side} @ ₹${t.entry}</span>
        <span style="color:${col}">${t.status}</span>
      </div>
      <div class="tmeta">SL: ₹${t.sl} · TG: ₹${t.tg} · <b>${pnlTxt}</b></div>
      <div class="tmeta">In: ${t.inTime} · Out: ${t.outTime}</div>
    </div>`;
  }).join("");
}

function handleIncomingTick(d) {
  if (!d || !d.ok) return;
  latestData = d;
  const cVal = Number(d.confidence || 0);
  if (cVal >= 35 && cVal < 40 && !preAlertPlayed) {
    preAlertPlayed = true;
    beepAlert();
  } else if (cVal < 35) {
    preAlertPlayed = false;
  }
  const tr = evaluateEngine(d, false);
  if (!window._viewingPast) renderUI(d, tr);
}

function startNiftyLiveStream() {
  if (liveStream) {
    try { liveStream.close(); } catch (e) {}
    liveStream = null;
  }
  liveStream = new EventSource("/api/live?symbol=NIFTY&interval=1");
  liveStream.onopen = () => { streamConnected = true; };
  liveStream.onmessage = (ev) => {
    streamConnected = true;
    try {
      const d = JSON.parse(ev.data);
      handleIncomingTick(d);
    } catch (e) {}
  };
  liveStream.onerror = () => { streamConnected = false; };
}

async function pollNifty(force = false) {
  try {
    const res = await fetch("/api/analyze?symbol=NIFTY" + (force ? "&force=1" : ""));
    const d = await res.json();
    handleIncomingTick(d);
  } catch (e) {}
}

window.manualTestSignal = () => { if (latestData) renderUI(latestData, evaluateEngine(latestData, true)); };
window.clearToday = () => { localStorage.removeItem(dayKey()); if (latestData) renderUI(latestData, []); };
window.exportPDF = () => {
  if (!loadTrades().length) { alert("No trades recorded today to export as PDF."); return; }
  window.print();
};

(function init() {
  const keep = dayKey();
  Object.keys(localStorage).forEach(k => {
    if (k !== keep && k !== "n50_lots") localStorage.removeItem(k);
  });
  sessionStorage.clear();
  pollNifty(true);
  startNiftyLiveStream();
  window.addEventListener("beforeunload", () => { if (liveStream) liveStream.close(); });
})();


window.checkPastDate = async () => {
  const dt = document.getElementById("hist-date").value;
  if (!dt) { alert("Select a date first."); return; }
  const todayIst = new Date(new Date().toLocaleString("en-US", { timeZone: "Asia/Kolkata" })).toLocaleDateString("en-CA");
  if (dt === todayIst) {
    window._viewingPast = false; document.getElementById("log-title").textContent = "TODAY'S TRADE LOG (LIVE)";
    if (latestData) renderUI(latestData, loadTrades());
    return;
  }
  document.getElementById("log-title").textContent = `LOADING ${dt}...`;
  try {
    const r = await fetch("/api/history?date=" + encodeURIComponent(dt)).then(x => x.json());
    if (!r.ok || !r.candles || r.candles.length < 50) {
      document.getElementById("log-title").textContent = `NO 1M DATA FOR ${dt} (MAX 7 DAYS)`;
      return;
    }
    const cands = r.candles, lots = getLots(), qty = getQty();
    const simTrades = [];
    let active = null;
    for (let i = 50; i < cands.length; i++) {
      const [tSec, c] = cands[i];
      const istMins = Math.floor(((tSec + 19800) % 86400) / 60);
      const hh = String(Math.floor(istMins / 60)).padStart(2, "0");
      const mm = String(istMins % 60).padStart(2, "0");
      const tStr = `${hh}:${mm}:00`;
      if (active) {
        const optMove = ((c - active.entrySpot) * (active.side === "CE" ? 1 : -1)) * 0.52;
        if (optMove >= 3.0 && !active.beLocked) { active.slPts = 1.0; active.beLocked = true; active.trailPts = 1; }
        if (optMove >= 6.0) {
          const st = Math.floor(optMove / 3.0);
          if (st > active.slPts) { active.slPts = st; active.trailPts = st; }
        }
        if (optMove >= TG_PTS) {
          simTrades.unshift({ side: active.side, strike: active.strike, entry: 150, ltp: 175, sl: Number((150 + active.slPts).toFixed(1)), tg: 175, inTime: active.inTime, outTime: tStr, status: "TARGET HIT", pnl: Math.round(TG_PTS * qty - calcFees(lots)) });
          active = null;
        } else if (optMove <= active.slPts) {
          const stName = active.beLocked ? `TRAIL EXIT (+${active.trailPts}pt)` : "SL HIT";
          simTrades.unshift({ side: active.side, strike: active.strike, entry: 150, ltp: Number((150 + active.slPts).toFixed(1)), sl: Number((150 + active.slPts).toFixed(1)), tg: 175, inTime: active.inTime, outTime: tStr, status: stName, pnl: Math.round(active.slPts * qty - calcFees(lots)) });
          active = null;
        } else if (istMins >= 915) {
          simTrades.unshift({ side: active.side, strike: active.strike, entry: 150, ltp: Number((150 + optMove).toFixed(1)), sl: Number((150 + active.slPts).toFixed(1)), tg: 175, inTime: active.inTime, outTime: tStr, status: "TIME EXIT (3:15)", pnl: Math.round(optMove * qty - calcFees(lots)) });
          active = null;
        }
        continue;
      }
      if (simTrades.length >= MAX_TRADES || istMins < 565 || istMins > 910) continue;
      const ema9 = cands.slice(i-9, i).reduce((a, b) => a + b[1], 0) / 9;
      const ema21 = cands.slice(i-21, i).reduce((a, b) => a + b[1], 0) / 21;
      const ema50 = cands.slice(i-50, i).reduce((a, b) => a + b[1], 0) / 50;
      const prevC = cands[i-1][1];
      const strike = Math.round(c / 50) * 50;
      if (ema21 > ema50 && ema9 > ema21 + 8 && c > prevC + 4) {
        active = { side: "CE", strike, entrySpot: c, inTime: tStr, slPts: -SL_PTS, beLocked: false, trailPts: 0 };
      } else if (ema21 < ema50 && ema9 < ema21 - 8 && c < prevC - 4) {
        active = { side: "PE", strike, entrySpot: c, inTime: tStr, slPts: -SL_PTS, beLocked: false, trailPts: 0 };
      }
    }
    window._viewingPast = true; document.getElementById("log-title").textContent = `BACKTEST LOG · ${dt}`;
    if (latestData) renderUI(latestData, simTrades);
  } catch (e) {
    document.getElementById("log-title").textContent = "ERROR LOADING DATE";
  }
};


window.resetToToday = () => {
  window._viewingPast = false;
  const dtEl = document.getElementById("hist-date");
  if (dtEl) dtEl.value = new Date(new Date().toLocaleString("en-US", { timeZone: "Asia/Kolkata" })).toLocaleDateString("en-CA");
  const titleEl = document.getElementById("log-title");
  if (titleEl) titleEl.textContent = "TODAY'S TRADE LOG (LIVE)";
  pollNifty(true);
};
