import streamlit as st
import sqlite3
import hashlib
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import date, datetime, timedelta
from collections import defaultdict
import plotly.express as px
import plotly.graph_objects as go

# ==========================================
# 1. 頁面基本設定與資料庫初始化
# ==========================================
st.set_page_config(page_title="個人財務管理系統", page_icon="🏦", layout="wide")
DB_FILE = "finance_system.db"

CURRENCY_SYMBOLS = {
    "TWD (新台幣)": "NT$",
    "USD (美金)": "US$",
    "JPY (日圓)": "¥",
    "EUR (歐元)": "€",
    "CNY (人民幣)": "CN¥"
}

def get_conn():
    return sqlite3.connect(DB_FILE, check_same_thread=False)

def init_db():
    conn = get_conn()
    c = conn.cursor()
    # ① 使用者資料表
    c.execute('''CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        email TEXT NOT NULL
    )''')
    # ③ 個人化設定資料表（幣別、每月結算日）
    c.execute('''CREATE TABLE IF NOT EXISTS user_settings (
        user_id INTEGER PRIMARY KEY,
        currency TEXT DEFAULT 'TWD (新台幣)',
        billing_day INTEGER DEFAULT 1
    )''')
    # ④ 自訂類別資料表
    c.execute('''CREATE TABLE IF NOT EXISTS categories (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        type TEXT,
        name TEXT,
        UNIQUE(user_id, type, name)
    )''')
    # ④ 收支紀錄資料表
    c.execute('''CREATE TABLE IF NOT EXISTS transactions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        t_date TEXT,
        type TEXT,
        category TEXT,
        amount REAL,
        note TEXT
    )''')
    # ⑥ 財務目標資料表（支援每月與年度目標）
    c.execute('''CREATE TABLE IF NOT EXISTS goals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        month TEXT,
        target_saving REAL,
        expense_limit REAL,
        yearly_saving_target REAL DEFAULT 100000,
        UNIQUE(user_id, month)
    )''')
    # ⑧ 月報發送紀錄表
    c.execute('''CREATE TABLE IF NOT EXISTS report_logs (
        user_id INTEGER,
        report_month TEXT,
        sent_at TEXT,
        PRIMARY KEY(user_id, report_month)
    )''')
    # 自動檢查並補齊舊版資料庫缺少的欄位
    try:
        c.execute("ALTER TABLE goals ADD COLUMN yearly_saving_target REAL DEFAULT 100000")
    except sqlite3.OperationalError:
        pass
    conn.commit()
    conn.close()

init_db()

# ==========================================
# 2. 安全性與輔助函式
# ==========================================
def hash_password(password: str) -> str:
    return hashlib.sha256(password.encode("utf-8")).hexdigest()

def init_user_defaults(user_id: int):
    conn = get_conn()
    c = conn.cursor()
    c.execute("INSERT OR IGNORE INTO user_settings (user_id, currency, billing_day) VALUES (?, 'TWD (新台幣)', 1)", (user_id,))
    default_incomes = ["薪資", "獎助金", "投資收益", "兼職", "其他"]
    default_expenses = ["飲食", "衣服", "房租", "交通", "教育", "娛樂", "醫療", "其他"]
    for name in default_incomes:
        c.execute("INSERT OR IGNORE INTO categories (user_id, type, name) VALUES (?, '收入', ?)", (user_id, name))
    for name in default_expenses:
        c.execute("INSERT OR IGNORE INTO categories (user_id, type, name) VALUES (?, '支出', ?)", (user_id, name))
    conn.commit()
    conn.close()

def get_billing_period(year: int, month: int, billing_day: int) -> tuple:
    """根據使用者設定的結算日，計算該帳期的起訖日期 (YYYY-MM-DD)"""
    start_date = date(year, month, min(billing_day, 28))
    if billing_day == 1:
        if month == 12:
            end_date = date(year, 12, 31)
        else:
            end_date = date(year, month + 1, 1) - timedelta(days=1)
    else:
        if month == 12:
            next_start = date(year + 1, 1, min(billing_day, 28))
        else:
            next_start = date(year, month + 1, min(billing_day, 28))
        end_date = next_start - timedelta(days=1)
    return str(start_date), str(end_date)

def get_last_month_str(today: date) -> str:
    first_day = today.replace(day=1)
    last_month_end = first_day - timedelta(days=1)
    return last_month_end.strftime("%Y-%m")

# ==========================================
# 3. ⑨ 分析與建議 & ⑧ 每月報表引擎
# ==========================================
def generate_insights(income: float, expense: float, cat_expenses: dict, goal_saving: float, expense_limit: float, total_balance: float, sym: str):
    insights = []
    saving = income - expense
    saving_rate = (saving / income * 100) if income > 0 else 0

    if income == 0 and expense == 0:
        insights.append("📌 本帳期尚無收支紀錄，建議開始每日記帳以建立財務基準線。")
        return insights

    # ⑦ 超支與餘額健康度檢查
    if expense > total_balance and total_balance >= 0:
        insights.append(f"🚨 **帳戶餘額警戒**：本期支出（{sym}{expense:,.0f}）已高於目前帳戶總餘額（{sym}{total_balance:,.0f}），請留意資金流動性！")

    # 儲蓄率評估 (50/30/20 法則)
    if saving_rate >= 20:
        insights.append(f"✅ **儲蓄表現優異**：本期儲蓄率達 **{saving_rate:.1f}%**（已超越建議的 20% 門檻），可考慮將結餘配置於投資或年度儲蓄目標。")
    elif saving_rate > 0:
        insights.append(f"⚠️ **儲蓄率偏低**：本期儲蓄率為 **{saving_rate:.1f}%**，距離理財建議的 20% 仍有空間，建議檢視非必要開銷。")
    else:
        insights.append(f"🚨 **赤字警告**：本期支出已超過收入 **{sym}{abs(saving):,.0f}**，請立即控管預算並暫停非必要消費。")

    # 類別異常佔比分析
    if expense > 0 and cat_expenses:
        top_cat, top_amt = max(cat_expenses.items(), key=lambda x: x[1])
        top_ratio = top_amt / expense * 100
        if top_ratio >= 40:
            insights.append(f"🔍 **支出集中度過高**：「**{top_cat}**」佔總支出 **{top_ratio:.1f}%**（{sym}{top_amt:,.0f}），建議設定該類別的每週預算上限。")
        if cat_expenses.get("娛樂", 0) + cat_expenses.get("衣服", 0) > expense * 0.3:
            insights.append("🛍️ **想要 vs 需要提醒**：「衣服」與「娛樂」合計超過總支出 30%，建議採用「購物冷靜期 48 小時」原則減少衝動消費。")

    # ⑥ 財務目標追蹤建議
    if goal_saving > 0:
        if saving >= goal_saving:
            insights.append(f"🎯 **月度儲蓄目標達成**：已達成設定的每月儲蓄目標 **{sym}{goal_saving:,.0f}**！")
        else:
            diff = goal_saving - saving
            insights.append(f"📉 **月度儲蓄目標進度**：距離每月儲蓄目標（{sym}{goal_saving:,.0f}）還差 **{sym}{diff:,.0f}**。")

    if expense_limit > 0 and expense > expense_limit:
        insights.append(f"🛑 **超出預算上限**：本期支出已超過設定上限（{sym}{expense_limit:,.0f}）達 **{sym}{expense - expense_limit:,.0f}**。")

    return insights

def build_monthly_report_html(username: str, period_label: str, transactions: list, goal: tuple, total_balance: float, sym: str) -> str:
    income = sum(t[3] for t in transactions if t[2] == "收入")
    expense = sum(t[3] for t in transactions if t[2] == "支出")
    saving = income - expense
    cat_exp = defaultdict(float)
    for t in transactions:
        if t[2] == "支出":
            cat_exp[t[1]] += t[3]

    goal_saving = goal[0] if goal else 0
    expense_limit = goal[1] if goal else 0
    insights = generate_insights(income, expense, dict(cat_exp), goal_saving, expense_limit, total_balance, sym)

    cat_rows = "".join([f"<li>{k}：{sym}{v:,.0f}</li>" for k, v in sorted(cat_exp.items(), key=lambda x: x[1], reverse=True)]) or "<li>無支出紀錄</li>"
    insight_rows = "".join([f"<li>{item}</li>" for item in insights])

    return f"""
    <html>
    <body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">
        <h2>📊 {username} 的 {period_label} 月度財務結算報表</h2>
        <table border="1" cellpadding="8" cellspacing="0" style="border-collapse: collapse; width: 100%; max-width: 520px;">
            <tr style="background-color: #f2f2f2;"><th>項目</th><th>金額</th></tr>
            <tr><td>本期總收入</td><td style="color: green;">+{sym}{income:,.0f}</td></tr>
            <tr><td>本期總支出</td><td style="color: red;">-{sym}{expense:,.0f}</td></tr>
            <tr><td><strong>當月結餘</strong></td><td><strong>{sym}{saving:,.0f}</strong></td></tr>
            <tr><td>累計帳戶總餘額</td><td>{sym}{total_balance:,.0f}</td></tr>
            <tr><td>設定儲蓄目標</td><td>{sym}{goal_saving:,.0f}</td></tr>
        </table>
        <h3>📌 各類別支出明細</h3>
        <ul>{cat_rows}</ul>
        <h3>💡 財務狀況分析與建議</h3>
        <ul>{insight_rows}</ul>
        <hr><small>此郵件由 Python 個人財務管理系統自動產生。</small>
    </body>
    </html>
    """

def send_email_report(to_email: str, subject: str, html_content: str, sender_email: str, app_password: str) -> tuple:
    if not sender_email or not app_password:
        return False, "尚未設定寄件者 Gmail 與應用程式密碼。"
    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = sender_email
        msg["To"] = to_email
        msg.attach(MIMEText(html_content, "html", "utf-8"))
        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
            server.login(sender_email, app_password)
            server.sendmail(sender_email, to_email, msg.as_string())
        return True, "月報已成功寄送至您的信箱！"
    except Exception as e:
        return False, f"寄送失敗：{e}"

# ==========================================
# 4. ① 使用者驗證介面 (登入 / 註冊)
# ==========================================
if "user" not in st.session_state:
    st.session_state.user = None

if st.session_state.user is None:
    st.title("🏦 個人財務管理系統")
    st.caption("安全、私密的智慧化個人記帳與財務目標追蹤平台")

    tab_login, tab_reg = st.tabs(["🔐 登入系統", "📝 註冊新帳號"])

    with tab_login:
        with st.form("login_form"):
            username = st.text_input("帳號")
            password = st.text_input("密碼", type="password")
            submitted = st.form_submit_button("登入", type="primary", use_container_width=True)
            if submitted:
                conn = get_conn()
                c = conn.cursor()
                c.execute("SELECT id, username, email FROM users WHERE username=? AND password_hash=?",
                          (username, hash_password(password)))
                user_row = c.fetchone()
                conn.close()
                if user_row:
                    st.session_state.user = {"id": user_row[0], "username": user_row[1], "email": user_row[2]}
                    st.rerun()
                else:
                    st.error("帳號或密碼錯誤！")

    with tab_reg:
        with st.form("register_form"):
            new_user = st.text_input("設定帳號")
            new_email = st.text_input("電子信箱（用於接收每月財務報表）")
            new_pass = st.text_input("設定密碼", type="password")
            new_pass2 = st.text_input("確認密碼", type="password")
            reg_btn = st.form_submit_button("建立帳號", use_container_width=True)
            if reg_btn:
                if not new_user or not new_email or not new_pass:
                    st.warning("所有欄位皆為必填！")
                elif new_pass != new_pass2:
                    st.error("兩次輸入的密碼不一致！")
                else:
                    try:
                        conn = get_conn()
                        c = conn.cursor()
                        c.execute("INSERT INTO users (username, password_hash, email) VALUES (?, ?, ?)",
                                  (new_user, hash_password(new_pass), new_email))
                        uid = c.lastrowid
                        conn.commit()
                        conn.close()
                        init_user_defaults(uid)
                        st.success("註冊成功！請切換至「登入系統」分頁登入。")
                    except sqlite3.IntegrityError:
                        st.error("此帳號已被註冊，請更換其他帳號名稱。")
    st.stop()

# ==========================================
# 5. 登入後主系統載入與設定讀取
# ==========================================
user = st.session_state.user
uid = user["id"]

# 讀取 ③ 個人化設定（幣別、結算日）
conn = get_conn()
c = conn.cursor()
c.execute("SELECT currency, billing_day FROM user_settings WHERE user_id=?", (uid,))
setting_row = c.fetchone()
if not setting_row:
    init_user_defaults(uid)
    user_currency, billing_day = "TWD (新台幣)", 1
else:
    user_currency, billing_day = setting_row[0], setting_row[1]
sym = CURRENCY_SYMBOLS.get(user_currency, "NT$")

# 計算 ② 累計帳戶總餘額（所有歷史收入 - 所有歷史支出）
c.execute("SELECT type, SUM(amount) FROM transactions WHERE user_id=? GROUP BY type", (uid,))
all_sums = dict(c.fetchall())
total_account_balance = all_sums.get("收入", 0.0) - all_sums.get("支出", 0.0)
conn.close()

# 每月 1 號（或結算日）自動檢查報表機制
today = date.today()
if today.day == billing_day:
    last_month = get_last_month_str(today)
    conn = get_conn()
    c = conn.cursor()
    c.execute("SELECT 1 FROM report_logs WHERE user_id=? AND report_month=?", (uid, last_month))
    if not c.fetchone():
        st.toast(f"📅 今天是每月結算日（{billing_day} 號）！系統已自動結算 {last_month} 財務報表。", icon="📊")
        c.execute("INSERT INTO report_logs (user_id, report_month, sent_at) VALUES (?, ?, ?)",
                  (uid, last_month, datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
        conn.commit()
    conn.close()

# ==========================================
# 6. 側邊欄：④ 日常收支記帳管理
# ==========================================
with st.sidebar:
    st.markdown(f"### 👋 歡迎，**{user['username']}**")
    st.caption(f"目前幣別：{user_currency} ｜ 結算日：每月 {billing_day} 號")
    if st.button("登出", use_container_width=True):
        st.session_state.user = None
        st.rerun()

    st.divider()
    st.subheader("➕ ④ 日常收支記帳")
    t_date = st.date_input("日期", value=date.today())
    t_type = st.radio("類型", ["支出", "收入"], horizontal=True)

    conn = get_conn()
    c = conn.cursor()
    c.execute("SELECT name FROM categories WHERE user_id=? AND type=?", (uid, t_type))
    cat_list = [row[0] for row in c.fetchall()]
    conn.close()

    t_cat = st.selectbox("分類", cat_list)
    t_amount = st.number_input(f"金額 ({sym})", min_value=1.0, step=10.0, value=100.0)
    t_note = st.text_input("備註", placeholder="例如：午餐、獎學金...")

    if st.button("儲存紀錄", type="primary", use_container_width=True):
        conn = get_conn()
        c = conn.cursor()
        c.execute("INSERT INTO transactions (user_id, t_date, type, category, amount, note) VALUES (?, ?, ?, ?, ?, ?)",
                  (uid, str(t_date), t_type, t_cat, float(t_amount), t_note))
        conn.commit()
        conn.close()
        st.success("已成功寫入資料庫！")
        st.rerun()

    st.divider()
    selected_month = st.selectbox(
        "📅 選擇檢視帳期月份",
        options=sorted(list({date.today().strftime("%Y-%m"), get_last_month_str(date.today())} |
                            {f"{date.today().year}-{m:02d}" for m in range(1, 13)}), reverse=True),
        index=0
    )

# 計算選定帳期的起訖日期（套用 ③ 結算日設定）
sel_year, sel_mon = map(int, selected_month.split("-"))
period_start, period_end = get_billing_period(sel_year, sel_mon, billing_day)

conn = get_conn()
c = conn.cursor()
c.execute("""SELECT id, t_date, type, category, amount, note FROM transactions
             WHERE user_id=? AND t_date >= ? AND t_date <= ? ORDER BY t_date DESC, id DESC""",
          (uid, period_start, period_end))
month_tx = c.fetchall()

c.execute("SELECT target_saving, expense_limit, yearly_saving_target FROM goals WHERE user_id=? AND month=?", (uid, selected_month))
month_goal = c.fetchone()

# 計算年度累計儲蓄（用於 ⑥ 年度財務目標）
c.execute("SELECT type, SUM(amount) FROM transactions WHERE user_id=? AND t_date LIKE ? GROUP BY type", (uid, f"{sel_year}%"))
year_sums = dict(c.fetchall())
yearly_net_saving = year_sums.get("收入", 0.0) - year_sums.get("支出", 0.0)
conn.close()

total_inc = sum(r[4] for r in month_tx if r[2] == "收入")
total_exp = sum(r[4] for r in month_tx if r[2] == "支出")
net_bal = total_inc - total_exp

# ==========================================
# 7. 主畫面與 ⑦ 超支提醒橫幅
# ==========================================
st.title("🏦 個人財務管理系統")

# ⑦ 超支提醒：確認支出總額是否小於帳戶餘額 & 是否超過預算上限
if total_exp > total_account_balance:
    st.error(f"🚨 【 超支提醒】警告！本期支出總額（{sym}{total_exp:,.0f}）已大於您的帳戶總餘額（{sym}{total_account_balance:,.0f}）！")
elif month_goal and (month_goal[1] or 0) > 0 and total_exp > month_goal[1]:
    st.warning(f"⚠️ 【 超支提醒】本期支出總額（{sym}{total_exp:,.0f}）已超過您設定的支出上限（{sym}{month_goal[1]:,.0f}）！")

tab1, tab2, tab3, tab4, tab5 = st.tabs([
    "💰  資產總覽與  分析建議",
    "🔍  搜尋篩選與  分類管理",
    "🎯  財務目標追蹤",
    "📧  每月報表",
    "⚙️  個人化設定"
])

# ==========================================
# 分頁 1：② 資產總覽、視覺化與 ⑨ 分析建議
# ==========================================
with tab1:
    st.subheader(f"📆 帳期：{period_start} ～ {period_end}")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("💰 帳戶總餘額 (累計)", f"{sym}{total_account_balance:,.0f}")
    c2.metric("📥 本期總收入", f"{sym}{total_inc:,.0f}")
    c3.metric("📤 本期總支出", f"{sym}{total_exp:,.0f}")
    c4.metric("⚖️ 當月結餘", f"{sym}{net_bal:,.0f}", delta=f"儲蓄率 {(net_bal/total_inc*100):.1f}%" if total_inc > 0 else None)

    st.divider()
    col_chart1, col_chart2 = st.columns(2)

    cat_exp_dict = defaultdict(float)
    cat_inc_dict = defaultdict(float)
    for r in month_tx:
        if r[2] == "支出":
            cat_exp_dict[r[3]] += r[4]
        else:
            cat_inc_dict[r[3]] += r[4]

    with col_chart1:
        st.markdown("#### 🍩 支出類別佔比分析")
        if cat_exp_dict:
            fig_pie = go.Figure(data=[go.Pie(
                labels=list(cat_exp_dict.keys()),
                values=list(cat_exp_dict.values()),
                hole=0.4,
                textposition="inside",
                textinfo="percent+label",
                marker=dict(colors=px.colors.qualitative.Pastel)
            )])
            st.plotly_chart(fig_pie, use_container_width=True)
        else:
            st.info("本帳期尚無支出資料可繪製圓餅圖。")

    with col_chart2:
        st.markdown("#### 📊 各類別收支金額對比")
        if cat_exp_dict or cat_inc_dict:
            fig_bar = go.Figure()
            if cat_inc_dict:
                fig_bar.add_trace(go.Bar(name="收入", x=list(cat_inc_dict.keys()), y=list(cat_inc_dict.values()), marker_color="#2ecc71"))
            if cat_exp_dict:
                fig_bar.add_trace(go.Bar(name="支出", x=list(cat_exp_dict.keys()), y=list(cat_exp_dict.values()), marker_color="#e74c3c"))
            fig_bar.update_layout(barmode="group", xaxis_title="類別", yaxis_title=f"金額 ({sym})")
            st.plotly_chart(fig_bar, use_container_width=True)
        else:
            st.info("本帳期尚無收支資料可繪製長條圖。")

    st.divider()
    st.subheader("💡 ⑨ 財務分析與建議")
    g_sav = month_goal[0] if month_goal else 0
    g_lim = month_goal[1] if month_goal else 0
    advice_list = generate_insights(total_inc, total_exp, dict(cat_exp_dict), g_sav, g_lim, total_account_balance, sym)
    for adv in advice_list:
        st.info(adv)

# ==========================================
# 分頁 2：⑤ 搜尋與篩選（含加總） & ④ 自訂分類
# ==========================================
with tab2:
    col_search, col_cat = st.columns([2.5, 1])

    with col_search:
        st.subheader("🔍 ⑤ 搜尋與篩選紀錄（自動加總）")
        with st.container(border=True):
            f_col1, f_col2 = st.columns(2)
            with f_col1:
                search_start = st.date_input("起始日期", value=date.fromisoformat(period_start))
                search_type = st.selectbox("篩選類型", ["全部", "支出", "收入"])
            with f_col2:
                search_end = st.date_input("結束日期", value=date.fromisoformat(period_end))
                search_keyword = st.text_input("備註關鍵字", placeholder="輸入關鍵字搜尋...")

            # 取得所有類別供篩選
            conn = get_conn()
            c = conn.cursor()
            c.execute("SELECT DISTINCT name FROM categories WHERE user_id=?", (uid,))
            all_cats = ["全部類別"] + [r[0] for r in c.fetchall()]
            search_cat = st.selectbox("篩選類別", all_cats)

            # 動態組合 SQL 查詢
            query = "SELECT id, t_date, type, category, amount, note FROM transactions WHERE user_id=? AND t_date >= ? AND t_date <= ?"
            params = [uid, str(search_start), str(search_end)]
            if search_type != "全部":
                query += " AND type=?"
                params.append(search_type)
            if search_cat != "全部類別":
                query += " AND category=?"
                params.append(search_cat)
            if search_keyword.strip():
                query += " AND note LIKE ?"
                params.append(f"%{search_keyword.strip()}%")
            query += " ORDER BY t_date DESC, id DESC"

            c.execute(query, tuple(params))
            filtered_tx = c.fetchall()
            conn.close()

        # 顯示篩選加總結果
        f_inc = sum(r[4] for r in filtered_tx if r[2] == "收入")
        f_exp = sum(r[4] for r in filtered_tx if r[2] == "支出")
        f_net = f_inc - f_exp

        m1, m2, m3, m4 = st.columns(4)
        m1.metric("符合筆數", f"{len(filtered_tx)} 筆")
        m2.metric("篩選收入加總", f"{sym}{f_inc:,.0f}")
        m3.metric("篩選支出加總", f"{sym}{f_exp:,.0f}")
        m4.metric("篩選淨額加總", f"{sym}{f_net:,.0f}")

        if filtered_tx:
            md = "| 編號 | 日期 | 類型 | 類別 | 金額 | 備註 |\n| :---: | :--- | :---: | :---: | ---: | :--- |\n"
            for r in filtered_tx:
                md += f"| {r[0]} | {r[1]} | {r[2]} | {r[3]} | {sym}{r[4]:,.0f} | {r[5]} |\n"
            st.markdown(md)

            st.write("")
            del_id = st.number_input("輸入欲刪除的紀錄「編號」", min_value=1, step=1)
            if st.button("刪除指定紀錄"):
                conn = get_conn()
                c = conn.cursor()
                c.execute("DELETE FROM transactions WHERE id=? AND user_id=?", (del_id, uid))
                conn.commit()
                conn.close()
                st.success(f"已刪除編號 {del_id} 的紀錄！")
                st.rerun()
        else:
            st.info("沒有符合篩選條件的紀錄。")

    with col_cat:
        st.subheader("🏷️ ④ 自訂收支類別")
        with st.form("add_cat_form"):
            new_cat_type = st.radio("類別屬性", ["支出", "收入"], horizontal=True)
            new_cat_name = st.text_input("新類別名稱", placeholder="例如：寵物、股息...")
            if st.form_submit_button("新增類別", use_container_width=True):
                if new_cat_name.strip():
                    conn = get_conn()
                    c = conn.cursor()
                    c.execute("INSERT OR IGNORE INTO categories (user_id, type, name) VALUES (?, ?, ?)",
                              (uid, new_cat_type, new_cat_name.strip()))
                    conn.commit()
                    conn.close()
                    st.success(f"已新增{new_cat_type}類別：{new_cat_name}")
                    st.rerun()

# ==========================================
# 分頁 3：⑥ 財務目標（每月 & 年度目標設定與追蹤）
# ==========================================
with tab3:
    st.subheader(f"🎯 ⑥ 財務目標設定與追蹤（{selected_month} / {sel_year} 年度）")
    cur_saving_target = month_goal[0] if month_goal else 5000.0
    cur_expense_limit = month_goal[1] if month_goal else 15000.0
    cur_yearly_target = month_goal[2] if (month_goal and month_goal[2]) else 100000.0

    with st.form("goal_form"):
        col_g1, col_g2, col_g3 = st.columns(3)
        with col_g1:
            input_saving = st.number_input(f"本月儲蓄目標 ({sym})", min_value=0.0, step=500.0, value=float(cur_saving_target))
        with col_g2:
            input_limit = st.number_input(f"本月支出上限警戒線 ({sym})", min_value=0.0, step=500.0, value=float(cur_expense_limit))
        with col_g3:
            input_yearly = st.number_input(f"{sel_year} 年度儲蓄目標 ({sym})", min_value=0.0, step=5000.0, value=float(cur_yearly_target))

        if st.form_submit_button("儲存財務目標", type="primary"):
            conn = get_conn()
            c = conn.cursor()
            c.execute('''INSERT INTO goals (user_id, month, target_saving, expense_limit, yearly_saving_target)
                         VALUES (?, ?, ?, ?, ?)
                         ON CONFLICT(user_id, month) DO UPDATE SET
                         target_saving=excluded.target_saving,
                         expense_limit=excluded.expense_limit,
                         yearly_saving_target=excluded.yearly_saving_target''',
                      (uid, selected_month, input_saving, input_limit, input_yearly))
            conn.commit()
            conn.close()
            st.success("每月與年度財務目標已更新！")
            st.rerun()

    st.divider()
    st.markdown("### 📈 目標達成率即時追蹤")
    if input_saving > 0:
        sav_progress = min(max(net_bal / input_saving, 0.0), 1.0)
        st.write(f"**【月度儲蓄目標】**：目前結餘 **{sym}{net_bal:,.0f}** / 目標 **{sym}{input_saving:,.0f}** ({net_bal/input_saving*100:.1f}%)")
        st.progress(sav_progress)

    if input_yearly > 0:
        yr_progress = min(max(yearly_net_saving / input_yearly, 0.0), 1.0)
        st.write(f"**【{sel_year} 年度儲蓄目標】**：今年累計淨儲蓄 **{sym}{yearly_net_saving:,.0f}** / 年度目標 **{sym}{input_yearly:,.0f}** ({yearly_net_saving/input_yearly*100:.1f}%)")
        st.progress(yr_progress)

    if input_limit > 0:
        exp_progress = min(max(total_exp / input_limit, 0.0), 1.0)
        st.write(f"**【月度支出預算控制】**：目前已支出 **{sym}{total_exp:,.0f}** / 上限 **{sym}{input_limit:,.0f}** ({total_exp/input_limit*100:.1f}%)")
        st.progress(exp_progress)

# ==========================================
# 分頁 4：⑧ 每月報表（顯示當月結餘與自動發送）
# ==========================================
with tab4:
    st.subheader("📧  每月財務結算報表")
    st.write(f"系統依照您設定的結算日（每月 **{billing_day} 號**）自動彙整帳期收支、顯示當月結餘並提供信箱發送功能。")

    report_target_month = st.text_input("選擇產生報表月份 (YYYY-MM)", value=selected_month)
    try:
        ry, rm = map(int, report_target_month.split("-"))
        r_start, r_end = get_billing_period(ry, rm, billing_day)
        period_str = f"{report_target_month} ({r_start} ~ {r_end})"

        conn = get_conn()
        c = conn.cursor()
        c.execute("SELECT t_date, category, type, amount, note FROM transactions WHERE user_id=? AND t_date >= ? AND t_date <= ?",
                  (uid, r_start, r_end))
        rep_tx = c.fetchall()
        c.execute("SELECT target_saving, expense_limit FROM goals WHERE user_id=? AND month=?", (uid, report_target_month))
        rep_goal = c.fetchone()
        conn.close()

        html_preview = build_monthly_report_html(user["username"], period_str, rep_tx, rep_goal, total_account_balance, sym)

        with st.expander("👁️ 展開預覽月度報表（含當月結餘與分析）", expanded=True):
            st.components.v1.html(html_preview, height=440, scrolling=True)

        st.divider()
        st.markdown("#### ✉️ 發送 Email 報表至註冊信箱")
        col_m1, col_m2 = st.columns(2)
        with col_m1:
            sender_mail = st.text_input("寄件者 Gmail 帳號", placeholder="your_email@gmail.com")
        with col_m2:
            sender_pwd = st.text_input("Gmail 應用程式密碼 (16位數)", type="password", placeholder="xxxx xxxx xxxx xxxx")

        if st.button("🚀 立即將此月報寄送至我的信箱", type="primary"):
            ok, msg = send_email_report(
                to_email=user["email"],
                subject=f"【個人財務管理系統】{period_str} 月度財務報表",
                html_content=html_preview,
                sender_email=sender_mail,
                app_password=sender_pwd
            )
            if ok:
                st.success(msg)
            else:
                st.error(msg)
    except ValueError:
        st.error("月份格式錯誤，請輸入 YYYY-MM（例如 2026-12）。")

# ==========================================
# 分頁 5：③ 個人化設定（幣別、結算日設定）
# ==========================================
with tab5:
    st.subheader("⚙️  個人化設定")
    st.write("自訂您的主要記帳幣別與每月帳期結算日（例如發薪日為每月 5 號，可將結算日設為 5 號）。")

    with st.form("settings_form"):
        cur_idx = list(CURRENCY_SYMBOLS.keys()).index(user_currency) if user_currency in CURRENCY_SYMBOLS else 0
        new_currency = st.selectbox("主要顯示幣別", options=list(CURRENCY_SYMBOLS.keys()), index=cur_idx)
        new_billing_day = st.slider("每月結算日（1 ～ 28 號）", min_value=1, max_value=28, value=int(billing_day))

        if st.form_submit_button("儲存個人化設定", type="primary"):
            conn = get_conn()
            c = conn.cursor()
            c.execute('''INSERT INTO user_settings (user_id, currency, billing_day)
                         VALUES (?, ?, ?)
                         ON CONFLICT(user_id) DO UPDATE SET
                         currency=excluded.currency, billing_day=excluded.billing_day''',
                      (uid, new_currency, new_billing_day))
            conn.commit()
            conn.close()
            st.success("個人化設定已儲存並立即套用！")
            st.rerun()