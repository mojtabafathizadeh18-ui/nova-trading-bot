
import streamlit as st
import json
import os
from datetime import datetime

st.set_page_config(
    page_title="NOVA Trading Bot",
    page_icon="🚀",
    layout="centered"
)

st.title("🚀 NOVA")
st.subheader("داشبورد مدیریت معاملات آزمایشی")

st.warning("این نسخه فقط آزمایشی است و سفارش واقعی ثبت نمی‌کند.")

st.success("وضعیت ربات: PAPER MODE")

symbols = ["BTC", "ETH", "SOL", "BNB", "XRP"]

symbol = st.selectbox("انتخاب ارز", symbols)

capital = st.number_input(
    "سرمایه آزمایشی (دلار)",
    min_value=10,
    value=100
)

st.metric("سرمایه اولیه", f"${capital}")

st.metric("ارز انتخاب‌شده", symbol)

st.info("در این نسخه هنوز قیمت زنده و اتصال به صرافی فعال نیست.")

st.write("زمان مشاهده:", datetime.now().strftime("%Y-%m-%d %H:%M"))

st.caption("NOVA v2.1 - Paper Trading Only")
