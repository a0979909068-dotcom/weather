import json
from datetime import timedelta
from pathlib import Path

import pandas as pd
import requests
import streamlit as st

# 地點清單存在 channels.json，之後增加 Channel 不用改程式
FILE = Path("channels.json")
DEFAULTS = {"宜蘭": 726135, "三星": 1079893, "南澳": 1248765}


def load_channels():
    if FILE.exists():
        return json.loads(FILE.read_text(encoding="utf-8"))
    return dict(DEFAULTS)


def save_channels(channels):
    FILE.write_text(json.dumps(channels, ensure_ascii=False), encoding="utf-8")


@st.cache_data(ttl=30)
def get_data(channel_id, **params):
    url = f"https://api.thingspeak.com/channels/{channel_id}/feeds.json"
    res = requests.get(url, params=params, timeout=10)
    res.raise_for_status()
    data = res.json()

    # 依欄位名稱找溫度、濕度，找不到就用 field1、field2
    def find(words, default):
        for key, name in data["channel"].items():
            if key.startswith("field") and any(w in str(name).lower() for w in words):
                return key
        return default

    temp = find(["溫", "temp"], "field1")
    hum = find(["濕", "溼", "humi"], "field2")
    rows = [(f["created_at"], f.get(temp), f.get(hum)) for f in data["feeds"]]
    df = pd.DataFrame(rows, columns=["時間", "溫度", "濕度"])
    # 格林威治時間轉台灣時間
    df["時間"] = (pd.to_datetime(df["時間"], utc=True)
                  .dt.tz_convert("Asia/Taipei").dt.tz_localize(None))
    df["溫度"] = pd.to_numeric(df["溫度"], errors="coerce")
    df["濕度"] = pd.to_numeric(df["濕度"], errors="coerce")
    # 過濾感測器錯誤值（例如 252、0），整筆當作無效
    ok = df["溫度"].between(-20, 60) & df["濕度"].between(1, 100)
    df.loc[~ok, ["溫度", "濕度"]] = float("nan")
    return df


st.set_page_config(page_title="物聯網溫溼度監測站", layout="wide")
st.title("物聯網溫溼度監測站")
channels = load_channels()

# 新增、移除地點
with st.sidebar:
    st.header("地點管理")
    new_name = st.text_input("地點名稱").strip()
    new_id = st.number_input("Channel ID", min_value=0, step=1)
    if st.button("新增") and new_name and new_id:
        try:
            assert not get_data(int(new_id), results=10).dropna().empty
        except Exception:
            st.error("這個 Channel ID 找不到、沒有公開，或沒有溫濕度資料")
        else:
            channels[new_name] = int(new_id)
            save_channels(channels)
            st.rerun()
    target = st.selectbox("要移除的地點", list(channels))
    if st.button("移除") and len(channels) > 1:
        channels.pop(target)
        save_channels(channels)
        st.rerun()

# 警示門檻（可在側邊欄調整）
with st.sidebar:
    st.header("警示設定")
    temp_max = st.number_input("溫度超過幾 °C 警示", value=30)
    hum_max = st.number_input("濕度超過幾 % 警示", value=90)

# 即時資料：每 60 秒自動更新這一區
@st.fragment(run_every=60)
def show_live():
    for col, (name, cid) in zip(st.columns(len(channels)), channels.items()):
        with col:
            try:
                df = get_data(cid, results=10).dropna()  # 取最新一筆有效資料
                if df.empty:
                    st.info(f"{name}：沒有有效的溫濕度資料")
                    continue
                last = df.iloc[-1]
                st.metric(f"{name} 溫度", f"{last['溫度']} °C")
                st.metric(f"{name} 濕度", f"{last['濕度']} %")
                st.caption(f"更新：{last['時間']:%Y-%m-%d %H:%M:%S}")
                now = pd.Timestamp.now(tz="Asia/Taipei").tz_localize(None)
                if now - last["時間"] > pd.Timedelta(hours=1):
                    st.error("感測器離線：超過 1 小時沒更新")
                else:
                    if last["溫度"] > temp_max:
                        st.error("溫度過高")
                    if last["濕度"] > hum_max:
                        st.warning("濕度過高")
            except Exception as e:
                st.error(f"{name} 讀取失敗：{e}")
    st.caption("即時資料每 60 秒自動更新")


show_live()

# 歷史查詢
st.subheader("歷史資料")
name = st.selectbox("地點", list(channels))
today = pd.Timestamp.now(tz="Asia/Taipei").date()
period = st.date_input("日期區間", (today - timedelta(days=1), today))

if len(period) == 2:
    try:
        df = get_data(channels[name],
                      start=f"{period[0]} 00:00:00",
                      end=f"{period[1]} 23:59:59",
                      timezone="Asia/Taipei")
    except Exception as e:
        st.error(f"讀取失敗：{e}")
        st.stop()

    if df.empty:
        st.info("這段期間沒有資料，請換日期。")
    else:
        bad = int(df["溫度"].isna().sum())
        st.caption(f"共 {len(df)} 筆，其中 {bad} 筆異常值未列入統計和圖表")
        # ThingSpeak 單次最多回傳 8000 筆，達到上限代表可能被截掉
        if len(df) >= 8000:
            st.warning("資料已達單次上限 8000 筆，可能不完整。下方統計和圖表只包含 "
                       f"{df['時間'].min():%Y-%m-%d %H:%M} 到 {df['時間'].max():%Y-%m-%d %H:%M}，"
                       "請縮短日期區間。")
        st.dataframe(df[["溫度", "濕度"]].agg(["max", "min", "mean"])
                     .rename(index={"max": "最高", "min": "最低", "mean": "平均"}))
        st.line_chart(df, x="時間", y="溫度", y_label="溫度 (°C)")
        st.line_chart(df, x="時間", y="濕度", y_label="濕度 (%)")
        st.dataframe(df, hide_index=True)
        st.download_button("匯出 CSV", df.to_csv(index=False).encode("utf-8-sig"),
                           f"{name}.csv", "text/csv")
