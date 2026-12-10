import json
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

import pandas as pd
import streamlit as st

st.set_page_config(page_title="NOVA", page_icon="🚀", layout="wide")

st.sidebar.page_link("pages/shared_dashboard.py", label="📊 داشبورد مشترک")

API_BASE = "https://apiv2.nobitex.ir"
TRADE_MARKETS = {"BTC": "BTCIRT", "ETH": "ETHIRT", "XRP": "XRPIRT"}
RISK_PER_TRADE = 0.005
DAILY_LOSS_LIMIT = 0.01
STOP_DISTANCE = 0.015
TAKE_PROFIT_DISTANCE = 0.03
FEE_RATE = 0.001
SCAN_SECONDS = 20


def api_get(path, params=None):
    query = urllib.parse.urlencode(params or {})
    url = f"{API_BASE}{path}" + (f"?{query}" if query else "")
    request = urllib.request.Request(
        url, headers={"User-Agent": "NOVA-Paper-Trading/6.0", "Accept": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=8) as response:
        payload = json.loads(response.read().decode("utf-8"))
    return payload


@st.cache_data(ttl=10, show_spinner=False)
def get_orderbooks():
    payload = api_get("/v3/orderbook/all")
    if payload.get("status") != "ok":
        raise RuntimeError(f"Nobitex orderbook response: {payload.get('status')}")
    result = {}
    for symbol, market in TRADE_MARKETS.items():
        book = payload.get(market)
        if not book:
            continue
        bids, asks = book.get("bids") or [], book.get("asks") or []
        if not bids or not asks:
            continue
        bid = max(float(level[0]) for level in bids)
        ask = min(float(level[0]) for level in asks)
        if bid > 0 and ask >= bid:
            result[symbol] = {
                "market": market, "bid": bid, "ask": ask,
                "last": float(book.get("lastTradePrice") or (bid + ask) / 2),
                "updated": book.get("lastUpdate"),
            }
    return result


@st.cache_data(ttl=20, show_spinner=False)
def get_indicators(market):
    now = int(time.time())
    payload = api_get("/market/udf/history", {
        "symbol": market, "resolution": "15",
        "from": now - 160 * 15 * 60, "to": now,
    })
    if payload.get("s") != "ok":
        raise RuntimeError(f"OHLC unavailable: {payload.get('s', 'unknown')}")
    frame = pd.DataFrame({
        "time": payload.get("t", []),
        "close": payload.get("c", []),
    })
    frame["close"] = pd.to_numeric(frame["close"], errors="coerce")
    close = frame["close"].dropna()
    if len(close) < 60:
        raise ValueError(f"کندل کافی نیست: {len(close)} از ۶۰ مورد لازم")
    # Ignore the latest potentially incomplete 15-minute candle.
    close = close.iloc[:-1]
    if len(close) < 50:
        raise ValueError("کندل تکمیل‌شده کافی نیست")
    ema20 = close.ewm(span=20, adjust=False).mean()
    ema50 = close.ewm(span=50, adjust=False).mean()
    delta = close.diff()
    gains = delta.clip(lower=0)
    losses = -delta.clip(upper=0)
    avg_gain = gains.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    avg_loss = losses.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    rs = avg_gain / avg_loss.replace(0, float("nan"))
    rsi_series = 100 - (100 / (1 + rs))
    e20, e50 = float(ema20.iloc[-1]), float(ema50.iloc[-1])
    rsi = float(rsi_series.iloc[-1]) if pd.notna(rsi_series.iloc[-1]) else None
    if e20 > e50 and rsi is not None and 50 <= rsi < 70:
        signal = "صعودی"
    elif e20 < e50 and rsi is not None and 30 < rsi <= 50:
        signal = "نزولی"
    else:
        signal = "انتظار"
    return {
        "market": market, "close": float(close.iloc[-1]),
        "ema20": e20, "ema50": e50, "rsi": rsi, "signal": signal,
        "candles": len(close),
    }


def init_account(starting_toman):
    st.session_state.cash = float(starting_toman) * 10  # toman input -> rial ledger
    st.session_state.initial_cash = st.session_state.cash
    st.session_state.position = None
    st.session_state.trades = []
    st.session_state.day = datetime.now(timezone.utc).date().isoformat()
    st.session_state.day_start_equity = st.session_state.cash
    st.session_state.last_entry = None


def close_position(exit_price, reason):
    p = st.session_state.position
    if p is None:
        return
    exit_fee = p["qty"] * exit_price * FEE_RATE
    gross = p["qty"] * (exit_price - p["entry"])
    net = gross - p["entry_fee"] - exit_fee
    st.session_state.cash += p["qty"] * exit_price - exit_fee
    st.session_state.trades.append({
        "opened": p["opened"], "closed": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "market": p["market"], "entry": p["entry"], "exit": exit_price,
        "qty": p["qty"], "fees": p["entry_fee"] + exit_fee, "net": net, "reason": reason,
    })
    st.session_state.position = None


def rial(value):
    return f"{value:,.0f} ریال"


@st.fragment(run_every=f"{SCAN_SECONDS}s")
def main_dashboard():
    st.title("🚀 NOVA")
    st.subheader("ربات آزمایشی بازار نوبیتکس")
    st.info("اسکن خودکار هر ۲۰ ثانیه؛ این داشبورد فقط هنگام باز بودن نشست مرورگر اسکن می‌کند.")
    st.warning("PAPER MODE — هیچ سفارش واقعی، ورود به حساب یا برداشت وجه انجام نمی‌شود.")
    st.caption("منبع اصلی داده: API عمومی نوبیتکس | بازارهای ریالی | بدون API Key")

    capital = st.number_input(
        "سرمایه اولیه آزمایشی (تومان)", min_value=100_000, value=10_000_000,
        step=500_000, format="%d",
    )
    if "cash" not in st.session_state:
        init_account(capital)
    col1, col2 = st.columns(2)
    if col1.button("شروع مجدد حساب آزمایشی"):
        init_account(capital)
        st.rerun()
    if col2.button("تازه‌سازی داده‌ها"):
        st.cache_data.clear()
        st.rerun()

    st.subheader("قیمت زنده بازار نوبیتکس")
    books, indicators, errors = {}, {}, []
    try:
        books = get_orderbooks()
    except Exception as exc:
        errors.append(f"دریافت اردربوک: {type(exc).__name__}: {exc}")

    # Render live order-book data before the slower candle requests.
    rows = []
    for symbol, book in books.items():
        rows.append({
            "ارز": symbol, "بازار": book["market"],
            "بهترین خرید (ریال)": book["bid"], "بهترین فروش (ریال)": book["ask"],
            "آخرین معامله (ریال)": book["last"],
            "اختلاف خرید/فروش (ریال)": book["ask"] - book["bid"],
        })
    if rows:
        st.dataframe(pd.DataFrame(rows).style.format({
            "بهترین خرید (ریال)": "{:,.0f}", "بهترین فروش (ریال)": "{:,.0f}",
            "آخرین معامله (ریال)": "{:,.0f}", "اختلاف خرید/فروش (ریال)": "{:,.0f}",
        }), use_container_width=True, hide_index=True)
    else:
        st.error("قیمت بازار دریافت نشد؛ ورود آزمایشی جدید متوقف است.")

    st.subheader("تحلیل تکنیکال ۱۵ دقیقه‌ای")
    with st.spinner("در حال دریافت کندل‌های ۱۵ دقیقه‌ای..."):
        for symbol, market in TRADE_MARKETS.items():
            try:
                indicators[symbol] = get_indicators(market)
            except Exception as exc:
                errors.append(f"{market} تحلیل: {type(exc).__name__}: {exc}")
    ind_rows = [{
        "ارز": symbol, "EMA 20 (ریال)": v["ema20"], "EMA 50 (ریال)": v["ema50"],
        "RSI 14": v["rsi"], "سیگنال": v["signal"], "کندل تکمیل‌شده": v["candles"],
    } for symbol, v in indicators.items()]
    if ind_rows:
        st.dataframe(pd.DataFrame(ind_rows).style.format({
            "EMA 20 (ریال)": "{:,.0f}", "EMA 50 (ریال)": "{:,.0f}", "RSI 14": "{:.2f}",
        }, na_rep="—"), use_container_width=True, hide_index=True)
    else:
        st.warning("اندیکاتور در دسترس نیست؛ تا دریافت داده معتبر معامله‌ای باز نمی‌شود.")

    p = st.session_state.position
    if p is not None and p["symbol"] in books:
        bid = books[p["symbol"]]["bid"]
        if bid <= p["stop"]:
            close_position(bid, "حد ضرر")
        elif bid >= p["target"]:
            close_position(bid, "حد سود")

    today = datetime.now(timezone.utc).date().isoformat()
    if st.session_state.day != today:
        current_equity = st.session_state.cash
        p = st.session_state.position
        if p and p["symbol"] in books:
            current_equity += p["qty"] * books[p["symbol"]]["bid"]
        st.session_state.day = today
        st.session_state.day_start_equity = current_equity

    p = st.session_state.position
    market_value, unrealized = 0.0, 0.0
    if p and p["symbol"] in books:
        bid = books[p["symbol"]]["bid"]
        market_value = p["qty"] * bid
        unrealized = p["qty"] * (bid - p["entry"]) - p["entry_fee"] - market_value * FEE_RATE
    equity = st.session_state.cash + market_value
    realized_today = sum(t["net"] for t in st.session_state.trades if t["closed"][:10] == today)
    daily_pnl = realized_today + unrealized
    daily_limit = st.session_state.day_start_equity * DAILY_LOSS_LIMIT
    loss_locked = daily_pnl <= -daily_limit

    st.subheader("موتور معاملات آزمایشی")
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("موجودی نقدی", rial(st.session_state.cash))
    m2.metric("ارزش کل حساب", rial(equity))
    m3.metric("سود/زیان امروز", rial(daily_pnl))
    m4.metric("سقف زیان روزانه", rial(daily_limit))
    st.caption("ریسک هر معامله ۰٫۵٪ | حد زیان روزانه ۱٪ | حد ضرر ۱٫۵٪ | حد سود ۳٪ | کارمزد فرضی هر سمت ۰٫۱٪ | بدون اهرم")

    p = st.session_state.position
    if p is not None:
        if p["symbol"] in books:
            st.info(
                f"موقعیت آزمایشی باز: {p['symbol']} | ورود: {rial(p['entry'])} | "
                f"حد ضرر: {rial(p['stop'])} | حد سود: {rial(p['target'])} | "
                f"سود/زیان شناور: {rial(unrealized)}"
            )
        else:
            st.warning("قیمت موقعیت باز فعلاً دریافت نشده؛ موقعیت بدون قیمت‌گذاری باقی مانده است.")
        if st.button("بستن دستی موقعیت آزمایشی"):
            if p["symbol"] in books:
                close_position(books[p["symbol"]]["bid"], "بستن دستی")
                st.rerun()
            else:
                st.error("قیمت خروج در دسترس نیست.")
    else:
        eligible = [
            (s, v) for s, v in indicators.items()
            if v["signal"] == "صعودی" and v["rsi"] is not None
            and 50 <= v["rsi"] <= 65 and s in books
        ]
        cooldown = False
        if st.session_state.last_entry:
            try:
                last = datetime.fromisoformat(st.session_state.last_entry)
                cooldown = (datetime.now(timezone.utc) - last).total_seconds() < 300
            except ValueError:
                pass
        if loss_locked:
            st.error("سقف زیان روزانه فعال شده؛ ورود جدید متوقف است.")
        elif cooldown:
            st.info("وقفه ۵ دقیقه‌ای پس از ورود قبلی فعال است.")
        elif eligible:
            symbol, signal = max(eligible, key=lambda x: x[1]["ema20"] / x[1]["ema50"] - 1)
            ask = books[symbol]["ask"]
            risk_budget = equity * RISK_PER_TRADE
            qty_risk = risk_budget / (ask * STOP_DISTANCE)
            qty_cash = st.session_state.cash / (ask * (1 + FEE_RATE))
            qty = min(qty_risk, qty_cash)
            notional = qty * ask
            fee = notional * FEE_RATE
            if qty > 0 and notional >= 100_000:
                now = datetime.now(timezone.utc).isoformat(timespec="seconds")
                st.session_state.cash -= notional + fee
                st.session_state.position = {
                    "symbol": symbol, "market": books[symbol]["market"], "entry": ask,
                    "qty": qty, "entry_fee": fee, "stop": ask * (1 - STOP_DISTANCE),
                    "target": ask * (1 + TAKE_PROFIT_DISTANCE), "opened": now,
                }
                st.session_state.last_entry = now
                st.success(f"ورود آزمایشی {symbol} با قیمت فروش بازار؛ هیچ سفارشی به صرافی ارسال نشد.")
            else:
                st.info("ارزش موقعیت از حداقل شبیه‌سازی کمتر است؛ معامله باز نشد.")
        elif not books or not indicators:
            st.warning("داده قیمت یا تحلیل ناقص است؛ موتور ورود در حالت توقف امن است.")
        else:
            st.info("فعلاً سیگنال ورود معتبر وجود ندارد؛ معامله‌ای باز نشد.")

    st.subheader("تاریخچه معاملات آزمایشی")
    if st.session_state.trades:
        history = pd.DataFrame(st.session_state.trades)
        st.dataframe(history.style.format({
            "entry": "{:,.0f}", "exit": "{:,.0f}", "qty": "{:.8f}",
            "fees": "{:,.0f}", "net": "{:,.0f}",
        }), use_container_width=True, hide_index=True)
        st.metric("سود/زیان خالص معاملات بسته‌شده", rial(sum(t["net"] for t in st.session_state.trades)))
    else:
        st.info("هنوز معامله آزمایشی بسته‌شده‌ای ثبت نشده است.")

    if errors:
        with st.expander(f"گزارش خطاها ({len(errors)})"):
            for error in errors:
                st.write(error)
    st.caption("توجه: تاریخچه و حساب آزمایشی فعلاً در نشست Streamlit نگهداری می‌شوند و با ری‌استارت ممکن است پاک شوند.")
    st.caption("NOVA v6.0 | Nobitex public data | Paper trading only | 20s scan")


main_dashboard()
