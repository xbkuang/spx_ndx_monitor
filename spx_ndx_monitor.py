import json
import os
import numpy as np
import requests
import yfinance as yf

# ================= 配置区 =================
# 优先从环境变量读取 PUSHPLUS_TOKEN（适配 GitHub Actions Secrets）
# 若本地直接运行，可在第二个引号中临时填入你的 token
PUSHPLUS_TOKEN = os.environ.get("PUSHPLUS_TOKEN", "")

# 确保状态文件始终生成在脚本同级目录下，方便 GitHub Actions 自动提交持久化
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(BASE_DIR, "market_state.json")

# 监控标的配置
WATCHLIST = [
    {
        "id": "SPX",
        "name": "标普500指数 (SPX)",
        "symbol": "^GSPC",
        "ma_windows": [90, 200],  # 同时监控 90日 与 200日 均线
        "low_window": 60,  # 监控近 60 个交易日的最低收盘价
    },
    {
        "id": "NDX",
        "name": "纳斯达克100 (NDX)",
        "symbol": "^NDX",
        "ma_windows": [200],  # 监控 200日 均线
        "low_window": 60,
    },
]
# ==========================================


def json_serial_fallback(obj):
    """序列化兜底：将 NumPy 标量转化为原生 Python 数据类型，防止 JSON 报错"""
    if isinstance(obj, (np.bool_, bool)):
        return bool(obj)
    if isinstance(obj, (np.floating, float)):
        return float(obj)
    if isinstance(obj, (np.integer, int)):
        return int(obj)
    return str(obj)


def load_state() -> dict:
    """读取上一次保存的状态记录"""
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            print(f"读取状态文件异常，初始化为空状态: {e}")
    return {}


def save_state(state: dict):
    """持久化状态到 JSON 文件"""
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(
                state,
                f,
                indent=2,
                ensure_ascii=False,
                default=json_serial_fallback,
            )
        print(f"【状态保存】{STATE_FILE} 保存成功。")
    except Exception as e:
        print(f"保存状态文件失败: {e}")


def send_pushplus(token: str, title: str, content: str):
    """通过 pushplus 发送标准 HTML 微信推送"""
    if not token:
        print("【推送跳过】未检测到有效的 PUSHPLUS_TOKEN 环境变量或配置！")
        return

    url = "https://www.pushplus.plus/send"
    headers = {"Content-Type": "application/json"}
    payload = {
        "token": token,
        "title": title,
        "content": content,
        "template": "html",
    }
    try:
        response = requests.post(
            url, data=json.dumps(payload), headers=headers, timeout=15
        )
        res_data = response.json()
        if res_data.get("code") == 200:
            print("【推送成功】微信通知已下发。")
        else:
            print(f"【推送失败】返回信息: {res_data.get('msg')}")
    except Exception as e:
        print(f"【推送异常】网络请求异常: {e}")


def check_single_asset(item: dict) -> dict:
    """拉取历史数据，计算均线、偏离度、历史最高点回撤比例以及近期低点涨跌比例"""
    symbol = item["symbol"]
    name = item["name"]
    ma_windows = item["ma_windows"]
    low_window = item.get("low_window", 60)

    print(f"\n正在拉取 {name} ({symbol}) 行情数据...")
    ticker = yf.Ticker(symbol)
    df = ticker.history(period="max")
    max_req_window = max(max(ma_windows), low_window)
    if len(df) < max_req_window:
        print(f"⚠️ {name} 历史数据不足，无法计算指标")
        return None

    # 最新交易日数据（收盘点位）
    latest = df.iloc[-1]
    latest_date = latest.name.strftime("%Y-%m-%d")
    close_price = float(latest["Close"])

    # 计算各条均线及破位状态
    ma_stats = {}
    for w in ma_windows:
        col_ma = f"MA{w}"
        df[col_ma] = df["Close"].rolling(window=w).mean()
        ma_val = float(df[col_ma].iloc[-1])
        diff_pct = float((close_price - ma_val) / ma_val * 100)
        is_breached = bool(close_price < ma_val)
        ma_stats[w] = {
            "value": ma_val,
            "diff_pct": diff_pct,
            "breached": is_breached,
        }

    # 1. 历史最高收盘价 (ATH Close) 与回撤比例 (Drawdown)
    historical_closes = df["Close"].iloc[:-1]
    prev_ath_price = float(historical_closes.max())
    is_new_high = bool(close_price > prev_ath_price)

    current_ath_price = max(prev_ath_price, close_price)
    drawdown_pct = float(
        (close_price - current_ath_price) / current_ath_price * 100
    )

    # 2. 近期阶段最低收盘价 (Recent Lowest Close) 与相对低点涨跌比例
    recent_closes = df["Close"].iloc[-(low_window + 1) : -1]
    recent_low_close = float(recent_closes.min())
    is_new_low = bool(close_price < recent_low_close)
    low_diff_pct = float(
        (close_price - recent_low_close) / recent_low_close * 100
    )

    print(f"交易日期: {latest_date} | 最新收盘: {close_price:.2f}")
    for w, s in ma_stats.items():
        print(
            f"MA{w}: {s['value']:.2f} ({s['diff_pct']:+.2f}%) | {'❌跌破' if s['breached'] else '✅线上'}"
        )
    print(
        f"历史最高收盘: {current_ath_price:.2f} | 当前回撤: {drawdown_pct:.2f}% | 创新高: {'🚀是' if is_new_high else '否'}"
    )
    print(
        f"近{low_window}日最低收盘: {recent_low_close:.2f} | 较前低: {low_diff_pct:+.2f}% | 创新低: {'🔻是' if is_new_low else '否'}"
    )

    return {
        "id": item["id"],
        "name": name,
        "date": latest_date,
        "close": close_price,
        "ma_stats": ma_stats,
        "prev_ath_price": prev_ath_price,
        "current_ath_price": current_ath_price,
        "drawdown_pct": drawdown_pct,
        "is_new_high": is_new_high,
        "low_window": int(low_window),
        "recent_low_price": recent_low_close,
        "low_diff_pct": low_diff_pct,
        "is_new_low": is_new_low,
    }


def main():
    state = load_state()
    actions = []
    summary_rows = []

    for item in WATCHLIST:
        res = check_single_asset(item)
        if not res:
            continue

        item_id = res["id"]
        item_state = state.get(item_id, {})
        today_date = res["date"]

        # 每日仅提醒一次的状态记录器
        ma_notified_dates = item_state.get("ma_notified_dates", {})
        last_ath_notified_date = item_state.get("last_ath_date", "")
        last_low_notified_date = item_state.get("last_low_date", "")

        tags = []
        ma_desc_list = []

        # 1. 均线状态判断：每天首次检测到破位时提醒
        for w, stats in res["ma_stats"].items():
            w_str = str(w)
            cur_breached = stats["breached"]
            ma_desc_list.append(
                f"MA{w}: {stats['value']:.2f} ({stats['diff_pct']:+.2f}%)"
            )

            if cur_breached:
                tags.append(
                    f"<span style='color:red; font-weight:bold;'>⚠️ 破 MA{w}</span>"
                )
                if ma_notified_dates.get(w_str) != today_date:
                    actions.append(
                        f"⚠️ 【均线破位】{res['name']} 低于 MA{w} ({stats['value']:.2f}, 偏离 {stats['diff_pct']:+.2f}%, 距高点回撤 {res['drawdown_pct']:.2f}%)"
                    )
                    ma_notified_dates[w_str] = today_date
            else:
                tags.append(f"<span style='color:green;'>MA{w}线上</span>")
                if w_str in ma_notified_dates:
                    del ma_notified_dates[w_str]

        # 2. 历史新高收盘价检测：每天首次提醒
        if res["is_new_high"]:
            tags.append(
                "<span style='color:#d9534f; font-weight:bold;'>🚀 创历史新高</span>"
            )
            if last_ath_notified_date != today_date:
                diff_ath_pct = (
                    (res["close"] - res["prev_ath_price"])
                    / res["prev_ath_price"]
                    * 100
                )
                actions.append(
                    f"🚀 【历史新高】{res['name']} 突破历史前高 {res['prev_ath_price']:.2f} (最新收盘: {res['close']:.2f}, +{diff_ath_pct:.2f}%)"
                )
                item_state["last_ath_date"] = today_date

        # 3. 近期最低收盘价检测：每天首次提醒
        if res["is_new_low"]:
            tags.append(
                f"<span style='color:#b22222; font-weight:bold;'>🔻 创{res['low_window']}日最低收盘</span>"
            )
            if last_low_notified_date != today_date:
                actions.append(
                    f"🔻 【阶段新低】{res['name']} 跌破近{res['low_window']}日最低收盘 {res['recent_low_price']:.2f} (最新收盘: {res['close']:.2f}, 较前低 {res['low_diff_pct']:+.2f}%, 距高点回撤 {res['drawdown_pct']:.2f}%)"
                )
                item_state["last_low_date"] = today_date

        # 历史最高与回撤格式化展示
        dd_color = "red" if res["drawdown_pct"] < 0 else "green"
        ath_html = f"{res['current_ath_price']:.2f}<br><span style='color:{dd_color};'>回撤: {res['drawdown_pct']:.2f}%</span>"

        # 近期最低与相对涨跌比例格式化展示
        low_color = "red" if res["low_diff_pct"] < 0 else "green"
        low_html = f"{res['recent_low_price']:.2f}<br><span style='color:{low_color};'>较前低: {res['low_diff_pct']:+.2f}%</span>"

        # 拼接 HTML 表格
        summary_rows.append(f"""
        <tr>
            <td style="padding: 8px; border: 1px solid #ddd;"><b>{res['name']}</b></td>
            <td style="padding: 8px; border: 1px solid #ddd;">{res['close']:.2f}</td>
            <td style="padding: 8px; border: 1px solid #ddd;">{'<br>'.join(ma_desc_list)}</td>
            <td style="padding: 8px; border: 1px solid #ddd;">{ath_html}</td>
            <td style="padding: 8px; border: 1px solid #ddd;">{low_html}</td>
            <td style="padding: 8px; border: 1px solid #ddd;">{' | '.join(tags)}</td>
        </tr>
        """)

        # 更新持久化字典
        item_state.update(
            {
                "name": res["name"],
                "ma_notified_dates": ma_notified_dates,
                "last_date": today_date,
                "last_close": round(res["close"], 2),
                "ath_price": round(res["current_ath_price"], 2),
                "drawdown_pct": round(res["drawdown_pct"], 2),
                "recent_low_price": round(res["recent_low_price"], 2),
                "low_diff_pct": round(res["low_diff_pct"], 2),
            }
        )
        state[item_id] = item_state

    # 当触发当天首次破位、创新高或创新低时发送微信通知
    if actions:
        title = actions[0] if len(actions) == 1 else "📢 美股技术点位突破/破位提醒"
        content = f"""
        <h3>美股关键点位异动提醒</h3>
        <p>今日首次触发以下关注事件：</p>
        <ul>{''.join([f'<li>{act}</li>' for act in actions])}</ul>
        <table style="border-collapse: collapse; width: 100%; text-align: left; font-size: 13px;">
            <tr style="background-color: #f2f2f2;">
                <th style="padding: 8px; border: 1px solid #ddd;">标的</th>
                <th style="padding: 8px; border: 1px solid #ddd;">最新收盘</th>
                <th style="padding: 8px; border: 1px solid #ddd;">监控均线</th>
                <th style="padding: 8px; border: 1px solid #ddd;">历史最高 / 回撤</th>
                <th style="padding: 8px; border: 1px solid #ddd;">近期最低 / 较前低</th>
                <th style="padding: 8px; border: 1px solid #ddd;">今日状态</th>
            </tr>
            {''.join(summary_rows)}
        </table>
        """
        send_pushplus(PUSHPLUS_TOKEN, title, content)
    else:
        print("\n今日已提醒过或无破位/新高/新低事件，跳过本次推送。")

    save_state(state)


if __name__ == "__main__":
    main()