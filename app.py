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


@st.cache_data(ttl=30, show_spinner=False)
def get_ticker(symbol, pair):
    """Fetch public market data. No API key and no trading permissions are used."""
    query = urllib.parse.urlencode({"pair": pair})
    url = f"https://api.kraken.com/0/public/Ticker?{query}"
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "NOVA-Paper-Trading/2.1"},
    )

    with urllib.request.urlopen(request, timeout=12) as response:
        payload = json.loads(response.read().decode("utf-8"))

    if payload.get("error"):
        raise ValueError(", ".join(payload["error"]))

    result = payload.get("result", {})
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


st.title("🚀 NOVA")
st.subheader("داشبورد قیمت زنده و معاملات آزمایشی")

st.warning(
    "حالت PAPER בלבד: این داشبورد فقط داده عمومی بازار را می‌خواند "
    "و هیچ سفارش واقعی ثبت نمی‌کند."
)
st.success("وضعیت سیستم: PAPER MODE | دریافت قیمت عمومی بدون API Key")

capital = st.number_input(
    "سرمایه آزمایشی (دلار)",
    min_value=10.0,
    value=100.0,
    step=10.0,
)
st.metric("سرمایه فرضی", f"${capital:,.2f}")

if st.button("🔄 دریافت دوباره قیمت‌ها"):
    st.cache_data.clear()
    st.rerun()

st.caption("منبع داده: Kraken Public Ticker API | به‌روزرسانی خودکار کش: هر ۳۰ ثانیه")
st.divider()

rows = []
errors = []

with st.spinner("در حال دریافت قیمت‌های بازار..."):
    for symbol, pair in PAIRS.items():
        try:
            rows.append(get_ticker(symbol, pair))
        except (urllib.error.URLError, TimeoutError, ValueError, KeyError, IndexError, json.JSONDecodeError) as exc:
            errors.append(f"{symbol}: {exc}")
        except Exception as exc:
            errors.append(f"{symbol}: خطای غیرمنتظره: {exc}")

if rows:
    df = pd.DataFrame(rows)
    st.subheader("قیمت زنده ارزها")
    st.dataframe(
        df.style.format({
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

    selected = st.selectbox("نمایش جزئیات ارز", [row["ارز"] for row in rows])
    item = next(row for row in rows if row["ارز"] == selected)
    a, b, c = st.columns(3)
    a.metric("آخرین قیمت", f"${item['آخرین قیمت (USD)']:,.6f}")
    b.metric("قیمت خرید بازار", f"${item['خرید (Bid)']:,.6f}")
    c.metric("قیمت فروش بازار", f"${item['فروش (Ask)']:,.6f}")
else:
    st.error("در حال حاضر هیچ قیمتی دریافت نشد. اتصال اینترنت یا منبع داده را بررسی کنید.")

if errors:
    with st.expander(f"جزئیات خطاها ({len(errors)})"):
        for error in errors:
            st.write(error)

st.caption(
    "زمان آخرین بارگذاری صفحه: "
    + datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
)
st.caption("NOVA v3.0 - Live Prices / Paper Trading Only")
