import json
import os
import sqlite3
import tempfile
from datetime import datetime, timezone

import pandas as pd
import streamlit as st

st.set_page_config(page_title="داشبورد مشترک ربات‌ها", page_icon="📊", layout="wide")
st.title("📊 داشبورد مشترک ربات‌ها")
st.caption("گزارش حساب‌های آزمایشی NOVA و XAU/USD از فایل‌های SQLite خروجی‌گرفته‌شده از Termux")
st.warning("این صفحه فقط فایل‌های بارگذاری‌شده را می‌خواند؛ به گوشی یا نشست‌های Termux اتصال زنده ندارد. برای دیدن آخرین وضعیت، فایل‌ها را دوباره خروجی بگیر و بارگذاری کن. هیچ معامله واقعی انجام نمی‌شود.")

def load_sqlite(upload, label):
    if upload is None:
        return None
    suffix = ".sqlite3"
    path = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            tmp.write(upload.getvalue())
            path = tmp.name
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        return conn
    except Exception as exc:
        st.error(f"خواندن فایل {label} ناموفق بود: {type(exc).__name__}: {exc}")
        return None
    finally:
        if path and os.path.exists(path):
            # SQLite opens the file lazily; defer deletion until the caller closes it.
            pass

def table_exists(conn, name):
    return conn is not None and conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None

def metric_account(conn, table, key_col=None, key=None):
    if not table_exists(conn, table):
        return None
    sql = f"SELECT * FROM {table}"
    params = ()
    if key_col:
        sql += f" WHERE {key_col}=?"
        params = (key,)
    row = conn.execute(sql + " LIMIT 1", params).fetchone()
    return dict(row) if row else None

def show_worker(label, upload, kind):
    conn = load_sqlite(upload, label)
    if conn is None:
        st.info(f"فایل پایگاه داده {label} را بارگذاری کن.")
        return
    try:
        if kind == "nova":
            account = metric_account(conn, "paper_account")
            trades_table, cycles_table = "paper_trades", "worker_cycles"
            currency = "ریال"
        else:
            account = metric_account(conn, "accounts", "market", "XAUUSD")
            trades_table, cycles_table = "trades", "cycles"
            currency = "دلار"
        if account is None:
            st.error(f"ساختار فایل {label} با پایگاه داده مورد انتظار مطابقت ندارد.")
            return

        position = None
        raw_position = account.get("position_json")
        if raw_position:
            try:
                position = json.loads(raw_position)
            except (TypeError, json.JSONDecodeError):
                position = None

        cash = float(account.get("cash") or 0)
        initial = float(account.get("initial_cash") or 0)
        latest = None
        if table_exists(conn, cycles_table):
            latest = conn.execute(
                f"SELECT * FROM {cycles_table} ORDER BY id DESC LIMIT 1"
            ).fetchone()
        latest = dict(latest) if latest else {}
        equity = latest.get("equity")
        if equity is None:
            equity = cash
            if position:
                # The most recent cycle price is preferred when present.
                price = latest.get("price")
                if price:
                    equity += float(position.get("qty", 0)) * float(price)
        trades = pd.read_sql_query(f"SELECT * FROM {trades_table} ORDER BY id DESC LIMIT 100", conn) if table_exists(conn, trades_table) else pd.DataFrame()
        total_net = float(trades["net"].fillna(0).sum()) if not trades.empty and "net" in trades else 0.0
        daily_pnl = latest.get("daily_pnl")
        observed = latest.get("observed_at")
        st.subheader(label)
        a, b, c, d = st.columns(4)
        a.metric("موجودی نقدی", f"{cash:,.2f} {currency}")
        b.metric("ارزش حساب (آخرین چرخه)", f"{float(equity):,.2f} {currency}")
        c.metric("سود/زیان روزانه", f"{float(daily_pnl):,.2f} {currency}" if daily_pnl is not None else "نامشخص")
        d.metric("سود/زیان معاملات بسته‌شده", f"{total_net:,.2f} {currency}")
        p1, p2, p3 = st.columns(3)
        p1.write(f"سرمایه اولیه: {initial:,.2f} {currency}")
        p2.write("موقعیت باز: " + ("بله" if position else "خیر"))
        p3.write("آخرین ثبت: " + (str(observed) if observed else "موجود نیست"))
        if position:
            st.write("جزئیات موقعیت باز")
            st.json({k: v for k, v in position.items() if k not in ("private_key", "api_key")})
        if not trades.empty:
            st.write("آخرین معاملات بسته‌شده")
            st.dataframe(trades, use_container_width=True, hide_index=True)
        else:
            st.info("هنوز معامله بسته‌شده‌ای در فایل ثبت نشده است.")
        st.caption("ارزش حساب و زمان آخرین چرخه مربوط به زمان خروجی فایل هستند، نه قیمت لحظه‌ای.")
    finally:
        conn.close()
        if 'path' in locals() and path and os.path.exists(path):
            os.unlink(path)

left, right = st.columns(2)
with left:
    nova_file = st.file_uploader("فایل حساب رمزارز NOVA (nova.sqlite3)", type=["sqlite3", "db"], key="nova_db")
with right:
    gold_file = st.file_uploader("فایل حساب طلای XAU/USD (gold_paper.sqlite3)", type=["sqlite3", "db"], key="gold_db")

if nova_file or gold_file:
    st.divider()
    if nova_file:
        show_worker("رمزارز NOVA — نوبیتکس", nova_file, "nova")
    if gold_file:
        show_worker("طلای جهانی XAU/USD", gold_file, "gold")
else:
    st.info("برای نمایش گزارش، فایل‌های SQLite هر دو ربات را از گوشی خروجی بگیر و اینجا بارگذاری کن.")
