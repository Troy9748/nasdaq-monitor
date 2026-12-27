import argparse
import io
import json
import math
import os
import re
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import yfinance as yf

from monitor import NEW_YORK, calculate_indicators


START_DATE = "2015-01-01"
SHANGHAI = ZoneInfo("Asia/Shanghai")
CSV_PATH = Path("sector_indices_daily.csv")
WEB_DATA_DIR = Path("web/public/data")
WEB_JSON_PATH = WEB_DATA_DIR / "sectors.json"
WEB_ANALYSIS_PATH = WEB_DATA_DIR / "sector_analysis.json"
WEB_CSV_PATH = WEB_DATA_DIR / CSV_PATH.name
WEB_SERIES_DIR = WEB_DATA_DIR / "sectors"
RAW_COLUMNS = ["Open", "High", "Low", "Close", "Volume", "Amount"]
UPDATED_NOTE = "本次获取成功"

CSI_URL = "https://www.csindex.com.cn/csindex-home/perf/index-perf"
CNI_URL = "https://hq.cnindex.com.cn/market/market/getIndexDailyDataWithDataFormat"
SGE_DAILY_URL = "https://en.sge.com.cn/graph/DayilyJzj"
SGE_LATEST_URL = "https://en.sge.com.cn/data_BenchmarkPrice_Daily"

INDEXES = {
    "931743": {
        "name": "半导体材料设备",
        "category": "国产芯片上游",
        "source": "中证指数",
        "provider": "csi",
        "calendar": "A股",
        "base_date": "2018-12-28",
        "color": "#22d3ee",
    },
    "931160": {
        "name": "通信设备",
        "category": "CPO · 光模块 · 通信",
        "source": "中证指数",
        "provider": "csi",
        "calendar": "A股",
        "base_date": "2004-12-31",
        "color": "#a78bfa",
    },
    "930713": {
        "name": "人工智能主题",
        "category": "AI全产业链",
        "source": "中证指数",
        "provider": "csi",
        "calendar": "A股",
        "base_date": "2012-06-29",
        "color": "#38bdf8",
    },
    "931719": {
        "name": "电池主题",
        "category": "动力电池 · 储能",
        "source": "中证指数",
        "provider": "csi",
        "calendar": "A股",
        "base_date": "2014-12-31",
        "color": "#34d399",
    },
    "930708": {
        "name": "中证有色金属",
        "category": "稀土 · 工业金属 · 矿业",
        "source": "中证指数",
        "provider": "csi",
        "calendar": "A股",
        "base_date": "2013-12-31",
        "color": "#f59e0b",
    },
    "980022": {
        "name": "国证机器人产业",
        "category": "机器人 · 自动化",
        "source": "国证指数",
        "provider": "cni",
        "calendar": "A股",
        "base_date": "2014-12-31",
        "color": "#fb7185",
    },
    "SHAU": {
        "name": "上海金",
        "category": "人民币黄金",
        "source": "上海黄金交易所",
        "provider": "sge",
        "calendar": "上海黄金交易所",
        "base_date": "2016-04-18",
        "color": "#facc15",
    },
    "SPX": {
        "name": "标普500",
        "category": "美国大盘",
        "source": "Yahoo Finance（S&P 500）",
        "provider": "yahoo",
        "calendar": "美股",
        "base_date": "1928-01-03",
        "color": "#60a5fa",
    },
}


def request_bytes(url: str, *, data: dict | None = None, timeout: int = 30) -> bytes:
    body = urllib.parse.urlencode(data).encode() if data else None
    request = urllib.request.Request(
        url,
        data=body,
        headers={
            "User-Agent": "Mozilla/5.0",
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Referer": "https://www.csindex.com.cn/",
            "X-Requested-With": "XMLHttpRequest",
        },
        method="POST" if body else "GET",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def download_csi(code: str, base_date: str) -> pd.DataFrame:
    end = datetime.now(SHANGHAI).strftime("%Y%m%d")
    params = urllib.parse.urlencode(
        {"indexCode": code, "startDate": START_DATE.replace("-", ""), "endDate": end}
    )
    payload = json.loads(request_bytes(f"{CSI_URL}?{params}"))
    rows = payload.get("data") or []
    if not rows:
        raise RuntimeError(f"中证指数 {code} 返回空数据")
    data = pd.DataFrame(rows)
    data["Date"] = pd.to_datetime(data["tradeDate"], format="%Y%m%d")
    for column in ("open", "high", "low", "close", "tradingVol", "tradingValue"):
        data[column] = pd.to_numeric(data[column], errors="coerce")
    # ponytail: API 会夹带基日/查询起点占位值；无开盘价的点不参与连续收益和均线计算。
    base = pd.Timestamp(base_date)
    data = data[data["open"].notna()]
    data = data[data["Date"] >= max(pd.Timestamp(START_DATE), base)]
    data = data.sort_values("Date")
    if (
        len(data) > 1
        and data.iloc[0]["Date"] == pd.Timestamp(START_DATE)
        and data.iloc[0][["open", "high", "low", "close"]].equals(
            data.iloc[1][["open", "high", "low", "close"]]
        )
    ):
        data = data.iloc[1:]
    return (
        data.rename(
            columns={
                "open": "Open",
                "high": "High",
                "low": "Low",
                "close": "Close",
                "tradingVol": "Volume",
                "tradingValue": "Amount",
            }
        )
        .set_index("Date")[["Open", "High", "Low", "Close", "Volume", "Amount"]]
        .assign(Amount=lambda frame: frame["Amount"] * 100_000_000)
        .sort_index()
    )


def download_cni(code: str, base_date: str) -> pd.DataFrame:
    end = datetime.now(SHANGHAI).date().isoformat()
    params = urllib.parse.urlencode(
        {"indexCode": code, "startDate": START_DATE, "endDate": end, "frequency": "Day"}
    )
    payload = json.loads(request_bytes(f"{CNI_URL}?{params}"))
    block = payload.get("data") or {}
    data = pd.DataFrame(block.get("data") or [], columns=block.get("item") or [])
    if data.empty:
        raise RuntimeError(f"国证指数 {code} 返回空数据")
    data["Date"] = pd.to_datetime(data["timestamp"])
    for column in ("open", "high", "low", "close", "volume", "amount"):
        data[column] = pd.to_numeric(data[column], errors="coerce")
    return (
        data[data["Date"] >= max(pd.Timestamp(START_DATE), pd.Timestamp(base_date))]
        .rename(
            columns={
                "open": "Open",
                "high": "High",
                "low": "Low",
                "close": "Close",
                "volume": "Volume",
                "amount": "Amount",
            }
        )
        .set_index("Date")[["Open", "High", "Low", "Close", "Volume", "Amount"]]
        .assign(Amount=lambda frame: frame["Amount"] * 100_000_000)
        .sort_index()
    )


def _sge_points(values: list[list[float]]) -> pd.Series:
    if not values:
        return pd.Series(dtype=float)
    dates = pd.to_datetime([row[0] for row in values], unit="ms", utc=True).tz_convert(SHANGHAI)
    index = dates.tz_localize(None).normalize()
    return pd.Series([float(row[1]) for row in values], index=index)


def download_sge() -> pd.DataFrame:
    payload = json.loads(
        request_bytes(
            SGE_DAILY_URL,
            data={"start": "2016-04-01", "end": datetime.now(SHANGHAI).date().isoformat()},
        )
    )
    am = _sge_points(payload.get("zp") or [])
    pm = _sge_points(payload.get("wp") or [])
    close = pm.combine_first(am).sort_index()

    latest_html = request_bytes(
        SGE_LATEST_URL,
        data={"start": datetime.now(SHANGHAI).date().isoformat(), "end": datetime.now(SHANGHAI).date().isoformat()},
    ).decode("utf-8", errors="ignore")
    for date, morning, afternoon in re.findall(
        r"<td>(\d{8})</td>\s*<td>SHAU</td>\s*<td>([\d./-]+)</td>\s*<td>([\d./-]+)</td>",
        latest_html,
    ):
        value = afternoon if afternoon not in {"/", "-"} else morning
        if value not in {"/", "-"}:
            close.loc[pd.Timestamp(date)] = float(value)
    if close.empty:
        raise RuntimeError("上海金返回空数据")
    return pd.DataFrame({"Close": close[close.index >= pd.Timestamp("2016-04-18")]})


def download_spx() -> pd.DataFrame:
    try:
        data = yf.download(
            "^GSPC",
            start=START_DATE,
            end=(datetime.now(SHANGHAI).date() + timedelta(days=1)).isoformat(),
            auto_adjust=False,
            progress=False,
            multi_level_index=False,
            timeout=25,
        )
    except Exception:
        data = pd.DataFrame()

    if data.empty or "Close" not in data:
        start = int(pd.Timestamp(START_DATE, tz="UTC").timestamp())
        end = int((pd.Timestamp.now(tz="UTC") + pd.Timedelta(days=1)).timestamp())
        url = (
            "https://query1.finance.yahoo.com/v8/finance/chart/%5EGSPC"
            f"?period1={start}&period2={end}&interval=1d&events=history"
        )
        try:
            result = json.loads(request_bytes(url))["chart"]["result"][0]
            quote = result["indicators"]["quote"][0]
            data = pd.DataFrame(
                {
                    "Open": quote["open"],
                    "High": quote["high"],
                    "Low": quote["low"],
                    "Close": quote["close"],
                    "Volume": quote["volume"],
                },
                index=pd.to_datetime(result["timestamp"], unit="s", utc=True).tz_localize(None),
            )
        except Exception as yahoo_error:
            # ponytail: FRED is a close-only fallback; remove it if Yahoo becomes reliably available.
            fred = pd.read_csv(
                io.BytesIO(
                    request_bytes(
                        f"https://fred.stlouisfed.org/graph/fredgraph.csv?id=SP500&cosd={START_DATE}"
                    )
                ),
                parse_dates=["observation_date"],
                na_values=".",
            ).dropna(subset=["SP500"])
            if fred.empty:
                raise RuntimeError(f"标普500返回空数据：{yahoo_error}") from yahoo_error
            data = fred.set_index("observation_date")[["SP500"]].rename(columns={"SP500": "Close"})
            data.attrs["source"] = "FRED（S&P 500）"

    data.index = pd.to_datetime(data.index).tz_localize(None).normalize()
    return data[[column for column in ("Open", "High", "Low", "Close", "Volume") if column in data]].dropna(
        subset=["Close"]
    )


def load_cached() -> dict[str, pd.DataFrame]:
    if not CSV_PATH.exists():
        return {}
    data = pd.read_csv(CSV_PATH, parse_dates=["Date"], dtype={"Code": str})
    # 缓存含整套派生指标，只取原始行情，避免再次计算时列名冲突。
    return {
        code: rows.set_index("Date").reindex(columns=RAW_COLUMNS).astype(float).sort_index()
        for code, rows in data.groupby("Code")
    }


def download_sector(code: str, cached: pd.DataFrame | None) -> pd.DataFrame:
    config = INDEXES[code]
    try:
        if config["provider"] == "csi":
            incoming = download_csi(code, config["base_date"])
        elif config["provider"] == "cni":
            incoming = download_cni(code, config["base_date"])
        elif config["provider"] == "sge":
            incoming = download_sge()
        else:
            incoming = download_spx()
        # ponytail: 提前收盘日也等到常规收盘时刻，避免把盘中价写入日线。
        now = datetime.now(NEW_YORK if code == "SPX" else SHANGHAI)
        close_hour = 16 if code == "SPX" else 15
        cutoff = now.date() if now.hour >= close_hour else now.date() - timedelta(days=1)
        fresh = incoming.loc[incoming.index <= pd.Timestamp(cutoff)].sort_index()
        if fresh.empty or fresh.index.has_duplicates or pd.isna(fresh["Close"].iloc[-1]):
            raise ValueError("没有完整交易日或日期重复")
        frame = fresh.combine_first(cached) if cached is not None else fresh
        frame = frame.reindex(columns=RAW_COLUMNS).astype(float).round(4)
        validate_frame(code, frame)
        if fresh.index[-1] < frame.index[-1]:
            frame.attrs["warning"] = "上游日期落后，保留缓存收盘"
        else:
            frame.attrs["source"] = incoming.attrs.get("source", config["source"])
        print(f"✅ {config['name']}：{frame.index[0].date()} 至 {frame.index[-1].date()}")
        return frame
    except Exception as error:
        if cached is None:
            raise
        validate_frame(code, cached)
        print(f"⚠️ {config['name']} 下载失败，保留历史缓存：{error}")
        frame = cached.copy()
        frame.attrs["warning"] = "下载或校验失败，沿用缓存"
        return frame


def prepare_frame(frame: pd.DataFrame) -> pd.DataFrame:
    data = calculate_indicators(frame)
    data["EMA20"] = data["Close"].ewm(span=20, adjust=False).mean()
    if "Amount" in data:
        data["Amount_Ratio20"] = data["Amount"] / data["Amount"].rolling(20).mean()
        if {"High", "Low"}.issubset(data.columns):
            spread = (data["High"] - data["Low"]).replace(0, float("nan"))
            data["Money_Flow_Ratio_Pct"] = ((2 * data["Close"] - data["High"] - data["Low"]) / spread).clip(-1, 1) * 100
            data["Estimated_Net_Flow"] = data["Amount"] * data["Money_Flow_Ratio_Pct"] / 100
            data["Estimated_Inflow"] = (data["Amount"] + data["Estimated_Net_Flow"]) / 2
            data["Estimated_Outflow"] = (data["Amount"] - data["Estimated_Net_Flow"]) / 2
            for sessions in (5, 20):
                rolling_amount = data["Amount"].rolling(sessions, min_periods=sessions).sum()
                rolling_net = data["Estimated_Net_Flow"].rolling(sessions, min_periods=sessions).sum()
                data[f"Estimated_Net_Flow_{sessions}"] = rolling_net
                data[f"Money_Flow_Ratio_{sessions}_Pct"] = rolling_net / rolling_amount * 100
            data["Flow_Confidence_Pct"] = (data["Amount_Ratio20"] * 100).clip(0, 100)
        else:
            data[["Money_Flow_Ratio_Pct", "Estimated_Net_Flow", "Estimated_Inflow", "Estimated_Outflow", "Estimated_Net_Flow_5", "Estimated_Net_Flow_20", "Money_Flow_Ratio_5_Pct", "Money_Flow_Ratio_20_Pct", "Flow_Confidence_Pct"]] = float("nan")
    else:
        data["Amount"] = float("nan")
        data["Amount_Ratio20"] = float("nan")
        data[["Money_Flow_Ratio_Pct", "Estimated_Net_Flow", "Estimated_Inflow", "Estimated_Outflow", "Estimated_Net_Flow_5", "Estimated_Net_Flow_20", "Money_Flow_Ratio_5_Pct", "Money_Flow_Ratio_20_Pct", "Flow_Confidence_Pct"]] = float("nan")
    return data.round(4)


def validate_frame(code: str, data: pd.DataFrame) -> None:
    if len(data) < 500:
        raise RuntimeError(f"{code} 历史数据不足，仅有 {len(data)} 行")
    if data.index.hasnans or data.index.has_duplicates or not data.index.is_monotonic_increasing:
        raise RuntimeError(f"{code} 日期无序或重复")
    if not ((data["Close"] > 0) & (data["Close"] < math.inf)).all():
        raise RuntimeError(f"{code} 有无效收盘值")


def period_return(close: pd.Series, sessions: int) -> float | None:
    if len(close) <= sessions:
        return None
    return round((float(close.iloc[-1]) / float(close.iloc[-sessions - 1]) - 1) * 100, 2)


def optional_number(value, digits: int = 2) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return round(number, digits) if math.isfinite(number) else None


def build_summary(data: pd.DataFrame) -> dict:
    latest = data.iloc[-1]
    close = data["Close"]
    market_date = data.index[-1]
    prior_year = close[close.index.year < market_date.year]
    ytd_base = float(prior_year.iloc[-1]) if not prior_year.empty else float(close.iloc[0])
    if latest["Close"] > latest["EMA50"] > latest["EMA200"]:
        trend = "多头排列"
    elif latest["Close"] < latest["EMA50"] < latest["EMA200"]:
        trend = "空头排列"
    elif latest["Close"] >= latest["EMA200"]:
        trend = "震荡偏强"
    else:
        trend = "震荡偏弱"
    return {
        "market_date": market_date.date().isoformat(),
        "close": round(float(latest["Close"]), 2),
        "daily_return_pct": optional_number(latest["Daily_Return_Pct"]),
        "returns": {
            "five_days": period_return(close, 5),
            "twenty_days": period_return(close, 20),
            "sixty_days": period_return(close, 60),
            "ytd": round((float(close.iloc[-1]) / ytd_base - 1) * 100, 2),
        },
        "ema20": optional_number(latest["EMA20"]),
        "ema50": optional_number(latest["EMA50"]),
        "ema200": optional_number(latest["EMA200"]),
        "distance_ema200_pct": optional_number((latest["Close"] / latest["EMA200"] - 1) * 100),
        "rsi14": optional_number(latest["RSI14"]),
        "volatility20_pct": optional_number(latest["Volatility20_Pct"]),
        "amount_billion": optional_number(latest["Amount"] / 1_000_000_000),
        "amount_ratio20": optional_number(latest["Amount_Ratio20"]),
        "estimated_inflow_billion": optional_number(latest["Estimated_Inflow"] / 1_000_000_000),
        "estimated_outflow_billion": optional_number(latest["Estimated_Outflow"] / 1_000_000_000),
        "estimated_net_flow_billion": optional_number(latest["Estimated_Net_Flow"] / 1_000_000_000),
        "money_flow_ratio_pct": optional_number(latest["Money_Flow_Ratio_Pct"]),
        "estimated_net_flow_5_billion": optional_number(latest["Estimated_Net_Flow_5"] / 1_000_000_000),
        "estimated_net_flow_20_billion": optional_number(latest["Estimated_Net_Flow_20"] / 1_000_000_000),
        "money_flow_ratio_5_pct": optional_number(latest["Money_Flow_Ratio_5_Pct"]),
        "money_flow_ratio_20_pct": optional_number(latest["Money_Flow_Ratio_20_Pct"]),
        "flow_confidence_pct": optional_number(latest["Flow_Confidence_Pct"]),
        "trend": trend,
    }


SECTION_LABELS = {
    "today": "今日强弱",
    "rotation": "主线与轮动",
    "confirmation": "趋势与成交验证",
    "risks": "主要风险",
    "next": "下一交易日观察",
}
METRIC_LABELS = {
    "daily_return_pct": "当日涨跌",
    "returns.five_days": "5日涨跌",
    "returns.twenty_days": "20日涨跌",
    "returns.sixty_days": "60日涨跌",
    "returns.ytd": "今年以来",
    "distance_ema200_pct": "距EMA200",
    "rsi14": "RSI14",
    "volatility20_pct": "20日波动率",
    "amount_ratio20": "成交活跃度",
    "money_flow_ratio_5_pct": "5日成交方向",
    "money_flow_ratio_20_pct": "20日成交方向",
    "flow_confidence_pct": "活跃度可信参考",
    "trend": "均线结构",
}


def metric_value(summary: dict, metric: str):
    value = summary
    for key in metric.split("."):
        if not isinstance(value, dict) or key not in value:
            return None
        value = value[key]
    return value


def make_analysis_bundle(sections: dict[str, str], evidence_requests: list[dict], summaries: dict[str, dict]) -> dict:
    clean_sections = {key: str(sections.get(key) or "").strip() for key in SECTION_LABELS}
    if any(not value for value in clean_sections.values()):
        raise ValueError("AI结构化分析缺少段落")
    names = [config["name"] for config in INDEXES.values()]
    for value in clean_sections.values():
        for name in names:
            value = value.replace(name, "")
        if re.search(r"\d", value):
            raise ValueError("AI定性正文不得包含未经后端校验的数字")
    evidence = []
    seen = set()
    for item in evidence_requests:
        code, metric = str(item.get("code") or ""), str(item.get("metric") or "")
        if code not in summaries or metric not in METRIC_LABELS or (code, metric) in seen:
            continue
        value = metric_value(summaries[code], metric)
        if value is None:
            continue
        seen.add((code, metric))
        evidence.append(
            {
                "code": code,
                "name": INDEXES[code]["name"],
                "metric": metric,
                "label": METRIC_LABELS[metric],
                "value": value,
            }
        )
    text = "\n\n".join(f"{SECTION_LABELS[key]}：{clean_sections[key]}" for key in SECTION_LABELS)
    return {"sections": clean_sections, "evidence": evidence[:12], "text": text}


def deterministic_analysis(summaries: dict[str, dict]) -> dict:
    latest = max(value["market_date"] for value in summaries.values())
    ranked = sorted(
        ((code, value) for code, value in summaries.items() if value["market_date"] == latest),
        key=lambda item: item[1]["daily_return_pct"], reverse=True,
    )
    leader, laggard = ranked[0], ranked[-1]
    strong = [INDEXES[code]["name"] for code, value in ranked if value["trend"] == "多头排列"]
    sections = {
        "today": (f"最新同日数据中，{INDEXES[leader[0]]['name']}表现最强，{INDEXES[laggard[0]]['name']}相对落后。"
                  if len(ranked) > 1 else "最新交易日仅有单个指数更新，暂不比较强弱。"),
        "rotation": f"当前多头排列板块为{'、'.join(strong) if strong else '暂无'}。",
        "confirmation": "优先观察价格、均线和成交活跃度是否同步确认；资金方向字段仅为成交额方向估算。",
        "risks": "单日反弹且成交额低于近期均值时，不直接视为趋势确认。",
        "next": "关注领涨板块能否维持均线结构及短中期成交方向的一致性。仅作数据观察，不构成投资建议。",
    }
    return make_analysis_bundle(
        sections,
        [
            {"code": leader[0], "metric": "daily_return_pct"},
            {"code": laggard[0], "metric": "daily_return_pct"},
            {"code": leader[0], "metric": "amount_ratio20"},
        ],
        summaries,
    )


def build_ai_request(summaries: dict[str, dict]) -> tuple[str, dict, str, str]:
    base_url = (os.getenv("DEEPSEEK_BASE_URL") or os.getenv("OPENAI_BASE_URL") or "https://api.deepseek.com").rstrip("/")
    model = os.getenv("DEEPSEEK_MODEL") or "deepseek-v4-pro"
    provider = "DeepSeek" if "api.deepseek.com" in base_url else "OpenAI"
    compact = {
        code: {"name": INDEXES[code]["name"], **summary} for code, summary in summaries.items()
    }
    payload = {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": (
                    "你是审慎的跨板块市场数据分析员，只能使用给定指数数据，不得虚构新闻或资金流向。"
                    "请注意各交易所交易日不同，明确提示缺失和滞后数据，禁止将不同日期的涨跌视为同日表现。"
                    "只返回JSON对象：sections必须包含today、rotation、confirmation、risks、next五个非空中文字符串；"
                    "evidence为3至12项数组，每项只能含code和metric，用于选择支撑结论的原始数据。"
                    f"metric只能取：{','.join(METRIC_LABELS)}。sections只写定性结论，严禁出现阿拉伯数字或百分比；所有数值只通过evidence选择，由后端挂载真实值。"
                    "estimated_* 与 money_flow_ratio_pct 只是依据收盘在日内高低区间位置拆分成交额的方向估算，"
                    "严禁称为主力资金、真实资金、真实净流入或资金流指标，只能称为资金方向估算或成交额方向估算。"
                    "明确区分成交活跃度与真实资金净流入，不给绝对买卖指令，结尾注明不构成投资建议。"
                ),
            },
            {"role": "user", "content": json.dumps(compact, ensure_ascii=False)},
        ],
        "max_tokens": 6000,
        "stream": False,
        "response_format": {"type": "json_object"},
    }
    if provider == "DeepSeek":
        payload["thinking"] = {"type": "enabled"}
        payload["reasoning_effort"] = "high"
    return f"{base_url}/chat/completions", payload, model, provider


def request_ai_analysis(summaries: dict[str, dict]) -> tuple[dict, str, str | None, str | None]:
    api_key = os.getenv("DEEPSEEK_API_KEY") or os.getenv("OPENAI_API_KEY")
    if not api_key:
        return deterministic_analysis(summaries), "规则分析（等待 DeepSeek）", None, "GitHub 尚未配置可用的 DeepSeek API Key"
    url, payload, model, provider = build_ai_request(summaries)
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        for attempt in range(2):
            with urllib.request.urlopen(request, timeout=120) as response:
                result = json.load(response)
            text = (result["choices"][0]["message"].get("content") or "").strip()
            if text:
                try:
                    clean = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE)
                    parsed = json.loads(clean)
                    return make_analysis_bundle(parsed.get("sections") or {}, parsed.get("evidence") or [], summaries), provider, model, None
                except (ValueError, KeyError) as error:
                    print(f"⚠️ DeepSeek 第 {attempt + 1} 次结构校验失败，重试：{error}")
                    continue
            print(f"⚠️ DeepSeek 第 {attempt + 1} 次未返回最终正文，重试")
        raise RuntimeError("DeepSeek 连续两次未返回最终正文")
    except (OSError, ValueError, KeyError, RuntimeError, TypeError, IndexError, AttributeError) as error:
        print(f"⚠️ 板块AI分析不可用，使用规则分析：{error}")
        return deterministic_analysis(summaries), "规则分析（DeepSeek 回退）", model, f"{type(error).__name__}: {error}"


def export_data(frames: dict[str, pd.DataFrame], summaries: dict[str, dict], analysis: dict) -> None:
    WEB_DATA_DIR.mkdir(parents=True, exist_ok=True)
    WEB_SERIES_DIR.mkdir(parents=True, exist_ok=True)
    csv_frames = []
    indices = []
    fields = [
        "Close",
        "Daily_Return_Pct",
        "EMA20",
        "EMA50",
        "EMA200",
        "RSI14",
        "Volatility20_Pct",
        "Amount",
        "Amount_Ratio20",
        "Estimated_Inflow",
        "Estimated_Outflow",
        "Estimated_Net_Flow",
        "Money_Flow_Ratio_Pct",
        "Estimated_Net_Flow_5",
        "Estimated_Net_Flow_20",
        "Money_Flow_Ratio_5_Pct",
        "Money_Flow_Ratio_20_Pct",
        "Flow_Confidence_Pct",
    ]
    for code, data in frames.items():
        csv = data.copy()
        csv.insert(0, "Name", INDEXES[code]["name"])
        csv.insert(0, "Code", code)
        csv.index.name = "Date"
        csv_frames.append(csv.reset_index())
        series = [
            {
                "date": date.date().isoformat(),
                "close": optional_number(row["Close"], 4),
                "daily_return_pct": optional_number(row["Daily_Return_Pct"], 4),
                "ema20": optional_number(row["EMA20"], 4),
                "ema50": optional_number(row["EMA50"], 4),
                "ema200": optional_number(row["EMA200"], 4),
                "rsi14": optional_number(row["RSI14"], 4),
                "volatility20_pct": optional_number(row["Volatility20_Pct"], 4),
                "amount_billion": optional_number(row["Amount"] / 1_000_000_000, 4),
                "amount_ratio20": optional_number(row["Amount_Ratio20"], 4),
                "estimated_inflow_billion": optional_number(row["Estimated_Inflow"] / 1_000_000_000, 4),
                "estimated_outflow_billion": optional_number(row["Estimated_Outflow"] / 1_000_000_000, 4),
                "estimated_net_flow_billion": optional_number(row["Estimated_Net_Flow"] / 1_000_000_000, 4),
                "money_flow_ratio_pct": optional_number(row["Money_Flow_Ratio_Pct"], 4),
                "estimated_net_flow_5_billion": optional_number(row["Estimated_Net_Flow_5"] / 1_000_000_000, 4),
                "estimated_net_flow_20_billion": optional_number(row["Estimated_Net_Flow_20"] / 1_000_000_000, 4),
                "money_flow_ratio_5_pct": optional_number(row["Money_Flow_Ratio_5_Pct"], 4),
                "money_flow_ratio_20_pct": optional_number(row["Money_Flow_Ratio_20_Pct"], 4),
                "flow_confidence_pct": optional_number(row["Flow_Confidence_Pct"], 4),
            }
            for date, row in data[fields].iterrows()
        ]
        quality = {
            "status": "cached" if data.attrs.get("warning") else "official",
            "age_days": max(0, (datetime.now(SHANGHAI).date() - data.index[-1].date()).days),
            "has_amount": summaries[code]["amount_billion"] is not None,
            "calendar": INDEXES[code]["calendar"],
            "note": data.attrs.get("warning", UPDATED_NOTE),
        }
        history_path = f"/data/sectors/{code}.json"
        (WEB_SERIES_DIR / f"{code}.json").write_text(
            json.dumps({"code": code, "series": series}, ensure_ascii=False, separators=(",", ":"), allow_nan=False),
            encoding="utf-8",
        )
        indices.append(
            {
                "code": code,
                **{key: INDEXES[code][key] for key in ("name", "category", "color", "calendar")},
                "source": data.attrs.get("source", INDEXES[code]["source"]),
                "start_date": data.index[0].date().isoformat(),
                "latest_date": data.index[-1].date().isoformat(),
                "history_path": history_path,
                "quality": quality,
                "summary": summaries[code],
                "series": series[-252:],
            }
        )
    combined = pd.concat(csv_frames, ignore_index=True)
    combined.to_csv(CSV_PATH, index=False, encoding="utf-8-sig", float_format="%.4f")
    combined.to_csv(WEB_CSV_PATH, index=False, encoding="utf-8-sig", float_format="%.4f")
    a_share_dates = [summaries[code]["market_date"] for code in INDEXES if INDEXES[code]["provider"] in {"csi", "cni"}]
    WEB_JSON_PATH.write_text(
        json.dumps(
            {
                "generated_at": datetime.now(ZoneInfo("UTC")).isoformat(),
                "latest_a_share_date": max(a_share_dates),
                "requested_start_date": START_DATE,
                "indices": indices,
            },
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ),
        encoding="utf-8",
    )
    WEB_ANALYSIS_PATH.write_text(
        json.dumps(analysis, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8"
    )


def job(*, force: bool = False) -> bool:
    previous = json.loads(WEB_JSON_PATH.read_text(encoding="utf-8")) if WEB_JSON_PATH.exists() else {}
    prior = {item["code"]: item for item in previous.get("indices", [])}
    cached = load_cached()
    with ThreadPoolExecutor(max_workers=4) as pool:
        tasks = {code: pool.submit(download_sector, code, cached.get(code)) for code in INDEXES}
        raw_frames = {code: task.result() for code, task in tasks.items()}
    latest_a = max(frame.index[-1] for code, frame in raw_frames.items() if INDEXES[code]["calendar"] == "A股")
    changed = False
    for code, frame in raw_frames.items():
        old = prior.get(code, {})
        frame.attrs.setdefault("source", old.get("source", INDEXES[code]["source"]))
        age = (datetime.now(SHANGHAI).date() - frame.index[-1].date()).days
        if age > 10:
            frame.attrs["warning"] = f"已滞后 {age} 天，保留历史"
        elif INDEXES[code]["calendar"] == "A股" and frame.index[-1] < latest_a:
            frame.attrs.setdefault("warning", "落后于其他 A 股指数，待补齐")
        if "warning" in frame.attrs:
            print(f"::warning::{code} {frame.attrs['warning']}，截至 {frame.index[-1].date()}")
        if (
            not frame.equals(cached.get(code))
            or frame.attrs["source"] != old.get("source")
            or frame.attrs.get("warning", UPDATED_NOTE) != old.get("quality", {}).get("note")
        ):
            changed = True
    if not force and not changed:
        print("各板块原始行情与数据质量均无变化，跳过分析和提交")
        return False
    frames = {code: prepare_frame(frame) for code, frame in raw_frames.items()}
    summaries = {code: build_summary(frame) for code, frame in frames.items()}
    for code, frame in frames.items():
        if "warning" in frame.attrs:
            summaries[code]["warning"] = frame.attrs["warning"]
    latest_a_share_date = latest_a.date().isoformat()
    bundle, source, model, ai_error = request_ai_analysis(summaries)
    analysis = {
        "market_date": latest_a_share_date,
        "generated_at": datetime.now(ZoneInfo("UTC")).isoformat(),
        "source": source,
        "model": model,
        "status": "ok" if ai_error is None else "fallback",
        "error": ai_error,
        **bundle,
        "disclaimer": "仅供数据研究与板块观察，不构成投资建议。",
    }
    export_data(frames, summaries, analysis)
    print(f"✅ 持仓板块监控已更新至 {latest_a_share_date}，分析来源：{source}")
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="持仓板块指数每日监控")
    parser.add_argument("--force", action="store_true", help="即使没有新交易日也重新生成")
    arguments = parser.parse_args()
    job(force=arguments.force)
