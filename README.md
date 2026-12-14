# Snowflake Stock Screener

A phone-friendly screener for about 900 US stocks (S&P 500, S&P MidCap 400 and the rest of the Nasdaq-100). Each stock gets a five-part "snowflake" score (Value, Future, Past, Health, Dividend), a two-stage DCF fair value and an AAOIFI-style Shariah check.

It's a static web app. Open it in a phone browser and add it to the home screen, and it runs like an app, including offline with the last data it saw.

## Install on a phone

- **iPhone:** open the site in Safari, tap Share, then **Add to Home Screen**.
- **Android:** open the site in Chrome, tap the ⋮ menu, then **Add to Home screen** or **Install app**.

## Data

`data/stocks.json` is rebuilt each weekday after the US close by `.github/workflows/refresh.yml`, which runs `scripts/build_data.py` (Python standard library only).

- **Statements:** SEC EDGAR XBRL company facts (public domain). US filers only, so some foreign companies have no statements.
- **Prices and market cap:** Nasdaq's public stock screener, with Yahoo Finance's chart data for the 52-week range and as a fallback. End of day, not live.
- **Index lists:** public S&P and Nasdaq constituent lists, November 2026 (`data/universe.json`).
- **Logos:** the community [nvstly/icons](https://github.com/nvstly/icons) set, packed into `logos.webp`. Logos are their companies' trademarks and are shown only to identify each stock. Stocks without a logo show their initials.

Free data has no analyst price targets or EPS forecasts, so 5 of the 6 Future checks can't pass and Future scores run low. P/E uses the last fiscal year's EPS.

To refresh by hand, open the **Actions** tab, pick **Refresh data**, then **Run workflow**.

## Not investment advice

Scores, fair values and the Shariah screen are this app's own simple model. Check a dedicated source before you buy anything.
