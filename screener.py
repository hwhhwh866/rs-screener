#!/usr/bin/env python3
"""
Relative-strength screener for weak markets (J Law style, mechanised).

Idea: when the index is weak, find stocks that refuse to fall with it —
above a rising 200-day MA, RS line (price / SPY) near or at new highs,
higher highs / higher lows while the index makes lower lows, shallow
drawdown vs the index, quiet pullback volume, and not extended.

Universe: all US-listed stocks (Nasdaq screener API), prefiltered market cap > $2B, price >= $10.
Data: Yahoo Finance daily bars (2y), cached under cache_rs/.
Output: rs_screener_results.csv + printed top list and market regime.

Educational screening tool only, not financial advice. Yahoo data is not
independently audited. A high score means "worth chart review", not "buy".
"""
import io, json, math, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np
import pandas as pd

OUT = Path(__file__).resolve().parent
CACHE = OUT / "cache_rs"
CACHE.mkdir(exist_ok=True)

EXTRA = ["APP","HOOD","COIN","MSTR","SMCI","SOFI","RKLB","IONQ","ASTS","NBIS",
         "CRWV","HIMS","DUOL","CELH","ELF","TOST","RDDT","ARM","MRVL","ANET"]
BENCH = ["SPY", "QQQ"]
SECTOR_ETFS = {"XLK":"Technology","XLE":"Energy","XLF":"Financials","XLV":"Health Care",
 "XLI":"Industrials","XLY":"Cons Discretionary","XLP":"Cons Staples","XLU":"Utilities",
 "XLB":"Materials","XLRE":"Real Estate","XLC":"Communication","SMH":"Semiconductors",
 "XBI":"Biotech","IGV":"Software","ITA":"Aerospace/Defense","XME":"Metals/Mining",
 "KRE":"Regional Banks","XRT":"Retail","IBB":"Biotech (large)","TAN":"Solar"}


def universe():
    """All US-listed stocks from Nasdaq screener API, prefiltered J Law style:
    market cap > $2B and price >= $10 (liquidity filter applied later)."""
    url = "https://api.nasdaq.com/api/screener/stocks?tableonly=true&limit=25&offset=0&download=true"
    rows = None
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=60) as r:
                rows = json.load(r)["data"]["rows"]
            break
        except Exception:
            if attempt == 1:
                # Nasdaq API unreachable: fall back to daily-updated public dataset
                try:
                    return universe_fallback()
                except Exception as e:
                    print(f"fallback dataset failed: {e}")
            if attempt == 3:
                cache_f = OUT / "universe_cache.json"
                if cache_f.exists():
                    print("Nasdaq API unreachable, using cached universe")
                    return json.loads(cache_f.read_text(encoding="utf-8"))
                raise
            time.sleep(5 * (attempt + 1))
    def num(x):
        try: return float(str(x).replace("$", "").replace(",", ""))
        except Exception: return 0.0
    out = {}
    for r in rows:
        sym = str(r["symbol"]).strip().replace("/", "-")
        if not sym or num(r.get("marketCap")) <= 3e8 or num(r.get("lastsale")) < 10:
            continue
        if any(k in sym for k in ["^", "."]):
            continue
        out[sym] = {"name": str(r.get("name", sym)), "sector": str(r.get("sector") or "Unknown"),
                    "industry": str(r.get("industry") or "Unknown"),
                    "mktcap_b": num(r.get("marketCap"))/1e9}
    for s_ in EXTRA:
        out.setdefault(s_, {"name": s_, "sector": "Extra growth", "industry": "Extra growth", "mktcap_b": 0})
    print(f"Nasdaq listed {len(rows)} -> prefiltered (mcap>$300M, price>=$10) {len(out)}")
    (OUT / "universe_cache.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return out


def universe_fallback():
    """Fallback universe: daily-updated public dataset (Yahoo sector/industry taxonomy).
    Source: https://github.com/lssee003/relative-strength"""
    import csv as _csv, io as _io
    url = "https://raw.githubusercontent.com/lssee003/relative-strength/main/output/rs_stocks.csv"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    text = urllib.request.urlopen(req, timeout=60).read().decode("utf-8", "ignore")
    out = {}
    for r in _csv.DictReader(_io.StringIO(text)):
        sym = str(r.get("Ticker", "")).strip().replace("/", "-")
        try:
            mcap = float(r.get("MarketCap") or 0); price = float(r.get("Price") or 0)
        except Exception:
            continue
        if not sym or mcap <= 3e8 or price < 10 or any(k in sym for k in ["^", "."]):
            continue
        out[sym] = {"name": sym, "sector": str(r.get("Sector") or "Unknown"),
                    "industry": str(r.get("Industry") or "Unknown"), "mktcap_b": mcap/1e9}
    for s_ in EXTRA:
        out.setdefault(s_, {"name": s_, "sector": "Extra growth", "industry": "Extra growth", "mktcap_b": 0})
    print(f"Fallback dataset -> prefiltered (mcap>$300M, price>=$10) {len(out)}")
    (OUT / "universe_cache.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return out


def fetch(ticker):
    f = CACHE / f"{ticker}.csv"
    if f.exists() and time.time() - f.stat().st_mtime < 12 * 3600:
        try:
            return ticker, pd.read_csv(f, parse_dates=["date"]).set_index("date")
        except Exception:
            pass
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?range=2y&interval=1d&events=div,splits"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.load(r)
    res = data["chart"]["result"][0]
    ts, q = res["timestamp"], res["indicators"]["quote"][0]
    adj = res["indicators"].get("adjclose", [{}])[0].get("adjclose")
    df = pd.DataFrame({
        "date": pd.to_datetime(ts, unit="s", utc=True).tz_convert("America/New_York").normalize().tz_localize(None),
        "open": q["open"], "high": q["high"], "low": q["low"], "close": q["close"],
        "volume": q["volume"], "adjclose": adj if adj else q["close"],
    })
    # Yahoo sometimes returns latest bar with null OHLC but meta has regular market price
    meta=res.get("meta",{})
    if len(df) and pd.isna(df["close"].iloc[-1]) and meta.get("regularMarketPrice"):
        i=df.index[-1]
        df.loc[i,"close"]=meta["regularMarketPrice"]
        df.loc[i,"open"]=df.loc[i,"open"] if not pd.isna(df.loc[i,"open"]) else meta["regularMarketPrice"]
        df.loc[i,"high"]=meta.get("regularMarketDayHigh") or meta["regularMarketPrice"]
        df.loc[i,"low"]=meta.get("regularMarketDayLow") or meta["regularMarketPrice"]
        df.loc[i,"volume"]=meta.get("regularMarketVolume") or 0
        df.loc[i,"adjclose"]=meta["regularMarketPrice"]
    df=df.dropna(subset=["open", "high", "low", "close"])
    factor = df["adjclose"] / df["close"]
    for c in ["open", "high", "low", "close"]:
        df[c] = df[c] * factor
    df = df.drop(columns=["adjclose"]).drop_duplicates("date").set_index("date").sort_index()
    df.to_csv(f)
    return ticker, df


def regime(df, name):
    c = df["close"]
    sma50, sma200 = c.rolling(50).mean(), c.rolling(200).mean()
    hi20, lo20 = df["high"].rolling(20).max(), df["low"].rolling(20).min()
    lower_low = bool(lo20.iloc[-1] < lo20.shift(20).iloc[-1])
    return {
        "name": name, "close": float(c.iloc[-1]),
        "vs50_pct": float(c.iloc[-1] / sma50.iloc[-1] - 1) * 100,
        "vs200_pct": float(c.iloc[-1] / sma200.iloc[-1] - 1) * 100,
        "drawdown_52w_pct": float(c.iloc[-1] / c.rolling(252).max().iloc[-1] - 1) * 100,
        "ret21_pct": float(c.iloc[-1] / c.iloc[-22] - 1) * 100,
        "ret63_pct": float(c.iloc[-1] / c.iloc[-64] - 1) * 100,
        "lower_low_20d": lower_low,
        "date": str(df.index[-1].date()),
    }


def metrics(ticker, df, spy, qqq, meta):
    if len(df) < 290:
        return None
    j = df.join(spy[["close"]].rename(columns={"close": "spy"}), how="inner")
    j = j.join(qqq[["close"]].rename(columns={"close": "qqq"}), how="inner")
    if len(j) < 290:
        return None
    c, v = j["close"], j["volume"]
    sma20, sma50, sma200 = c.rolling(20).mean(), c.rolling(50).mean(), c.rolling(200).mean()
    ema20 = c.ewm(span=20, adjust=False).mean()
    ema9 = c.ewm(span=9, adjust=False).mean()
    ema21 = c.ewm(span=21, adjust=False).mean()
    rs = c / j["spy"]
    rs_q = c / j["qqq"]
    dollar_vol_m = (c * v).rolling(20).mean().iloc[-1] / 1e6
    adr = ((j["high"] / j["low"] - 1).rolling(20).mean().iloc[-1]) * 100
    # beta vs SPY, 252d daily returns
    r, rm = c.pct_change().tail(252), j["spy"].pct_change().tail(252)
    beta = float(np.cov(r.dropna(), rm.loc[r.dropna().index])[0, 1] / np.var(rm.loc[r.dropna().index]))
    def ret(s, n): return float(s.iloc[-1] / s.iloc[-1 - n] - 1) * 100
    # IBD-style weighted RS raw score: recent quarter double weight
    rs_raw = 0.4 * ret(c, 63) + 0.2 * (ret(c, 126) - ret(c, 63)) + 0.2 * (ret(c, 189) - ret(c, 126)) + 0.2 * (ret(c, 252) - ret(c, 189))
    hi252, lo252 = j["high"].rolling(252).max().iloc[-1], j["low"].rolling(252).min().iloc[-1]
    rs_hi252 = rs.rolling(252).max().iloc[-1]
    rs_new_high_10d = bool(rs.tail(10).max() >= rs.rolling(252).max().shift(10).iloc[-1])
    hi20, lo20 = j["high"].rolling(20).max(), j["low"].rolling(20).min()
    higher_high = bool(hi20.iloc[-1] > hi20.shift(20).iloc[-1])
    higher_low = bool(lo20.iloc[-1] > lo20.shift(20).iloc[-1])
    # volume character: quiet recent pullback + up-day vs down-day volume
    vol_ratio_5_20 = float(v.tail(5).mean() / v.tail(25).head(20).mean())
    chg = c.diff().tail(20); vv = v.tail(20)
    up_vol = vv[chg > 0].mean(); dn_vol = vv[chg < 0].mean()
    up_dn = float(up_vol / dn_vol) if dn_vol and not math.isnan(dn_vol) else 1.0
    # tightness: 10-day range vs ADR
    range10_pct = float(j["high"].tail(10).max() / j["low"].tail(10).min() - 1) * 100
    # Pinned-price detection (e.g. buyout/merger-arb pinning): a huge jump then
    # dead-flat trading, or abnormally low range for a liquid stock. Normal
    # tight bases keep ADR well above these thresholds, so they survive.
    adr10 = float(((j["high"] / j["low"] - 1).tail(10)).mean()) * 100
    close_std10 = float(c.tail(10).std(ddof=0) / c.tail(10).mean()) * 100
    day_gain = (c / c.shift(1) - 1) * 100
    gap_gain = (j["open"] / c.shift(1) - 1) * 100
    jump60 = pd.concat([day_gain.tail(60), gap_gain.tail(60)], axis=1).max(axis=1)
    max_jump60 = float(jump60.max()); jump_age = int(len(jump60) - 1 - int(jump60.values.argmax()))
    pinned = bool((max_jump60 > 15 and jump_age >= 5 and adr10 < 1.0)
                  or (adr10 < 0.6 and close_std10 < 0.5))
    rng = (j["high"] - j["low"]).replace(0, np.nan)
    clv = ((c - j["low"]) - (j["high"] - c)) / rng
    ad_raw = float((clv.tail(65) * v.tail(65)).sum() / v.tail(65).sum())
    def ret_at(s_, n, lag): return float(s_.iloc[-1-lag] / s_.iloc[-1-lag-n] - 1) * 100
    rs_raw_lag20 = (0.4*ret_at(c,63,20) + 0.2*(ret_at(c,126,20)-ret_at(c,63,20))
                    + 0.2*(ret_at(c,189,20)-ret_at(c,126,20)) + 0.2*(ret_at(c,252,20)-ret_at(c,189,20)))
    return {
        "ticker": ticker, "name": meta["name"], "sector": meta["sector"], "industry": meta["industry"], "mktcap_b": meta.get("mktcap_b",0),
        "close": float(c.iloc[-1]),
        "vs20ema_pct": float(c.iloc[-1] / ema20.iloc[-1] - 1) * 100,
        "vs50_pct": float(c.iloc[-1] / sma50.iloc[-1] - 1) * 100,
        "vs200_pct": float(c.iloc[-1] / sma200.iloc[-1] - 1) * 100,
        "sma200_rising": bool(sma200.iloc[-1] > sma200.iloc[-22]),
        "sma50_above_200": bool(sma50.iloc[-1] > sma200.iloc[-1]),
        "ret21": ret(c, 21), "ret63": ret(c, 63), "ret126": ret(c, 126), "ret252": ret(c, 252),
        "excess21_vs_spy": ret(c, 21) - ret(j["spy"], 21),
        "excess63_vs_spy": ret(c, 63) - ret(j["spy"], 63),
        "excess63_vs_qqq": ret(c, 63) - ret(j["qqq"], 63),
        "excess126_vs_spy": ret(c, 126) - ret(j["spy"], 126),
        "excess21_vs_qqq": ret(c, 21) - ret(j["qqq"], 21),
        "rs_raw": rs_raw,
        "rs_line_vs_high_pct": float(rs.iloc[-1] / rs_hi252 - 1) * 100,
        "rs_line_63d_pct": ret(rs, 63),
        "rs_new_high_10d": rs_new_high_10d,
        "price_vs_52w_high_pct": float(c.iloc[-1] / hi252 - 1) * 100,
        "higher_high_20d": higher_high, "higher_low_20d": higher_low,
        "dollar_vol_m": float(dollar_vol_m), "adr_pct": float(adr), "beta": beta,
        "vol_ratio_5_20": vol_ratio_5_20, "up_down_vol": up_dn,
        "range10_pct": range10_pct, "pinned": pinned, "adr10_pct": adr10,
        "pivot20": float(hi20.iloc[-1]),
        "dist_pivot_pct": float(hi20.iloc[-1] / c.iloc[-1] - 1) * 100,
        "ad_raw": ad_raw, "rs_raw_lag20": rs_raw_lag20,
        "vs9ema_pct": float(c.iloc[-1] / ema9.iloc[-1] - 1) * 100,
        "vs21ema_pct": float(c.iloc[-1] / ema21.iloc[-1] - 1) * 100,
        "ema9_rising": bool(ema9.iloc[-1] > ema9.iloc[-6]),
        "gap_pct": float(j["open"].iloc[-1] / c.iloc[-2] - 1) * 100,
        "day_chg_pct": float(c.iloc[-1] / c.iloc[-2] - 1) * 100,
        "vol_surge": float(v.iloc[-1] / v.tail(51).head(50).mean()),
        "day_low": float(j["low"].iloc[-1]),
        "low10": float(j["low"].tail(10).min()),
        "ret10": ret(c, 10),
        "excess63_lag20": ret_at(c,63,20) - ret_at(j["spy"],63,20),
        "excess21_lag20": ret_at(c,21,20) - ret_at(j["spy"],21,20),
        "excess126_lag20": ret_at(c,126,20) - ret_at(j["spy"],126,20),
    }


def score(df):
    df["rs_rating"] = (df["rs_raw"].rank(pct=True) * 98 + 1).round(0)
    s = pd.Series(0.0, index=df.index)
    s += df["rs_rating"] / 100 * 25                                    # RS rating
    s += (1 + df["rs_line_vs_high_pct"].clip(-25, 0) / 25) * 12        # RS line near high
    s += df["rs_new_high_10d"] * 8                                     # RS new high (leading)
    s += (df["vs200_pct"] > 0) * 6 + df["sma200_rising"] * 4
    s += (df["vs50_pct"] > 0) * 3 + df["sma50_above_200"] * 2          # trend stack
    s += df["higher_high_20d"] * 5 + df["higher_low_20d"] * 5
    s += (1 + df["price_vs_52w_high_pct"].clip(-40, 0) / 40) * 5       # shallow drawdown
    s += (df["vol_ratio_5_20"] < 0.85) * 5 + (df["up_down_vol"] > 1.1) * 5
    s += (df["dist_pivot_pct"].between(0, 6)) * 5                      # near pivot, not chasing
    s += (df["range10_pct"] < df["adr_pct"] * 3) * 5                   # tight base
    s += (df["dollar_vol_m"] >= 50) * 2 + (df["adr_pct"] >= 2) * 1.5 + (df["beta"] >= 0.9) * 1.5
    s -= (df["vs50_pct"] - 15).clip(lower=0) * 0.6                     # extension penalty
    s -= (df["vs20ema_pct"] - 8).clip(lower=0) * 0.8
    df["score"] = s.round(1)
    return df


def main():
    uni = universe()
    tickers = BENCH + ["^VIX"] + list(SECTOR_ETFS) + sorted(uni)
    data, failed = {}, []
    with ThreadPoolExecutor(max_workers=12) as ex:
        futs = {ex.submit(fetch, t): t for t in tickers}
        for fut in as_completed(futs):
            try:
                t, df = fut.result(); data[t] = df
            except Exception:
                failed.append(futs[fut])
    spy, qqq = data["SPY"], data["QQQ"]
    print("=== Market regime ===")
    for b in BENCH:
        r = regime(data[b], b)
        print(f"{b} {r['date']} close {r['close']:.2f} | vs50 {r['vs50_pct']:+.1f}% vs200 {r['vs200_pct']:+.1f}% "
              f"| 52w drawdown {r['drawdown_52w_pct']:.1f}% | 21d {r['ret21_pct']:+.1f}% 63d {r['ret63_pct']:+.1f}% "
              f"| 20d lower-low: {r['lower_low_20d']}")
    rows = []
    for t, meta in uni.items():
        if t in data:
            m = metrics(t, data[t], spy, qqq, meta)
            if m: rows.append(m)
    df = score(pd.DataFrame(rows))
    df["ad_rating"] = pd.cut(df["ad_raw"].rank(pct=True), [0,.2,.4,.6,.8,1.01], labels=["E","D","C","B","A"])
    # --- MarketSurge-style industry group ranking (GICS sub-industry) ---
    g = df.groupby("industry").agg(
        n=("ticker","count"), med_rs=("rs_rating","median"),
        med_excess63=("excess63_vs_spy","median"),
        med_excess21=("excess21_vs_spy","median"), med_ret21=("ret21","median"),
        med_excess126=("excess126_vs_spy","median"),
        pct_above200=("vs200_pct", lambda x: (x>0).mean()*100),
        pct_above50=("vs50_pct", lambda x: (x>0).mean()*100),
        med_rs_raw=("rs_raw","median"), med_rs_raw_lag=("rs_raw_lag20","median"),
        med_excess63_lag=("excess63_lag20","median"),
        med_excess21_lag=("excess21_lag20","median"),
        med_excess126_lag=("excess126_lag20","median"),
        leaders=("ticker", lambda x: ",".join(df.loc[x.index].nlargest(3,"score")["ticker"])),
    ).reset_index()
    g = g[g.n >= 3].copy()
    # Group strength (2026-12-24, per user: rank by RS + multi-window excess vs market):
    #   median 12m RS raw 25% + median excess vs SPY: 21d 30% + 63d 25% + 126d 20%.
    # Recent window carries the largest single weight so sector rotation (e.g.
    # cybersecurity / networking turning strong) shows up in weeks, not months.
    g["group_strength"] = (g["med_rs_raw"].rank(pct=True)*25 + g["med_excess21"].rank(pct=True)*30
                           + g["med_excess63"].rank(pct=True)*25 + g["med_excess126"].rank(pct=True)*20)
    g["group_strength_lag"] = (g["med_rs_raw_lag"].rank(pct=True)*25 + g["med_excess21_lag"].rank(pct=True)*30
                               + g["med_excess63_lag"].rank(pct=True)*25 + g["med_excess126_lag"].rank(pct=True)*20)
    g["group_rank"] = g["group_strength"].rank(ascending=False).astype(int)
    g["group_rank_20d_ago"] = g["group_strength_lag"].rank(ascending=False).astype(int)
    g["rank_change_20d"] = g["group_rank_20d_ago"] - g["group_rank"]
    g = g.sort_values("group_rank")
    g.to_csv(OUT / "industry_group_ranking.csv", index=False)
    rank_map = dict(zip(g.industry, g.group_rank)); pct_map = dict(zip(g.industry, 1-(g.group_rank-1)/max(len(g)-1,1)))
    df["group_rank"] = df["industry"].map(rank_map)
    df["group_pct"] = df["industry"].map(pct_map).fillna(0.5)
    # Excess score (2026-12-24): multi-window excess vs SPY percentile blend,
    # recent window heaviest: 21d 40% + 63d 35% + 126d 25% (0-100).
    df["excess_score"] = (df["excess21_vs_spy"].rank(pct=True)*40 + df["excess63_vs_spy"].rank(pct=True)*35
                          + df["excess126_vs_spy"].rank(pct=True)*25).round(1)
    # Composite = 70% base score (RS Rating is its largest leg, 25/100) + 15% excess
    # score + 10% group strength percentile + 5% A/D percentile.
    df["composite"] = (0.70*df["score"] + df["excess_score"]*0.15 + df["group_pct"]*10
                       + df["ad_raw"].rank(pct=True)*5).round(1)
    print(f"\n=== Breadth ({len(df)} stocks) ===")
    print(f"Above 50DMA {(df.vs50_pct>0).mean()*100:.0f}% | Above 200DMA {(df.vs200_pct>0).mean()*100:.0f}% | "
          f"RS rating>=80 {(df.rs_rating>=80).sum()} | RS line new high 10d {df.rs_new_high_10d.sum()}")
    print(f"\n=== Top industry groups (of {len(g)}, min 3 stocks; rank change vs 20d ago) ===")
    print(g.head(15)[["group_rank","industry","n","med_rs","med_excess63","pct_above200","pct_above50","rank_change_20d","leaders"]]
          .to_string(index=False, float_format=lambda x: f"{x:.0f}"))
    print("\n=== Bottom industry groups ===")
    print(g.tail(5)[["group_rank","industry","n","med_rs","med_excess63","pct_above200","rank_change_20d"]]
          .to_string(index=False, float_format=lambda x: f"{x:.0f}"))
    print("\n=== Fastest rising groups (20d) ===")
    print(g.nlargest(5,"rank_change_20d")[["group_rank","industry","n","med_rs","rank_change_20d","leaders"]]
          .to_string(index=False, float_format=lambda x: f"{x:.0f}"))
    # --- Sector / theme ETF ranking ---
    spy_c = spy["close"]
    etf_rows = []
    for t, label in SECTOR_ETFS.items():
        if t not in data: continue
        c = data[t]["close"]
        def rr(n): return float(c.iloc[-1]/c.iloc[-1-n]-1)*100
        def rs_(n): return float(spy_c.iloc[-1]/spy_c.iloc[-1-n]-1)*100
        etf_rows.append({"etf":t,"theme":label,"ret21":rr(21),"ret63":rr(63),"ret126":rr(126),
            "excess63":rr(63)-rs_(63),"excess126":rr(126)-rs_(126),
            "vs200_pct":float(c.iloc[-1]/c.rolling(200).mean().iloc[-1]-1)*100,
            "drawdown52w":float(c.iloc[-1]/c.rolling(252).max().iloc[-1]-1)*100})
    etf = pd.DataFrame(etf_rows).sort_values("excess63", ascending=False)
    etf.to_csv(OUT / "sector_etf_ranking.csv", index=False)
    print("\n=== Sector/theme ETFs ranked by 63d excess vs SPY ===")
    print(etf.to_string(index=False, float_format=lambda x: f"{x:+.1f}"))
    # Hard filters (J Law Stage 2 style): above rising 200MA, liquid.
    hard = df[(df.vs200_pct > 0) & df.sma200_rising & (df.dollar_vol_m >= 30) & (df.close >= 10) & ~df.pinned].copy()
    print(f"Pinned-price filter excluded {int(df.pinned.sum())} stocks: {', '.join(df.loc[df.pinned,'ticker'].head(20))}")
    hard["tier"] = np.where((hard.vs50_pct > 0) & (hard.rs_rating >= 80), "A-ready", "B-watch")
    # --- Setup classification (J Law / Martin Luk / Qullamaggie style) ---
    def classify(r):
        setups=[]
        if r.gap_pct>=4 and r.vol_surge>=2 and r.day_chg_pct>0: setups.append("Episodic Pivot")
        if 0<=r.dist_pivot_pct<=3 and r.range10_pct<r.adr_pct*3 and r.rs_rating>=80: setups.append("Breakout 近 pivot")
        if abs(r.vs9ema_pct)<=2.5 and r.ema9_rising and r.ret63>=15 and r.vol_ratio_5_20<0.9: setups.append("Pullback 9EMA")
        elif abs(r.vs21ema_pct)<=2.5 and r.ret63>=15 and r.vol_ratio_5_20<0.9: setups.append("Pullback 21EMA")
        if r.rs_new_high_10d and r.price_vs_52w_high_pct<-3: setups.append("RS 線先創新高")
        if r.range10_pct<r.adr_pct*2 and r.dist_pivot_pct<=6 and r.rs_rating>=85: setups.append("Tight base")
        return setups
    hard["setups"]=hard.apply(lambda r: classify(r),axis=1)
    # stop distance proxy: tighter of day low / 10d low, capped concept 0.5*ADR (Martin Luk)
    hard["stop_dist_pct"]=((hard.close/hard.low10-1)*100).clip(lower=0.8,upper=12)
    # EV proxy score 0-100: setup quality + tight stop + ADR room + RS + group + liquidity - extension
    ev=pd.Series(0.0,index=hard.index)
    ev+=hard.setups.apply(lambda x: min(len(x),3))*12
    ev+=(hard.stop_dist_pct<=hard.adr_pct*0.6)*15+(hard.stop_dist_pct<=hard.adr_pct)*8
    ev+=(hard.adr_pct>=3.5)*10+(hard.adr_pct>=2.5)*5
    ev+=hard.rs_rating/100*15
    ev+=hard.group_pct*10
    ev+=(hard.dollar_vol_m>=100)*5+(hard.beta>=0.9)*5
    ev-=(hard.vs9ema_pct-6).clip(lower=0)*2
    hard["ev_score"]=ev.clip(0,100).round(1)
    hard["setup_label"]=hard.setups.apply(lambda x: "、".join(x) if x else "—")
    hard=hard.drop(columns=["setups"])
    hard = hard.sort_values("composite", ascending=False)
    out = OUT / "rs_screener_results.csv"
    hard.to_csv(out, index=False)
    print(f"\nUniverse {len(uni)} | fetched {len(data)-2-len(SECTOR_ETFS)} | failed {len(failed)} {failed[:10]}")
    print(f"Pass hard filters (>{'200MA rising, $30m+ dollar vol'}): {len(hard)}  "
          f"(A-ready {(hard.tier=='A-ready').sum()}, B-watch {(hard.tier=='B-watch').sum()})")
    cols = ["ticker","industry","group_rank","composite","score","tier","close","rs_rating","ad_rating","rs_line_vs_high_pct","rs_new_high_10d",
            "excess63_vs_spy","vs50_pct","vs200_pct","price_vs_52w_high_pct","higher_high_20d",
            "higher_low_20d","vol_ratio_5_20","dist_pivot_pct","adr_pct","beta","dollar_vol_m"]
    pd.set_option("display.width", 250)
    print(hard[cols].head(30).to_string(index=False, float_format=lambda x: f"{x:.1f}"))
    print("\nIndustry counts in top 30 (composite):")
    print(hard.head(30)["industry"].value_counts().head(8).to_string())
    # Export website data.json
    def clean(records):
        out_r=[]
        for r in records:
            out_r.append({k:(None if (isinstance(v,float) and (math.isnan(v) or math.isinf(v))) else
                             (round(v,2) if isinstance(v,float) else v)) for k,v in r.items()})
        return out_r
    # --- Catalyst / news headlines (Yahoo Finance RSS, unverified headlines) ---
    import urllib.request, xml.etree.ElementTree as ET
    def headlines(ticker, limit=3):
        try:
            url=f"https://feeds.finance.yahoo.com/rss/2.0/headline?s={ticker}&region=US&lang=en-US"
            req=urllib.request.Request(url,headers={"User-Agent":"Mozilla/5.0"})
            root=ET.fromstring(urllib.request.urlopen(req,timeout=12).read())
            items=[]
            for it in root.iter("item"):
                items.append({"title":it.findtext("title",""),"link":it.findtext("link",""),
                              "date":it.findtext("pubDate","")})
                if len(items)>=limit: break
            return items
        except Exception:
            return []
    news=[]
    top_groups=g.head(8)
    for _,gr in top_groups.iterrows():
        leaders=[x for x in str(gr.leaders).split(",") if x][:2]
        entry={"industry":gr.industry,"group_rank":int(gr.group_rank),
               "rank_change_20d":int(gr.rank_change_20d),"leaders":leaders,"items":[]}
        for t in leaders:
            for h in headlines(t,2): entry["items"].append({**h,"ticker":t})
        news.append(entry)
    setup_top=hard[hard.setup_label!="—"].nlargest(12,"ev_score")
    stock_news=[]
    for t in setup_top.ticker:
        items=headlines(t,2)
        if items: stock_news.append({"ticker":t,"items":items})
    print(f"News: {len(news)} groups, {len(stock_news)} setup stocks with headlines")
    # --- Market-moving news: index headlines + US econ calendar + big earnings ---
    market_news=[]
    for t,label in [("SPY","S&P 500"),("QQQ","Nasdaq 100"),("^VIX","VIX 波動率"),("CL=F","原油"),("GC=F","黃金")]:
        items=headlines(t,4)
        if items: market_news.append({"label":label,"ticker":t,"items":items})
    import datetime as _dt
    econ=[]; earnings=[]
    major_kw=["CPI","PPI","Nonfarm","Payroll","Unemployment","FOMC","Federal Reserve","Interest Rate","GDP","Retail Sales","PCE","ISM","Consumer Confidence","Jobless","Powell"]
    today=_dt.date.today()
    for offset in range(0,4):
        day=today+_dt.timedelta(days=offset)
        try:
            req=urllib.request.Request(f"https://api.nasdaq.com/api/calendar/economicevents?date={day}",
                headers={"User-Agent":"Mozilla/5.0","Accept":"application/json"})
            rows=(json.load(urllib.request.urlopen(req,timeout=20)).get("data") or {}).get("rows") or []
            for r in rows:
                if r.get("country")=="United States" and any(k.lower() in str(r.get("eventName","")).lower() for k in major_kw):
                    econ.append({"date":str(day),"time_gmt":r.get("gmt",""),"event":r.get("eventName",""),
                                 "actual":str(r.get("actual","")).replace("&nbsp;","").strip(),"consensus":str(r.get("consensus","")).strip(),
                                 "previous":str(r.get("previous","")).replace("&nbsp;","").strip()})
        except Exception: pass
        try:
            req=urllib.request.Request(f"https://api.nasdaq.com/api/calendar/earnings?date={day}",
                headers={"User-Agent":"Mozilla/5.0","Accept":"application/json"})
            rows=(json.load(urllib.request.urlopen(req,timeout=20)).get("data") or {}).get("rows") or []
            def _mc(x):
                try: return float(str(x).replace("$","").replace(",",""))
                except Exception: return 0
            for r in sorted(rows,key=lambda x:-_mc(x.get("marketCap")))[:5]:
                if _mc(r.get("marketCap"))>5e10:
                    earnings.append({"date":str(day),"time":r.get("time",""),"symbol":r.get("symbol",""),
                                     "name":r.get("name",""),"eps_forecast":r.get("epsForecast","")})
        except Exception: pass
    print(f"Market news: {len(market_news)} feeds, {len(econ)} econ events, {len(earnings)} big earnings")
    # --- Market top/bottom probability model (heuristic, not backtested) ---
    def ma_sig(df_):
        c=df_["close"]
        return {"close":float(c.iloc[-1]),"sma10":float(c.rolling(10).mean().iloc[-1]),
                "sma20":float(c.rolling(20).mean().iloc[-1]),"sma50":float(c.rolling(50).mean().iloc[-1]),
                "sma200":float(c.rolling(200).mean().iloc[-1]),
                "sma10_prev":float(c.rolling(10).mean().iloc[-6]),"sma20_prev":float(c.rolling(20).mean().iloc[-6]),
                "hi52":float(c.rolling(252).max().iloc[-1]),"lo20":float(df_["low"].tail(20).min()),
                "ret5":float(c.iloc[-1]/c.iloc[-6]-1)*100,"ret20":float(c.iloc[-1]/c.iloc[-21]-1)*100}
    spy_s,qqq_s=ma_sig(spy),ma_sig(qqq)
    vix=float(data["^VIX"]["close"].iloc[-1]) if "^VIX" in data else None
    breadth50=float((df.vs50_pct>0).mean()*100); breadth200=float((df.vs200_pct>0).mean()*100)
    green = qqq_s["sma10"]>qqq_s["sma20"] and qqq_s["sma10"]>qqq_s["sma10_prev"] and qqq_s["sma20"]>=qqq_s["sma20_prev"] and qqq_s["close"]>qqq_s["sma10"]
    signals=[]; bottom=20.0; top=20.0
    def sig(label,side,pts):
        nonlocal bottom,top
        signals.append({"label":label,"side":side,"pts":pts})
        if side=="bottom": bottom+=pts
        else: top+=pts
    dd_spy=(spy_s["close"]/spy_s["hi52"]-1)*100
    if dd_spy<-15: sig(f"SPY 距52週高 {dd_spy:.1f}%（深度回撤）","bottom",15)
    elif dd_spy<-8: sig(f"SPY 距52週高 {dd_spy:.1f}%（修正級別）","bottom",8)
    if dd_spy>-2: sig("SPY 接近52週高位","top",12)
    if spy_s["close"]>spy_s["sma20"]: sig("SPY 收復 SMA20","bottom",10)
    else: sig("SPY 低於 SMA20（趨勢未修復）","top",8)
    if spy_s["close"]>spy_s["sma50"]: sig("SPY 高於 SMA50","bottom",8)
    if spy_s["close"]<spy_s["sma200"]: sig("SPY 低於 SMA200（熊市區間）","top",12)
    if green: sig("QQQ 綠燈（10DMA>20DMA、兩者上升、收市高於10DMA）","bottom",20)
    elif qqq_s["close"]>qqq_s["sma20"]: sig("QQQ 收復 SMA20 但未綠燈","bottom",6)
    else: sig("QQQ 低於 SMA20","top",8)
    if vix is not None:
        if vix>=30: sig(f"VIX {vix:.1f}（恐慌，歷史上近底）","bottom",12)
        elif vix>=25: sig(f"VIX {vix:.1f}（偏高）","bottom",6)
        elif vix<15: sig(f"VIX {vix:.1f}（自滿）","top",10)
    if breadth50<25: sig(f"只有 {breadth50:.0f}% 股票高於50日線（超賣）","bottom",10)
    elif breadth50>75: sig(f"{breadth50:.0f}% 股票高於50日線（過熱）","top",10)
    if spy_s["ret5"]>4: sig(f"SPY 5日升 {spy_s['ret5']:.1f}%（急彈）","bottom",6)
    if spy_s["ret20"]<-8: sig(f"SPY 20日跌 {spy_s['ret20']:.1f}%（急跌）","bottom",6)
    if int((df.rs_new_high_10d).sum())>300: sig("RS線創新高股票眾多（領袖先行）","bottom",6)
    bottom_prob=int(max(5,min(90,round(bottom)))); top_prob=int(max(5,min(90,round(top))))
    market_signal={"bottomProb":bottom_prob,"topProb":top_prob,"greenLight":bool(green),
                   "vix":round(vix,1) if vix else None,"signals":signals,
                   "spyLow20":round(spy_s["lo20"],2)}
    print(f"Market signal: bottom {bottom_prob}% top {top_prob}% green={green} VIX={vix}")
    # --- Daily chart data for selected stocks (hollow candles + EMA9/21/50/150 + volume) ---
    # Compact embedding in data.json so existing Actions auto-update refreshes charts too.
    # Shared trading dates; per ticker OHLC arrays (2dp), volume in thousands,
    # 50 extra prior volumes so volume 50MA is available from first displayed bar,
    # and EMA seed values at first displayed bar (computed from full 2y history)
    # so the page can reconstruct exact EMA lines from closes.
    CHART_BARS = 160
    spy_dates = spy.index[-CHART_BARS:]
    chart_dates = [str(d.date()) for d in spy_dates]
    chart_series = {}
    for t in hard.ticker:
        if t not in data:
            continue
        d = data[t].reindex(spy.index)
        c_full = d["close"]
        emas = [c_full.ewm(span=n, adjust=False).mean() for n in (9, 21, 50, 150)]
        tail = d.tail(CHART_BARS)
        vol_tail = d["volume"].tail(CHART_BARS + 50)
        def arr(s, nd=2):
            return [None if pd.isna(x) else round(float(x), nd) for x in s]
        chart_series[t] = {
            "o": arr(tail["open"]), "h": arr(tail["high"]),
            "l": arr(tail["low"]), "c": arr(tail["close"]),
            "v": [None if pd.isna(x) else int(round(float(x) / 1000)) for x in vol_tail],
            "e": [round(float(e.iloc[-CHART_BARS]), 2) if not pd.isna(e.iloc[-CHART_BARS]) else None for e in emas],
        }
    charts = {"dates": chart_dates, "series": chart_series}
    print(f"Charts: {len(chart_series)} stocks x {CHART_BARS} bars")
    import datetime as _d2
    payload={
      "generatedAt": _d2.datetime.now(_d2.timezone(_d2.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M HKT"),
      "dataDate": regime(data["SPY"],"SPY")["date"],
      "regime":[regime(data[b],b) for b in BENCH],
      "breadth":{"scanned":int(len(df)),"above50":round(float((df.vs50_pct>0).mean()*100)),
                 "above200":round(float((df.vs200_pct>0).mean()*100)),
                 "rs80":int((df.rs_rating>=80).sum()),"rsNewHigh":int(df.rs_new_high_10d.sum()),
                 "pass":int(len(hard)),"aReady":int((hard.tier=="A-ready").sum())},
      "stocks":clean(hard.to_dict("records")),
      "groups":clean(g.to_dict("records")),
      "etfs":clean(etf.to_dict("records")),
      "marketSignal":market_signal,"news":news,"stockNews":stock_news,"marketNews":market_news,"econ":econ,"earnings":earnings,
      "charts":charts,
    }
    (OUT/"data.json").write_text(json.dumps(payload,ensure_ascii=False),encoding="utf-8")
    print(f"\nSaved {out} and data.json")


if __name__ == "__main__":
    main()
