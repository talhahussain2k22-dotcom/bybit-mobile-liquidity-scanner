# Bybit Mobile Liquidity Scanner

A mobile-first Streamlit dashboard for Android browsers. It scans all active Bybit linear USDT-settled perpetual contracts, filters candidates, ranks up to 50 (configurable), and provides a basic 5-minute liquidity-event review.

## Features
- Public Bybit V5 market endpoints only; no API keys required.
- Instrument pagination to discover the full USDT perpetual universe.
- 24h turnover and bid/ask spread filters.
- 5m ATR%, relative volume, and optional order-book depth scoring.
- Top 25/50/75/100 ranked candidates.
- 5m candlestick chart and heuristic sweep/MSS/FVG review.
- Dashboard-only watch alerts for high market-quality scores.
- Manual trading only: no order placement or account access.

## Run locally on Android (optional)
A hosted deployment is easier on a phone. If you want to run locally, use Termux:
1. Install Termux from F-Droid.
2. In Termux run:
   ```bash
   pkg update -y
   pkg install python -y
   pip install -r requirements.txt
   streamlit run app.py --server.address 0.0.0.0
   ```
3. Open `http://127.0.0.1:8501` in Chrome.

## Free cloud hosting with Streamlit Community Cloud
1. Create a GitHub account if you do not already have one.
2. Create a new public GitHub repository and upload `app.py` and `requirements.txt`.
3. Go to https://share.streamlit.io/ and sign in with GitHub.
4. Choose the repository, branch, and `app.py` as the main file.
5. Deploy, then open the generated app URL in Chrome on Android.

Free-hosting limitations:
- Apps may sleep when idle and need to wake up.
- A free instance is not a guaranteed always-on scanner.
- Dashboard alerts appear only when the app is open and a scan has run; no push notifications or Telegram messages are sent.
- Bybit public API rate limits and temporary network failures can affect scans. If a scan fails, retry after a short wait.

## Scanner model
Hard filters:
- 24h turnover >= configured threshold (default $20M)
- spread <= configured threshold (default 0.07%)
- 5m ATR% within configured band (default 0.08%-0.80%)

Market quality score (normalized to 100):
- 24h turnover: 25 points
- spread: 20 points
- 5m ATR suitability: 15 points
- 5m relative volume: 15 points
- order-book depth: up to 10 points
- remaining normalization preserves a comparable 100-point scale

Liquidity setup review:
- A basic 5m lookback sweep/reclaim heuristic
- candle body/range displacement check
- local structure shift check
- three-candle FVG check
- contextual discount/premium half-range check

These are candidate filters only, not a validated strategy. Validate with historical, out-of-sample tests and forward testing on demo before risking capital. The scanner intentionally does not execute trades.

## Files
- `app.py`: Streamlit app
- `requirements.txt`: Python dependencies
