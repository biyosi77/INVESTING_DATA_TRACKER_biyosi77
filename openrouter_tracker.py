#!/usr/bin/env python3
"""
Standalone OpenRouter Global AI Token Usage & Agent Traffic Tracker (Prototype)
- Fetches free, unauthenticated public endpoints from OpenRouter:
  1. https://openrouter.ai/api/frontend/v1/public/stats/rankings/market-share (52W author token volumes)
  2. https://openrouter.ai/api/frontend/v1/public/stats/rankings/tools (13W tool call volumes)
  3. https://openrouter.ai/api/frontend/v1/public/stats/rankings/apps (day/week/month top apps)
  4. https://openrouter.ai/rankings (RSC macroCategories spend & token share)
- Marks in-progress partial weeks cleanly (`is_partial_week`) so charts & WoW/YoY never cliff-drop.
- Saves structured DB files in data/:
  - data/openrouter_weekly_tokens.csv
  - data/openrouter_weekly_author_long.csv
  - data/openrouter_apps_snapshot.csv
  - data/openrouter_task_spend.csv
  - data/openrouter_snapshot.json
- Generates minimalist dark-mode 2x2 dashboard:
  - reports/openrouter_ai_usage_dashboard.png
- Generates Markdown briefing report:
  - reports/openrouter_latest_report.md
"""

import argparse
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import numpy as np
import pandas as pd
import requests

from report_branding import REPORT_CREDIT

KST = timezone(timedelta(hours=9))
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
REPORTS_DIR = BASE_DIR / "reports"

MARKET_SHARE_URL = "https://openrouter.ai/api/frontend/v1/public/stats/rankings/market-share"
TOOLS_URL = "https://openrouter.ai/api/frontend/v1/public/stats/rankings/tools"
APPS_URL = "https://openrouter.ai/api/frontend/v1/public/stats/rankings/apps"
RANKINGS_PAGE_URL = "https://openrouter.ai/rankings"

WEEKLY_CSV_PATH = DATA_DIR / "openrouter_weekly_tokens.csv"
AUTHOR_LONG_CSV_PATH = DATA_DIR / "openrouter_weekly_author_long.csv"
APPS_CSV_PATH = DATA_DIR / "openrouter_apps_snapshot.csv"
TASK_SPEND_CSV_PATH = DATA_DIR / "openrouter_task_spend.csv"
SNAPSHOT_JSON_PATH = DATA_DIR / "openrouter_snapshot.json"
STATE_PATH = DATA_DIR / "openrouter_last_state.json"

CHART_PATH = REPORTS_DIR / "openrouter_ai_usage_dashboard.png"
REPORT_PATH = REPORTS_DIR / "openrouter_latest_report.md"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

US_FRONTIER_AUTHORS = {"openai", "anthropic", "google", "x-ai"}
CHINA_OPEN_AUTHORS = {
    "deepseek",
    "qwen",
    "z-ai",
    "tencent",
    "moonshotai",
    "minimax",
    "xiaomi",
    "baidu",
}


def _to_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    return num if np.isfinite(num) else None


def _is_partial_week(week_start_str: str) -> bool:
    """Each OpenRouter bucket `x` is Monday start date; partial if Sunday >= today UTC."""
    try:
        start_dt = datetime.strptime(week_start_str, "%Y-%m-%d").date()
    except ValueError:
        return False
    today_utc = datetime.now(timezone.utc).date()
    return (start_dt + timedelta(days=6)) >= today_utc


def _extract_macro_categories(html_text: str) -> Dict[str, List[Dict[str, Any]]]:
    """Extract rolling 30D `spend` and `tokens` macroCategories from RSC payload."""
    out: Dict[str, List[Dict[str, Any]]] = {"spend": [], "tokens": []}
    txt = html_text.replace('\\"', '"')
    dec = json.JSONDecoder()
    for kind in ("spend", "tokens"):
        m = re.search(rf'"{kind}":\{{"windowDays":\d+,"macroCategories":\[', txt)
        if not m:
            continue
        arr_start = m.end() - 1
        try:
            arr, _ = dec.raw_decode(txt, arr_start)
            if isinstance(arr, list):
                out[kind] = arr
        except json.JSONDecodeError:
            continue
    return out


def fetch_openrouter_data(timeout: int = 20) -> Dict[str, Any]:
    """Fetch public unauthenticated OpenRouter rankings datasets."""
    ms_resp = requests.get(MARKET_SHARE_URL, headers=HEADERS, timeout=timeout)
    ms_resp.raise_for_status()
    market_share = (ms_resp.json() or {}).get("data") or []
    if not market_share:
        raise RuntimeError("OpenRouter market-share endpoint returned empty data.")

    tools_resp = requests.get(TOOLS_URL, headers=HEADERS, timeout=timeout)
    tools_resp.raise_for_status()
    tools = (tools_resp.json() or {}).get("data") or []

    apps_resp = requests.get(APPS_URL, headers=HEADERS, timeout=timeout)
    apps_resp.raise_for_status()
    apps = (apps_resp.json() or {}).get("data") or {}

    macro_cats: Dict[str, List[Dict[str, Any]]] = {"spend": [], "tokens": []}
    try:
        page_resp = requests.get(RANKINGS_PAGE_URL, headers=HEADERS, timeout=timeout)
        page_resp.raise_for_status()
        macro_cats = _extract_macro_categories(page_resp.text)
    except Exception as exc:
        print(f"[OpenRouter] taskSpend RSC extraction warning (non-fatal): {exc}")

    print(
        "[OpenRouter] Extracted: "
        f"market_share_weeks={len(market_share)}, "
        f"tools_weeks={len(tools)}, "
        f"apps_day={len(apps.get('day') or [])}, "
        f"apps_week={len(apps.get('week') or [])}, "
        f"apps_month={len(apps.get('month') or [])}, "
        f"macro_spend={len(macro_cats['spend'])}, "
        f"macro_tokens={len(macro_cats['tokens'])}"
    )
    return {
        "market_share": market_share,
        "tools": tools,
        "apps": apps,
        "macro_categories": macro_cats,
    }


def _upsert_csv(path: Path, new_df: pd.DataFrame, key_cols: List[str], sort_cols: List[str]) -> pd.DataFrame:
    if path.exists():
        old_df = pd.read_csv(path, encoding="utf-8-sig")
        combined = pd.concat([old_df, new_df], ignore_index=True) if not new_df.empty else old_df
    else:
        combined = new_df.copy()

    if combined.empty:
        return combined

    combined = (
        combined.drop_duplicates(subset=key_cols, keep="last")
        .sort_values(sort_cols)
        .reset_index(drop=True)
    )
    combined.to_csv(path, index=False, encoding="utf-8-sig")
    return combined


def build_weekly_dataframes(raw: Dict[str, Any]) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """Build weekly summary wide CSV + author long CSV, merged with weekly tool calls."""
    tools_map: Dict[str, float] = {}
    for row in raw.get("tools") or []:
        dt = str(row.get("x") or "").strip()
        ys = row.get("ys") or {}
        if dt and isinstance(ys, dict):
            tot_calls = sum(float(v) for v in ys.values() if _to_float(v) is not None)
            tools_map[dt] = tot_calls / 1e9  # billions

    wide_rows: List[Dict[str, Any]] = []
    long_rows: List[Dict[str, Any]] = []

    for row in raw.get("market_share") or []:
        dt = str(row.get("x") or "").strip()
        ys = row.get("ys") or {}
        if not dt or not isinstance(ys, dict):
            continue
        partial = _is_partial_week(dt)

        clean_ys: Dict[str, float] = {}
        for author, val in ys.items():
            fv = _to_float(val)
            if fv is not None and fv >= 0:
                clean_ys[str(author).strip()] = fv

        total_raw = sum(clean_ys.values())
        total_t = total_raw / 1e12

        def _get_t(key: str) -> float:
            return clean_ys.get(key, 0.0) / 1e12

        def _get_share(key: str) -> float:
            return (clean_ys.get(key, 0.0) / total_raw * 100.0) if total_raw > 0 else 0.0

        us_sum = sum(clean_ys.get(a, 0.0) for a in US_FRONTIER_AUTHORS)
        cn_sum = sum(clean_ys.get(a, 0.0) for a in CHINA_OPEN_AUTHORS)

        wide_rows.append(
            {
                "week_start_date": dt,
                "is_partial_week": partial,
                "total_tokens_t": round(total_t, 3),
                "total_tokens_wow_pct": np.nan,
                "deepseek_t": round(_get_t("deepseek"), 3),
                "openai_t": round(_get_t("openai"), 3),
                "anthropic_t": round(_get_t("anthropic"), 3),
                "google_t": round(_get_t("google"), 3),
                "xai_t": round(_get_t("x-ai"), 3),
                "meta_t": round(_get_t("meta"), 3),
                "qwen_t": round(_get_t("qwen"), 3),
                "zai_t": round(_get_t("z-ai"), 3),
                "tencent_t": round(_get_t("tencent"), 3),
                "others_t": round(_get_t("others"), 3),
                "deepseek_share_pct": round(_get_share("deepseek"), 2),
                "openai_share_pct": round(_get_share("openai"), 2),
                "anthropic_share_pct": round(_get_share("anthropic"), 2),
                "google_share_pct": round(_get_share("google"), 2),
                "xai_share_pct": round(_get_share("x-ai"), 2),
                "us_frontier_share_pct": round((us_sum / total_raw * 100.0) if total_raw > 0 else 0.0, 2),
                "china_open_share_pct": round((cn_sum / total_raw * 100.0) if total_raw > 0 else 0.0, 2),
                "weekly_tool_calls_b": round(tools_map[dt], 3) if dt in tools_map else np.nan,
            }
        )

        for author, fv in sorted(clean_ys.items(), key=lambda kv: kv[1], reverse=True):
            long_rows.append(
                {
                    "week_start_date": dt,
                    "is_partial_week": partial,
                    "author": author,
                    "tokens_t": round(fv / 1e12, 4),
                    "share_pct": round((fv / total_raw * 100.0) if total_raw > 0 else 0.0, 3),
                }
            )

    new_wide = pd.DataFrame(wide_rows)
    wide_df = _upsert_csv(WEEKLY_CSV_PATH, new_wide, ["week_start_date"], ["week_start_date"])

    # Recompute WoW % cleanly on complete weeks only; leave partial weeks NaN
    if not wide_df.empty:
        wide_df["is_partial_week"] = wide_df["week_start_date"].map(_is_partial_week)
        comp_mask = ~wide_df["is_partial_week"]
        comp_wow = wide_df.loc[comp_mask, "total_tokens_t"].pct_change() * 100.0
        wide_df["total_tokens_wow_pct"] = np.nan
        wide_df.loc[comp_mask, "total_tokens_wow_pct"] = comp_wow.round(2)
        wide_df.to_csv(WEEKLY_CSV_PATH, index=False, encoding="utf-8-sig")

    new_long = pd.DataFrame(long_rows)
    long_df = _upsert_csv(
        AUTHOR_LONG_CSV_PATH,
        new_long,
        ["week_start_date", "author"],
        ["week_start_date", "author"],
    )
    if not long_df.empty:
        long_df["is_partial_week"] = long_df["week_start_date"].map(_is_partial_week)
        long_df.to_csv(AUTHOR_LONG_CSV_PATH, index=False, encoding="utf-8-sig")

    return wide_df, long_df


def build_apps_and_tasks_dataframes(raw: Dict[str, Any], snapshot_date: str) -> Tuple[pd.DataFrame, pd.DataFrame]:
    app_rows: List[Dict[str, Any]] = []
    apps_data = raw.get("apps") or {}
    for window in ("day", "week", "month"):
        items = apps_data.get(window) or []
        for idx, item in enumerate(items, 1):
            app = item.get("app") or {}
            title = str(app.get("title") or app.get("name") or f"app_{item.get('app_id')}").strip()
            tot_tok = _to_float(item.get("total_tokens"))
            cats = app.get("categories") or []
            app_rows.append(
                {
                    "snapshot_date": snapshot_date,
                    "window": window,
                    "rank": int(item.get("rank") or idx),
                    "app_title": title,
                    "total_tokens_t": round(tot_tok / 1e12, 3) if tot_tok is not None else np.nan,
                    "total_requests": int(_to_float(item.get("total_requests")) or 0),
                    "categories": "|".join(str(c) for c in cats),
                }
            )
    apps_cols = ["snapshot_date", "window", "rank", "app_title", "total_tokens_t", "total_requests", "categories"]
    new_apps = pd.DataFrame(app_rows, columns=apps_cols)
    apps_df = _upsert_csv(
        APPS_CSV_PATH,
        new_apps,
        ["snapshot_date", "window", "rank"],
        ["snapshot_date", "window", "rank"],
    )

    macro_cats = raw.get("macro_categories") or {}
    spend_map = {str(x.get("key")): x for x in (macro_cats.get("spend") or []) if x.get("key")}
    tok_map = {str(x.get("key")): x for x in (macro_cats.get("tokens") or []) if x.get("key")}
    all_keys = sorted(set(spend_map.keys()) | set(tok_map.keys()))
    task_rows: List[Dict[str, Any]] = []
    for key in all_keys:
        s_item = spend_map.get(key) or {}
        t_item = tok_map.get(key) or {}
        label = str(s_item.get("label") or t_item.get("label") or key)
        sp_v = _to_float(s_item.get("spendShare"))
        tk_v = _to_float(t_item.get("spendShare"))
        task_rows.append(
            {
                "snapshot_date": snapshot_date,
                "category_key": key,
                "category_label": label,
                "spend_share_pct": round(sp_v * 100.0, 2) if sp_v is not None else np.nan,
                "token_share_pct": round(tk_v * 100.0, 2) if tk_v is not None else np.nan,
            }
        )
    task_cols = ["snapshot_date", "category_key", "category_label", "spend_share_pct", "token_share_pct"]
    new_tasks = pd.DataFrame(task_rows, columns=task_cols)
    tasks_df = _upsert_csv(
        TASK_SPEND_CSV_PATH,
        new_tasks,
        ["snapshot_date", "category_key"],
        ["snapshot_date", "category_key"],
    )
    return apps_df, tasks_df


def _style_axis(ax, bg_panel: str, border_col: str, grid_col: str, text_muted: str) -> None:
    ax.set_facecolor(bg_panel)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color(border_col)
    ax.spines["bottom"].set_color(border_col)
    ax.spines["left"].set_linewidth(0.9)
    ax.spines["bottom"].set_linewidth(0.9)
    ax.tick_params(colors=text_muted, labelsize=8.8)
    ax.grid(True, linestyle="--", alpha=0.5, color=grid_col, linewidth=0.7)


def _style_twin_axis(ax_r, border_col: str, label_color: str) -> None:
    ax_r.spines["top"].set_visible(False)
    ax_r.spines["left"].set_visible(False)
    ax_r.spines["bottom"].set_visible(False)
    ax_r.spines["right"].set_color(border_col)
    ax_r.spines["right"].set_linewidth(0.9)
    ax_r.tick_params(axis="y", colors=label_color, labelsize=8.8)
    ax_r.grid(False)


def _add_clean_credits(fig, primary_axes: List[Any], footer_y: float = 0.015) -> None:
    fig.text(
        0.975,
        footer_y,
        REPORT_CREDIT,
        color="#CBD5E1",
        fontsize=10,
        fontweight="bold",
        ha="right",
        parse_math=False,
    )
    for ax in primary_axes:
        if ax.get_visible():
            ax.text(
                0.975,
                0.055,
                REPORT_CREDIT,
                transform=ax.transAxes,
                color="#CBD5E1",
                alpha=0.22,
                fontsize=10.5,
                ha="right",
                va="bottom",
                clip_on=True,
                zorder=2.5,
                parse_math=False,
            )


def generate_dashboard_chart(
    wide_df: pd.DataFrame,
    apps_df: pd.DataFrame,
    tasks_df: pd.DataFrame,
    snapshot_date: str,
) -> Path:
    """Render dark-mode 2x2 OpenRouter global AI usage dashboard (complete weeks only)."""
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    bg_outer = "#0D1017"
    bg_panel = "#12161F"
    border_col = "#222834"
    grid_col = "#242B38"
    text_main = "#F1F5F9"
    text_muted = "#94A3B8"
    cyan = "#64D2FF"
    orange = "#FB923C"
    emerald = "#34D399"
    purple = "#A78BFA"

    comp_df = wide_df[~wide_df["is_partial_week"].astype(bool)].copy().sort_values("week_start_date")
    if comp_df.empty:
        comp_df = wide_df.copy().sort_values("week_start_date")

    x_dt = pd.to_datetime(comp_df["week_start_date"])
    first_row = comp_df.iloc[0]
    latest_row = comp_df.iloc[-1]
    latest_week = str(latest_row["week_start_date"])
    first_week = str(first_row["week_start_date"])

    fig, axes = plt.subplots(2, 2, figsize=(15.5, 9.2), dpi=180)
    fig.patch.set_facecolor(bg_outer)
    ax1, ax2 = axes[0]
    ax3, ax4 = axes[1]

    # ── Panel 1: Global Weekly Token Volume (T) & Agent Tool Calls (B) ─────────
    _style_axis(ax1, bg_panel, border_col, grid_col, text_muted)
    ax1_r = ax1.twinx()
    _style_twin_axis(ax1_r, border_col, orange)

    tot_tok = pd.to_numeric(comp_df["total_tokens_t"], errors="coerce")
    tool_b = pd.to_numeric(comp_df["weekly_tool_calls_b"], errors="coerce")

    (h1_l,) = ax1.plot(
        x_dt,
        tot_tok,
        color=cyan,
        linewidth=2.3,
        label=f"Total Tokens ({tot_tok.dropna().iloc[-1]:.1f}T/wk)",
        zorder=4,
    )
    ax1.fill_between(x_dt, 0, tot_tok, color=cyan, alpha=0.10, zorder=2)

    handles1 = [h1_l]
    if tool_b.notna().any():
        tool_mask = tool_b.notna()
        (h1_r,) = ax1_r.plot(
            x_dt[tool_mask],
            tool_b[tool_mask],
            color=orange,
            linewidth=2.0,
            linestyle="--",
            label=f"Tool Calls ({tool_b.dropna().iloc[-1]:.2f}B/wk, R)",
            zorder=3.6,
        )
        handles1.append(h1_r)
        ax1_r.set_ylim(0, float(tool_b.max()) * 1.42)
    else:
        ax1_r.set_ylim(0, 3.0)

    ax1.set_ylim(0, float(tot_tok.max()) * 1.38)
    ax1.yaxis.set_major_formatter(mticker.StrMethodFormatter("{x:.0f}T"))
    ax1_r.yaxis.set_major_formatter(mticker.StrMethodFormatter("{x:.1f}B"))
    ax1.tick_params(axis="y", colors=cyan, labelsize=8.8)
    ax1.set_ylabel("Weekly Tokens (Trillions)", color=cyan, fontsize=8.8, labelpad=4)
    ax1_r.set_ylabel("Weekly Tool Calls (Billions)", color=orange, fontsize=8.8, labelpad=6)
    ax1.xaxis.set_major_formatter(mdates.DateFormatter("%y-%m"))
    ax1.xaxis.set_major_locator(mdates.MonthLocator(interval=2))
    ax1.legend(
        handles=handles1,
        loc="upper left",
        frameon=True,
        facecolor="#161B26",
        edgecolor=border_col,
        labelcolor=text_main,
        fontsize=8.6,
    )

    first_t = _to_float(first_row["total_tokens_t"]) or 0.0
    last_t = _to_float(latest_row["total_tokens_t"]) or 0.0
    if first_t > 0:
        mult = last_t / first_t
        ax1.text(
            0.025,
            0.64,
            f"52W Growth: {mult:.1f}x ({first_t:.1f}T → {last_t:.1f}T)",
            transform=ax1.transAxes,
            color="#FDE68A",
            fontsize=8.2,
            fontweight="bold",
            bbox=dict(boxstyle="round,pad=0.35", facecolor="#1E2330", edgecolor="#3B4252", linewidth=0.8),
            zorder=5,
            parse_math=False,
        )

    ax1.set_title(
        "Global Weekly Token Volume (T) & Agent Tool Calls (B)",
        loc="left",
        color=text_main,
        fontsize=11.1,
        fontweight="bold",
        pad=10,
        parse_math=False,
    )

    # ── Panel 2: US Frontier Labs Weekly Token Volume (T) ──────────────────────
    _style_axis(ax2, bg_panel, border_col, grid_col, text_muted)
    frontier_specs = [
        ("openai_t", "openai_share_pct", "OpenAI", cyan, 2.2),
        ("anthropic_t", "anthropic_share_pct", "Anthropic", orange, 2.2),
        ("google_t", "google_share_pct", "Google", emerald, 2.0),
        ("xai_t", "xai_share_pct", "xAI", purple, 1.8),
    ]
    h2_list = []
    f_max = 0.0
    for col_t, col_s, label, color, lw in frontier_specs:
        s = pd.to_numeric(comp_df[col_t], errors="coerce")
        if s.dropna().empty:
            continue
        last_v = float(s.dropna().iloc[-1])
        last_sh = _to_float(latest_row.get(col_s))
        f_max = max(f_max, float(s.max()))
        lbl = f"{label} {last_v:.1f}T ({last_sh:.1f}%)" if last_sh is not None else f"{label} {last_v:.1f}T"
        (h,) = ax2.plot(x_dt, s, color=color, linewidth=lw, label=lbl, zorder=3.8)
        h2_list.append(h)

    ax2.set_ylim(0, max(f_max, 5.0) * 1.44)
    ax2.yaxis.set_major_formatter(mticker.StrMethodFormatter("{x:.0f}T"))
    ax2.set_ylabel("Weekly Tokens (Trillions)", color=text_muted, fontsize=8.8)
    ax2.xaxis.set_major_formatter(mdates.DateFormatter("%y-%m"))
    ax2.xaxis.set_major_locator(mdates.MonthLocator(interval=2))
    ax2.legend(
        handles=h2_list,
        loc="upper left",
        ncol=2,
        frameon=True,
        facecolor="#161B26",
        edgecolor=border_col,
        labelcolor=text_main,
        fontsize=8.0,
    )

    ds_t = _to_float(latest_row.get("deepseek_t"))
    ds_sh = _to_float(latest_row.get("deepseek_share_pct"))
    if ds_t is not None and ds_sh is not None:
        ax2.text(
            0.025,
            0.69,
            f"DeepSeek: {ds_t:.1f}T/wk ({ds_sh:.1f}% share)",
            transform=ax2.transAxes,
            color="#FDE68A",
            fontsize=8.2,
            fontweight="bold",
            bbox=dict(boxstyle="round,pad=0.33", facecolor="#1E2330", edgecolor="#3B4252", linewidth=0.8),
            zorder=5,
            parse_math=False,
        )

    ax2.set_title(
        "US Frontier Labs Weekly Token Volume (Trillions)",
        loc="left",
        color=text_main,
        fontsize=11.1,
        fontweight="bold",
        pad=10,
        parse_math=False,
    )

    # ── Panel 3: Top AI Apps & Coding Agents — Rolling 7D Tokens (T) ──────────
    _style_axis(ax3, bg_panel, border_col, grid_col, text_muted)
    ax3.grid(True, axis="x", linestyle="--", alpha=0.5, color=grid_col, linewidth=0.7)
    ax3.grid(False, axis="y")

    w_apps = (
        apps_df[(apps_df["snapshot_date"] == snapshot_date) & (apps_df["window"] == "week")]
        .sort_values("total_tokens_t", ascending=False)
        .head(8)
        .iloc[::-1]
    )
    if not w_apps.empty:
        a_labels = [
            (s if len(s) <= 22 else s[:20] + "…") for s in w_apps["app_title"].astype(str).tolist()
        ]
        a_vals = w_apps["total_tokens_t"].astype(float).values
        a_colors = [orange if i == len(a_vals) - 1 else (cyan if i >= len(a_vals) - 3 else "#3B82F6") for i in range(len(a_vals))]
        y_pos = np.arange(len(a_vals))
        bars = ax3.barh(y_pos, a_vals, color=a_colors, height=0.62, edgecolor="none", zorder=3)
        ax3.set_yticks(y_pos)
        ax3.set_yticklabels(a_labels, color=text_main, fontsize=8.9, fontweight="bold")
        max_a = float(a_vals.max()) if len(a_vals) else 15.0
        ax3.set_xlim(0, max_a * 1.26)
        ax3.xaxis.set_major_locator(mticker.MaxNLocator(nbins=5, integer=True))
        ax3.xaxis.set_major_formatter(mticker.StrMethodFormatter("{x:.0f}T"))
        for bar, v in zip(bars, a_vals):
            ax3.text(
                v + max_a * 0.02,
                bar.get_y() + bar.get_height() / 2,
                f"{v:.1f}T",
                color=text_main,
                va="center",
                ha="left",
                fontsize=8.7,
                fontweight="bold",
                parse_math=False,
            )
    else:
        ax3.text(0.5, 0.5, "No app data", color=text_muted, ha="center", va="center", transform=ax3.transAxes)

    ax3.set_title(
        "Top AI Apps & Coding Agents — Rolling 7D Tokens (T)",
        loc="left",
        color=text_main,
        fontsize=11.1,
        fontweight="bold",
        pad=10,
        parse_math=False,
    )

    # ── Panel 4: AI Spend Share by Macro Use Case (Rolling 30D) ────────────────
    _style_axis(ax4, bg_panel, border_col, grid_col, text_muted)
    ax4.grid(True, axis="x", linestyle="--", alpha=0.5, color=grid_col, linewidth=0.7)
    ax4.grid(False, axis="y")

    cur_tasks = (
        tasks_df[(tasks_df["snapshot_date"] == snapshot_date) & tasks_df["spend_share_pct"].notna()]
        .sort_values("spend_share_pct", ascending=False)
        .iloc[::-1]
    )
    if not cur_tasks.empty:
        t_labels = cur_tasks["category_label"].astype(str).tolist()
        t_vals = cur_tasks["spend_share_pct"].astype(float).values
        t_colors = [orange if i == len(t_vals) - 1 else (cyan if i == len(t_vals) - 2 else "#3B82F6") for i in range(len(t_vals))]
        y_pos = np.arange(len(t_vals))
        bars = ax4.barh(y_pos, t_vals, color=t_colors, height=0.62, edgecolor="none", zorder=3)
        ax4.set_yticks(y_pos)
        ax4.set_yticklabels(t_labels, color=text_main, fontsize=9.0, fontweight="bold")
        max_t = float(t_vals.max()) if len(t_vals) else 40.0
        ax4.set_xlim(0, max_t * 1.24)
        ax4.xaxis.set_major_formatter(mticker.FormatStrFormatter("%.0f%%"))
        for bar, v in zip(bars, t_vals):
            ax4.text(
                v + max_t * 0.02,
                bar.get_y() + bar.get_height() / 2,
                f"{v:.1f}%",
                color=text_main,
                va="center",
                ha="left",
                fontsize=8.7,
                fontweight="bold",
                parse_math=False,
            )
    else:
        ax4.text(0.5, 0.5, "No category data", color=text_muted, ha="center", va="center", transform=ax4.transAxes)

    ax4.set_title(
        "AI Spend Share by Macro Use Case (Rolling 30D)",
        loc="left",
        color=text_main,
        fontsize=11.1,
        fontweight="bold",
        pad=10,
        parse_math=False,
    )

    fig.suptitle(
        f"OpenRouter Global AI Usage & Agent Traffic Dashboard (Week of {latest_week})",
        color=text_main,
        fontsize=14.8,
        fontweight="bold",
        x=0.025,
        ha="left",
        y=0.965,
        parse_math=False,
    )
    fig.text(
        0.025,
        0.015,
        f"Source: OpenRouter Public Rankings API (openrouter.ai/rankings) · Complete weeks only ({first_week} to {latest_week}, "
        f"{len(comp_df)} wks) · Snapshot {snapshot_date}",
        color=text_muted,
        fontsize=8.5,
        parse_math=False,
    )

    plt.tight_layout(rect=[0.012, 0.038, 0.992, 0.93], w_pad=2.8, h_pad=2.6)
    _add_clean_credits(fig, [ax1, ax2, ax3, ax4], footer_y=0.015)
    plt.savefig(CHART_PATH, dpi=180, facecolor=bg_outer)
    plt.close(fig)
    print(f"[Chart] Saved OpenRouter dashboard to {CHART_PATH}")
    return CHART_PATH


def _fmt_pct(val: Any, decimals: int = 1, signed: bool = False) -> str:
    v = _to_float(val)
    if v is None:
        return "—"
    if signed:
        sign = "+" if v > 0 else ""
        return f"{sign}{v:.{decimals}f}%"
    return f"{v:.{decimals}f}%"


def generate_markdown_report(
    wide_df: pd.DataFrame,
    long_df: pd.DataFrame,
    apps_df: pd.DataFrame,
    tasks_df: pd.DataFrame,
    snapshot_date: str,
) -> Tuple[str, Dict[str, Any]]:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    comp_df = wide_df[~wide_df["is_partial_week"].astype(bool)].sort_values("week_start_date")
    partial_df = wide_df[wide_df["is_partial_week"].astype(bool)].sort_values("week_start_date")

    latest = comp_df.iloc[-1]
    prev = comp_df.iloc[-2] if len(comp_df) >= 2 else pd.Series(dtype=object)
    first = comp_df.iloc[0]
    latest_week = str(latest["week_start_date"])
    prev_week = str(prev.get("week_start_date", "—"))
    first_week = str(first["week_start_date"])

    def _mult_str(cur: Any, base: Any) -> str:
        c, b = _to_float(cur), _to_float(base)
        if c is None or b is None or b <= 0:
            return "—"
        return f"{c / b:.1f}x"

    lines = [
        f"# OpenRouter 글로벌 AI 토큰 사용량·에이전트 트래픽 브리핑 (마감주 `{latest_week}`)",
        "",
        f"*{REPORT_CREDIT}*",
        "",
        f"소스: [OpenRouter Rankings]({RANKINGS_PAGE_URL}) (무료 · 무인증 공개 JSON · 마감주 기준 `{first_week}`~`{latest_week}`, 총 {len(comp_df)}주)",
        "",
    ]
    if not partial_df.empty:
        pr = partial_df.iloc[-1]
        lines.append(
            f"> 진행중 미마감 주간 참고: `{pr['week_start_date']}` 주차 현재 **{pr['total_tokens_t']:.1f}T** / 툴콜 "
            f"**{pr['weekly_tool_calls_b']:.2f}B** *(집계 진행중이라 차트 및 WoW/YoY 비교에서 제외)*"
        )
        lines.append("")

    lines.extend(
        [
            "## 1. 핵심 주간 지표 (마감주 기준)",
            "",
            f"| 지표 | 최신 (`{latest_week}`) | 전주 (`{prev_week}`) | WoW | 1년 전 (`{first_week}`) | 배수 (vs `{first_week}`) |",
            "| :--- | :---: | :---: | :---: | :---: | :---: |",
            f"| **글로벌 총 토큰량** | **{latest['total_tokens_t']:.1f}T** | {prev.get('total_tokens_t', float('nan')):.1f}T | {_fmt_pct(latest['total_tokens_wow_pct'], signed=True)} | {first['total_tokens_t']:.1f}T | **{_mult_str(latest['total_tokens_t'], first['total_tokens_t'])}** |",
            f"| **US 프론티어 4사 점유율** | {latest['us_frontier_share_pct']:.1f}% | {prev.get('us_frontier_share_pct', float('nan')):.1f}% | — | {first['us_frontier_share_pct']:.1f}% | — |",
            f"| **중국 오픈·저가권 점유율** | {latest['china_open_share_pct']:.1f}% | {prev.get('china_open_share_pct', float('nan')):.1f}% | — | {first['china_open_share_pct']:.1f}% | — |",
            f"| **에이전트 툴콜 (주간)** | **{latest['weekly_tool_calls_b']:.2f}B** | {prev.get('weekly_tool_calls_b', float('nan')):.2f}B | — | — | — |",
            "",
            f"## 2. 벤더별 주간 토큰량 & 점유율 Top 10 (`{latest_week}`)",
            "",
            "| 순위 | 벤더 (`author`) | 주간 토큰량 (T) | 점유율 (%) |",
            "| :---: | :--- | :---: | :---: |",
        ]
    )

    l_sub = (
        long_df[long_df["week_start_date"] == latest_week]
        .sort_values("tokens_t", ascending=False)
        .head(10)
    )
    for idx, (_, lr) in enumerate(l_sub.iterrows(), 1):
        lines.append(f"| {idx} | **{lr['author']}** | {lr['tokens_t']:.2f}T | {lr['share_pct']:.1f}% |")

    lines.extend(
        [
            "",
            f"## 3. Top 10 AI 앱·코딩 에이전트 (스냅샷 `{snapshot_date}`, 롤링 7D / 30D)",
            "",
            "| 순위 (7D) | 앱 | 7일 토큰 (T) | 7일 요청 수 | 30일 토큰 (T) | 카테고리 |",
            "| :---: | :--- | :---: | :---: | :---: | :--- |",
        ]
    )

    w_apps = (
        apps_df[(apps_df["snapshot_date"] == snapshot_date) & (apps_df["window"] == "week")]
        .sort_values("total_tokens_t", ascending=False)
        .head(10)
    )
    m_apps_map = {
        str(r["app_title"]): _to_float(r["total_tokens_t"])
        for _, r in apps_df[(apps_df["snapshot_date"] == snapshot_date) & (apps_df["window"] == "month")].iterrows()
    }
    top_apps_json: List[Dict[str, Any]] = []
    for idx, (_, ar) in enumerate(w_apps.iterrows(), 1):
        m_val = m_apps_map.get(str(ar["app_title"]))
        m_str = f"{m_val:.1f}T" if m_val is not None else "—"
        cats = str(ar["categories"]).replace("|", ", ") if pd.notna(ar["categories"]) and ar["categories"] else "—"
        lines.append(
            f"| {idx} | **{ar['app_title']}** | {ar['total_tokens_t']:.2f}T | "
            f"{int(ar['total_requests']):,} | {m_str} | {cats} |"
        )
        top_apps_json.append(
            {
                "rank": idx,
                "app_title": str(ar["app_title"]),
                "week_tokens_t": _to_float(ar["total_tokens_t"]),
                "week_requests": int(ar["total_requests"]),
                "month_tokens_t": m_val,
            }
        )

    lines.extend(
        [
            "",
            f"## 4. 업무 카테고리별 AI 지출·토큰 비중 (롤링 30D, `{snapshot_date}`)",
            "",
            "| 카테고리 | 지출 비중 (%) | 토큰량 비중 (%) |",
            "| :--- | :---: | :---: |",
        ]
    )
    t_sub = tasks_df[tasks_df["snapshot_date"] == snapshot_date].sort_values("spend_share_pct", ascending=False)
    macro_json: List[Dict[str, Any]] = []
    for _, tr in t_sub.iterrows():
        lines.append(
            f"| **{tr['category_label']}** | {_fmt_pct(tr['spend_share_pct'])} | {_fmt_pct(tr['token_share_pct'])} |"
        )
        macro_json.append(
            {
                "category_key": str(tr["category_key"]),
                "category_label": str(tr["category_label"]),
                "spend_share_pct": _to_float(tr["spend_share_pct"]),
                "token_share_pct": _to_float(tr["token_share_pct"]),
            }
        )

    now_kst = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S KST")
    lines.extend(["", f"- **생성 시각:** {now_kst}"])
    text = "\n".join(lines) + "\n"
    REPORT_PATH.write_text(text, encoding="utf-8")

    snapshot = {
        "updated_at_kst": now_kst,
        "snapshot_date": snapshot_date,
        "latest_complete_week": latest_week,
        "in_progress_week": str(partial_df.iloc[-1]["week_start_date"]) if not partial_df.empty else None,
        "total_complete_weeks": int(len(comp_df)),
        "latest_complete_metrics": {k: (None if pd.isna(v) else (bool(v) if isinstance(v, (bool, np.bool_)) else v)) for k, v in latest.to_dict().items()},
        "top_apps_week": top_apps_json,
        "macro_categories": macro_json,
    }
    SNAPSHOT_JSON_PATH.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    return text, snapshot


def load_last_state() -> Dict[str, str]:
    if not STATE_PATH.exists():
        return {}
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_last_state(latest_complete_week: str) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    state = {"last_notified_complete_week": latest_complete_week}
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def detect_new_complete_week(wide_df: pd.DataFrame) -> Tuple[bool, str]:
    comp_df = wide_df[~wide_df["is_partial_week"].astype(bool)].sort_values("week_start_date")
    if comp_df.empty:
        return False, ""
    latest_complete_week = str(comp_df["week_start_date"].iloc[-1])
    old = load_last_state()
    changed = bool(latest_complete_week) and latest_complete_week != old.get("last_notified_complete_week", "")
    return changed, latest_complete_week


def send_telegram_briefing(
    wide_df: pd.DataFrame,
    apps_df: pd.DataFrame,
    tasks_df: pd.DataFrame,
    snapshot_date: str,
    week_changed: bool,
    force_notify: bool = False,
) -> None:
    token = (os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
    chat_id = (os.getenv("TELEGRAM_CHAT_ID") or "").strip()
    if not token or not chat_id:
        print("[Telegram] TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID not set; skipping.")
        return

    # IMPORTANT: Do NOT force-send on workflow_dispatch (Apps Script triggers daily via workflow_dispatch).
    if not (week_changed or force_notify):
        print("[Telegram] No new OpenRouter complete week since last notification; skipping.")
        return

    comp_df = wide_df[~wide_df["is_partial_week"].astype(bool)].sort_values("week_start_date")
    if comp_df.empty:
        return
    latest = comp_df.iloc[-1]
    first = comp_df.iloc[0]
    latest_week = str(latest["week_start_date"])
    first_t = _to_float(first["total_tokens_t"]) or 0.0
    last_t = _to_float(latest["total_tokens_t"]) or 0.0
    mult_str = f" · 52주 <b>{last_t / first_t:.1f}배</b>" if first_t > 0 else ""
    wow_str = _fmt_pct(latest["total_tokens_wow_pct"], signed=True)
    tool_b = _to_float(latest["weekly_tool_calls_b"])
    tool_line = f"\n• 에이전트 툴콜: <b>{tool_b:.2f}B/주</b>" if tool_b is not None else ""

    tag = "🆕 신규 주간 마감" if week_changed else "📊 현황 확인"

    vendor_parts = []
    for label, ct, cs in (
        ("DeepSeek", "deepseek_t", "deepseek_share_pct"),
        ("OpenAI", "openai_t", "openai_share_pct"),
        ("Anthropic", "anthropic_t", "anthropic_share_pct"),
        ("Google", "google_t", "google_share_pct"),
    ):
        vt = _to_float(latest.get(ct))
        vs = _to_float(latest.get(cs))
        if vt is not None and vs is not None:
            vendor_parts.append(f"{label} <b>{vt:.1f}T</b>({vs:.1f}%)")

    w_apps = (
        apps_df[(apps_df["snapshot_date"] == snapshot_date) & (apps_df["window"] == "week")]
        .sort_values("total_tokens_t", ascending=False)
        .head(3)
    )
    apps_parts = [f"{r['app_title']} <b>{float(r['total_tokens_t']):.1f}T</b>" for _, r in w_apps.iterrows()]

    t_top = (
        tasks_df[(tasks_df["snapshot_date"] == snapshot_date) & tasks_df["spend_share_pct"].notna()]
        .sort_values("spend_share_pct", ascending=False)
        .head(3)
    )
    task_parts = [f"{r['category_label']} <b>{float(r['spend_share_pct']):.1f}%</b>" for _, r in t_top.iterrows()]

    lines = [
        f"🌐 <b>OpenRouter 글로벌 AI 토큰 브리핑 (마감주 {latest_week})</b> [{tag}]",
        f"<i>{REPORT_CREDIT}</i>\n",
        f"• 주간 총 토큰량: <b>{last_t:.1f}T</b> (WoW {wow_str}{mult_str}){tool_line}",
    ]
    if vendor_parts:
        lines.append("• 주요 벤더: " + " | ".join(vendor_parts))
    if apps_parts:
        lines.append("• 앱 Top 3 (7D): " + " · ".join(apps_parts))
    if task_parts:
        lines.append("• 업무 지출 Top 3 (30D): " + " · ".join(task_parts))

    text = "\n".join(lines)
    resp = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={"chat_id": chat_id, "text": text, "parse_mode": "HTML"},
        timeout=15,
    )
    if not resp.ok:
        print(f"[Telegram] sendMessage error {resp.status_code}: {resp.text}")
        resp.raise_for_status()

    if CHART_PATH.exists():
        with open(CHART_PATH, "rb") as img_f:
            p_resp = requests.post(
                f"https://api.telegram.org/bot{token}/sendPhoto",
                data={
                    "chat_id": chat_id,
                    "caption": f"📈 OpenRouter Global AI Usage & Agent Traffic ({latest_week})\n{REPORT_CREDIT}",
                },
                files={"photo": img_f},
                timeout=30,
            )
            if not p_resp.ok:
                print(f"[Telegram] sendPhoto error {p_resp.status_code}: {p_resp.text}")
                p_resp.raise_for_status()

    save_last_state(latest_week)
    print(f"[Telegram] Sent OpenRouter briefing & chart (complete_week={latest_week}).")


def main() -> None:
    parser = argparse.ArgumentParser(description="OpenRouter Global AI Token Usage & Agent Traffic Tracker")
    parser.add_argument(
        "--force-notify",
        action="store_true",
        help="Force Telegram briefing even if latest complete week is unchanged",
    )
    args = parser.parse_args()

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    snapshot_date = datetime.now(KST).strftime("%Y-%m-%d")

    raw = fetch_openrouter_data()
    wide_df, long_df = build_weekly_dataframes(raw)
    apps_df, tasks_df = build_apps_and_tasks_dataframes(raw, snapshot_date)

    print(f"[DB] Saved {len(wide_df)} rows x {len(wide_df.columns)} cols to {WEEKLY_CSV_PATH}")
    print(f"[DB] Saved {len(long_df)} rows x {len(long_df.columns)} cols to {AUTHOR_LONG_CSV_PATH}")
    print(f"[DB] Saved {len(apps_df)} rows x {len(apps_df.columns)} cols to {APPS_CSV_PATH}")
    print(f"[DB] Saved {len(tasks_df)} rows x {len(tasks_df.columns)} cols to {TASK_SPEND_CSV_PATH}")

    generate_dashboard_chart(wide_df, apps_df, tasks_df, snapshot_date)
    report, _ = generate_markdown_report(wide_df, long_df, apps_df, tasks_df, snapshot_date)
    print(report)

    week_changed, _ = detect_new_complete_week(wide_df)
    force_notify = bool(args.force_notify or os.getenv("ALWAYS_NOTIFY", "").lower() == "true")
    send_telegram_briefing(wide_df, apps_df, tasks_df, snapshot_date, week_changed, force_notify=force_notify)


if __name__ == "__main__":
    main()
