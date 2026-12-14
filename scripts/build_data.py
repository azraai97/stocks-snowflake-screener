#!/usr/bin/env python3
"""Build data/stocks.json for the screener from free public sources.

Statements: SEC EDGAR XBRL company facts (public domain, US filers).
Prices: Nasdaq's public stock screener (price, change, market cap),
with Yahoo Finance's chart endpoint for 52-week range and as a fallback.

Run daily by .github/workflows/refresh.yml. Standard library only.
"""
import concurrent.futures as cf
import datetime as dt
import gzip
import json
import os
import re
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UNIVERSE = os.path.join(ROOT, "data", "universe.json")
OUT = os.path.join(ROOT, "data", "stocks.json")
REPO = os.environ.get("GITHUB_REPOSITORY", "snowflake-screener")
# The SEC asks automated tools to send a contact email. Add a repo secret named SEC_USER_AGENT
# holding your name and a contact email, for example "Your Name you@example.com". Without it the SEC refuses.
SEC_UA = " ".join((os.environ.get("SEC_USER_AGENT") or "").split()) or f"SnowflakeScreener/1.0 (+https://github.com/{REPO})"
WEB_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"


def get(url, ua, accept="application/json", tries=3, timeout=40):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept": accept, "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
                return json.loads(body)
        except urllib.error.HTTPError as e:
            last = e
            if i == 0 and "sec.gov" in url and e.code == 403:
                try:
                    print("  SEC said:", re.sub(r"<[^>]+>|\s+", " ", (lambda b: gzip.decompress(b) if b[:2] == b"\x1f\x8b" else b)(e.read()).decode("utf-8", "replace"))[:400], file=sys.stderr)
                except Exception:
                    pass
            if e.code == 404:
                return None
            time.sleep(2 + 3 * i)
        except Exception as e:  # network hiccup
            last = e
            time.sleep(2 + 3 * i)
    print(f"  failed {url}: {last}", file=sys.stderr)
    return None


def num(v):
    try:
        f = float(str(v).replace("$", "").replace(",", "").replace("%", ""))
        return f if f == f else None
    except (TypeError, ValueError):
        return None


def key(s):
    return re.sub(r"[^A-Z0-9]", "", s.upper())


# ---------------- Prices ----------------
def nasdaq_prices():
    out = {}
    d = get("https://api.nasdaq.com/api/screener/stocks?tableonly=true&limit=10000&offset=0&download=true", WEB_UA)
    rows = ((d or {}).get("data") or {}).get("rows") or []
    for r in rows:
        p = num(r.get("lastsale"))
        if not p:
            continue
        pct = num(r.get("pctchange"))
        out[key(r.get("symbol", ""))] = {
            "price": p,
            "change_ratio": pct / 100 if pct is not None else None,
            "market_value": num(r.get("marketCap")) or None,
        }
    print(f"nasdaq: {len(out)} prices")
    return out


def yahoo(sym):
    y = sym.replace(".", "-")
    d = get(f"https://query1.finance.yahoo.com/v8/finance/chart/{y}?range=1y&interval=1d", WEB_UA, tries=2, timeout=20)
    try:
        res = d["chart"]["result"][0]
        m = res["meta"]
        closes = [c for c in res["indicators"]["quote"][0]["close"] if c is not None]
        price = num(m.get("regularMarketPrice")) or (closes[-1] if closes else None)
        prev = num(m.get("chartPreviousClose")) if len(closes) < 2 else closes[-2]
        return {
            "price": price,
            "change_ratio": (price / prev - 1) if price and prev else None,
            "fifty_two_wk_high": num(m.get("fiftyTwoWeekHigh")) or (max(closes) if closes else None),
            "fifty_two_wk_low": num(m.get("fiftyTwoWeekLow")) or (min(closes) if closes else None),
        }
    except Exception:
        return None


# ---------------- SEC statements ----------------
def facts_for(cik):
    return get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json", SEC_UA, timeout=60)


def series(facts, tags, unit="USD", annual=None):
    """{period_end: value} merged over tags in priority order; latest filing wins."""
    out = {}
    g = facts.get("facts", {})
    for tag in tags:
        ns, _, name = tag.rpartition(":")
        node = g.get(ns or "us-gaap", {}).get(name)
        if not node:
            continue
        vals = node.get("units", {}).get(unit) or []
        best = {}
        for v in vals:
            if not str(v.get("form", "")).startswith(("10-K", "10-Q", "20-F", "40-F")):
                continue
            end, start = v.get("end"), v.get("start")
            if annual is True:
                if not start:
                    continue
                days = (dt.date.fromisoformat(end) - dt.date.fromisoformat(start)).days
                if not 340 <= days <= 390:
                    continue
            elif annual is False and start:
                continue  # instants only
            prev = best.get(end)
            if prev is None or v.get("filed", "") >= prev.get("filed", ""):
                best[end] = v
        for end, v in best.items():
            out.setdefault(end, v["val"])
    return out


def fy_of(end):
    return int(end[:4])


def build_fund(sym, facts, built_ms):
    yr = lambda tags, unit="USD": {fy_of(e): v for e, v in sorted(series(facts, tags, unit, True).items())}
    rev = yr(["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "RevenueFromContractWithCustomerIncludingAssessedTax",
              "SalesRevenueNet", "RevenuesNetOfInterestExpense", "RevenueNet"])
    ni = yr(["NetIncomeLoss", "NetIncomeLossAvailableToCommonStockholdersBasic", "ProfitLoss"])
    eps = yr(["EarningsPerShareDiluted", "EarningsPerShareBasicAndDiluted", "EarningsPerShareBasic"], "USD/shares")
    dps = yr(["CommonStockDividendsPerShareDeclared", "CommonStockDividendsPerShareCashPaid"], "USD/shares")
    divpaid = yr(["PaymentsOfDividendsCommonStock", "PaymentsOfDividends"])
    wsh = yr(["WeightedAverageNumberOfDilutedSharesOutstanding", "WeightedAverageNumberOfSharesOutstandingBasic"], "shares")
    cfo = yr(["NetCashProvidedByUsedInOperatingActivities", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"])
    capex = yr(["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets", "PaymentsForCapitalImprovements"])

    years = sorted(set(rev) | set(ni) | set(eps))[-5:]
    doc = {"s": sym, "t": built_ms, "v": 2, "cur": "USD", "src": "sec"}
    inc = []
    for y in years:
        d = dps.get(y)
        if d is None and divpaid.get(y) and wsh.get(y):
            d = round(abs(divpaid[y]) / wsh[y], 4)
        inc.append({"fy": y, "rev": rev.get(y), "ni": ni.get(y), "eps": eps.get(y), "dps": d if d is not None else 0})
    if inc:
        doc["inc"] = inc
    cyears = sorted(set(cfo))[-5:]
    if cyears:
        doc["cf"] = [{"fy": y, "cfo": cfo.get(y), "capex": -abs(capex.get(y) or 0), "div": -abs(divpaid.get(y) or 0)} for y in cyears]

    inst = lambda tags: series(facts, tags, "USD", False)
    ta, ca, cl = inst(["Assets"]), inst(["AssetsCurrent"]), inst(["LiabilitiesCurrent"])
    tl = inst(["Liabilities"])
    eq = inst(["StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"])
    le = inst(["LiabilitiesAndStockholdersEquity"])
    ltd = inst(["LongTermDebt", "LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities", "DebtLongtermAndShorttermCombinedAmount"])
    ltdn = inst(["LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations", "LongTermNotesPayable"])
    ltdc = inst(["LongTermDebtCurrent", "DebtCurrent", "LongTermDebtAndCapitalLeaseObligationsCurrent"])
    std = inst(["ShortTermBorrowings", "CommercialPaper"])
    cash = inst(["CashAndCashEquivalentsAtCarryingValue", "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents", "Cash"])
    sti = inst(["ShortTermInvestments", "MarketableSecuritiesCurrent", "AvailableForSaleSecuritiesDebtSecuritiesCurrent"])
    ends = sorted([e for e in ta if e in eq], reverse=True)[:5]
    bs = []
    for e in ends:
        liab = tl.get(e)
        if liab is None and le.get(e) is not None:
            liab = le[e] - eq[e]
        if e in ltd:
            debt = ltd[e] + (std.get(e) or 0)
        else:
            debt = (ltdn.get(e) or 0) + (ltdc.get(e) or 0) + ((std.get(e) or 0) if e not in ltdc else 0)
        c = cash.get(e)
        bs.append({"end": e, "ca": ca.get(e), "cl": cl.get(e),
                   "ncl": (liab - cl[e]) if liab is not None and e in cl else liab,
                   "debt": debt, "eq": eq[e], "cash": (c or 0) + (sti.get(e) or 0) if c is not None or e in sti else None,
                   "ta": ta[e]})
    if bs:
        doc["bs"] = bs
    so = {}  # (end, filed) -> shares summed over share classes
    for v in (facts.get("facts", {}).get("dei", {}).get("EntityCommonStockSharesOutstanding", {}).get("units", {}).get("shares") or []):
        k = (v.get("end", ""), v.get("filed", ""))
        so[k] = so.get(k, 0) + (v.get("val") or 0)
    shares = so[max(so)] if so else None
    return doc, shares


def main():
    uni = json.load(open(UNIVERSE))
    syms = [r[0] for r in uni["u"]]
    built = dt.datetime.now(dt.timezone.utc)
    built_ms = int(built.timestamp() * 1000)

    # tickers -> CIK
    tk = get("https://www.sec.gov/files/company_tickers.json", SEC_UA) or {}
    cik = {key(v["ticker"]): int(v["cik_str"]) for v in tk.values()}
    print(f"sec tickers: {len(cik)}")
    if not cik:
        sys.exit("The SEC refused the request. Add a repo secret named SEC_USER_AGENT with your name and contact email, then rerun.")

    prev = {}
    if os.path.exists(OUT):
        try:
            prev = json.load(open(OUT))
        except Exception:
            prev = {}

    funds, shares = {}, {}

    def one(s):
        c = cik.get(key(s))
        if not c:
            return s, None, None
        time.sleep(0.12)
        f = facts_for(c)
        if not f:
            return s, None, None
        try:
            return (s, *build_fund(s, f, built_ms))
        except Exception as e:
            print(f"  {s}: {e}", file=sys.stderr)
            return s, None, None

    with cf.ThreadPoolExecutor(6) as ex:
        for s, doc, sh in ex.map(one, syms):
            if doc and (doc.get("inc") or doc.get("bs")):
                funds[s] = doc
            elif s in prev.get("funds", {}):
                funds[s] = prev["funds"][s]  # keep yesterday's rather than lose the stock
            if sh:
                shares[s] = sh
    print(f"statements: {len(funds)} of {len(syms)}")

    nq = nasdaq_prices()
    # Yahoo rate-limits cloud runners, so only ask it for the few symbols Nasdaq didn't price.
    missing = [s for s in syms if not (nq.get(key(s)) or {}).get("price")]
    yh = {}
    for s_ in missing[:60]:
        yh[s_] = yahoo(s_)
        time.sleep(1.5)
    print(f"yahoo: {sum(1 for v in yh.values() if v)} charts")

    snaps = {}
    for s in syms:
        n, y = nq.get(key(s)) or {}, yh.get(s) or {}
        price = n.get("price") or y.get("price")
        if not price:
            if s in prev.get("snaps", {}):
                snaps[s] = prev["snaps"][s]
            continue
        f = funds.get(s) or {}
        inc, bs = f.get("inc") or [], f.get("bs") or []
        sh = shares.get(s)
        mcap = n.get("market_value") or (price * sh if sh else None)
        if mcap and price and (not sh or abs(sh * price / mcap - 1) > 0.5):
            sh = mcap / price  # filings report one share class only (e.g. BRK.B) or none
        last = inc[-1] if inc else {}
        snap = {
            "price": price,
            "change_ratio": n.get("change_ratio") if n.get("change_ratio") is not None else y.get("change_ratio"),
            "market_value": mcap,
            "total_shares": sh,
            "eps_ttm": last.get("eps"),
            "pb_ratio": (mcap / bs[0]["eq"]) if mcap and bs and bs[0].get("eq") and bs[0]["eq"] > 0 else None,
            "ps_ratio": (mcap / last["rev"]) if mcap and last.get("rev") else None,
            "yield": (last.get("dps") or 0) / price,
            "fifty_two_wk_high": y.get("fifty_two_wk_high"),
            "fifty_two_wk_low": y.get("fifty_two_wk_low"),
        }
        snaps[s] = {k: (round(v, 6) if isinstance(v, float) else v) for k, v in snap.items() if v is not None}
    print(f"prices: {len(snaps)} of {len(syms)}")
    if len(snaps) < len(syms) * 0.5 or len(funds) < len(syms) * 0.5:
        sys.exit("too little data this run; keeping the previous file")

    ends = sorted(f["bs"][0]["end"] for f in funds.values() if f.get("bs"))
    filings_to = ends[int(len(ends) * 0.9)] if ends else None  # most companies are covered up to this date
    out = {"asOf": built.strftime("%Y-%m-%dT%H:%MZ"), "filingsTo": filings_to, "snaps": snaps, "funds": funds}
    tmp = OUT + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(out, fh, separators=(",", ":"))
    os.replace(tmp, OUT)
    print(f"wrote {OUT}: {os.path.getsize(OUT) // 1024} KB")


if __name__ == "__main__":
    main()
