import time
import math
import requests
import pandas as pd
import numpy as np
import streamlit as st
import plotly.graph_objects as go
from datetime import datetime, timezone

BASE_URL = "https://api.bybit.com"
CATEGORY = "linear"
QUOTE = "USDT"
TIMEOUT = 15

st.set_page_config(
    page_title="Bybit Liquidity Scanner",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="collapsed",
)

st.markdown("""
<style>
.block-container {padding-top: 1rem; padding-bottom: 2rem; max-width: 1500px;}
div[data-testid="stMetric"] {background: rgba(128,128,128,.08); padding: 10px 12px; border-radius: 12px;}
.stButton button {width: 100%; min-height: 2.7rem; border-radius: 10px;}
[data-testid="stDataFrame"] {font-size: 0.9rem;}
.small-note {font-size: .85rem; opacity: .8;}
</style>
""", unsafe_allow_html=True)

st.title("📊 Bybit Liquidity Scanner")
st.caption("Mobile-first • Public market data • USDT perpetuals • Manual trading only")

with st.sidebar:
    st.subheader("Scanner settings")
    min_turnover = st.number_input("Minimum 24h turnover (USDT, millions)", min_value=1.0, max_value=1000.0, value=20.0, step=5.0)
    max_spread = st.number_input("Maximum spread (%)", min_value=0.01, max_value=1.0, value=0.07, step=0.01, format="%.2f")
    min_atr = st.number_input("Minimum 5m ATR (%)", min_value=0.01, max_value=5.0, value=0.08, step=0.01, format="%.2f")
    max_atr = st.number_input("Maximum 5m ATR (%)", min_value=0.05, max_value=10.0, value=0.80, step=0.05, format="%.2f")
    top_n = st.selectbox("Ranking size", [25, 50, 75, 100], index=1)
    scan_depth = st.selectbox("Depth check", ["Top 50 candidates", "Top 25 candidates", "Off"], index=0)
    auto_refresh = st.checkbox("Auto-refresh every 60 seconds", value=False)
    st.caption("Free hosting may sleep. Auto-refresh works only while this page is open and awake.")

@st.cache_data(ttl=300, show_spinner=False)
def get_instruments():
    rows, cursor = [], None
    while True:
        params = {"category": CATEGORY, "limit": 1000}
        if cursor:
            params["cursor"] = cursor
        data = api_get("/v5/market/instruments-info", params)
        batch = data.get("result", {}).get("list", [])
        rows.extend(batch)
        cursor = data.get("result", {}).get("nextPageCursor")
        if not cursor or not batch:
            break
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df = df[
        (df["status"] == "Trading") &
        (df["quoteCoin"] == QUOTE) &
        (df["settleCoin"] == QUOTE) &
        (df["contractType"].astype(str).str.contains("Perpetual", case=False, na=False))
    ].copy()
    return df[["symbol", "baseCoin", "quoteCoin"]].drop_duplicates("symbol")

@st.cache_data(ttl=20, show_spinner=False)
def get_tickers():
    data = api_get("/v5/market/tickers", {"category": CATEGORY})
    rows = data.get("result", {}).get("list", [])
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    for c in ["lastPrice", "bid1Price", "ask1Price", "turnover24h", "volume24h", "price24hPcnt"]:
        df[c] = pd.to_numeric(df.get(c), errors="coerce")
    mid = (df["bid1Price"] + df["ask1Price"]) / 2
    df["spread_pct"] = (df["ask1Price"] - df["bid1Price"]) / mid * 100
    df["turnover_m"] = df["turnover24h"] / 1_000_000
    df["change_24h_pct"] = df["price24hPcnt"] * 100
    return df

def api_get(path, params):
    url = BASE_URL + path
    response = requests.get(url, params=params, timeout=TIMEOUT)
    response.raise_for_status()
    payload = response.json()
    if payload.get("retCode") != 0:
        raise RuntimeError(f"Bybit API error {payload.get('retCode')}: {payload.get('retMsg')}")
    return payload

@st.cache_data(ttl=90, show_spinner=False)
def get_klines(symbol, interval="5", limit=80):
    data = api_get("/v5/market/kline", {
        "category": CATEGORY, "symbol": symbol, "interval": interval, "limit": limit
    })
    rows = data.get("result", {}).get("list", [])
    if not rows:
        return pd.DataFrame()
    # Bybit returns newest first. Drop the currently forming candle.
    df = pd.DataFrame(rows, columns=["start", "open", "high", "low", "close", "volume", "turnover"])
    for c in ["open", "high", "low", "close", "volume", "turnover"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df["start"] = pd.to_datetime(pd.to_numeric(df["start"]), unit="ms", utc=True)
    df = df.sort_values("start").reset_index(drop=True)
    if len(df) > 1:
        df = df.iloc[:-1].copy()
    return df

def atr_percent(df, period=14):
    if len(df) < period + 2:
        return np.nan
    prev_close = df["close"].shift(1)
    tr = pd.concat([
        df["high"] - df["low"],
        (df["high"] - prev_close).abs(),
        (df["low"] - prev_close).abs()
    ], axis=1).max(axis=1)
    atr = tr.rolling(period).mean().iloc[-1]
    return float(atr / df["close"].iloc[-1] * 100) if df["close"].iloc[-1] else np.nan

def rvol(df):
    if len(df) < 22:
        return np.nan
    baseline = df["volume"].iloc[-21:-1].mean()
    return float(df["volume"].iloc[-1] / baseline) if baseline > 0 else np.nan

def score_turnover(x):
    if x >= 500: return 25
    if x >= 200: return 22
    if x >= 100: return 19
    if x >= 50: return 15
    if x >= 20: return 10
    return 0

def score_spread(x):
    if pd.isna(x): return 0
    if x < .01: return 20
    if x < .02: return 18
    if x < .03: return 16
    if x < .05: return 12
    if x <= .07: return 8
    return 0

def score_atr(x):
    if pd.isna(x): return 0
    # Smooth preference around 0.30%; score range 0-15.
    return max(0, 15 * (1 - abs(x - .30) / .50))

def score_rvol(x):
    if pd.isna(x): return 0
    if x >= 2: return 15
    if x >= 1.5: return 13
    if x >= 1.2: return 10
    if x >= .8: return 7
    if x >= .5: return 3
    return 0

def score_depth(symbol):
    try:
        data = api_get("/v5/market/orderbook", {"category": CATEGORY, "symbol": symbol, "limit": 50})
        ob = data.get("result", {})
        bids, asks = ob.get("b", []), ob.get("a", [])
        if not bids or not asks:
            return np.nan
        mid = (float(bids[0][0]) + float(asks[0][0])) / 2
        band = mid * .001  # 10 bps
        bid_usd = sum(float(p) * float(q) for p, q in bids if float(p) >= mid - band)
        ask_usd = sum(float(p) * float(q) for p, q in asks if float(p) <= mid + band)
        total = bid_usd + ask_usd
        # Score relative to $100k / $1m depth; cap at 10.
        return min(10.0, 10 * math.log1p(total / 100_000) / math.log1p(1_000_000 / 100_000))
    except Exception:
        return np.nan

def setup_analysis(df):
    """A conservative, candle-close-only 5m liquidity event heuristic."""
    out = {"setup_score": 0, "stage": "No setup", "sweep": "—", "mss": "—", "fvg": "—"}
    if len(df) < 35:
        return out
    # Use only completed candles. Prior range excludes the latest signal candle.
    recent = df.iloc[-31:-1]
    last = df.iloc[-1]
    prior_low = float(recent["low"].min())
    prior_high = float(recent["high"].max())
    swept_low = last["low"] < prior_low and last["close"] > prior_low
    swept_high = last["high"] > prior_high and last["close"] < prior_high
    direction = "Bullish" if swept_low else ("Bearish" if swept_high else "")
    score = 0
    if direction:
        score += 30
        out["sweep"] = direction
    # Basic displacement and local structure shift.
    body = abs(last["close"] - last["open"])
    rng = max(last["high"] - last["low"], 1e-12)
    displacement = body / rng >= .65
    prev = df.iloc[-8:-1]
    mss = (direction == "Bullish" and last["close"] > prev["high"].max()) or (direction == "Bearish" and last["close"] < prev["low"].min())
    if displacement:
        score += 20
    if mss:
        score += 25
        out["mss"] = direction
    # Three-candle FVG; most recent three completed bars.
    a, b, c = df.iloc[-3], df.iloc[-2], df.iloc[-1]
    fvg = None
    if direction == "Bullish" and c["low"] > a["high"]:
        fvg = (float(a["high"]), float(c["low"]))
    elif direction == "Bearish" and c["high"] < a["low"]:
        fvg = (float(c["high"]), float(a["low"]))
    if fvg:
        score += 15
        out["fvg"] = f"{fvg[0]:.8g} – {fvg[1]:.8g}"
    # Reward a close near the relevant half of the recent dealing range.
    midpoint = (prior_high + prior_low) / 2
    if direction == "Bullish" and last["close"] <= midpoint:
        score += 10
    if direction == "Bearish" and last["close"] >= midpoint:
        score += 10
    out["setup_score"] = min(100, score)
    if score >= 80: out["stage"] = "High-priority review"
    elif score >= 60: out["stage"] = "Forming"
    elif score >= 30: out["stage"] = "Developing"
    else: out["stage"] = "No setup"
    return out

def build_scan():
    instruments = get_instruments()
    tickers = get_tickers()
    if instruments.empty or tickers.empty:
        raise RuntimeError("Bybit returned no instruments or ticker data.")
    df = instruments.merge(tickers, on="symbol", how="inner")
    df = df[
        (df["turnover_m"] >= min_turnover) &
        (df["spread_pct"] <= max_spread) &
        (df["spread_pct"] >= 0) &
        (df["lastPrice"] > 0)
    ].copy()
    if df.empty:
        return df
    # Limit candle calls to liquid candidates first, then rank final candidates.
    df = df.sort_values("turnover_m", ascending=False).head(120).copy()
    atrs, rvols = [], []
    progress = st.progress(0, text="Calculating 5m volatility and relative volume…")
    for i, symbol in enumerate(df["symbol"].tolist()):
        try:
            candles = get_klines(symbol)
            atrs.append(atr_percent(candles))
            rvols.append(rvol(candles))
        except Exception:
            atrs.append(np.nan)
            rvols.append(np.nan)
        progress.progress((i + 1) / len(df), text=f"Checking {symbol} ({i+1}/{len(df)})")
    progress.empty()
    df["atr5m_pct"] = atrs
    df["rvol5m"] = rvols
    df = df[
        df["atr5m_pct"].between(min_atr, max_atr, inclusive="both")
    ].copy()
    if df.empty:
        return df
    df["turnover_score"] = df["turnover_m"].apply(score_turnover)
    df["spread_score"] = df["spread_pct"].apply(score_spread)
    df["atr_score"] = df["atr5m_pct"].apply(score_atr)
    df["rvol_score"] = df["rvol5m"].apply(score_rvol)
    df["depth_score"] = 5.0
    depth_n = 50 if scan_depth == "Top 50 candidates" else (25 if scan_depth == "Top 25 candidates" else 0)
    if depth_n:
        depth_candidates = df.sort_values("turnover_m", ascending=False).head(depth_n)
        for symbol in depth_candidates["symbol"]:
            depth_value = score_depth(symbol)
            df.loc[df["symbol"] == symbol, "depth_score"] = depth_value if pd.notna(depth_value) else 5.0
    df["quality_score"] = (
        df["turnover_score"] + df["spread_score"] + df["atr_score"] +
        df["rvol_score"] + df["depth_score"]
    ).clip(0, 85) / 85 * 100
    df = df.sort_values(["quality_score", "turnover_m"], ascending=[False, False]).head(top_n)
    return df

if "scan_df" not in st.session_state:
    st.session_state.scan_df = None
if "scan_time" not in st.session_state:
    st.session_state.scan_time = None

col_a, col_b = st.columns([1, 1])
with col_a:
    run_scan = st.button("🔄 Scan / refresh market", type="primary")
with col_b:
    st.button("Clear cached market data", on_click=st.cache_data.clear)

if run_scan:
    try:
        with st.spinner("Loading all Bybit USDT perpetuals and ranking candidates…"):
            st.session_state.scan_df = build_scan()
            st.session_state.scan_time = datetime.now(timezone.utc)
    except Exception as e:
        st.error(f"Scan failed: {e}")
        st.caption("Try again in a moment. The app uses public Bybit endpoints and does not need API keys.")

if st.session_state.scan_df is None:
    st.info("Tap **Scan / refresh market** to load all eligible USDT perpetual contracts and rank the best candidates.")
    st.markdown("""
    **What the scanner checks**
    - All active Bybit linear USDT-settled perpetual contracts.
    - 24h turnover and bid/ask spread hard filters.
    - 5-minute ATR% and relative volume.
    - Order-book depth for the leading candidates.
    - Separate 5m liquidity-event review for each ranked symbol.
    """)
else:
    df = st.session_state.scan_df.copy()
    if st.session_state.scan_time:
        st.caption("Last scan: " + st.session_state.scan_time.strftime("%Y-%m-%d %H:%M:%S UTC") + " • Data is a snapshot, not a continuously running service.")
    if df.empty:
        st.warning("No symbols passed the current filters. Relax the turnover, spread, or ATR limits and scan again.")
    else:
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Ranked contracts", len(df))
        m2.metric("Best quality score", f"{df['quality_score'].max():.1f}/100")
        m3.metric("Median 24h turnover", f"${df['turnover_m'].median():.0f}M")
        m4.metric("Median spread", f"{df['spread_pct'].median():.3f}%")

        st.subheader("🏆 Top USDT perpetuals")
        show = df.copy()
        show.insert(0, "Rank", range(1, len(show) + 1))
        show["24h turnover"] = show["turnover_m"].map(lambda x: f"${x:,.1f}M")
        show["Spread"] = show["spread_pct"].map(lambda x: f"{x:.3f}%")
        show["5m ATR"] = show["atr5m_pct"].map(lambda x: f"{x:.3f}%")
        show["5m RVOL"] = show["rvol5m"].map(lambda x: f"{x:.2f}x" if pd.notna(x) else "—")
        show["Quality"] = show["quality_score"].map(lambda x: f"{x:.1f}")
        show["24h change"] = show["change_24h_pct"].map(lambda x: f"{x:+.2f}%")
        st.dataframe(
            show[["Rank", "symbol", "lastPrice", "24h change", "24h turnover", "Spread", "5m ATR", "5m RVOL", "Quality"]],
            use_container_width=True, hide_index=True
        )

        symbols = show["symbol"].tolist()
        selected = st.selectbox("Choose a contract for liquidity review", symbols)
        selected_row = df[df["symbol"] == selected].iloc[0]
        candles = get_klines(selected)
        setup = setup_analysis(candles)
        st.subheader(f"🔎 {selected} — 5m liquidity review")
        s1, s2, s3 = st.columns(3)
        s1.metric("Liquidity setup score", f"{setup['setup_score']}/100")
        s2.metric("Stage", setup["stage"])
        s3.metric("24h change", f"{selected_row['change_24h_pct']:+.2f}%")
        st.write(f"**Sweep:** {setup['sweep']}  |  **MSS:** {setup['mss']}  |  **FVG:** {setup['fvg']}")
        if not candles.empty:
            fig = go.Figure(data=[go.Candlestick(
                x=candles["start"], open=candles["open"], high=candles["high"],
                low=candles["low"], close=candles["close"], name="5m"
            )])
            fig.update_layout(
                height=420, margin=dict(l=5, r=5, t=25, b=5),
                xaxis_rangeslider_visible=False, template="plotly_dark",
                title=f"{selected} • completed 5-minute candles"
            )
            st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})
        st.caption("The liquidity score is a simple heuristic, not a trade signal. Confirm HTF levels and candle-close sequence manually.")

        st.subheader("🔔 Dashboard watch alerts")
        alerts = df[df["quality_score"] >= 70].copy()
        if alerts.empty:
            st.info("No high-quality market candidates at this scan.")
        else:
            st.success(f"{len(alerts)} contracts have a market-quality score of 70 or higher.")
            st.dataframe(alerts[["symbol", "quality_score", "turnover_m", "spread_pct", "atr5m_pct", "rvol5m"]].rename(columns={
                "quality_score": "Quality score", "turnover_m": "Turnover ($M)",
                "spread_pct": "Spread (%)", "atr5m_pct": "5m ATR (%)", "rvol5m": "5m RVOL"
            }), use_container_width=True, hide_index=True)

st.divider()
st.markdown("""
**Important:** This is a market scanner and chart-review aid only. It does not connect to your account,
place orders, manage positions, or provide financial advice. It uses public Bybit market data; never enter
your API key or secret into this app. Scores are research filters, not evidence of a profitable edge.
""")

if auto_refresh:
    st.caption("Auto-refresh is enabled. The browser may need to remain open; free hosting can pause when idle.")
    time.sleep(60)
    st.rerun()
