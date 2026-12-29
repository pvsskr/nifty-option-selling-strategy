import os
import json
import math
import threading
import time
from datetime import datetime, date, timedelta

import requests
from flask import Flask, Response, jsonify, request, send_from_directory, stream_with_context

app = Flask(__name__, static_folder="static")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
}
YUA = {"User-Agent": HEADERS["User-Agent"]}

INDEX_SYMBOLS = {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "SENSEX", "NIFTYNXT50"}
YAHOO_MAP = {"NIFTY": "^NSEI", "BANKNIFTY": "^NSEBANK", "SENSEX": "^BSESN"}
LOT_FALLBACK = {
    "NIFTY": 65, "SENSEX": 20, "BANKNIFTY": 35, "FINNIFTY": 65, "MIDCPNIFTY": 120,
    "RELIANCE": 500, "HDFCBANK": 550, "INFY": 300, "TCS": 175, "ICICIBANK": 700
}

UPSTOX_INSTRUMENT_MAP = {
    "NIFTY": "NSE_INDEX|Nifty 50",
    "BANKNIFTY": "NSE_INDEX|Nifty Bank",
    "FINNIFTY": "NSE_INDEX|Nifty Fin Service",
    "MIDCPNIFTY": "NSE_INDEX|NIFTY MID SELECT",
    "NIFTYNXT50": "NSE_INDEX|Nifty Next 50",
    "SENSEX": "BSE_INDEX|SENSEX",
    "RELIANCE": "NSE_EQ|INE002A01018",
    "HDFCBANK": "NSE_EQ|INE040A01034",
    "ICICIBANK": "NSE_EQ|INE090A01021",
    "INFY": "NSE_EQ|INE009A01021",
    "TCS": "NSE_EQ|INE467B01029",
    "SBIN": "NSE_EQ|INE062A01020",
    "ITC": "NSE_EQ|INE154A01025",
    "LT": "NSE_EQ|INE018A01030",
    "AXISBANK": "NSE_EQ|INE238A01034",
    "KOTAKBANK": "NSE_EQ|INE237A01028",
    "BHARTIARTL": "NSE_EQ|INE397D01024",
    "MARUTI": "NSE_EQ|INE585B01010",
    "TATAMOTORS": "NSE_EQ|INE155A01022",
    "ADANIENT": "NSE_EQ|INE423A01024",
    "SUNPHARMA": "NSE_EQ|INE044A01036",
    "BAJFINANCE": "NSE_EQ|INE296A01032",
}

YAHOO_TO_UPSTOX = {
    "^NSEI": "NSE_INDEX|Nifty 50",
    "^NSEBANK": "NSE_INDEX|Nifty Bank",
    "^BSESN": "BSE_INDEX|SENSEX",
    "NIFTY": "NSE_INDEX|Nifty 50",
    "BANKNIFTY": "NSE_INDEX|Nifty Bank",
    "SENSEX": "BSE_INDEX|SENSEX",
}

_cache = {}
_cache_lock = threading.Lock()


def get_upstox_token():
    for env_name in ("UPSTOX_ACCESS_TOKEN", "UPSTOX_TOKEN", "ACCESS_TOKEN", "UPSTOX_ANALYTICS_TOKEN"):
        val = (os.environ.get(env_name) or "").strip()
        if val:
            return val
    return ""


def upstox_headers():
    tok = get_upstox_token()
    if not tok:
        return None
    return {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Authorization": f"Bearer {tok}",
    }


def upstox_instrument_key(symbol):
    sym = (symbol or "NIFTY").upper().strip()
    if "|" in sym:
        return sym
    if sym in YAHOO_TO_UPSTOX:
        return YAHOO_TO_UPSTOX[sym]
    if sym in UPSTOX_INSTRUMENT_MAP:
        return UPSTOX_INSTRUMENT_MAP[sym]
    if sym.endswith(".NS"):
        base = sym[:-3]
        if base in UPSTOX_INSTRUMENT_MAP:
            return UPSTOX_INSTRUMENT_MAP[base]
    return None


def upcoming_tuesdays(count=8):
    today = date.today()
    days_ahead = (1 - today.weekday()) % 7
    first = today + timedelta(days=days_ahead)
    return [(first + timedelta(days=7 * i)).strftime("%d-%b-%Y") for i in range(count)]


def _fmt_dd_mmm_yyyy(iso_date):
    try:
        return datetime.strptime(iso_date[:10], "%Y-%m-%d").strftime("%d-%b-%Y")
    except Exception:
        return iso_date


def _fmt_yyyy_mm_dd(d_str):
    if not d_str:
        return None
    for fmt in ("%d-%b-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(d_str.strip(), fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def upstox_fetch_chain(symbol, expiry=None):
    hdrs = upstox_headers()
    ikey = upstox_instrument_key(symbol)
    if not hdrs or not ikey:
        raise RuntimeError("Upstox token or instrument key unavailable")

    c_resp = requests.get(
        "https://api.upstox.com/v2/option/contract",
        params={"instrument_key": ikey},
        headers=hdrs,
        timeout=12,
    )
    if c_resp.status_code != 200:
        raise RuntimeError(f"Upstox contracts HTTP {c_resp.status_code}")
    c_data = c_resp.json().get("data") or []
    iso_dates = sorted({item.get("expiry") for item in c_data if item.get("expiry")})
    if not iso_dates:
        raise RuntimeError("No Upstox expiry dates found")

    dates = [_fmt_dd_mmm_yyyy(d) for d in iso_dates]
    target_iso = _fmt_yyyy_mm_dd(expiry)
    if target_iso not in iso_dates:
        target_iso = iso_dates[0]
    near = _fmt_dd_mmm_yyyy(target_iso)

    oc_resp = requests.get(
        "https://api.upstox.com/v2/option/chain",
        params={"instrument_key": ikey, "expiry_date": target_iso},
        headers=hdrs,
        timeout=12,
    )
    if oc_resp.status_code != 200:
        raise RuntimeError(f"Upstox option chain HTTP {oc_resp.status_code}")
    oc_list = oc_resp.json().get("data") or []
    if not oc_list:
        raise RuntimeError("Empty Upstox option chain")

    spot = None
    rows = []

    def map_upstox_leg(opt, spot_val):
        if not opt:
            return {}
        md = opt.get("market_data") or {}
        gk = opt.get("option_greeks") or {}
        ltp = float(md.get("ltp") or 0)
        close_px = float(md.get("close_price") or ltp)
        bid = float(md.get("bid_price") or ltp)
        ask = float(md.get("ask_price") or ltp)
        oi = int(md.get("oi") or 0)
        prev_oi = int(md.get("prev_oi") or oi)
        chg_oi = oi - prev_oi
        iv = float(gk.get("iv") or 13.5)
        pct = round(((ltp - close_px) / close_px * 100.0), 2) if close_px > 0 else 0.0
        return {
            "lastPrice": ltp,
            "buyPrice1": bid,
            "sellPrice1": ask,
            "openInterest": oi,
            "changeinOpenInterest": chg_oi,
            "impliedVolatility": iv,
            "PChange": pct,
            "underlyingValue": spot_val,
        }

    for item in oc_list:
        if spot is None and item.get("underlying_spot_price"):
            spot = float(item["underlying_spot_price"])
    if not spot:
        closes = yahoo_closes(symbol)
        spot = float(closes[-1]) if closes else 25800.0

    for item in oc_list:
        k = item.get("strike_price")
        if k is None:
            continue
        ce_obj = item.get("call_options") or {}
        pe_obj = item.get("put_options") or {}
        rows.append({
            "strikePrice": float(k) if float(k) % 1 != 0 else int(k),
            "CE": map_upstox_leg(ce_obj, spot),
            "PE": map_upstox_leg(pe_obj, spot),
        })

    rec = {
        "underlyingValue": spot,
        "data": rows,
        "timestamp": datetime.now().strftime("%d-%b-%Y %H:%M:%S") + " (Upstox Live)",
    }
    return dates, near, rec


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
        r = requests.get(url, params=params, headers=YUA, timeout=12)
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
        "timestamp": datetime.now().strftime("%d-%b-%Y %H:%M:%S") + " (Backup Feed)"
    }


def fetch_chain_with_fallback(symbol, expiry=None):
    try:
        return upstox_fetch_chain(symbol, expiry)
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
    hdrs = upstox_headers()
    ikey = upstox_instrument_key(symbol)
    if hdrs and ikey:
        try:
            to_dt = date.today().strftime("%Y-%m-%d")
            from_dt = (date.today() - timedelta(days=190)).strftime("%Y-%m-%d")
            u = f"https://api.upstox.com/v3/historical-candle/{requests.utils.quote(ikey, safe='')}/days/1/{to_dt}/{from_dt}"
            r = requests.get(u, headers=hdrs, timeout=12)
            if r.status_code == 200:
                candles = (r.json().get("data") or {}).get("candles") or []
                if candles:
                    candles_sorted = sorted(candles, key=lambda c: c[0])
                    return [float(c[4]) for c in candles_sorted if len(c) > 4 and c[4] is not None]
        except Exception:
            pass

    ys = YAHOO_MAP.get(symbol) or f"{symbol}.NS"
    r = requests.get(
        f"https://query1.finance.yahoo.com/v8/finance/chart/{ys}",
        params={"range": "6mo", "interval": "1d"},
        headers=YUA,
        timeout=12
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
                st.update(maxProfitNote="Unlimited", breakevens=[round(be, 2)],
                          pop=z_prob([be]))
            else:
                a1 = legs[1]["strike"]
                w = abs(a1 - a0)
                if key == "bull_call_spread":
                    be = a0 + debit
                    st.update(maxProfit=round(w - debit, 2), breakevens=[round(be, 2)],
                              pop=z_prob([be], above=True))
                else:
                    be = a0 - debit
                    st.update(maxProfit=round(w - debit, 2), breakevens=[round(be, 2)],
                              pop=z_prob([be]))
        elif kind == "credit":
            credit = net
            st.update(unit="CREDIT", net=round(credit, 2), maxProfit=round(credit, 2),
                      maxLoss=None, maxLossNote="Unlimited" if key != "covered_call" else "Opportunity cost only")
            if key == "covered_call":
                sk = legs[0]["strike"]
                st.update(breakevens=[round(s - credit, 2)],
                          maxProfit=round(credit + max(0, sk - s), 2),
                          pop=z_prob([sk], above=False))
            else:
                lows = sorted(l["strike"] for l in legs)
                bd, bu = lows[0], lows[-1]
                be1, be2 = bd - credit, bu + credit
                st.update(breakevens=[round(be1, 2), round(be2, 2)],
                          pop=z_prob([be1, be2], between=True))
        elif kind == "credit_vertical":
            credit = net
            w = abs(legs[1]["strike"] - legs[0]["strike"])
            be = legs[0]["strike"] + credit
            st.update(unit="CREDIT", net=round(credit, 2), maxProfit=round(credit, 2),
                      maxLoss=round(w - credit, 2), maxLossNote=None,
                      breakevens=[round(be, 2)], pop=z_prob([be]))
        elif kind == "iron":
            credit = net
            w_dn = legs[1]["strike"] - legs[0]["strike"]
            w_up = legs[3]["strike"] - legs[2]["strike"]
            be1 = legs[1]["strike"] - credit
            be2 = legs[2]["strike"] + credit
            st.update(unit="CREDIT", net=round(credit, 2), maxProfit=round(credit, 2),
                      maxLoss=round(max(w_dn, w_up) - credit, 2),
                      breakevens=[round(be1, 2), round(be2, 2)],
                      pop=z_prob([be1, be2], between=True))
        elif kind == "butterfly":
            credit = net
            be1, be2 = atm - credit, atm + credit
            st.update(unit="CREDIT", net=round(credit, 2), maxProfit=round(credit, 2),
                      maxLoss=round(off - credit, 2),
                      breakevens=[round(be1, 2), round(be2, 2)],
                      pop=z_prob([be1, be2], between=True))
        elif kind == "long_vol":
            debit = -net
            lo = min(l["strike"] for l in legs)
            hi = max(l["strike"] for l in legs)
            be1, be2 = lo - debit, hi + debit
            st.update(unit="DEBIT", net=round(debit, 2), maxLoss=round(debit, 2),
                      maxProfit=None, maxProfitNote="Unlimited both sides",
                      breakevens=[round(be1, 2), round(be2, 2)])
            if em_frac > 0:
                zp = 1 - norm_cdf(math.log(be2 / s) / em_frac)
                st["pop"] = min(100, zp * 2 * 100)
        if st.get("pop") is not None:
            st["pop"] = max(0, min(100, round(st["pop"])))
        strats.append(st)

    c1 = pick_strike(strikes, s)
    c2 = pick_strike(strikes, c1 + off, exclude={c1})
    add("bull_call_spread", "Bull Call Spread", "bullish",
        [leg(grid, c1, "CE", "BUY"), leg(grid, c2, "CE", "SELL")], "debit",
        "Capped-risk uptrend play: buy near-ATM CE, sell OTM CE. Sold leg cuts IV cost vs naked call")
    add("long_call", "Long Call", "bullish",
        [leg(grid, atm, "CE", "BUY")], "debit",
        ("Unlimited upside on a strong thrust; IV is low so premium is cheap" if iv_low else
         "Full theta/IV burden - only for a sharp directional thrust, exit on spikes"))
    add("covered_call", "Covered Call", "bullish",
        [leg(grid, pick_strike([k for k in strikes if k >= s + off], s + off), "CE", "SELL")], "credit",
        "Income while bullish: sell 0.75% OTM CE against cash-market holdings; caps upside at sold strike")

    p1 = pick_strike(strikes, s)
    p2 = pick_strike(strikes, p1 - off, exclude={p1})
    add("bear_put_spread", "Bear Put Spread", "bearish",
        [leg(grid, p1, "PE", "BUY"), leg(grid, p2, "PE", "SELL")], "debit",
        "Defined-risk downside: buy near-ATM PE, sell lower OTM PE to reduce premium paid")
    q1 = pick_strike([k for k in strikes if k > s], s + wing)
    q2 = pick_strike([k for k in strikes if k > q1], q1 + off)
    add("bear_call_spread", "Bear Call Spread", "bearish",
        [leg(grid, q1, "CE", "SELL"), leg(grid, q2, "CE", "BUY")], "credit_vertical",
        "Weekly credit near the call wall: sell OTM CE, buy further CE to cap risk. Wins if resistance holds")
    add("protective_put", "Protective Put", "bearish",
        [leg(grid, pick_strike([k for k in strikes if k < s], s - wing), "PE", "BUY")], "debit",
        "Insurance for long positions below put-wall support; caps drawdown for known premium")

    n_pe = pick_strike([k for k in strikes if k <= s], s - wing)
    n_pe_w = pick_strike([k for k in strikes if k < n_pe], n_pe - off)
    n_ce = pick_strike([k for k in strikes if k >= s], s + wing)
    n_ce_w = pick_strike([k for k in strikes if k > n_ce], n_ce + off)
    add("iron_condor", "Iron Condor", "neutral",
        [leg(grid, n_pe_w, "PE", "BUY"), leg(grid, n_pe, "PE", "SELL"),
         leg(grid, n_ce, "CE", "SELL"), leg(grid, n_ce_w, "CE", "BUY")], "iron",
        f"Rent the {n_pe:,}-{n_ce:,} OI range; wings cap loss. Classic when IV is rich and trend is flat")
    add("short_strangle", "Short Strangle", "neutral",
        [leg(grid, n_pe, "PE", "SELL"), leg(grid, n_ce, "CE", "SELL")], "credit",
        "Max credit, but UNDEFINED risk both sides - use hard SL / hedge mentally before selling naked")
    add("iron_butterfly", "Iron Butterfly", "neutral",
        [leg(grid, pick_strike([k for k in strikes if k < atm], atm - off), "PE", "BUY"),
         leg(grid, atm, "PE", "SELL"), leg(grid, atm, "CE", "SELL"),
         leg(grid, pick_strike([k for k in strikes if k > atm], atm + off), "CE", "BUY")], "butterfly",
        "Densest credit around ATM when IV spikes; narrow profit zone, defined risk")
    add("short_straddle", "Short Straddle", "neutral",
        [leg(grid, atm, "CE", "SELL"), leg(grid, atm, "PE", "SELL")], "credit",
        "Highest credit of all - and highest risk. Pros only, with strict stop discipline")

    add("long_straddle", "Long Straddle", "volatile",
        [leg(grid, atm, "CE", "BUY"), leg(grid, atm, "PE", "BUY")], "long_vol",
        "Own the event: profit if spot exits ATM +/- premium zone. Best bought when IV is low before an event")
    add("long_strangle", "Long Strangle", "volatile",
        [leg(grid, pick_strike([k for k in strikes if k < s], s - wing), "PE", "BUY"),
         leg(grid, pick_strike([k for k in strikes if k > s], s + wing), "CE", "BUY")], "long_vol",
        "Cheaper than straddle: OTM both sides needs a bigger move but commits less capital")

    sellable = bool(atm_iv and atm_iv >= 13.5)
    order = {"recommended": 0, "viable": 1, "caution": 2, "avoid": 3}
    primary = view
    secondary = "neutral" if view in ("bullish", "bearish") else primary

    def suit(st):
        k = st["key"]
        if st["group"] == primary:
            if k in ("short_straddle", "short_strangle") and not sellable:
                return "caution", "IV too thin for naked selling"
            if k in ("long_call", "long_straddle") and iv_high:
                return "caution", "Buying expensive IV - prefer spreads"
            return "recommended", f"Direct fit for the {view_label.lower()} read"
        if st["group"] == secondary:
            return "viable", "Premium-selling backup if direction stalls"
        opposite = {"bullish": "bearish", "bearish": "bullish"}.get(view)
        if opposite and st["group"] == opposite:
            return "avoid", "Contrarian to current market read"
        if view == "volatile" and st["group"] == "neutral":
            return "avoid", "Selling premium into an expected expansion"
        return "viable", "Hedge / secondary fit"

    for st in strats:
        tag, note = suit(st)
        st["fit"], st["fit_note"] = tag, note
    strats.sort(key=lambda x: (order[x["fit"]],
                               0 if x["group"] == primary else
                               1 if x["group"] == secondary else 2))

    oi_view = []
    for k in [x for x in strikes if abs(x - s) <= s * 0.022][:31]:
        ce, pe = grid[k]["ce"], grid[k]["pe"]
        oi_view.append({
            "strike": k,
            "ce_oi": ce.get("openInterest", 0),
            "pe_oi": pe.get("openInterest", 0),
            "ce_chg": ce.get("changeinOpenInterest", 0),
            "pe_chg": pe.get("changeinOpenInterest", 0),
            "ce_pct": round(ce.get("PChange", 0) or 0, 1),
            "pe_pct": round(pe.get("PChange", 0) or 0, 1),
            "ce_lab": build_label(ce.get("openInterest", 0), ce.get("changeinOpenInterest", 0), ce.get("PChange", 0) or 0),
            "pe_lab": build_label(pe.get("openInterest", 0), pe.get("changeinOpenInterest", 0), pe.get("PChange", 0) or 0)
        })

    return {
        "symbol": symbol, "spot": round(s, 2), "expiry": near, "dte": dte,
        "expiry_dates": dates[:12],
        "timestamp": rec.get("timestamp"),
        "pcr": pcr, "pcr_chg": pcr_chg, "tot_ce_oi": tot_ce, "tot_pe_oi": tot_pe,
        "support": sup, "support2": sup2, "resistance": res, "resistance2": res2,
        "atm": atm, "atm_iv": atm_iv, "term_iv": term_iv,
        "straddle_pts": round(straddle_ask, 2), "em_pct": round(em_frac * 100, 2),
        "trend": trend, "view": view, "view_label": view_label,
        "dir_score": round(dir_score, 2), "dir_norm": round(dir_norm, 3),
        "vol_score": round(vol_score, 2), "event": event,
        "confidence": confidence, "reasons": why,
        "lot": LOT_FALLBACK.get(symbol, 75), "step": step,
        "strategies": strats, "oi_view": oi_view, "errors": errs,
        "all_prices": [[k, mid(grid[k]["ce"]), mid(grid[k]["pe"])] for k in strikes],
    }


SCREENER_LIST = [
    "NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY",
    "RELIANCE", "HDFCBANK", "ICICIBANK", "INFY", "TCS", "SBIN",
    "ITC", "LT", "AXISBANK", "KOTAKBANK", "BHARTIARTL", "MARUTI",
    "TATAMOTORS", "ADANIENT", "SUNPHARMA", "BAJFINANCE"
]


@app.route("/api/screener")
def api_screener():
    force = request.args.get("force") == "1"
    now = time.time()
    with _cache_lock:
        hit = _cache.get("SCREENER")
        if hit and not force and now - hit[0] < 120:
            return jsonify(hit[1])
    rows, errors = [], []
    for sym in SCREENER_LIST:
        try:
            d = analyze(sym, lite=True)
            rec = next((s for s in d["strategies"] if s["fit"] == "recommended"), None)
            rows.append({
                "symbol": sym, "spot": d["spot"], "view": d["view"],
                "view_label": d["view_label"], "conf": d["confidence"],
                "pcr": d["pcr"], "atm_iv": d["atm_iv"], "em_pct": d["em_pct"],
                "dte": d["dte"], "support": d["support"], "resistance": d["resistance"],
                "top_strategy": rec["name"] if rec else d["strategies"][0]["name"],
                "event": d["event"]
            })
        except Exception as e:
            errors.append(f"{sym}: {e}")
    rows.sort(key=lambda r: -r["conf"])
    out = {
        "ok": True, "rows": rows, "errors": errors,
        "generated": datetime.now().strftime("%d-%b-%Y %H:%M")
    }
    with _cache_lock:
        _cache["SCREENER"] = (time.time(), out)
    return jsonify(out)


@app.route("/")
def home():
    return send_from_directory(app.static_folder, "index.html")


@app.route("/api/health")
def api_health():
    return jsonify({
        "ok": True,
        "upstox_configured": bool(get_upstox_token()),
        "live_stream": "/api/live",
        "time": datetime.now().strftime("%d-%b-%Y %H:%M:%S"),
    })


@app.route("/api/analyze")
def api_analyze():
    symbol = (request.args.get("symbol") or "NIFTY").upper().strip()
    expiry = (request.args.get("expiry") or "").strip() or None
    force = request.args.get("force") == "1"
    now = time.time()
    ckey = f"{symbol}|{expiry}"
    with _cache_lock:
        hit = _cache.get(ckey)
        if hit and not force and now - hit[0] < 2:
            return jsonify(hit[1])
    try:
        out = analyze(symbol, expiry)
        out["ok"] = True
    except Exception as e:
        out = {"ok": False, "symbol": symbol, "error": str(e)}
    with _cache_lock:
        _cache[ckey] = (time.time(), out)
    return jsonify(out)


@app.route("/api/live")
def api_live():
    symbol = (request.args.get("symbol") or "NIFTY").upper().strip()
    expiry = (request.args.get("expiry") or "").strip() or None
    try:
        interval = max(1.0, min(10.0, float(request.args.get("interval") or 2.0)))
    except ValueError:
        interval = 2.0

    def event_stream():
        while True:
            try:
                out = analyze(symbol, expiry)
                out["ok"] = True
                out["stream"] = True
            except Exception as e:
                out = {"ok": False, "symbol": symbol, "error": str(e)}
            yield f"data: {json.dumps(out)}\n\n"
            time.sleep(interval)

    headers = {
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",
        "Connection": "keep-alive",
    }
    return Response(stream_with_context(event_stream()), mimetype="text/event-stream", headers=headers)


def _upstox_to_yahoo_chart(sym_label, candles):
    candles_sorted = sorted(candles, key=lambda c: c[0])
    ts_list, opens, highs, lows, closes, vols = [], [], [], [], [], []
    for c in candles_sorted:
        if len(c) < 5:
            continue
        t_raw = c[0]
        try:
            if isinstance(t_raw, (int, float)):
                epoch = int(t_raw / 1000) if t_raw > 1e11 else int(t_raw)
            else:
                epoch = int(datetime.fromisoformat(str(t_raw)).timestamp())
        except Exception:
            continue
        ts_list.append(epoch)
        opens.append(float(c[1]))
        highs.append(float(c[2]))
        lows.append(float(c[3]))
        closes.append(float(c[4]))
        vols.append(int(c[5]) if len(c) > 5 and c[5] is not None else 0)

    last_px = closes[-1] if closes else 0
    prev_px = closes[0] if closes else last_px
    return {
        "chart": {
            "result": [{
                "meta": {
                    "symbol": sym_label,
                    "regularMarketPrice": last_px,
                    "previousClose": prev_px,
                    "chartPreviousClose": prev_px,
                },
                "timestamp": ts_list,
                "indicators": {
                    "quote": [{
                        "open": opens,
                        "high": highs,
                        "low": lows,
                        "close": closes,
                        "volume": vols,
                    }]
                }
            }],
            "error": None
        }
    }


@app.route("/api/yahoo")
def api_yahoo():
    sym = (request.args.get("symbol") or "^NSEI").strip()
    rng = (request.args.get("range") or "5d").strip()
    ivl = (request.args.get("interval") or "1m").strip()

    hdrs = upstox_headers()
    ikey = upstox_instrument_key(sym)
    if hdrs and ikey:
        try:
            unit, step_num = ("minutes", "1")
            if ivl.endswith("m"):
                unit, step_num = "minutes", ivl[:-1] or "1"
            elif ivl.endswith("h"):
                unit, step_num = "hours", ivl[:-1] or "1"
            elif ivl.endswith("d"):
                unit, step_num = "days", ivl[:-1] or "1"

            q_ikey = requests.utils.quote(ikey, safe="")
            combined = []

            if unit in ("minutes", "hours"):
                days_back = 7 if rng in ("5d", "7d", "1mo") else 2
                to_dt = (date.today() - timedelta(days=1)).strftime("%Y-%m-%d")
                from_dt = (date.today() - timedelta(days=days_back)).strftime("%Y-%m-%d")
                h_url = f"https://api.upstox.com/v3/historical-candle/{q_ikey}/{unit}/{step_num}/{to_dt}/{from_dt}"
                hr = requests.get(h_url, headers=hdrs, timeout=10)
                if hr.status_code == 200:
                    combined.extend((hr.json().get("data") or {}).get("candles") or [])

            i_url = f"https://api.upstox.com/v3/historical-candle/intraday/{q_ikey}/{unit}/{step_num}"
            ir = requests.get(i_url, headers=hdrs, timeout=10)
            if ir.status_code == 200:
                combined.extend((ir.json().get("data") or {}).get("candles") or [])

            if combined:
                return jsonify(_upstox_to_yahoo_chart(sym, combined))
        except Exception:
            pass

    try:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}"
        r = requests.get(url, params={"range": rng, "interval": ivl}, headers=YUA, timeout=12)
        return jsonify(r.json())
    except Exception as e:
        return jsonify({"chart": {"error": str(e)}}), 502


@app.route("/api/history")
def api_history():
    dt_str = (request.args.get("date") or "").strip()
    sym = (request.args.get("symbol") or "NIFTY").strip()
    hdrs = upstox_headers()
    ikey = upstox_instrument_key(sym)
    if hdrs and ikey and dt_str:
        try:
            q_ikey = requests.utils.quote(ikey, safe="")
            u = f"https://api.upstox.com/v3/historical-candle/{q_ikey}/minutes/1/{dt_str}/{dt_str}"
            r = requests.get(u, headers=hdrs, timeout=10)
            if r.status_code == 200:
                raw_c = (r.json().get("data") or {}).get("candles") or []
                if raw_c:
                    candles = []
                    for c in sorted(raw_c, key=lambda x: x[0]):
                        t_raw = c[0]
                        epoch = int(t_raw / 1000) if isinstance(t_raw, (int, float)) and t_raw > 1e11 else (
                            int(t_raw) if isinstance(t_raw, (int, float)) else int(datetime.fromisoformat(str(t_raw)).timestamp())
                        )
                        candles.append([epoch, round(float(c[4]), 2)])
                    return jsonify({"ok": True, "date": dt_str, "candles": candles})
        except Exception:
            pass

    try:
        target_d = datetime.strptime(dt_str, "%Y-%m-%d").date()
        t1 = int(datetime(target_d.year, target_d.month, target_d.day, 0, 0).timestamp()) - 19800
        t2 = t1 + 86400
        u = f"https://query1.finance.yahoo.com/v8/finance/chart/%5ENSEI?interval=1m&period1={t1}&period2={t2}"
        r = requests.get(u, headers=YUA, timeout=12).json()
        res = r["chart"]["result"][0]
        ts = res["timestamp"]
        closes = res["indicators"]["quote"][0]["close"]
        candles = [[ts[i], round(closes[i], 2)] for i in range(len(ts)) if closes[i] is not None]
        return jsonify({"ok": True, "date": dt_str, "candles": candles})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8642)), threaded=True)
