#!/usr/bin/env python3
"""
Daily DRAM & NAND Flash Price Tracker (DRAMeXchange Free Public Data)
- Scrapes free public spot & contract tables from https://www.dramexchange.com/
- Stacks daily snapshots into wide-format CSV (data/memory_prices_daily.csv) & JSON
- Computes DoD (1D) & WoW (7D) % changes
- Generates minimalist dark-mode trend chart (reports/memory_daily_trends.png)
- Generates Markdown briefing report (reports/memory_latest_report.md)
- Sends Telegram text + chart briefing if TELEGRAM_BOT_TOKEN & TELEGRAM_CHAT_ID are set
"""

import argparse
import json
import os
import re
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from bs4 import BeautifulSoup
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

CSV_PATH = DATA_DIR / "memory_prices_daily.csv"
JSON_PATH = DATA_DIR / "memory_prices_daily.json"
REF_CSV_PATH = DATA_DIR / "memory_reference_daily.csv"
REF_JSON_PATH = DATA_DIR / "memory_reference_daily.json"
CHART_PATH = REPORTS_DIR / "memory_daily_trends.png"

MEMORYINDEX_URL = "https://memoryindex.io/api/public/v1/prices"
MEMORYINDEX_REF_IDS = ["hbm3-24", "hbm3e-36", "hbm4-48", "ddr5-rdimm-64", "essd-30t"]

DRAMEXCHANGE_URL = "https://www.dramexchange.com/"
TRENDFORCE_DRAM_URL = "https://www.trendforce.com/price/dram/dram_contract"
TRENDFORCE_FLASH_URL = "https://www.trendforce.com/price/flash/flash_contract"

PRICE_SOURCES: List[Tuple[str, str]] = [
    ("TrendForce DRAM", TRENDFORCE_DRAM_URL),
    ("TrendForce NAND", TRENDFORCE_FLASH_URL),
    ("DRAMeXchange", DRAMEXCHANGE_URL),
]

AVG_HEADERS = {
    "session average",
    "session avg.",
    "session avg",
    "average",
    "avg.",
    "avg",
}
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

# Ordered columns for wide CSV stacking (mirrors DRAMeXchange spot & contract structure)
TRACKED_ITEMS: List[Tuple[str, List[str]]] = [
    ("DDR5 16Gb", ["DDR5 16Gb (2Gx8) 4800/5600", "DDR5 16Gb (2Gx8)"]),
    ("DDR4 16Gb", ["DDR4 16Gb (2Gx8) 3200"]),
    ("DDR4 8Gb", ["DDR4 8Gb (1Gx8) 3200"]),
    ("DDR4 8Gb eTT", ["DDR4 8Gb (1Gx8) eTT"]),
    ("DDR5 UDIMM 16GB", ["DDR5 UDIMM 16GB"]),
    ("DDR5 RDIMM 32GB", ["DDR5 RDIMM 32GB"]),
    ("DDR4 UDIMM 16GB", ["DDR4 UDIMM 16GB"]),
    ("GDDR6 8Gb", ["GDDR6 8Gb"]),
    ("SLC 2Gb", ["SLC 2Gb 256MBx8"]),
    ("MLC 64Gb", ["MLC 64Gb 8GBx8"]),
    ("MLC 32Gb", ["MLC 32Gb 4GBx8"]),
    ("512Gb TLC Wafer", ["512Gb TLC"]),
    ("256Gb TLC Wafer", ["256Gb TLC"]),
    ("DDR5 8GB Contract", ["DDR5 8GB SO-DIMM"]),
    ("DDR4 16GB Contract", ["DDR4 16GB SO-DIMM"]),
    ("NAND 128Gb MLC Contract", ["NAND 128Gb 16Gx8 MLC"]),
]

CHART_ITEMS = [
    "DDR5 16Gb",
    "DDR4 16Gb",
    "DDR5 RDIMM 32GB",
    "DDR5 UDIMM 16GB",
    "DDR4 8Gb",
    "MLC 64Gb",
]


def _parse_float(text: str) -> Optional[float]:
    cleaned = re.sub(r"[^0-9.\-]", "", (text or "").strip())
    if not cleaned or cleaned in ("-", "."):
        return None
    try:
        val = float(cleaned)
        return val if val > 0 else None
    except ValueError:
        return None


def _match_item_key(raw_name: str) -> Optional[str]:
    norm = " ".join((raw_name or "").split()).lower()
    # Skip eTT unless explicitly matched
    for key, patterns in TRACKED_ITEMS:
        for pat in patterns:
            pat_l = pat.lower()
            if pat_l in norm:
                if "ett" not in pat_l and "ett" in norm:
                    continue
                return key
    return None


def _parse_price_tables(html: str, extracted: Dict[str, float]) -> None:
    """Parse leaf HTML price tables into extracted dict using exact average header matching."""
    soup = BeautifulSoup(html, "html.parser")

    for table in soup.find_all("table"):
        # Skip non-leaf wrapper tables so outer layout tables never pollute avg_col_idx
        if table.find("table"):
            continue
        rows = table.find_all("tr")
        if not rows:
            continue

        avg_col_idx: Optional[int] = None
        for r in rows:
            cells = [c.get_text(" ", strip=True) for c in r.find_all(["th", "td"])]
            if not cells:
                continue

            cells_lower = [" ".join(c.lower().split()) for c in cells]
            if any(h in AVG_HEADERS for h in cells_lower):
                for idx, h in enumerate(cells_lower):
                    if h in AVG_HEADERS:
                        avg_col_idx = idx
                        break
                continue

            if len(cells) < 4:
                continue

            item_key = _match_item_key(cells[0])
            if not item_key or item_key in extracted:
                continue

            val: Optional[float] = None
            if avg_col_idx is not None and avg_col_idx < len(cells):
                val = _parse_float(cells[avg_col_idx])

            # Fallback heuristic by column count if header wasn't matched
            if val is None:
                if len(cells) >= 8:
                    val = _parse_float(cells[5])  # Spot Session Avg.
                elif len(cells) >= 4:
                    val = _parse_float(cells[3])  # Contract Avg.

            if val is not None:
                extracted[item_key] = round(val, 3)


def fetch_dramexchange_prices(timeout: int = 25) -> Dict[str, float]:
    """Parse free public spot and contract prices from TrendForce and DRAMeXchange."""
    extracted: Dict[str, float] = {}
    for source_name, url in PRICE_SOURCES:
        if len(extracted) == len(TRACKED_ITEMS):
            break
        try:
            resp = requests.get(url, headers=HEADERS, timeout=timeout)
            resp.raise_for_status()
            _parse_price_tables(resp.text, extracted)
        except Exception as exc:
            print(f"[{source_name}] warning: {exc}")

    if not extracted:
        raise RuntimeError("Failed to extract any memory prices from TrendForce/DRAMeXchange.")

    print(f"[DRAMeXchange/TrendForce] Extracted {len(extracted)}/{len(TRACKED_ITEMS)} memory price items.")
    return extracted


def upsert_memory_timeseries(today_str: str, prices: Dict[str, float]) -> pd.DataFrame:
    """Stack daily snapshot row into wide CSV/JSON sorted by date."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    cols = ["date"] + [k for k, _ in TRACKED_ITEMS]

    new_row: Dict[str, object] = {"date": today_str}
    for k, _ in TRACKED_ITEMS:
        new_row[k] = prices.get(k)

    new_df = pd.DataFrame([new_row], columns=cols)
    if CSV_PATH.exists():
        hist_df = pd.read_csv(CSV_PATH, encoding="utf-8-sig")
        hist_df.columns = [str(c).lstrip("\ufeff").strip() for c in hist_df.columns]
        hist_df = hist_df.loc[:, ~hist_df.columns.duplicated(keep="last")]
        for c in cols:
            if c not in hist_df.columns:
                hist_df[c] = None
        combined = pd.concat([hist_df[cols], new_df], ignore_index=True)
    else:
        combined = new_df

    combined = combined.loc[:, ~combined.columns.duplicated(keep="last")]

    combined["date"] = pd.to_datetime(combined["date"]).dt.strftime("%Y-%m-%d")
    combined = combined.drop_duplicates(subset=["date"], keep="last")
    combined = combined.sort_values("date").reset_index(drop=True)

    combined.to_csv(CSV_PATH, index=False, encoding="utf-8-sig")
    combined.to_json(JSON_PATH, orient="records", indent=2, force_ascii=False)
    return combined


def _calc_pct_change(df: pd.DataFrame, col: str, days_back: int) -> Optional[float]:
    sub = df[["date", col]].dropna()
    if len(sub) < 2:
        return None
    cur_date = pd.to_datetime(sub.iloc[-1]["date"])
    cur_val = float(sub.iloc[-1][col])

    if days_back == 1:
        prev_val = float(sub.iloc[-2][col])
    else:
        target = (cur_date - timedelta(days=days_back)).strftime("%Y-%m-%d")
        older = sub[sub["date"] <= target]
        if older.empty:
            return None
        prev_val = float(older.iloc[-1][col])

    if prev_val <= 0:
        return None
    return round(((cur_val - prev_val) / prev_val) * 100, 2)


def generate_memory_chart(df: pd.DataFrame, days: int = 2000) -> Path:
    """Render minimalist dark-mode 2x3 chart for key DRAM & NAND prices."""
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)

    bg_outer = "#0D1017"
    bg_panel = "#12161F"
    border_col = "#222834"
    grid_col = "#242B38"
    text_main = "#F1F5F9"
    text_muted = "#94A3B8"
    line_col = "#38BDF8"

    fig, axes = plt.subplots(2, 3, figsize=(14, 8.5), dpi=180)
    fig.patch.set_facecolor(bg_outer)
    cmap = LinearSegmentedColormap.from_list("sky_fade", [(0.22, 0.74, 0.97, 0.0), (0.22, 0.74, 0.97, 0.24)])

    recent = df.tail(days).copy()

    for ax, item in zip(axes.flatten(), CHART_ITEMS):
        ax.set_facecolor(bg_panel)
        for sp in ("top", "right"):
            ax.spines[sp].set_visible(False)
        for sp in ("left", "bottom"):
            ax.spines[sp].set_color(border_col)
            ax.spines[sp].set_linewidth(0.9)

        sub = recent[["date", item]].dropna() if item in recent.columns else pd.DataFrame()
        if not sub.empty:
            x_dt = pd.to_datetime(sub["date"])
            y_vals = sub[item].astype(float).values
            y_min, y_max = float(y_vals.min()), float(y_vals.max())
            pad = max((y_max - y_min) * 0.25, y_max * 0.03, 0.2)
            y_bot, y_top = max(0.0, y_min - pad), y_max + pad

            if len(x_dt) > 1:
                ax.plot(x_dt, y_vals, color=line_col, linewidth=1.9, zorder=3)
                z = np.linspace(0, 1, 100).reshape(-1, 1)
                x_num = mdates.date2num(x_dt)
                im = ax.imshow(
                    z,
                    aspect="auto",
                    cmap=cmap,
                    origin="lower",
                    extent=[x_num[0], x_num[-1], y_bot, y_top],
                    zorder=1,
                )
                poly = ax.fill_between(x_dt, y_bot, y_vals, facecolor="none", edgecolor="none", zorder=2)
                im.set_clip_path(poly.get_paths()[0], transform=ax.transData)
            else:
                ax.scatter(x_dt, y_vals, color=line_col, s=48, zorder=4)

            ax.set_ylim(y_bot, y_top)
            ax.xaxis.set_major_formatter(mdates.DateFormatter("%y-%m"))
            if len(x_dt) >= 12:
                ax.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=4, maxticks=6))
            else:
                ax.set_xticks(x_dt)
            ax.set_title(f"{item}  (${y_vals[-1]:,.2f})", loc="left", color=text_main, fontsize=11, fontweight="bold", pad=8)
        else:
            ax.set_title(f"{item}  (No data)", loc="left", color=text_muted, fontsize=11, pad=8)

        ax.yaxis.set_major_formatter("${x:,.2f}")
        ax.tick_params(colors=text_muted, labelsize=8.5)
        ax.grid(True, linestyle="--", alpha=0.55, color=grid_col, linewidth=0.7)

    fig.suptitle(
        "DRAM & NAND Flash Daily Spot Price Trend (USD, DRAMeXchange)",
        color=text_main,
        fontsize=14,
        fontweight="bold",
        x=0.03,
        ha="left",
        y=0.97,
    )
    fig.text(
        0.03,
        0.015,
        "Source: DRAMeXchange / TrendForce Public Spot & Contract Quotes · Auto-stacked daily",
        color=text_muted,
        fontsize=8.5,
    )
    plt.tight_layout(rect=[0.01, 0.035, 0.99, 0.94])
    add_chart_credit(fig, footer_y=0.015)
    plt.savefig(CHART_PATH, dpi=180, facecolor=bg_outer)
    plt.close(fig)
    print(f"[Chart] Saved memory trend chart to {CHART_PATH}")
    return CHART_PATH


def _fmt_pct(val: Optional[float]) -> str:
    if val is None:
        return "—"
    sign = "+" if val > 0 else ""
    return f"{sign}{val:.2f}%"


def fetch_memoryindex_reference(timeout: int = 15) -> List[Dict[str, Any]]:
    """Fetch 5 non-overlapping AI/enterprise reference items from MemoryIndex free slice (never fatal)."""
    try:
        resp = requests.get(MEMORYINDEX_URL, headers=HEADERS, timeout=timeout)
        resp.raise_for_status()
        payload = resp.json()
        by_id = {
            str(item.get("id")): item
            for item in payload.get("memory", [])
            if isinstance(item, dict) and item.get("id")
        }
        items: List[Dict[str, Any]] = []
        for ref_id in MEMORYINDEX_REF_IDS:
            raw = by_id.get(ref_id)
            if not raw:
                continue
            items.append(
                {
                    "id": ref_id,
                    "ticker": str(raw.get("ticker") or ref_id),
                    "name": str(raw.get("name") or ref_id),
                    "segment": str(raw.get("segment") or ""),
                    "unit": str(raw.get("unit") or ""),
                    "spot_usd": float(raw["spot_usd"]) if raw.get("spot_usd") is not None else None,
                    "basis": str(raw.get("basis") or ""),
                    "as_of": str(raw.get("as_of") or ""),
                    "source": str(raw.get("source") or ""),
                }
            )
        print(f"[MemoryIndex] Fetched {len(items)}/{len(MEMORYINDEX_REF_IDS)} reference items.")
        return items
    except Exception as exc:
        print(f"[MemoryIndex] warning (skipping reference block): {exc}")
        return []


def upsert_memory_reference(
    today_str: str, items: List[Dict[str, Any]]
) -> Tuple[pd.DataFrame, Dict[str, bool]]:
    """Stack daily reference items into separate CSV/JSON and detect as_of updates."""
    ref_cols = ["date", "id", "ticker", "name", "segment", "unit", "spot_usd", "basis", "as_of", "source"]
    existing = pd.DataFrame(columns=ref_cols)
    if REF_CSV_PATH.exists():
        try:
            existing = pd.read_csv(REF_CSV_PATH, encoding="utf-8-sig")
            existing["date"] = pd.to_datetime(existing["date"]).dt.strftime("%Y-%m-%d")
        except Exception as exc:
            print(f"[MemoryIndex] existing CSV read warning: {exc}")
            existing = pd.DataFrame(columns=ref_cols)

    if not items:
        return existing, {}

    updated_map: Dict[str, bool] = {}
    new_rows: List[Dict[str, Any]] = []
    prior_all = existing[existing["date"] < today_str] if not existing.empty else pd.DataFrame(columns=ref_cols)

    for item in items:
        ref_id = item["id"]
        cur_as_of = str(item.get("as_of") or "")
        is_updated = False
        if not prior_all.empty:
            prev_sub = prior_all[prior_all["id"] == ref_id].sort_values("date")
            if not prev_sub.empty:
                prev_as_of = str(prev_sub.iloc[-1].get("as_of") or "")
                if prev_as_of and cur_as_of and prev_as_of != cur_as_of:
                    is_updated = True
        updated_map[ref_id] = is_updated
        new_rows.append({"date": today_str, **item})

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    new_df = pd.DataFrame(new_rows, columns=ref_cols)
    frames = [f for f in (existing, new_df) if not f.empty]
    combined = pd.concat(frames, ignore_index=True)
    combined["date"] = pd.to_datetime(combined["date"]).dt.strftime("%Y-%m-%d")
    combined = combined.drop_duplicates(subset=["date", "id"], keep="last")
    combined = combined.sort_values(["date", "id"]).reset_index(drop=True)
    combined = combined[ref_cols]

    combined.to_csv(REF_CSV_PATH, index=False, encoding="utf-8-sig")
    combined.to_json(REF_JSON_PATH, orient="records", indent=2, force_ascii=False)
    return combined, updated_map


def _select_ref_rows(ref_df: Optional[pd.DataFrame], target_date: str) -> pd.DataFrame:
    if ref_df is None or ref_df.empty:
        return pd.DataFrame()
    sub = ref_df[ref_df["date"] == target_date]
    if sub.empty:
        latest_date = str(ref_df["date"].max())
        sub = ref_df[ref_df["date"] == latest_date]
    order_map = {k: i for i, k in enumerate(MEMORYINDEX_REF_IDS)}
    sub = sub.copy()
    sub["_order"] = sub["id"].map(lambda x: order_map.get(x, 999))
    return sub.sort_values("_order").drop(columns=["_order"])


def generate_markdown_report(
    df: pd.DataFrame,
    target_date: str,
    ref_df: Optional[pd.DataFrame] = None,
    ref_updated: Optional[Dict[str, bool]] = None,
) -> str:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    row = df[df["date"] == target_date].iloc[-1]

    lines = [
        f"# DRAM · NAND Flash 일일 가격 브리핑 ({target_date} KST)",
        "",
        f"*{REPORT_CREDIT}*",
        "",
        "단위: USD · 출처: [DRAMeXchange](https://www.dramexchange.com/) · [TrendForce](https://www.trendforce.com/price/dram/dram_contract) 무료 공개 시세",
        "",
        "| 품목 | 현재가 (USD) | 전일 대비 (1D) | 7일 대비 (7D) |",
        "| :--- | :---: | :---: | :---: |",
    ]

    for item, _ in TRACKED_ITEMS:
        val = row.get(item)
        val_str = f"${float(val):,.3f}" if pd.notna(val) else "—"
        d1 = _calc_pct_change(df, item, 1)
        d7 = _calc_pct_change(df, item, 7)
        lines.append(f"| **{item}** | {val_str} | {_fmt_pct(d1)} | {_fmt_pct(d7)} |")

    lines.extend(["", f"- **누적 일수:** {len(df)}일", f"- **생성 시각:** {datetime.now(KST).strftime('%Y-%m-%d %H:%M:%S KST')}"])

    ref_sub = _select_ref_rows(ref_df, target_date)
    if not ref_sub.empty:
        upd_map = ref_updated or {}
        lines.extend(
            [
                "",
                "## 📌 참고 지표: AI 메모리 추정치 (MemoryIndex · 비실시간/추정)",
                "",
                "※ 공개 거래시장이 없는 HBM·eSSD·64GB RDIMM의 보도/추정/파생 참고치이며 실시간 체결가가 아닙니다(`as_of` 기준일 변동 시 `🆕` 표시).",
                "",
                "| 품목 | 참고가 (USD) | 단위 | 구분 | 기준일 (`as_of`) | 비고 |",
                "| :--- | :---: | :---: | :---: | :---: | :--- |",
            ]
        )
        for _, rr in ref_sub.iterrows():
            price_str = f"${float(rr['spot_usd']):,.2f}" if pd.notna(rr.get("spot_usd")) else "—"
            note = "🆕 기준일 갱신" if upd_map.get(str(rr["id"])) else "—"
            lines.append(
                f"| **{rr['name']}** (`{rr['ticker']}`) | {price_str} | {rr['unit']} | {rr['basis']} | {rr['as_of']} | {note} |"
            )

    text = "\n".join(lines) + "\n"
    (REPORTS_DIR / f"memory_report_{target_date}.md").write_text(text, encoding="utf-8")
    (REPORTS_DIR / "memory_latest_report.md").write_text(text, encoding="utf-8")
    return text


def send_telegram_briefing(
    df: pd.DataFrame,
    target_date: str,
    ref_df: Optional[pd.DataFrame] = None,
    ref_updated: Optional[Dict[str, bool]] = None,
) -> None:
    token = (os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
    chat_id = (os.getenv("TELEGRAM_CHAT_ID") or "").strip()
    if not token or not chat_id:
        print("[Telegram] TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID not set; skipping.")
        return

    row = df[df["date"] == target_date].iloc[-1]
    msg_lines = [
        f"💾 <b>DRAM · NAND 일일 시세 브리핑 ({target_date})</b>",
        f"<i>{REPORT_CREDIT}</i>\n",
    ]
    for item in CHART_ITEMS + ["512Gb TLC Wafer", "DDR5 8GB Contract", "DDR4 16GB Contract", "NAND 128Gb MLC Contract"]:
        val = row.get(item)
        if pd.isna(val):
            continue
        d1 = _calc_pct_change(df, item, 1)
        msg_lines.append(f"• <b>{item}</b>: ${float(val):,.3f} (1D: {_fmt_pct(d1)})")

    ref_sub = _select_ref_rows(ref_df, target_date)
    if not ref_sub.empty:
        upd_map = ref_updated or {}
        msg_lines.extend(["", "📌 <b>참고: AI 메모리 추정치 (MemoryIndex)</b>"])
        for _, rr in ref_sub.iterrows():
            if pd.isna(rr.get("spot_usd")):
                continue
            badge = " 🆕" if upd_map.get(str(rr["id"])) else ""
            msg_lines.append(
                f"• <b>{rr['ticker']}</b>: ${float(rr['spot_usd']):,.2f} ({rr['basis']}, {rr['as_of']}){badge}"
            )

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
                data={"chat_id": chat_id, "caption": f"📈 DRAM & NAND 일별 가격 추이 ({target_date})\n{REPORT_CREDIT}"},
                files={"photo": img_f},
                timeout=30,
            )
            p_resp.raise_for_status()
    print("[Telegram] Memory briefing and chart sent successfully.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Daily DRAM & NAND Price Tracker")
    parser.add_argument("--seed-file", type=str, default=None, help="Optional JSON snapshot for offline testing")
    args = parser.parse_args()

    today_str = datetime.now(KST).strftime("%Y-%m-%d")
    ref_items: List[Dict[str, Any]] = []
    if args.seed_file:
        seed = json.loads(Path(args.seed_file).read_text(encoding="utf-8"))
        today_str = seed.get("date", today_str)
        prices = {k: v for k, v in seed.items() if k != "date"}
    else:
        prices = fetch_dramexchange_prices()
        ref_items = fetch_memoryindex_reference()

    df = upsert_memory_timeseries(today_str, prices)
    ref_df, ref_updated = upsert_memory_reference(today_str, ref_items)
    generate_memory_chart(df)
    report = generate_markdown_report(df, today_str, ref_df=ref_df, ref_updated=ref_updated)
    print(report)
    send_telegram_briefing(df, today_str, ref_df=ref_df, ref_updated=ref_updated)


if __name__ == "__main__":
    main()
