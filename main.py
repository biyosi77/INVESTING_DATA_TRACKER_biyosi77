#!/usr/bin/env python3
"""
Daily AI GPU Rental Price Tracker
- Collects hourly rental prices (USD/GPU/hr) from:
  1. Silicon Data Public Indices (data/silicon_data_indices.csv via silicon_data_tracker.py)
  2. Price of Compute Public API (priceofcompute.com/api/v1/prices/:sku & /history/:sku?format=csv)
  3. RunPod Public GraphQL API (api.runpod.io/graphql)
- Auto-detects next-gen GPUs (GB200, VR200 / Vera Rubin) as soon as they appear on marketplaces
- Normalizes metrics, calculates DoD (1D), WoW (7D), and MoM (30D) delta ($) & % changes
- Appends/upserts to data/daily_gpu_prices.csv and data/daily_gpu_prices.json
- Generates minimalist dark-mode 30-day daily trend chart (reports/gpu_daily_trends.png)
- Generates Markdown briefing report in reports/
- Sends Telegram briefing + chart if TELEGRAM_BOT_TOKEN & TELEGRAM_CHAT_ID are set
"""

import argparse
import io
import json
import math
import os
import statistics
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from matplotlib.colors import LinearSegmentedColormap
import numpy as np
import pandas as pd
import requests

from report_branding import REPORT_CREDIT, add_chart_credit

KST = timezone(timedelta(hours=9))
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
REPORTS_DIR = BASE_DIR / "reports"
CSV_PATH = DATA_DIR / "daily_gpu_prices.csv"
JSON_PATH = DATA_DIR / "daily_gpu_prices.json"
SD_CSV_PATH = DATA_DIR / "silicon_data_indices.csv"
CHART_PATH = REPORTS_DIR / "gpu_daily_trends.png"
SPREAD_CHART_PATH = REPORTS_DIR / "ai_compute_spread_tokens.png"

CORE_MODELS = [
    "H100 SXM",
    "H100 PCIe",
    "H200",
    "B200",
    "B300",
    "A100 80GB",
]

CHART_CORE_MODELS = [
    "H100 SXM",
    "H200",
    "B200",
    "B300",
    "A100 80GB",
    "MI300X",
]

SD_NEO_MAP = {
    "H100 SXM": "h100-neo",
    "H200": "h200-neo",
    "B200": "b200-neo",
    "B300": "b300-neo",
    "A100 80GB": "a100-neo",
    "MI300X": "mi300x-neo",
}

SD_CATEGORY_LABELS = {
    "gpu_neocloud": "GPU Neo-Cloud",
    "gpu_hyperscaler": "GPU Hyperscaler",
    "llm_token": "LLM Token",
    "memory": "Memory",
}

SD_INDEX_ORDER = [
    "h100-neo",
    "h200-neo",
    "b200-neo",
    "b300-neo",
    "a100-neo",
    "mi300x-neo",
    "h100-hs",
    "a100-hs",
    "expenditure",
    "open_expenditure",
    "closed_expenditure",
    "ram-gddr6",
]

# 신규 세대 자동 감지 대상: 마켓플레이스에 첫 호가가 뜨면 자동으로 리포트/차트/텔레그램에 포함
WATCH_MODELS = [
    "GB200",
    "VR200",
]

TARGET_MODELS = CORE_MODELS + WATCH_MODELS

POC_SLUGS = {
    "H100 SXM": ["h100-sxm"],
    "H100 PCIe": ["h100-pcie"],
    "H200": ["h200-sxm"],
    "B200": ["b200"],
    "B300": ["b300"],
    "A100 80GB": ["a100-sxm-80gb"],
    "GB200": ["gb200"],
    "VR200": ["vr200", "vera-rubin", "rubin"],
}

HEADERS = {
    "User-Agent": "gpu-rental-price-tracker/1.0 (+https://github.com)",
    "Accept": "application/json, text/csv;q=0.9, */*;q=0.8",
}


def normalize_runpod_model(gpu_id: str, display_name: str, mem_gb: float = 0) -> Optional[str]:
    text = f"{gpu_id} {display_name}".upper()
    if "VR200" in text or "RUBIN" in text:
        return "VR200"
    if "GB200" in text:
        return "GB200"
    if "B300" in text:
        return "B300"
    if "B200" in text:
        return "B200"
    if "H200" in text:
        if "NVL" in text:
            return None
        return "H200"
    if "H100" in text:
        if "NVL" in text:
            return None
        if "PCIE" in text:
            return "H100 PCIe"
        return "H100 SXM"
    if "A100" in text and (mem_gb >= 75 or "80" in text):
        return "A100 80GB"
    return None


def fetch_runpod_data(timeout: int = 15) -> Dict[str, Dict[str, Any]]:
    url = "https://api.runpod.io/graphql"
    query_full = """
    query {
      gpuTypes {
        id
        displayName
        memoryInGb
        securePrice
        communityPrice
        lowestPrice(input: { gpuCount: 1 }) {
          minimumBidPrice
          uninterruptablePrice
          stockStatus
        }
      }
    }
    """
    query_simple = """
    query {
      gpuTypes {
        id
        displayName
        memoryInGb
        securePrice
        communityPrice
      }
    }
    """
    resp = requests.post(url, json={"query": query_full}, headers=HEADERS, timeout=timeout)
    if resp.status_code != 200 or "errors" in resp.json():
        resp = requests.post(url, json={"query": query_simple}, headers=HEADERS, timeout=timeout)
    resp.raise_for_status()

    stock_rank = {"High": 3, "Medium": 2, "Low": 1}
    out: Dict[str, Dict[str, Any]] = {}
    meta: Dict[str, Tuple[bool, bool, int]] = {}
    for g in resp.json().get("data", {}).get("gpuTypes", []):
        gpu_id = g.get("id", "")
        display_name = g.get("displayName", "")
        model = normalize_runpod_model(
            gpu_id,
            display_name,
            float(g.get("memoryInGb") or 0),
        )
        if not model:
            continue
        lp = g.get("lowestPrice") or {}
        sec_price = g.get("securePrice")
        status = lp.get("stockStatus")
        text_u = f"{gpu_id} {display_name}".upper()
        is_sxm = "SXM" in text_u or (model == "H200" and "NVL" not in text_u)
        has_valid_price = bool(sec_price and float(sec_price) > 0)
        cand_score = (has_valid_price, is_sxm, stock_rank.get(str(status or ""), 0))

        # Prefer valid price, SXM variant, and higher stock status (e.g., B300 AC High over PC Low)
        if model in out and meta[model] >= cand_score:
            continue

        meta[model] = cand_score
        out[model] = {
            "secure_price": sec_price,
            "community_price": g.get("communityPrice"),
            "spot_min_bid": lp.get("minimumBidPrice"),
            "stock_status": status,
        }
    return out


def _fetch_poc_history_series(slug: str, timeout: int = 15) -> Dict[str, float]:
    """Fetch full daily on-demand median history from Price of Compute (CSV first, JSON fallback)."""
    series: Dict[str, float] = {}

    # 1) Try ?format=csv first (cleanest flat table)
    try:
        csv_resp = requests.get(
            f"https://priceofcompute.com/api/v1/history/{slug}",
            params={"format": "csv"},
            headers=HEADERS,
            timeout=timeout,
        )
        if csv_resp.status_code == 200 and "," in csv_resp.text:
            hdf = pd.read_csv(io.StringIO(csv_resp.text))
            cols_lower = {c.lower().strip(): c for c in hdf.columns}
            date_col = next((cols_lower[k] for k in ("day", "date", "timestamp") if k in cols_lower), None)
            if date_col:
                if "pricing_type" in cols_lower:
                    pt_col = cols_lower["pricing_type"]
                    od_rows = hdf[hdf[pt_col].astype(str).str.lower() == "on_demand"]
                    val_col = next(
                        (cols_lower[k] for k in ("usd_per_gpu_hr", "median", "price", "value") if k in cols_lower),
                        None,
                    )
                    if val_col:
                        for _, r in od_rows.iterrows():
                            if pd.notna(r[date_col]) and pd.notna(r[val_col]):
                                series[str(r[date_col])[:10]] = float(r[val_col])
                else:
                    val_col = next(
                        (
                            cols_lower[k]
                            for k in ("on_demand", "on_demand_median", "ondemand_median_usd", "usd_per_gpu_hr", "median", "price")
                            if k in cols_lower
                        ),
                        None,
                    )
                    if val_col:
                        for _, r in hdf.iterrows():
                            if pd.notna(r[date_col]) and pd.notna(r[val_col]):
                                series[str(r[date_col])[:10]] = float(r[val_col])
            if series:
                return series
    except Exception:
        pass

    # 2) Fallback to JSON endpoint with flexible key matching
    try:
        j_resp = requests.get(
            f"https://priceofcompute.com/api/v1/history/{slug}",
            headers=HEADERS,
            timeout=timeout,
        )
        if j_resp.status_code == 200:
            payload = j_resp.json()
            rows = []
            if isinstance(payload, list):
                rows = payload
            elif isinstance(payload, dict):
                for key in ("history", "data", "series", "points", "rows", "items"):
                    if isinstance(payload.get(key), list):
                        rows = payload[key]
                        break
                if not rows and isinstance(payload.get("series"), dict):
                    od_list = payload["series"].get("on_demand") or []
                    if isinstance(od_list, list):
                        rows = od_list
                if not rows and isinstance(payload.get("on_demand"), list):
                    rows = payload["on_demand"]

            for item in rows:
                if not isinstance(item, dict):
                    continue
                day = item.get("day") or item.get("date") or item.get("timestamp")
                val = (
                    item.get("on_demand")
                    or item.get("ondemand_median_usd")
                    or item.get("usd_per_gpu_hr")
                    or item.get("median")
                    or item.get("price")
                    or item.get("value")
                )
                if isinstance(val, dict):
                    val = val.get("usd_per_gpu_hr") or val.get("median") or val.get("price")
                if day and val is not None:
                    series[str(day)[:10]] = float(val)
    except Exception:
        pass

    return series


def fetch_priceofcompute_data(timeout: int = 15) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for model, slugs in POC_SLUGS.items():
        for slug in slugs:
            try:
                resp = requests.get(
                    f"https://priceofcompute.com/api/v1/prices/{slug}",
                    headers=HEADERS,
                    timeout=timeout,
                )
                if resp.status_code != 200:
                    continue
                payload = resp.json()
                prices = payload.get("prices", {})
                providers = payload.get("providers", [])
                od_list = [
                    float(p["usd_per_gpu_hr"])
                    for p in providers
                    if p.get("pricing_type") == "on_demand" and p.get("usd_per_gpu_hr")
                ]
                spot_list = [
                    float(p["usd_per_gpu_hr"])
                    for p in providers
                    if p.get("pricing_type") in ("spot", "interruptible", "community")
                    and p.get("usd_per_gpu_hr")
                ]

                history_series = _fetch_poc_history_series(slug, timeout=timeout)
                print(f"[PriceOfCompute] {model}: {len(history_series)} daily history points loaded")

                out[model] = {
                    "od_median": (prices.get("on_demand") or {}).get("usd_per_gpu_hr"),
                    "od_providers": (prices.get("on_demand") or {}).get("providers", len(od_list)),
                    "spot_median": (prices.get("spot") or prices.get("community") or {}).get("usd_per_gpu_hr"),
                    "od_list": od_list,
                    "spot_list": spot_list,
                    "history": history_series,
                }
                break
            except Exception as exc:
                print(f"[PriceOfCompute] {model} ({slug}) warning: {exc}")
                continue
    return out


def _calc_delta(cur_val: Optional[float], prev_val: Optional[float]) -> Tuple[Optional[float], Optional[float]]:
    if cur_val is None or prev_val is None or pd.isna(cur_val) or pd.isna(prev_val) or float(prev_val) <= 0:
        return None, None
    diff = round(float(cur_val) - float(prev_val), 2)
    pct = round((diff / float(prev_val)) * 100, 2)
    return diff, pct


def aggregate_daily_records(today_str: str) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, float]]]:
    runpod_data: Dict[str, Dict[str, Any]] = {}
    poc_data: Dict[str, Dict[str, Any]] = {}

    try:
        runpod_data = fetch_runpod_data()
        print(f"[RunPod] fetched {len(runpod_data)} target models")
    except Exception as exc:
        print(f"[RunPod] fetch warning: {exc}")

    try:
        poc_data = fetch_priceofcompute_data()
    except Exception as exc:
        print(f"[PriceOfCompute] fetch warning: {exc}")

    records: List[Dict[str, Any]] = []
    external_history: Dict[str, Dict[str, float]] = {}

    for model in TARGET_MODELS:
        rp = runpod_data.get(model, {})
        poc = poc_data.get(model, {})
        if poc.get("history"):
            external_history[model] = poc["history"]

        od_pool: List[float] = []
        od_pool.extend(poc.get("od_list", []))
        if rp.get("secure_price"):
            od_pool.append(float(rp["secure_price"]))
        if rp.get("community_price"):
            od_pool.append(float(rp["community_price"]))

        spot_pool: List[float] = []
        spot_pool.extend(poc.get("spot_list", []))
        if rp.get("spot_min_bid"):
            spot_pool.append(float(rp["spot_min_bid"]))

        od_min = round(min(od_pool), 2) if od_pool else None
        od_median = (
            round(float(poc["od_median"]), 2)
            if poc.get("od_median")
            else (round(statistics.median(od_pool), 2) if od_pool else None)
        )
        od_mean = round(statistics.mean(od_pool), 2) if od_pool else None

        spot_min = round(min(spot_pool), 2) if spot_pool else None
        spot_median = (
            round(float(poc["spot_median"]), 2)
            if poc.get("spot_median")
            else (round(statistics.median(spot_pool), 2) if spot_pool else None)
        )

        rp_secure = round(float(rp["secure_price"]), 2) if rp.get("secure_price") else None
        has_live = any([od_min is not None, od_median is not None, rp_secure is not None])

        # WATCH_MODELS(GB200, VR200)는 실제 호가/물량이 포착될 때만 기록
        if model in WATCH_MODELS and not has_live:
            continue

        records.append(
            {
                "date": today_str,
                "gpu_model": model,
                "ondemand_min_usd": od_min,
                "ondemand_median_usd": od_median,
                "ondemand_mean_usd": od_mean,
                "spot_min_usd": spot_min,
                "spot_median_usd": spot_median,
                "runpod_secure_usd": rp_secure,
                "runpod_stock_status": rp.get("stock_status") or "N/A",
                "poc_providers": int(poc.get("od_providers") or 0),
            }
        )
    return records, external_history


def _lookup_external_ref(ext_hist: Dict[str, float], target_date_str: str) -> Optional[float]:
    if not ext_hist:
        return None
    candidates = [d for d in sorted(ext_hist.keys()) if d <= target_date_str]
    if not candidates:
        return None
    return ext_hist[candidates[-1]]


def upsert_timeseries(
    new_records: List[Dict[str, Any]],
    external_history: Optional[Dict[str, Dict[str, float]]] = None,
    backfill_days: int = 30,
) -> pd.DataFrame:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    external_history = external_history or {}

    backfill_rows: List[Dict[str, Any]] = []
    if external_history and backfill_days > 0:
        today_dt = datetime.now(KST).date()
        cutoff_str = (today_dt - timedelta(days=backfill_days)).strftime("%Y-%m-%d")
        for model, hist_map in external_history.items():
            for d_str, val in hist_map.items():
                if cutoff_str <= d_str < today_dt.strftime("%Y-%m-%d"):
                    backfill_rows.append(
                        {
                            "date": d_str,
                            "gpu_model": model,
                            "ondemand_median_usd": round(float(val), 2),
                        }
                    )

    frames = []
    # Backfill comes FIRST so existing detailed daily rows always take precedence over sparse PoC backfill
    if backfill_rows:
        frames.append(pd.DataFrame(backfill_rows))
    if CSV_PATH.exists():
        frames.append(pd.read_csv(CSV_PATH))
    frames.append(pd.DataFrame(new_records))

    combined = pd.concat(frames, ignore_index=True)
    combined = combined.drop(columns=["vast_available_gpus"], errors="ignore")
    combined["date"] = pd.to_datetime(combined["date"]).dt.strftime("%Y-%m-%d")
    combined = combined.drop_duplicates(subset=["date", "gpu_model"], keep="last")
    combined = combined.sort_values(["date", "gpu_model"]).reset_index(drop=True)

    delta_cols = {
        "dod_change_usd": [],
        "dod_change_pct": [],
        "wow_7d_change_usd": [],
        "wow_7d_change_pct": [],
        "mom_30d_change_usd": [],
        "mom_30d_change_pct": [],
    }

    for _, row in combined.iterrows():
        cur_date = pd.to_datetime(row["date"])
        model = row["gpu_model"]
        cur_val = row["ondemand_median_usd"]
        ext_hist = external_history.get(model, {})

        model_hist = combined[
            (combined["gpu_model"] == model) & (pd.to_datetime(combined["date"]) < cur_date)
        ]

        d1_usd, d1_pct = (row.get("dod_change_usd"), row.get("dod_change_pct"))
        if pd.isna(d1_usd) or pd.isna(d1_pct):
            prev_1d = model_hist.iloc[-1]["ondemand_median_usd"] if not model_hist.empty else _lookup_external_ref(
                ext_hist, (cur_date - timedelta(days=1)).strftime("%Y-%m-%d")
            )
            d1_usd, d1_pct = _calc_delta(cur_val, prev_1d)

        d7_usd, d7_pct = (row.get("wow_7d_change_usd"), row.get("wow_7d_change_pct"))
        if pd.isna(d7_usd) or pd.isna(d7_pct):
            target_7d = (cur_date - timedelta(days=7)).strftime("%Y-%m-%d")
            hist_7d = model_hist[model_hist["date"] <= target_7d]
            prev_7d = hist_7d.iloc[-1]["ondemand_median_usd"] if not hist_7d.empty else _lookup_external_ref(
                ext_hist, target_7d
            )
            d7_usd, d7_pct = _calc_delta(cur_val, prev_7d)

        d30_usd, d30_pct = (row.get("mom_30d_change_usd"), row.get("mom_30d_change_pct"))
        if pd.isna(d30_usd) or pd.isna(d30_pct):
            target_30d = (cur_date - timedelta(days=30)).strftime("%Y-%m-%d")
            hist_30d = model_hist[model_hist["date"] <= target_30d]
            prev_30d = hist_30d.iloc[-1]["ondemand_median_usd"] if not hist_30d.empty else _lookup_external_ref(
                ext_hist, target_30d
            )
            d30_usd, d30_pct = _calc_delta(cur_val, prev_30d)

        delta_cols["dod_change_usd"].append(d1_usd if pd.notna(d1_usd) else None)
        delta_cols["dod_change_pct"].append(d1_pct if pd.notna(d1_pct) else None)
        delta_cols["wow_7d_change_usd"].append(d7_usd if pd.notna(d7_usd) else None)
        delta_cols["wow_7d_change_pct"].append(d7_pct if pd.notna(d7_pct) else None)
        delta_cols["mom_30d_change_usd"].append(d30_usd if pd.notna(d30_usd) else None)
        delta_cols["mom_30d_change_pct"].append(d30_pct if pd.notna(d30_pct) else None)

    for col, vals in delta_cols.items():
        combined[col] = vals

    combined.to_csv(CSV_PATH, index=False, encoding="utf-8-sig")
    combined.to_json(JSON_PATH, orient="records", indent=2, force_ascii=False)
    return combined


def _load_silicon_df(sd_df: Optional[pd.DataFrame] = None) -> pd.DataFrame:
    if sd_df is not None:
        return sd_df
    if SD_CSV_PATH.exists():
        try:
            loaded = pd.read_csv(SD_CSV_PATH, encoding="utf-8-sig")
            if not loaded.empty:
                return loaded
        except Exception as exc:
            print(f"[SiliconData] load warning: {exc}")
    return pd.DataFrame()


def _get_sd_latest_summary(sd_df: pd.DataFrame) -> pd.DataFrame:
    if sd_df is None or sd_df.empty:
        return pd.DataFrame()
    latest = sd_df.sort_values("date").groupby("index_key", as_index=False).last()
    order_map = {k: i for i, k in enumerate(SD_INDEX_ORDER)}
    latest["_order"] = latest["index_key"].map(lambda x: order_map.get(x, 999))
    return latest.sort_values("_order").drop(columns=["_order"]).reset_index(drop=True)


def _fmt_sd_price(val: Any, unit: str) -> str:
    if val is None or pd.isna(val):
        return "—"
    v = float(val)
    if "token" in (unit or "").lower():
        return f"${v:.4f}"
    return f"${v:.2f}"


def _fmt_sd_pct(val: Any) -> str:
    if val is None or pd.isna(val):
        return "—"
    v = round(float(val), 1)
    if v == 0.0:
        return "0.0%"
    sign = "+" if v > 0 else ""
    return f"{sign}{v:.1f}%"


def _active_chart_models_for_date(df: pd.DataFrame, target_date: str) -> List[str]:
    present = set(df[df["date"] == target_date]["gpu_model"].dropna().tolist())
    extra_watch = [m for m in WATCH_MODELS if m in present and m not in CHART_CORE_MODELS]
    return CHART_CORE_MODELS + extra_watch


def generate_daily_charts(
    df: pd.DataFrame,
    external_history: Optional[Dict[str, Dict[str, float]]] = None,
    days: int = 30,
    target_date: Optional[str] = None,
    sd_df: Optional[pd.DataFrame] = None,
) -> Path:
    """Render minimalist dark-mode 2x3 overlay chart: Silicon Data Neo-Cloud vs Price of Compute."""
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    external_history = external_history or {}
    sd_data = _load_silicon_df(sd_df)
    ref_date = target_date or str(df["date"].max())
    plot_models = _active_chart_models_for_date(df, ref_date)

    bg_outer = "#0D1017"
    bg_panel = "#12161F"
    border_col = "#222834"
    grid_col = "#242B38"
    text_main = "#F1F5F9"
    text_muted = "#94A3B8"
    sd_col = "#64D2FF"
    poc_col = "#F59E0B"

    ncols = 3
    nrows = math.ceil(len(plot_models) / ncols)
    fig, axes = plt.subplots(nrows, ncols, figsize=(14.5, 4.35 * nrows), dpi=180)
    fig.patch.set_facecolor(bg_outer)
    axes_flat = np.array(axes).flatten()

    cmap = LinearSegmentedColormap.from_list("cyan_fade", [(0.39, 0.82, 1.0, 0.0), (0.39, 0.82, 1.0, 0.22)])

    today_ref = df[df["date"] == ref_date]

    for idx, ax in enumerate(axes_flat):
        if idx >= len(plot_models):
            ax.set_visible(False)
            continue

        model = plot_models[idx]
        ax.set_facecolor(bg_panel)
        for spine in ax.spines.values():
            spine.set_color(border_col)
            spine.set_linewidth(0.9)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)

        poc_map: Dict[str, float] = {}
        for d_str, val in external_history.get(model, {}).items():
            poc_map[d_str] = float(val)
        sub_poc = df[df["gpu_model"] == model].dropna(subset=["ondemand_median_usd"])
        for _, r in sub_poc.iterrows():
            poc_map[str(r["date"])[:10]] = float(r["ondemand_median_usd"])

        sd_map: Dict[str, float] = {}
        sd_key = SD_NEO_MAP.get(model)
        if sd_key and not sd_data.empty:
            sub_sd = sd_data[sd_data["index_key"] == sd_key].dropna(subset=["price_usd"])
            for _, r in sub_sd.iterrows():
                sd_map[str(r["date"])[:10]] = float(r["price_usd"])

        all_dates = sorted(set(poc_map.keys()) | set(sd_map.keys()))[-days:]
        combined_vals: List[float] = []
        sd_last: Optional[float] = None
        poc_last: Optional[float] = None

        sd_dates = [d for d in all_dates if d in sd_map]
        poc_dates = [d for d in all_dates if d in poc_map]

        sd_handle = None
        poc_handle = None

        if poc_dates:
            x_poc = pd.to_datetime(poc_dates)
            y_poc = np.array([poc_map[d] for d in poc_dates], dtype=float)
            poc_last = float(y_poc[-1])
            combined_vals.extend(y_poc.tolist())
            (poc_handle,) = ax.plot(
                x_poc,
                y_poc,
                color=poc_col,
                linewidth=1.6,
                linestyle="--",
                alpha=0.92,
                label=f"PoC On-Demand (${poc_last:.2f})",
                zorder=3,
            )

        if sd_dates:
            x_sd = pd.to_datetime(sd_dates)
            y_sd = np.array([sd_map[d] for d in sd_dates], dtype=float)
            sd_last = float(y_sd[-1])
            combined_vals.extend(y_sd.tolist())
            (sd_handle,) = ax.plot(
                x_sd,
                y_sd,
                color=sd_col,
                linewidth=2.0,
                label=f"SD Neo-Cloud (${sd_last:.2f})",
                zorder=4,
            )

        if combined_vals:
            y_min, y_max = min(combined_vals), max(combined_vals)
            y_span = max(y_max - y_min, 0.25)
            y_bot = max(0.0, y_min - max(y_span * 0.22, 0.20))
            y_top = y_max + max(y_span * 0.45, 0.35)

            if sd_dates and len(sd_dates) > 1:
                x_num = mdates.date2num(pd.to_datetime(sd_dates))
                y_sd = np.array([sd_map[d] for d in sd_dates], dtype=float)
                z = np.linspace(0, 1, 100).reshape(-1, 1)
                im = ax.imshow(
                    z,
                    aspect="auto",
                    cmap=cmap,
                    origin="lower",
                    extent=[x_num[0], x_num[-1], y_bot, y_top],
                    zorder=1,
                )
                poly = ax.fill_between(pd.to_datetime(sd_dates), y_bot, y_sd, facecolor="none", edgecolor="none", zorder=2)
                im.set_clip_path(poly.get_paths()[0], transform=ax.transData)
            elif sd_dates:
                ax.scatter(pd.to_datetime(sd_dates), [sd_map[sd_dates[0]]], color=sd_col, s=28, zorder=5)

            ax.set_ylim(y_bot, y_top)
            x_all_dt = pd.to_datetime(all_dates)
            ax.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d"))
            if len(x_all_dt) >= 12:
                ax.xaxis.set_major_locator(mdates.DayLocator(interval=6))
            else:
                ax.set_xticks(x_all_dt)

            ax.set_title(model, loc="left", color=text_main, fontsize=11, fontweight="bold", pad=8)

            handles = [h for h in (sd_handle, poc_handle) if h is not None]
            if handles:
                ax.legend(
                    handles=handles,
                    loc="upper right",
                    frameon=True,
                    facecolor="#161B26",
                    edgecolor=border_col,
                    labelcolor=text_main,
                    fontsize=8.0,
                    handlelength=1.8,
                    borderpad=0.45,
                    labelspacing=0.35,
                )

            # Spot badge placed cleanly inside top-left of axis
            spot_rows = today_ref[today_ref["gpu_model"] == model]
            if not spot_rows.empty and pd.notna(spot_rows.iloc[-1].get("spot_median_usd")):
                spot_val = float(spot_rows.iloc[-1]["spot_median_usd"])
                ax.text(
                    0.03,
                    0.93,
                    f"Spot ${spot_val:.2f}",
                    transform=ax.transAxes,
                    color="#CBD5E1",
                    fontsize=8.2,
                    va="top",
                    ha="left",
                    bbox=dict(boxstyle="round,pad=0.22", facecolor="#1A2230", edgecolor="#2E3748", linewidth=0.7),
                    zorder=5,
                )
        else:
            ax.set_title(f"{model}  (No data)", loc="left", color=text_muted, fontsize=10.5, pad=8)

        ax.yaxis.set_major_formatter("${x:.2f}")
        ax.tick_params(colors=text_muted, labelsize=8.5)
        ax.grid(True, linestyle="--", alpha=0.55, color=grid_col, linewidth=0.7)

    fig.suptitle(
        "AI GPU Daily Rental Price Trend (30D: Silicon Data Neo-Cloud vs Price of Compute)",
        color=text_main,
        fontsize=13.5,
        fontweight="bold",
        x=0.025,
        ha="left",
        y=0.968,
    )
    fig.text(
        0.025,
        0.015,
        "Source: Silicon Data (Neo-Cloud), Price of Compute, RunPod · Auto-updated daily",
        color=text_muted,
        fontsize=8.5,
    )
    plt.tight_layout(rect=[0.01, 0.035, 0.99, 0.935])
    add_chart_credit(fig, footer_y=0.015)
    plt.savefig(CHART_PATH, dpi=180, facecolor=bg_outer)
    plt.close(fig)
    print(f"[Chart] Saved daily trend chart to {CHART_PATH}")
    return CHART_PATH


def fmt_usd(val: Any) -> str:
    return f"${float(val):.2f}" if pd.notna(val) and val is not None else "—"


def fmt_delta(usd_val: Any, pct_val: Any) -> str:
    if (pd.isna(usd_val) or usd_val is None) and (pd.isna(pct_val) or pct_val is None):
        return "—"
    parts = []
    if pd.notna(usd_val) and usd_val is not None:
        u = float(usd_val)
        u_sign = "+" if u > 0 else ("-" if u < 0 else "")
        parts.append(f"{u_sign}${abs(u):.2f}")
    if pd.notna(pct_val) and pct_val is not None:
        p = float(pct_val)
        p_sign = "+" if p > 0 else ""
        parts.append(f"({p_sign}{p:.1f}%)")
    return " ".join(parts)


def _build_spread_summary_line(sd_latest: pd.DataFrame) -> Optional[str]:
    if sd_latest.empty:
        return None
    by_key = {r["index_key"]: float(r["price_usd"]) for _, r in sd_latest.iterrows() if pd.notna(r["price_usd"])}
    parts = []
    for label, neo_k, hs_k in [("H100", "h100-neo", "h100-hs"), ("A100", "a100-neo", "a100-hs")]:
        if neo_k in by_key and hs_k in by_key and by_key[neo_k] > 0 and by_key[hs_k] > 0:
            neo, hs = by_key[neo_k], by_key[hs_k]
            diff = neo - hs
            pct = (diff / hs) * 100
            ratio = hs / neo
            parts.append(f"**{label}**: -\\${abs(diff):.2f} ({pct:.1f}%, {ratio:.2f}x)".replace("\\$", "$"))
    return " · ".join(parts) if parts else None


def generate_markdown_report(df: pd.DataFrame, target_date: str, sd_df: Optional[pd.DataFrame] = None) -> str:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    today_df = df[df["date"] == target_date].copy()

    order_map = {m: i for i, m in enumerate(TARGET_MODELS)}
    today_df["_order"] = today_df["gpu_model"].map(lambda x: order_map.get(x, 999))
    today_df = today_df.sort_values("_order")

    lines = [
        f"# AI GPU 일일 임대가격 & 시계열 변동폭 브리핑 ({target_date} KST)",
        "",
        f"*{REPORT_CREDIT}*",
        "",
        "단위: USD / GPU / hour · 소스: Silicon Data, Price of Compute, RunPod",
        "",
        "| GPU 모델 | 온디맨드 최저 | 온디맨드 중간값 | 스팟 최저 | 스팟 중간값 | 전일 대비 (1D) | 1주일 대비 (7D) | 한달 대비 (30D) | RunPod 정가 |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]

    for _, r in today_df.iterrows():
        lines.append(
            f"| **{r['gpu_model']}** "
            f"| {fmt_usd(r['ondemand_min_usd'])} "
            f"| {fmt_usd(r['ondemand_median_usd'])} "
            f"| {fmt_usd(r['spot_min_usd'])} "
            f"| {fmt_usd(r['spot_median_usd'])} "
            f"| {fmt_delta(r.get('dod_change_usd'), r.get('dod_change_pct'))} "
            f"| {fmt_delta(r.get('wow_7d_change_usd'), r.get('wow_7d_change_pct'))} "
            f"| {fmt_delta(r.get('mom_30d_change_usd'), r.get('mom_30d_change_pct'))} "
            f"| {fmt_usd(r.get('runpod_secure_usd'))} |"
        )

    lines.extend(
        [
            "",
            f"- **생성 시각:** {datetime.now(KST).strftime('%Y-%m-%d %H:%M:%S KST')}",
        ]
    )

    sd_data = _load_silicon_df(sd_df)
    sd_latest = _get_sd_latest_summary(sd_data)
    if not sd_latest.empty:
        lines.extend(
            [
                "",
                "## Silicon Data 기관 벤치마크 요약 (Neo-Cloud · Hyperscaler · LLM Token)",
                "",
                "| 구분 | 지수 (티커) | 최신가 | 1W | 4W | 기준일 |",
                "| :--- | :--- | :---: | :---: | :---: | :---: |",
            ]
        )
        for _, r in sd_latest.iterrows():
            cat_label = SD_CATEGORY_LABELS.get(str(r.get("category", "")), str(r.get("category", "")))
            ticker = str(r.get("ticker") or "").strip()
            name_disp = f"**{r['index_name']}** (`{ticker}`)" if ticker and ticker.lower() != "nan" else f"**{r['index_name']}**"
            price_str = _fmt_sd_price(r.get("price_usd"), str(r.get("unit", "")))
            lines.append(
                f"| {cat_label} | {name_disp} | {price_str} | {_fmt_sd_pct(r.get('chg_1w_pct'))} | {_fmt_sd_pct(r.get('chg_4w_pct'))} | {r['date']} |"
            )
        spread_line = _build_spread_summary_line(sd_latest)
        if spread_line:
            lines.extend(["", f"- **Hyperscaler 대비 Neo-Cloud 할인율(스프레드):** {spread_line}"])

    report_text = "\n".join(lines) + "\n"
    (REPORTS_DIR / f"daily_report_{target_date}.md").write_text(report_text, encoding="utf-8")
    (REPORTS_DIR / "latest_report.md").write_text(report_text, encoding="utf-8")
    return report_text


def send_telegram_briefing(df: pd.DataFrame, target_date: str, sd_df: Optional[pd.DataFrame] = None) -> None:
    token = (os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
    chat_id = (os.getenv("TELEGRAM_CHAT_ID") or "").strip()
    if not token or not chat_id:
        print("[Telegram] TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID not set; skipping.")
        return

    today_df = df[df["date"] == target_date]
    order_map = {m: i for i, m in enumerate(TARGET_MODELS)}
    today_df = today_df.assign(_order=today_df["gpu_model"].map(lambda x: order_map.get(x, 999))).sort_values("_order")

    msg_lines = [
        f"📊 <b>AI GPU 일일 임대가격 브리핑 ({target_date})</b>",
        f"<i>{REPORT_CREDIT}</i>\n",
    ]
    for _, r in today_df.iterrows():
        badge = "🆕 " if r["gpu_model"] in WATCH_MODELS else ""
        msg_lines.append(
            f"• {badge}<b>{r['gpu_model']}</b>: 중간값 {fmt_usd(r['ondemand_median_usd'])} "
            f"(최저 {fmt_usd(r['ondemand_min_usd'])} | 스팟 {fmt_usd(r['spot_median_usd'])})\n"
            f"  └ 1D: {fmt_delta(r.get('dod_change_usd'), r.get('dod_change_pct'))} | "
            f"7D: {fmt_delta(r.get('wow_7d_change_usd'), r.get('wow_7d_change_pct'))} | "
            f"30D: {fmt_delta(r.get('mom_30d_change_usd'), r.get('mom_30d_change_pct'))}"
        )

    sd_data = _load_silicon_df(sd_df)
    sd_latest = _get_sd_latest_summary(sd_data)
    if not sd_latest.empty:
        by_k = {r["index_key"]: r for _, r in sd_latest.iterrows()}
        sd_lines = ["", "🏦 <b>Silicon Data 기관 벤치마크</b>"]
        if "h100-neo" in by_k and "h100-hs" in by_k:
            neo = float(by_k["h100-neo"]["price_usd"])
            hs = float(by_k["h100-hs"]["price_usd"])
            disc = (neo - hs) / hs * 100 if hs > 0 else 0.0
            sd_lines.append(f"• SD H100 Neo <b>${neo:.2f}</b> vs HS <b>${hs:.2f}</b> ({disc:.1f}%)")
        if "mi300x-neo" in by_k:
            mi = float(by_k["mi300x-neo"]["price_usd"])
            sd_lines.append(f"• AMD MI300X <b>${mi:.2f}</b> (4W {_fmt_sd_pct(by_k['mi300x-neo'].get('chg_4w_pct'))})")
        if "expenditure" in by_k:
            tok = float(by_k["expenditure"]["price_usd"])
            sd_lines.append(f"• LLM Token (SDLLMTK) <b>${tok:.2f}</b>/M (4W {_fmt_sd_pct(by_k['expenditure'].get('chg_4w_pct'))})")
        msg_lines.extend(sd_lines)

    text = "\n".join(msg_lines)
    resp = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={"chat_id": chat_id, "text": text, "parse_mode": "HTML"},
        timeout=15,
    )
    resp.raise_for_status()
    if CHART_PATH.exists():
        with open(CHART_PATH, "rb") as img_f:
            p_resp = requests.post(
                f"https://api.telegram.org/bot{token}/sendPhoto",
                data={"chat_id": chat_id, "caption": f"📈 AI GPU 30일 임대가격 추이 (SD vs PoC, {target_date})\n{REPORT_CREDIT}"},
                files={"photo": img_f},
                timeout=30,
            )
            p_resp.raise_for_status()
    if SPREAD_CHART_PATH.exists():
        with open(SPREAD_CHART_PATH, "rb") as img_f:
            p2_resp = requests.post(
                f"https://api.telegram.org/bot{token}/sendPhoto",
                data={"chat_id": chat_id, "caption": f"📊 Hyperscaler vs Neo-Cloud 스프레드 & LLM 토큰 지수 ({target_date})\n{REPORT_CREDIT}"},
                files={"photo": img_f},
                timeout=30,
            )
            p2_resp.raise_for_status()
    print("[Telegram] Briefing sent successfully.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Daily AI GPU Rental Price Tracker")
    parser.add_argument(
        "--seed-file",
        type=str,
        default=None,
        help="Optional local JSON file to test normalization/report generation offline.",
    )
    args = parser.parse_args()

    today_str = datetime.now(KST).strftime("%Y-%m-%d")
    ext_hist: Dict[str, Dict[str, float]] = {}
    if args.seed_file:
        seed_records = json.loads(Path(args.seed_file).read_text(encoding="utf-8"))
        target_date = max(r["date"] for r in seed_records)
        df = upsert_timeseries(seed_records)
    else:
        target_date = today_str
        records, ext_hist = aggregate_daily_records(today_str)
        df = upsert_timeseries(records, ext_hist, backfill_days=30)

    sd_df = _load_silicon_df()
    generate_daily_charts(df, ext_hist, target_date=target_date, sd_df=sd_df)
    report = generate_markdown_report(df, target_date, sd_df=sd_df)
    print(report)
    send_telegram_briefing(df, target_date, sd_df=sd_df)


if __name__ == "__main__":
    main()
