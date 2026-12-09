import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

import pandas as pd
import streamlit as st


st.set_page_config(
    page_title="NOVA Trading Bot",
    page_icon="🚀",
    layout="wide",
)

PAIRS = {
    "BTC": "XBTUSD",
    "ETH": "ETHUSD",
    "SOL": "SOLUSD",
    "BNB": "BNBUSD",
    "XRP": "XRPUSD",
}


def kraken_get(endpoint, params):
    query = urllib.parse.urlencode(params)
    url = f"https://api.kraken.com/0/public/{endpoint}?{query}"
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "NOVA-Paper-Trading/3.1"},
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        payload = json.loads(response.read().decode("utf-8"))

    if payload.get("error"):
        raise ValueError(", ".join(payload["error"]))
    return payload.get("result", {})


@st.cache_data(ttl=30, show_spinner=False)
def get_ticker(symbol, pair):
    result = kraken_get("Ticker", {"pair": pair})
    if not result:
        raise ValueError("No ticker data returned")
    ticker = next(iter(result.values()))
    return {
        "ارز": symbol,
        "آخرین قیمت (USD)": float(ticker["c"][0]),
        "خرید (Bid)": float(ticker["b"][0]),
        "فروش (Ask)": float(ticker["a"][0]),
        "بیشترین ۲۴ساعت": float(ticker["h"][1]),
        "کمترین ۲۴ساعت": float(ticker["l"][1]),
        "حجم ۲۴ساعت": float(ticker["v"][1]),
    }


@st.cache_data(ttl=300, show_spinner=False)
def get_indicators(symbol, pair):
    # 15-minute candles; public endpoint, read-only.
    result = kraken_get("OHLC", {"pair": pair, "interval": 15})
    candle_key = next((key for key in result if key != "last"), None)
    if candle_key is None:
        raise ValueError("No OHLC candles returned")

    candles = result[candle_key]
    if len(candles) < 60:
        raise ValueError("Not enough candle history for EMA 50")

    frame = pd.DataFrame(
        candles,
        columns=["time", "open", "high", "low", "close", "vwap", "volume", "count"],
    )
    close = pd.to_numeric(frame["close"], errors="coerce").dropna()
    if len(close) < 60:
        raise ValueError("Not enough valid closing prices")

    ema20 = close.ewm(span=20, adjust=False).mean()
    ema50 = close.ewm(span=50, adjust=False).mean()

    delta = close.diff()
    gains = delta.clip(lower=0)
    losses = -delta.clip(upper=0)
    avg_gain = gains.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    avg_loss = losses.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    relative_strength = avg_gain / avg_loss.replace(0, float("nan"))
    rsi = 100 - (100 / (1 + relative_strength))

    latest_close = float(close.iloc[-1])
    latest_ema20 = float(ema20.iloc[-1])
    latest_ema50 = float(ema50.iloc[-1])
    latest_rsi = float(rsi.iloc[-1]) if pd.notna(rsi.iloc[-1]) else None

    if latest_ema20 > latest_ema50 and latest_rsi is not None and 50 <= latest_rsi < 70:
        signal = "روند صعودی"
        explanation = "EMA20 بالاتر از EMA50 و RSI در محدوده ۵۰ تا ۷۰ است."
    elif latest_ema20 < latest_ema50 and latest_rsi is not None and 30 < latest_rsi <= 50:
        signal = "روند نزولی"
        explanation = "EMA20 پایین‌تر از EMA50 و RSI در محدوده ۳۰ تا ۵۰ است."
    else:
        signal = "انتظار"
        explanation = "شرایط هم‌زمان برای تأیید روند فراهم نیست."

    return {
        "ارز": symbol,
        "قیمت آخرین کندل": latest_close,
        "EMA 20": latest_ema20,
        "EMA 50": latest_ema50,
        "RSI 14": latest_rsi,
        "وضعیت تحلیلی": signal,
        "توضیح": explanation,
    }


st.title("🚀 NOVA")
st.subheader("داشبورد قیمت زنده و تحلیل تکنیکال آزمایشی")

st.warning(
    "حالت PAPER: فقط داده عمومی بازار دریافت می‌شود. "
    "هیچ سفارش واقعی ثبت نمی‌شود و سیگنال‌ها توصیه مالی نیستند."
)
st.success("وضعیت سیستم: PAPER MODE | بدون کلید API و بدون دسترسی معامله")

capital = st.number_input(
    "سرمایه آزمایشی (دلار)",
    min_value=10.0,
    value=100.0,
    step=10.0,
)
st.metric("سرمایه فرضی", f"${capital:,.2f}")

if st.button("🔄 دریافت دوباره اطلاعات"):
    st.cache_data.clear()
    st.rerun()

st.caption("قیمت‌ها: Kraken Ticker | تحلیل: کندل‌های ۱۵ دقیقه‌ای Kraken OHLC")
st.divider()

price_rows = []
indicator_rows = []
errors = []

with st.spinner("در حال دریافت قیمت‌ها و محاسبه اندیکاتورها..."):
    for symbol, pair in PAIRS.items():
        try:
            price_rows.append(get_ticker(symbol, pair))
        except Exception as exc:
            errors.append(f"{symbol} قیمت: {exc}")
        try:
            indicator_rows.append(get_indicators(symbol, pair))
        except Exception as exc:
            errors.append(f"{symbol} تحلیل: {exc}")

if price_rows:
    st.subheader("قیمت زنده ارزها")
    price_df = pd.DataFrame(price_rows)
    st.dataframe(
        price_df.style.format({
            "آخرین قیمت (USD)": "${:,.6f}",
            "خرید (Bid)": "${:,.6f}",
            "فروش (Ask)": "${:,.6f}",
            "بیشترین ۲۴ساعت": "${:,.6f}",
            "کمترین ۲۴ساعت": "${:,.6f}",
            "حجم ۲۴ساعت": "{:,.2f}",
        }),
        use_container_width=True,
        hide_index=True,
    )

    selected = st.selectbox("نمایش جزئیات قیمت", [row["ارز"] for row in price_rows])
    item = next(row for row in price_rows if row["ارز"] == selected)
    a, b, c = st.columns(3)
    a.metric("آخرین قیمت", f"${item['آخرین قیمت (USD)']:,.6f}")
    b.metric("قیمت خرید بازار", f"${item['خرید (Bid)']:,.6f}")
    c.metric("قیمت فروش بازار", f"${item['فروش (Ask)']:,.6f}")
else:
    st.error("هیچ قیمتی دریافت نشد. اتصال اینترنت یا منبع داده را بررسی کنید.")

st.divider()
st.subheader("تحلیل تکنیکال آزمایشی")
st.caption("EMA 20 / EMA 50 / RSI 14 | تایم‌فریم ۱۵ دقیقه | محاسبه بر اساس کندل‌های بازار")

if indicator_rows:
    indicator_df = pd.DataFrame(indicator_rows)
    st.dataframe(
        indicator_df.style.format({
            "قیمت آخرین کندل": "${:,.6f}",
            "EMA 20": "${:,.6f}",
            "EMA 50": "${:,.6f}",
            "RSI 14": "{:.2f}",
        }, na_rep="—"),
        use_container_width=True,
        hide_index=True,
    )
    st.info(
        "تفسیر: «روند صعودی» یا «روند نزولی» فقط وضعیت اندیکاتورها را توصیف می‌کند؛ "
        "به معنی دستور خرید یا فروش نیست. در وضعیت «انتظار» معامله آزمایشی هم باز نمی‌شود."
    )
else:
    st.warning("فعلاً داده کافی برای محاسبه اندیکاتورها دریافت نشد.")

if errors:
    with st.expander(f"جزئیات خطاها ({len(errors)})"):
        for error in errors:
            st.write(error)

st.caption(
    "زمان بارگذاری: "
    + datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
)
st.caption("NOVA v3.1 - Live Prices / EMA & RSI / Paper Trading Only")
