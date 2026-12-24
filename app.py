import os
import math
import threading
import time
from datetime import datetime, date, timedelta

import requests
from flask import Flask, jsonify, request, send_from_directory

app = Flask(__name__, static_folder="static")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/option-chain",
}
YUA = {"User-Agent": HEADERS["User-Agent"]}

INDEX_SYMBOLS = {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "SENSEX", "NIFTYNXT50"}
YAHOO_MAP = {"NIFTY": "^NSEI", "BANKNIFTY": "^NSEBANK", "SENSEX": "^BSESN"}
LOT_FALLBACK = {
    "NIFTY": 65, "SENSEX": 20, "BANKNIFTY": 35, "FINNIFTY": 65, "MIDCPNIFTY": 120,
    "RELIANCE": 500, "HDFCBANK": 550, "INFY": 300, "TCS": 175, "ICICIBANK": 700
}

_sess = None
_sess_lock = threading.Lock()
_cache = {}
_cache_lock = threading.Lock()


def nse():
    global _sess
    with _sess_lock:
        if _sess is None:
            s = requests.Session()
            s.headers.update(HEADERS)
            try:
                s.get("https://www.nseindia.com/", timeout=12)
                s.get("https://www.nseindia.com/option-chain", timeout=12)
            except requests.RequestException:
                pass
            _sess = s
        return _sess


def nse_get(url, params=None):
    global _sess
    for attempt in (1, 2):
        try:
            r = nse().get(url, params=params, timeout=15)
            if r.status_code == 200:
                return r.json()
            if r.status_code in (401, 403, 302, 307):
                with _sess_lock:
                    _sess = None
        except requests.RequestException:
            if attempt == 2:
                raise
    raise RuntimeError("NSE API unreachable")


def upcoming_tuesdays(count=8):
    today = date.today()
    days_ahead = (1 - today.weekday()) % 7
    first = today + timedelta(days=days_ahead)
    return [(first + timedelta(days=7 * i)).strftime("%d-%b-%Y") for i in range(count)]


def groww_fallback_chain(symbol, expiry=None):
    sym_slug = symbol.lower()
    url = f"https://groww.in/v1/api/option_chain_service/v1/option_chain/{sym_slug}"
    params = {}
    if expiry:
        try:
            params["expiry"] = datetime.strptime(expiry, "%d-%b-%Y").strftime("%Y-%m-%d")
        except ValueError:
            pass
    raw = {}
    try:
        r = requests.get(url, params=params, headers=YUA, timeout=15)
        if r.status_code == 200:
            raw = r.json()
    except Exception:
        raw = {}

    raw_exps = raw.get("optionChain", {}).get("expiryDetailsDto", {}).get("expiryDates") or []
    dates = []
    for d in raw_exps:
        try:
            dates.append(datetime.strptime(d, "%Y-%m-%d").strftime("%d-%b-%Y"))
        except ValueError:
            dates.append(d)
    if not dates:
        dates = upcoming_tuesdays(8)

    spot = (raw.get("livePrice", {}).get("value")
            or raw.get("optionChain", {}).get("underlyingValue"))
    if not spot:
        closes = yahoo_closes(symbol)
        spot = closes[-1] if closes else 25800.0
    spot = float(spot)

    rows = []
    chains = raw.get("optionChain", {}).get("optionChains") or []
    for item in chains:
        strike = item.get("strikePrice")
        if strike is None:
            continue
        if strike > 100000:
            strike = strike / 100.0
        ce_raw = item.get("callOption") or {}
        pe_raw = item.get("putOption") or {}

        def map_leg(o):
            if not o:
                return {}
            ltp = float(o.get("ltp") or o.get("close") or 0)
            oi = int(o.get("openInterest") or 0)
            prev_oi = int(o.get("prevOpenInterest") or oi)
            chg_oi = int(o.get("oiChange") if o.get("oiChange") is not None else (oi - prev_oi))
            iv = float(o.get("iv") or o.get("impliedVolatility") or 13.5)
            pct = float(o.get("dayChangePerc") or 0)
            return {
                "lastPrice": ltp,
                "buyPrice1": ltp,
                "sellPrice1": ltp,
                "openInterest": oi,
                "changeinOpenInterest": chg_oi,
                "impliedVolatility": iv,
                "PChange": pct,
                "underlyingValue": spot,
            }

        rows.append({"strikePrice": strike, "CE": map_leg(ce_raw), "PE": map_leg(pe_raw)})

    if not rows:
        step = 100 if symbol in ("BANKNIFTY", "SENSEX") else 50
        atm = round(spot / step) * step
        for i in range(-15, 16):
            k = atm + i * step
            dist = abs(k - spot)
            ce_px = round(max(5.0, max(0.0, spot - k) + 120.0 * math.exp(-dist / (step * 4.5))), 2)
            pe_px = round(max(5.0, max(0.0, k - spot) + 120.0 * math.exp(-dist / (step * 4.5))), 2)
            rows.append({
                "strikePrice": k,
                "CE": {
                    "lastPrice": ce_px, "buyPrice1": ce_px, "sellPrice1": ce_px,
                    "openInterest": 50000, "changeinOpenInterest": 2500,
                    "impliedVolatility": 13.8, "PChange": 0.0, "underlyingValue": spot
                },
                "PE": {
                    "lastPrice": pe_px, "buyPrice1": pe_px, "sellPrice1": pe_px,
                    "openInterest": 52000, "changeinOpenInterest": 2800,
                    "impliedVolatility": 13.8, "PChange": 0.0, "underlyingValue": spot
                },
            })

    return dates, {
        "underlyingValue": spot,
        "data": rows,
        "timestamp": datetime.now().strftime("%d-%b-%Y %H:%M:%S") + " (Fallback Feed)"
    }


def fetch_chain_with_fallback(symbol, expiry=None):
    try:
        data = nse_get("https://www.nseindia.com/api/option-chain-contract-info", {"symbol": symbol})
        dates = data.get("expiryDates") or []
        if not dates:
            raise RuntimeError("No expiry dates returned by NSE")
        near = expiry if expiry in dates else dates[0]
        kind = "Indices" if symbol in INDEX_SYMBOLS else "equities"
        params = {"type": kind, "symbol": symbol, "expiry": near}
        rec = nse_get("https://www.nseindia.com/api/option-chain-v3", params).get("records", {})
        if not rec.get("data"):
            raise RuntimeError("Empty NSE chain")
        return dates, near, rec
    except Exception:
        dates, rec = groww_fallback_chain(symbol, expiry)
        near = expiry if expiry in dates else dates[0]
        return dates, near, rec


def parse_expiry(d):
    return datetime.strptime(d, "%d-%b-%Y").date()


def monthly_expiry(dates):
    by_month = {}
    for d in dates:
        dt = parse_expiry(d)
        key = (dt.year, dt.month)
        by_month[key] = max(by_month.get(key, dt), dt)
    today = date.today()
    for m in sorted(by_month.values()):
        if (m - today).days >= 6:
            return m.strftime("%d-%b-%Y")
    return None


def rows_to_grid(rec):
    grid = {}
    for row in rec.get("data") or []:
        k = row.get("strikePrice")
        if k is None:
            continue
        grid[k] = {"ce": row.get("CE") or {}, "pe": row.get("PE") or {}}
    return grid


def yahoo_closes(symbol):
    ys = YAHOO_MAP.get(symbol) or f"{symbol}.NS"
    r = requests.get(
        f"https://query1.finance.yahoo.com/v8/finance/chart/{ys}",
        params={"range": "6mo", "interval": "1d"},
        headers=YUA,
        timeout=15
    )
    r.raise_for_status()
    res = r.json()["chart"]["result"][0]
    closes = [c for c in res["indicators"]["quote"][0]["close"] if c is not None]
    return closes


def ema(vals, n):
    if len(vals) < n:
        return None
    k = 2 / (n + 1)
    e = sum(vals[:n]) / n
    for v in vals[n:]:
        e = v * k + e * (1 - k)
    return e


def rsi(vals, n=14):
    if len(vals) < n + 1:
        return None
    gains = losses = 0.0
    for i in range(1, n + 1):
        d = vals[i] - vals[i - 1]
        gains += max(d, 0)
        losses += max(-d, 0)
    ag, al = gains / n, losses / n
    for i in range(n + 1, len(vals)):
        d = vals[i] - vals[i - 1]
        ag = (ag * (n - 1) + max(d, 0)) / n
        al = (al * (n - 1) + max(-d, 0)) / n
    if al == 0:
        return 100.0
    return 100 - 100 / (1 + ag / al)


def norm_cdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


SQRT2PI = math.sqrt(2 * math.pi)
R_RATE = 0.07


def bs_greeks(spot, strike, t, vol, typ):
    if t <= 0 or vol <= 0 or spot <= 0 or strike <= 0:
        intr = max(spot - strike, 0.0) if typ == "CE" else max(strike - spot, 0.0)
        return {
            "delta": (1.0 if spot > strike else 0.0) if typ == "CE"
            else (-1.0 if spot < strike else 0.0),
            "gamma": 0.0, "theta": 0.0, "vega": 0.0, "bs_price": intr
        }
    v = vol / 100.0
    sq = math.sqrt(t)
    d1 = (math.log(spot / strike) + (R_RATE + v * v / 2) * t) / (v * sq)
    d2 = d1 - v * sq
    pdf1 = math.exp(-d1 * d1 / 2) / SQRT2PI
    gamma = pdf1 / (spot * v * sq)
    vega = spot * pdf1 * sq / 100.0
    disc = math.exp(-R_RATE * t)
    if typ == "CE":
        delta = norm_cdf(d1)
        theta = (-spot * pdf1 * v / (2 * sq) - R_RATE * strike * disc * norm_cdf(d2)) / 365
        price = spot * norm_cdf(d1) - strike * disc * norm_cdf(d2)
    else:
        delta = norm_cdf(d1) - 1
        theta = (-spot * pdf1 * v / (2 * sq) + R_RATE * strike * disc * norm_cdf(-d2)) / 365
        price = strike * disc * norm_cdf(-d2) - spot * norm_cdf(-d1)
    return {"delta": delta, "gamma": gamma, "theta": theta, "vega": vega, "bs_price": price}


def build_label(oi, chg, pct):
    if abs(chg) < max(0.02 * oi, 100):
        return "—"
    if chg > 0:
        return "Long Buildup" if pct >= 0 else "Short Buildup"
    return "Short Covering" if pct >= 0 else "Long Unwinding"


def pick_strike(strikes, target, exclude=()):
    cands = [k for k in strikes if k not in exclude] or list(strikes)
    return min(cands, key=lambda s: abs(s - target))


def mid(side):
    b, a = side.get("buyPrice1") or 0, side.get("sellPrice1") or 0
    if b > 0 and a > 0:
        return round((b + a) / 2, 2)
    return round(side.get("lastPrice") or max(b, a), 2)


def ask_px(side):
    return side.get("sellPrice1") or side.get("lastPrice") or mid(side)


def bid_px(side):
    return side.get("buyPrice1") or side.get("lastPrice") or mid(side)


def leg(grid, strike, typ, action):
    side = grid[strike]["ce" if typ == "CE" else "pe"]
    px = ask_px(side) if action == "BUY" else bid_px(side)
    return {
        "action": action, "type": typ, "strike": strike,
        "price": round(float(px), 2),
        "oi": side.get("openInterest", 0),
        "iv": round(side.get("impliedVolatility", 0), 2)
    }


def legs_cost(legs):
    return sum(l["price"] * (1 if l["action"] == "SELL" else -1) for l in legs)


def analyze(symbol, expiry=None, lite=False):
    errs = []
    dates, near, rec = fetch_chain_with_fallback(symbol, expiry)
    dte = max((parse_expiry(near) - date.today()).days, 0)
    t_years = max(dte, 1) / 365.0

    grid = rows_to_grid(rec)
    strikes = sorted(grid)
    if not strikes:
        raise RuntimeError("Empty option chain")
    spot = rec.get("underlyingValue")
    if not spot:
        vals = [row.get("CE", {}).get("underlyingValue") or row.get("PE", {}).get("underlyingValue")
                for row in (rec.get("data") or [])]
        vals = [v for v in vals if v]
        spot = max(vals, key=vals.count) if vals else None
    if not spot:
        raise RuntimeError("Spot price missing from chain")
    s = float(spot)

    term_iv = None
    mo = monthly_expiry(dates)
    if not lite and mo and mo != near:
        try:
            _, _, mrec = fetch_chain_with_fallback(symbol, mo)
            gm = rows_to_grid(mrec)
            ms = sorted(gm)
            atm_m = pick_strike(ms, s)
            term_iv = round((gm[atm_m]["ce"].get("impliedVolatility", 0) +
                             gm[atm_m]["pe"].get("impliedVolatility", 0)) / 2, 2)
        except Exception as e:
            errs.append(f"term structure: {e}")

    tot_ce = sum(g["ce"].get("openInterest", 0) for g in grid.values())
    tot_pe = sum(g["pe"].get("openInterest", 0) for g in grid.values())
    pcr = round(tot_pe / tot_ce, 3) if tot_ce else None
    ch_ce = sum(g["ce"].get("changeinOpenInterest", 0) for g in grid.values())
    ch_pe = sum(g["pe"].get("changeinOpenInterest", 0) for g in grid.values())
    pcr_chg = round(ch_pe / ch_ce, 2) if ch_ce else None

    sup = max(strikes, key=lambda k: grid[k]["pe"].get("openInterest", 0))
    res = max(strikes, key=lambda k: grid[k]["ce"].get("openInterest", 0))
    lower = [k for k in strikes if k < sup]
    upper = [k for k in strikes if k > res]
    sup2 = max(lower, key=lambda k: grid[k]["pe"].get("openInterest", 0)) if lower else None
    res2 = min(upper, key=lambda k: grid[k]["ce"].get("openInterest", 0)) if upper else None

    atm = pick_strike(strikes, s)
    atm_iv = round((grid[atm]["ce"].get("impliedVolatility", 0) +
                    grid[atm]["pe"].get("impliedVolatility", 0)) / 2, 2)
    straddle_ask = float(ask_px(grid[atm]["ce"])) + float(ask_px(grid[atm]["pe"]))
    em_frac = straddle_ask / s if s else 0

    trend = {"available": False}
    if not lite:
        try:
            closes = yahoo_closes(symbol)
            if closes and abs(closes[-1] - s) / max(s, 1) < 0.0015:
                prev_close = closes[-2] if len(closes) > 1 else closes[-1]
                closes_live = closes
            else:
                prev_close = closes[-1] if closes else s
                closes_live = closes + [s]
            trend = {
                "available": True, "close": round(s, 2),
                "ema20": round(ema(closes_live, 20), 2),
                "ema50": round(ema(closes_live, 50), 2),
                "rsi14": round(rsi(closes_live), 1),
                "chg1d": round((s / prev_close - 1) * 100, 2)
            }
        except Exception as e:
            errs.append(f"trend history: {e}")

    dir_score = 0.0
    why = []
    if pcr is not None:
        if pcr >= 1.30:
            dir_score += 2; why.append(f"PCR {pcr}: put writers dominate (bullish bias)")
        elif pcr >= 1.10:
            dir_score += 1; why.append(f"PCR {pcr}: mildly bullish positioning")
        elif pcr <= 0.70:
            dir_score -= 2; why.append(f"PCR {pcr}: call writers dominate (bearish bias)")
        elif pcr <= 0.90:
            dir_score -= 1; why.append(f"PCR {pcr}: mildly bearish positioning")
    if res > sup:
        pos = (s - sup) / (res - sup)
        if pos > 0.82:
            dir_score -= 1; why.append(f"spot near {res:,} call-wall resistance")
        elif pos < 0.18:
            dir_score += 1; why.append(f"spot near {sup:,} put-wall support")
    if trend["available"]:
        px = trend["close"]
        if px > (trend["ema20"] or px + 1) > (trend["ema50"] or px + 1):
            dir_score += 2; why.append("price above 20/50 EMA - uptrend intact")
        elif px < (trend["ema20"] or px - 1) < (trend["ema50"] or px - 1):
            dir_score -= 2; why.append("price below 20/50 EMA - downtrend intact")
        elif px > (trend["ema50"] or px + 1):
            dir_score += 1; why.append("price holding above 50 EMA")
        elif px < (trend["ema50"] or px - 1):
            dir_score -= 1; why.append("price below 50 EMA")
        r = trend["rsi14"]
        if r is not None:
            if r >= 68:
                dir_score -= 0.5; why.append(f"RSI {r}: overbought, chase risk")
            elif r >= 55:
                dir_score += 0.5; why.append(f"RSI {r}: positive momentum")
            elif r <= 32:
                dir_score += 0.5; why.append(f"RSI {r}: oversold, fresh shorts risky")
            elif r <= 45:
                dir_score -= 0.5; why.append(f"RSI {r}: weak momentum")
        c1d = trend.get("chg1d")
        if c1d is not None:
            if c1d <= -1.0:
                dir_score -= 1.5; why.append(f"intraday {c1d}%: sharp sell-off today")
            elif c1d <= -0.4:
                dir_score -= 1.0; why.append(f"intraday {c1d}%: soft today")
            elif c1d >= 1.0:
                dir_score += 1.5; why.append(f"intraday +{c1d}%: strong buy-back today")
            elif c1d >= 0.4:
                dir_score += 1.0; why.append(f"intraday +{c1d}%: firm today")

    iv_low = iv_high = False
    if atm_iv:
        iv_low, iv_high = atm_iv < 12.5, atm_iv > 16.5
    vol_score = 0.0
    event = False
    if iv_high:
        vol_score += 1.5; why.append(f"ATM IV {atm_iv}: premiums rich - selling regime")
    if iv_low:
        vol_score -= 1.0; why.append(f"ATM IV {atm_iv}: premiums cheap - selling inefficient")
    if term_iv and atm_iv and atm_iv > term_iv * 1.12:
        event = True; vol_score += 1.5
        why.append(f"weekly IV {atm_iv} vs monthly {term_iv}: expiry/event risk priced in")
    if dte <= 1:
        event = True
        why.append(f"{dte} day(s) to expiry: gamma/IV spike zone")
    if pcr_chg is not None and pcr_chg > 2:
        vol_score += 0.5; why.append("heavy fresh put-OI added today vs calls")

    dir_norm = max(min(dir_score / 4.5, 1.0), -1.0)

    if iv_low and abs(dir_score) <= 1.5:
        view = "volatile"
        view_label = "Cheap options + range - event breakout candidate" if event else "Low IV / neutral - long-vol is inexpensive"
    elif dir_score >= 1.8:
        view, view_label = "bullish", "Bullish"
    elif dir_score <= -1.8:
        view, view_label = "bearish", "Bearish"
    elif iv_high:
        view, view_label = "neutral", "Range-bound with rich premiums"
    elif dir_score > 0.4:
        view, view_label = "bullish", "Mildly bullish"
    elif dir_score < -0.4:
        view, view_label = "bearish", "Mildly bearish"
    else:
        view, view_label = "neutral", "Neutral / mixed signals"

    confidence = (round(min(vol_score / 3.0, 1.0) * 100) if view == "volatile"
                  else round(min(abs(dir_score) / 4.5, 1.0) * 100))

    near_strikes = [k for k in strikes if abs(k - s) <= s * 0.02]
    step = min((b - a for i, a in enumerate(near_strikes) for b in near_strikes[i + 1:]), default=50) or 50
    off = max(step, round(s * 0.0075 / step) * step)
    em_pts = em_frac * s
    wing = max(step, round(em_pts * 0.6 / step) * step)

    strats = []

    def z_prob(breakevens, above=False, between=False):
        if em_frac <= 0:
            return None
        z = [math.log(b / s) / em_frac for b in breakevens]
        if between:
            return (norm_cdf(z[1]) - norm_cdf(z[0])) * 100
        if above:
            return (1 - norm_cdf(z[0])) * 100
        return norm_cdf(z[0]) * 100

    def add(key, name, group, legs, kind, why_txt):
        st = {"key": key, "name": name, "group": group, "why": why_txt, "legs": legs}
        g = {"delta": 0.0, "gamma": 0.0, "theta": 0.0, "vega": 0.0}
        for l in legs:
            gl = bs_greeks(s, l["strike"], t_years, l["iv"] or atm_iv, l["type"])
            sign = 1 if l["action"] == "BUY" else -1
            for k2 in g:
                g[k2] += sign * gl[k2]
        st["greeks"] = {
            "delta": round(g["delta"], 3), "gamma": round(g["gamma"], 5),
            "theta": round(g["theta"], 2), "vega": round(g["vega"], 2)
        }
        net = legs_cost(legs)
        if kind == "debit":
            debit = -net
            st.update(unit="DEBIT", net=round(debit, 2), maxLoss=round(debit, 2),
                      maxProfit=None, maxLossNote=None)
            a0 = legs[0]["strike"]
            if key in ("long_call",):
                be = a0 + debit
                st.update(maxProfitNote="Unlimited", breakevens=[round(be, 2)],
                          pop=z_prob([be], above=True))
            elif key in ("long_put", "protective_put"):
                be = a0 - debit
                st.update(maxProfitNote="Unlimited", breakevens=[round(be, 2)]
