import json
import urllib.parse
import urllib.request
from datetime import datetime, timezone

import pandas as pd
import streamlit as st


st.set_page_config(page_title="NOVA Trading Bot", page_icon="🚀", layout="wide")

PAIRS = {
    "BTC": "XBTUSD",
    "ETH": "ETHUSD",
    "SOL": "SOLUSD",
    "BNB": "BNBUSD",
    "XRP": "XRPUSD",
}
RISK_PER_TRADE = 0.005
DAILY_LOSS_LIMIT = 0.01
STOP_DISTANCE = 0.015
TAKE_PROFIT_DISTANCE = 0.03
FEE_RATE = 0.001


def kraken_get(endpoint, params):
    query = urllib.parse.urlencode(params)
    url = f"https://api.kraken.com/0/public/{endpoint}?{query}"
    request = urllib.request.Request(url, headers={"User-Agent": "NOVA-Paper-Trading/4.0"})
    with urllib.request.urlopen(request, timeout=15) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if payload.get("error"):
        raise ValueError(", ".join(payload["error"]))
    return payload.get("result", {})


@st.cache_data(ttl=15, show_spinner=False)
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


@st.cache_data(ttl=20, show_spinner=False)
def get_indicators(symbol, pair):
    result = kraken_get("OHLC", {"pair": pair, "interval": 15})
    candle_key = next((key for key in result if key != "last"), None)
    if candle_key is None:
        raise ValueError("No OHLC candles returned")
    candles = result[candle_key][:-1]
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
    rs = avg_gain / avg_loss.replace(0, float("nan"))
    rsi = 100 - (100 / (1 + rs))

    e20 = float(ema20.iloc[-1])
    e50 = float(ema50.iloc[-1])
    rsi_value = float(rsi.iloc[-1]) if pd.notna(rsi.iloc[-1]) else None

    if e20 > e50 and rsi_value is not None and 50 <= rsi_value < 70:
        signal = "روند صعودی"
    elif e20 < e50 and rsi_value is not None and 30 < rsi_value <= 50:
        signal = "روند نزولی"
    else:
        signal = "انتظار"

    return {
        "ارز": symbol,
        "قیمت آخرین کندل": float(close.iloc[-1]),
        "EMA 20": e20,
        "EMA 50": e50,
        "RSI 14": rsi_value,
        "وضعیت تحلیلی": signal,
    }


def init_paper_account(starting_cash):
    st.session_state.paper_initial_capital = float(starting_cash)
    st.session_state.paper_cash = float(starting_cash)
    st.session_state.paper_position = None
    st.session_state.paper_trades = []
    st.session_state.paper_day = datetime.now(timezone.utc).date().isoformat()
    st.session_state.paper_day_start_equity = float(starting_cash)
    st.session_state.paper_last_entry_time = None


def close_paper_position(exit_price, reason):
    position = st.session_state.paper_position
    if position is None:
        return
    qty = position["quantity"]
    exit_fee = qty * exit_price * FEE_RATE
    gross_pnl = qty * (exit_price - position["entry_price"])
    net_pnl = gross_pnl - position["entry_fee"] - exit_fee
    proceeds = qty * exit_price - exit_fee
    st.session_state.paper_cash += proceeds
    st.session_state.paper_trades.append({
        "زمان بازشدن (UTC)": position["opened_at"],
        "زمان بسته‌شدن (UTC)": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        "ارز": position["symbol"],
        "قیمت ورود": position["entry_price"],
        "قیمت خروج": exit_price,
        "مقدار": qty,
        "کارمزد کل": position["entry_fee"] + exit_fee,
        "سود/زیان خالص": net_pnl,
        "علت خروج": reason,
    })
    st.session_state.paper_position = None


@st.fragment(run_every="20s")
def trading_dashboard():
    st.title("🚀 NOVA")
    st.subheader("داشبورد قیمت زنده، تحلیل و معاملات آزمایشی خودکار")
    st.info("اسکن خودکار هر ۲۰ ثانیه؛ برای ادامه اسکن، داشبورد باید در مرورگر باز بماند.")
    st.warning("PAPER MODE: فقط داده عمومی بازار. هیچ سفارش واقعی یا اتصال معاملاتی وجود ندارد.")
    st.success("امنیت: بدون API Key، بدون اهرم و بدون ارسال سفارش به صرافی.")

    capital_input = st.number_input("سرمایه اولیه حساب آزمایشی (دلار)", min_value=10.0, value=100.0, step=10.0)
    if "paper_cash" not in st.session_state:
        init_paper_account(capital_input)

    with st.expander("تنظیمات مدیریت ریسک"):
        st.write("ریسک هر معامله: ۰٫۵٪ از ارزش حساب")
        st.write("حد زیان روزانه: ۱٪ از ارزش حساب ابتدای روز")
        st.write("حد ضرر: ۱٫۵٪ پایین‌تر از قیمت ورود")
        st.write("حد سود: ۳٪ بالاتر از قیمت ورود (نسبت سود به زیان هدف ۲ به ۱)")
        st.write("حداکثر یک موقعیت هم‌زمان | بدون اهرم | کارمزد فرضی هر سمت: ۰٫۱٪")
        st.caption("این‌ها تنظیمات شبیه‌سازی محافظه‌کارانه‌اند، نه تضمین عملکرد.")

    col_reset, col_refresh = st.columns(2)
    with col_reset:
        reset_clicked = st.button("شروع مجدد حساب آزمایشی")
    with col_refresh:
        refresh_clicked = st.button("🔄 تازه‌سازی قیمت‌ها")
    if reset_clicked:
        init_paper_account(capital_input)
        st.rerun()
    if refresh_clicked:
        st.cache_data.clear()
        st.rerun()

    price_rows = []
    indicator_rows = []
    errors = []
    with st.spinner("دریافت قیمت و محاسبه اندیکاتورها..."):
        for symbol, pair in PAIRS.items():
            try:
                price_rows.append(get_ticker(symbol, pair))
            except Exception as exc:
                errors.append(f"{symbol} قیمت: {exc}")
            try:
                indicator_rows.append(get_indicators(symbol, pair))
            except Exception as exc:
                errors.append(f"{symbol} تحلیل: {exc}")

    prices = {row["ارز"]: row for row in price_rows}
    signals = {row["ارز"]: row for row in indicator_rows}

    st.divider()
    st.subheader("قیمت زنده ارزها")
    if price_rows:
        price_df = pd.DataFrame(price_rows)
        st.dataframe(price_df.style.format({
            "آخرین قیمت (USD)": "${:,.6f}",
            "خرید (Bid)": "${:,.6f}",
            "فروش (Ask)": "${:,.6f}",
            "بیشترین ۲۴ساعت": "${:,.6f}",
            "کمترین ۲۴ساعت": "${:,.6f}",
            "حجم ۲۴ساعت": "{:,.2f}",
        }), use_container_width=True, hide_index=True)
    else:
        st.error("قیمت دریافت نشد؛ موتور معاملات در این نوبت غیرفعال است.")

    st.divider()
    st.subheader("تحلیل تکنیکال آزمایشی")
    if indicator_rows:
        ind_df = pd.DataFrame(indicator_rows)
        st.dataframe(ind_df.style.format({
            "قیمت آخرین کندل": "${:,.6f}",
            "EMA 20": "${:,.6f}",
            "EMA 50": "${:,.6f}",
            "RSI 14": "{:.2f}",
        }, na_rep="—"), use_container_width=True, hide_index=True)
    else:
        st.warning("داده کافی برای تحلیل تکنیکال دریافت نشد.")

    # Mark-to-market and automatic simulated exits at the current public bid.
    position = st.session_state.paper_position
    if position is not None and position["symbol"] in prices:
        live_bid = prices[position["symbol"]]["خرید (Bid)"]
        if live_bid <= position["stop_loss"]:
            close_paper_position(live_bid, "حد ضرر")
        elif live_bid >= position["take_profit"]:
            close_paper_position(live_bid, "حد سود")

    # Reset the daily loss reference at UTC day boundary.
    today = datetime.now(timezone.utc).date().isoformat()
    if st.session_state.paper_day != today:
        current_position = st.session_state.paper_position
        current_equity = st.session_state.paper_cash
        if current_position is not None and current_position["symbol"] in prices:
            current_equity += current_position["quantity"] * prices[current_position["symbol"]]["خرید (Bid)"]
        st.session_state.paper_day = today
        st.session_state.paper_day_start_equity = current_equity

    position = st.session_state.paper_position
    unrealized_pnl = 0.0
    position_value = 0.0
    if position is not None and position["symbol"] in prices:
        current_bid = prices[position["symbol"]]["خرید (Bid)"]
        position_value = position["quantity"] * current_bid
        estimated_exit_fee = position_value * FEE_RATE
        unrealized_pnl = (
            position["quantity"] * (current_bid - position["entry_price"])
            - position["entry_fee"]
            - estimated_exit_fee
        )

    equity = st.session_state.paper_cash + position_value
    today_realized = sum(
        trade["سود/زیان خالص"]
        for trade in st.session_state.paper_trades
        if trade["زمان بسته‌شدن (UTC)"].startswith(today)
    )
    daily_pnl = today_realized + unrealized_pnl
    daily_limit_amount = st.session_state.paper_day_start_equity * DAILY_LOSS_LIMIT
    daily_limit_hit = daily_pnl <= -daily_limit_amount

    st.divider()
    st.subheader("موتور معاملات آزمایشی")
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("موجودی نقدی", f"${st.session_state.paper_cash:,.2f}")
    m2.metric("ارزش کل حساب", f"${equity:,.2f}")
    m3.metric("سود/زیان امروز", f"${daily_pnl:,.2f}")
    m4.metric("حد زیان روزانه", f"${daily_limit_amount:,.2f}")

    if daily_limit_hit:
        st.error("حد زیان روزانه فعال شده؛ باز کردن معامله جدید تا روز بعد متوقف است.")

    if st.session_state.paper_position is not None:
        p = st.session_state.paper_position
        st.info(
            f"موقعیت باز: {p['symbol']} | ورود: ${p['entry_price']:,.6f} | "
            f"حد ضرر: ${p['stop_loss']:,.6f} | حد سود: ${p['take_profit']:,.6f} | "
            f"سود/زیان شناور: ${unrealized_pnl:,.2f}"
        )
        if st.button("بستن دستی موقعیت آزمایشی"):
            if p["symbol"] in prices:
                close_paper_position(prices[p["symbol"]]["خرید (Bid)"], "بستن دستی")
                st.rerun()
            else:
                st.error("قیمت خروج در دسترس نیست؛ فعلاً موقعیت باز می‌ماند.")
    else:
        eligible_symbols = [
            (symbol, signal) for symbol, signal in signals.items()
            if signal["وضعیت تحلیلی"] == "روند صعودی" and symbol in prices
            and signal["RSI 14"] is not None and 50 <= signal["RSI 14"] <= 65
        ]
        cooldown_active = False
        last_entry = st.session_state.get("paper_last_entry_time")
        if last_entry:
            try:
                last_dt = datetime.strptime(last_entry, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
                cooldown_active = (datetime.now(timezone.utc) - last_dt).total_seconds() < 300
            except ValueError:
                cooldown_active = False
        if not price_rows:
            st.warning("قیمت زنده در دسترس نیست؛ ورود خودکار متوقف شد.")
        elif daily_limit_hit:
            st.error("سقف زیان روزانه فعال است؛ موتور ورود خودکار متوقف شد.")
        elif cooldown_active:
            st.info("دوره استراحت ۵ دقیقه‌ای پس از آخرین ورود فعال است.")
        elif not eligible_symbols:
            st.info("سیگنال معتبر وجود ندارد؛ NOVA معامله‌ای باز نمی‌کند.")
        else:
            chosen, chosen_signal = max(eligible_symbols, key=lambda item: (item[1]["EMA 20"] / item[1]["EMA 50"] - 1))
            ask_price = prices[chosen]["فروش (Ask)"]
            risk_budget = equity * RISK_PER_TRADE
            stop_price = ask_price * (1 - STOP_DISTANCE)
            target_price = ask_price * (1 + TAKE_PROFIT_DISTANCE)
            quantity_by_risk = risk_budget / (ask_price - stop_price)
            max_affordable_quantity = st.session_state.paper_cash / (ask_price * (1 + FEE_RATE))
            quantity = min(quantity_by_risk, max_affordable_quantity)
            notional = quantity * ask_price
            entry_fee = notional * FEE_RATE
            if quantity > 0 and notional >= 5:
                st.session_state.paper_cash -= notional + entry_fee
                opened_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
                st.session_state.paper_position = {
                    "symbol": chosen, "entry_price": ask_price, "quantity": quantity,
                    "entry_fee": entry_fee, "stop_loss": stop_price,
                    "take_profit": target_price, "opened_at": opened_at,
                }
                st.session_state.paper_last_entry_time = opened_at
                st.success(f"ورود خودکار آزمایشی: {chosen} | قیمت ورود ${ask_price:,.6f} | RSI {chosen_signal['RSI 14']:.2f}")
            else:
                st.warning("اندازه موقعیت کمتر از حداقل مجاز است؛ معامله باز نشد.")
    st.caption("در نشست باز مرورگر، NOVA هر ۲۰ ثانیه بازار را اسکن و در صورت وجود سیگنال معتبر معامله آزمایشی را خودکار باز/مدیریت می‌کند؛ این سرویس پس‌زمینه دائمی نیست.")

    st.divider()
    st.subheader("تاریخچه معاملات آزمایشی")
    if st.session_state.paper_trades:
        history = pd.DataFrame(st.session_state.paper_trades)
        st.dataframe(history.style.format({
            "قیمت ورود": "${:,.6f}",
            "قیمت خروج": "${:,.6f}",
            "مقدار": "{:.8f}",
            "کارمزد کل": "${:,.4f}",
            "سود/زیان خالص": "${:,.4f}",
        }), use_container_width=True, hide_index=True)
        total_pnl = sum(t["سود/زیان خالص"] for t in st.session_state.paper_trades)
        st.metric("سود/زیان خالص معاملات بسته‌شده", f"${total_pnl:,.2f}")
    else:
        st.info("هنوز معامله آزمایشی بسته‌شده‌ای ثبت نشده است.")

    if errors:
        with st.expander(f"جزئیات خطاها ({len(errors)})"):
            for error in errors:
                st.write(error)

    st.caption("زمان بارگذاری: " + datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"))
    st.caption("NOVA v5.0 - 20s Auto Scan / Automatic Paper Entries / Risk Controls")


trading_dashboard()
