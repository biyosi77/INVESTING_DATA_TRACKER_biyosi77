#!/usr/bin/env python3
"""
Daily Silicon Data Public Index Tracker
- Fetches all 12 standardized public daily indices (rolling 30-day history each) from:
  https://www.silicondata.com/products/silicon-index
  1. GPU Rental (Neo-Cloud, 6): H100 (SDH100RT), H200, A100 (SDA100RT), B200 (SDB200RT), B300, MI300X
  2. GPU Rental (Hyperscaler, 2): H100, A100
  3. LLM Token Price Index (3): Blended (SDLLMTK), Open LLM, Proprietary LLM
  4. Memory (1): RAM Index · GDDR6 (USD / GB)
- Upserts into separate long-format DB: data/silicon_data_indices.csv & .json
- Computes 1D, 1W (7D), and 4W (28D) % changes per index_key
- Generates minimalist dark-mode 1x2 dashboard: reports/ai_compute_spread_tokens.png
  (Left: Hyperscaler vs Neo-Cloud Spread / Right: LLM Inference Token Price Index)
"""

import json
import re
from datetime import timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import pandas as pd
import requests

from report_branding import add_chart_credit

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
REPORTS_DIR = BASE_DIR / "reports"

SILICON_INDEX_URL = "https://www.silicondata.com/products/silicon-index"
SD_CSV_PATH = DATA_DIR / "silicon_data_indices.csv"
SD_JSON_PATH = DATA_DIR / "silicon_data_indices.json"
SPREAD_CHART_PATH = REPORTS_DIR / "ai_compute_spread_tokens.png"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

GROUP_TO_CATEGORY = {
    "neo": "gpu_neocloud",
    "hs": "gpu_hyperscaler",
    "token": "llm_token",
    "ram": "memory",
}

CATEGORY_LABELS = {
    "gpu_neocloud": "GPU Neo-Cloud",
    "gpu_hyperscaler": "GPU Hyperscaler",
    "llm_token": "LLM Token",
    "memory": "Memory",
}

INDEX_ORDER = [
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

OUTPUT_COLS = [
    "date",
    "category",
    "index_key",
    "index_name",
    "ticker",
    "unit",
    "price_usd",
    "chg_1d_pct",
    "chg_1w_pct",
    "chg_4w_pct",
]


def fetch_silicon_data_indices(timeout: int = 25) -> List[Dict[str, Any]]:
    """Extract all 12 public 30-day rolling series embedded in Silicon Data's overview page."""
    resp = requests.get(SILICON_INDEX_URL, headers=HEADERS, timeout=timeout)
    resp.raise_for_status()

    # Unescape Next.js RSC serialized JSON quotes
    txt = resp.text.replace('\\"', '"')
    decoder = json.JSONDecoder()

    found: Dict[str, Dict[str, Any]] = {}
    for match in re.finditer(r'\{"key":', txt):
        try:
            obj, _ = decoder.raw_decode(txt[match.start():])
        except Exception:
            continue
        if not isinstance(obj, dict):
            continue
        key = obj.get("key")
        group = obj.get("group")
        name = obj.get("name")
        points = obj.get("points")
        if (
            not key
            or not group
            or not name
            or not isinstance(points, list)
            or not points
            or not isinstance(points[0], dict)
            or "date" not in points[0]
        ):
            continue
        if key not in found:
            found[key] = obj

    if len(found) < 10:
        raise RuntimeError(
            f"Expected >= 10 Silicon Data indices, extracted only {len(found)}: {sorted(found.keys())}"
        )

    rows: List[Dict[str, Any]] = []
    for key, obj in found.items():
        group = str(obj.get("group", "")).strip()
        category = GROUP_TO_CATEGORY.get(group, group)
        index_name = str(obj.get("name", "")).strip()
        ticker = str(obj.get("ticker") or "").strip()
        unit = str(obj.get("unit") or "").strip()
        for pt in obj.get("points", []):
            d_raw = pt.get("date")
            p_raw = pt.get("price")
            if not d_raw or p_raw is None:
                continue
            try:
                price_val = float(p_raw)
            except (TypeError, ValueError):
                continue
            rows.append(
                {
                    "date": str(d_raw)[:10],
                    "category": category,
                    "index_key": key,
                    "index_name": index_name,
                    "ticker": ticker,
                    "unit": unit,
                    "price_usd": round(price_val, 4),
                }
            )

    print(f"[SiliconData] Extracted {len(found)} indices ({len(rows)} daily points).")
    return rows


def _calc_pct_change(cur_val: float, prev_val: Optional[float]) -> Optional[float]:
    if prev_val is None or pd.isna(prev_val) or float(prev_val) <= 0:
        return None
    return round(((float(cur_val) - float(prev_val)) / float(prev_val)) * 100, 2)


def upsert_silicon_data_timeseries(rows: List[Dict[str, Any]]) -> pd.DataFrame:
    """Stack Silicon Data rows into long-format CSV/JSON and compute 1D / 1W / 4W % changes."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    new_df = pd.DataFrame(rows)

    frames = []
    if SD_CSV_PATH.exists():
        existing = pd.read_csv(SD_CSV_PATH, encoding="utf-8-sig")
        frames.append(existing)
    if not new_df.empty:
        frames.append(new_df)

    if not frames:
        return pd.DataFrame(columns=OUTPUT_COLS)

    combined = pd.concat(frames, ignore_index=True)
    combined["date"] = pd.to_datetime(combined["date"]).dt.strftime("%Y-%m-%d")
    combined["ticker"] = combined["ticker"].fillna("").astype(str)
    combined["price_usd"] = pd.to_numeric(combined["price_usd"], errors="coerce")
    combined = combined.dropna(subset=["date", "index_key", "price_usd"])
    combined = combined.drop_duplicates(subset=["date", "index_key"], keep="last")
    combined = combined.sort_values(["index_key", "date"]).reset_index(drop=True)

    # Compute 1D / 1W (7D) / 4W (28D) % changes per index_key
    chg_1d_list: List[Optional[float]] = []
    chg_1w_list: List[Optional[float]] = []
    chg_4w_list: List[Optional[float]] = []

    for key, grp in combined.groupby("index_key", sort=False):
        dates = pd.to_datetime(grp["date"]).tolist()
        date_strs = grp["date"].tolist()
        prices = grp["price_usd"].astype(float).tolist()

        for i in range(len(grp)):
            cur_val = prices[i]
            cur_dt = dates[i]

            prev_1d = prices[i - 1] if i >= 1 else None
            chg_1d_list.append(_calc_pct_change(cur_val, prev_1d))

            target_7d = (cur_dt - timedelta(days=7)).strftime("%Y-%m-%d")
            prev_7d = None
            for j in range(i - 1, -1, -1):
                if date_strs[j] <= target_7d:
                    prev_7d = prices[j]
                    break
            chg_1w_list.append(_calc_pct_change(cur_val, prev_7d))

            target_28d = (cur_dt - timedelta(days=28)).strftime("%Y-%m-%d")
            prev_28d = None
            for j in range(i - 1, -1, -1):
                if date_strs[j] <= target_28d:
                    prev_28d = prices[j]
                    break
            chg_4w_list.append(_calc_pct_change(cur_val, prev_28d))

    combined["chg_1d_pct"] = chg_1d_list
    combined["chg_1w_pct"] = chg_1w_list
    combined["chg_4w_pct"] = chg_4w_list

    combined = combined[OUTPUT_COLS]
    combined.to_csv(SD_CSV_PATH, index=False, encoding="utf-8-sig")
    combined.to_json(SD_JSON_PATH, orient="records", indent=2, force_ascii=False)
    print(f"[SiliconData] Saved {len(combined)} rows ({combined['index_key'].nunique()} indices) to {SD_CSV_PATH}")
    return combined


def get_latest_silicon_summary(df: pd.DataFrame) -> pd.DataFrame:
    """Return latest observation per index_key in curated display order."""
    if df is None or df.empty:
        return pd.DataFrame(columns=OUTPUT_COLS)
    latest = df.sort_values("date").groupby("index_key", as_index=False).last()
    order_map = {k: i for i, k in enumerate(INDEX_ORDER)}
    latest["_order"] = latest["index_key"].map(lambda x: order_map.get(x, 999))
    latest = latest.sort_values("_order").drop(columns=["_order"]).reset_index(drop=True)
    return latest


def _fmt_signed_pct(val: Any) -> str:
    if val is None or pd.isna(val):
        return "N/A"
    v = round(float(val), 1)
    if v == 0.0:
        return "0.0%"
    sign = "+" if v > 0 else ""
    return f"{sign}{v:.1f}%"


def generate_spread_and_tokens_chart(df: pd.DataFrame, days: int = 90) -> Path:
    """Render minimalist dark-mode 1x2 dashboard (Hyperscaler vs Neo-Cloud Spread & LLM Token Index)."""
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    if df is None or df.empty:
        raise ValueError("Cannot generate Silicon Data chart from empty DataFrame.")

    bg_outer = "#0D1017"
    bg_panel = "#12161F"
    border_col = "#222834"
    grid_col = "#242B38"
    text_main = "#F1F5F9"
    text_muted = "#94A3B8"

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14.5, 5.8), dpi=180)
    fig.patch.set_facecolor(bg_outer)

    for ax in (ax1, ax2):
        ax.set_facecolor(bg_panel)
        for sp in ("top", "right"):
            ax.spines[sp].set_visible(False)
        for sp in ("left", "bottom"):
            ax.spines[sp].set_color(border_col)
            ax.spines[sp].set_linewidth(0.9)
        ax.tick_params(colors=text_muted, labelsize=8.5)
        ax.grid(True, linestyle="--", alpha=0.55, color=grid_col, linewidth=0.7)

    # Helper to get last N days for a given index_key
    def _series(key: str) -> pd.DataFrame:
        sub = df[df["index_key"] == key].sort_values("date").tail(days).copy()
        return sub

    # --- Left Panel: Hyperscaler vs Neo-Cloud Spread ---
    h100_hs = _series("h100-hs")
    h100_neo = _series("h100-neo")
    a100_hs = _series("a100-hs")
    a100_neo = _series("a100-neo")

    spread_title = "Hyperscaler vs Neo-Cloud Spread"
    all_left_vals: List[float] = []

    if not h100_hs.empty:
        ax1.plot(
            pd.to_datetime(h100_hs["date"]),
            h100_hs["price_usd"],
            color="#F59E0B",
            linewidth=2.2,
            label=f"H100 Hyperscaler (${h100_hs.iloc[-1]['price_usd']:.2f})",
            zorder=4,
        )
        all_left_vals.extend(h100_hs["price_usd"].tolist())

    if not h100_neo.empty:
        ax1.plot(
            pd.to_datetime(h100_neo["date"]),
            h100_neo["price_usd"],
            color="#64D2FF",
            linewidth=2.2,
            label=f"H100 Neo-Cloud (${h100_neo.iloc[-1]['price_usd']:.2f})",
            zorder=4,
        )
        all_left_vals.extend(h100_neo["price_usd"].tolist())

    if not h100_hs.empty and not h100_neo.empty:
        merged = pd.merge(
            h100_hs[["date", "price_usd"]].rename(columns={"price_usd": "hs"}),
            h100_neo[["date", "price_usd"]].rename(columns={"price_usd": "neo"}),
            on="date",
            how="inner",
        ).sort_values("date")
        if not merged.empty:
            ax1.fill_between(
                pd.to_datetime(merged["date"]),
                merged["neo"],
                merged["hs"],
                color="#64D2FF",
                alpha=0.10,
                zorder=1,
            )
            hs_last = float(merged.iloc[-1]["hs"])
            neo_last = float(merged.iloc[-1]["neo"])
            if hs_last > 0 and neo_last > 0:
                disc_pct = (neo_last - hs_last) / hs_last * 100
                ratio = hs_last / neo_last
                spread_title = f"Hyperscaler vs Neo-Cloud Spread  (H100: {disc_pct:.1f}% / {ratio:.2f}x)"

    if not a100_hs.empty:
        ax1.plot(
            pd.to_datetime(a100_hs["date"]),
            a100_hs["price_usd"],
            color="#FB7185",
            linewidth=1.6,
            linestyle="--",
            label=f"A100 Hyperscaler (${a100_hs.iloc[-1]['price_usd']:.2f})",
            zorder=3,
        )
        all_left_vals.extend(a100_hs["price_usd"].tolist())

    if not a100_neo.empty:
        ax1.plot(
            pd.to_datetime(a100_neo["date"]),
            a100_neo["price_usd"],
            color="#38BDF8",
            linewidth=1.6,
            linestyle="--",
            label=f"A100 Neo-Cloud (${a100_neo.iloc[-1]['price_usd']:.2f})",
            zorder=3,
        )
        all_left_vals.extend(a100_neo["price_usd"].tolist())

    if all_left_vals:
        y_min, y_max = min(all_left_vals), max(all_left_vals)
        pad = max((y_max - y_min) * 0.14, 0.35)
        ax1.set_ylim(max(0.0, y_min - pad * 1.55), y_max + pad * 2.1)
    ax1.yaxis.set_major_formatter("${x:.2f}")
    ax1.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d"))
    ax1.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=5, maxticks=7))
    ax1.set_title(spread_title, loc="left", color=text_main, fontsize=11, fontweight="bold", pad=10)
    ax1.legend(
        loc="upper left",
        ncol=2,
        frameon=True,
        facecolor="#161B26",
        edgecolor=border_col,
        labelcolor=text_main,
        fontsize=8.3,
    )

    # --- Right Panel: LLM Token Price Index ---
    token_specs = [
        ("closed_expenditure", "#FB923C", 2.0, "Proprietary"),
        ("expenditure", "#64D2FF", 2.3, "Blended SDLLMTK"),
        ("open_expenditure", "#34D399", 2.0, "Open LLM"),
    ]
    all_right_vals: List[float] = []
    for key, col, lw, short_label in token_specs:
        sub = _series(key)
        if sub.empty:
            continue
        last_row = sub.iloc[-1]
        p_last = float(last_row["price_usd"])
        chg_4w = _fmt_signed_pct(last_row.get("chg_4w_pct"))
        lbl = f"{short_label} (${p_last:.2f}, 4W {chg_4w})"
        ax2.plot(
            pd.to_datetime(sub["date"]),
            sub["price_usd"],
            color=col,
            linewidth=lw,
            label=lbl,
            zorder=4,
        )
        all_right_vals.extend(sub["price_usd"].tolist())

    if all_right_vals:
        y_max_r = max(all_right_vals)
        ax2.set_ylim(0.0, max(y_max_r * 1.28, 0.5))
    ax2.yaxis.set_major_formatter("${x:.2f}")
    ax2.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d"))
    ax2.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=5, maxticks=7))
    ax2.set_title("LLM Inference Token Price Index  (USD / M tokens)", loc="left", color=text_main, fontsize=11, fontweight="bold", pad=10)
    ax2.legend(
        loc="upper left",
        frameon=True,
        facecolor="#161B26",
        edgecolor=border_col,
        labelcolor=text_main,
        fontsize=8.5,
    )

    fig.suptitle(
        "AI Compute Spread & LLM Token Price Index (Silicon Data)",
        color=text_main,
        fontsize=14,
        fontweight="bold",
        x=0.025,
        ha="left",
        y=0.965,
    )
    fig.text(
        0.025,
        0.015,
        "Source: Silicon Data Public Indices (SDH100RT, SDA100RT, SDLLMTK) · Auto-stacked daily",
        color=text_muted,
        fontsize=8.5,
    )
    plt.tight_layout(rect=[0.01, 0.04, 0.99, 0.92])
    add_chart_credit(fig, footer_y=0.015)
    plt.savefig(SPREAD_CHART_PATH, dpi=180, facecolor=bg_outer)
    plt.close(fig)
    print(f"[SiliconData] Saved spread & tokens chart to {SPREAD_CHART_PATH}")
    return SPREAD_CHART_PATH


def run_silicon_data_pipeline() -> pd.DataFrame:
    rows = fetch_silicon_data_indices()
    df = upsert_silicon_data_timeseries(rows)
    generate_spread_and_tokens_chart(df)
    return df


if __name__ == "__main__":
    run_silicon_data_pipeline()
