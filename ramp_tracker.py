#!/usr/bin/env python3
"""
Standalone Ramp AI Index Corporate Spend & Adoption Tracker (Prototype)
- Fetches free public embedded Next.js RSC datasets directly from:
  https://ramp.com/data/ai-index
  (Zero auth, no API key required, 41+ monthly rows starting 2023-07-01)
- Extracts & normalizes:
  1. Overall corporate AI adoption rate (%) & MoM/YoY (pp)
  2. AI share of total payment volume (TPV %) — overall & by NAICS sector
  3. AI spend per employee / month (PEPM, USD) — overall, top 10%, top 1%,
     financing cohorts (VC-backed, PE-backed, Other), and curated sectors
  4. Vendor adoption race (OpenAI, Anthropic, xAI, Mistral AI, DeepSeek)
  5. Business size adoption (Micro-SMB, SMB, Mid-Market, Enterprise)
- Writes structured DB files:
  - data/ramp_ai_monthly_core.csv
  - data/ramp_ai_sector_monthly.csv
  - data/ramp_ai_snapshot.json
- Generates minimalist dark-mode 2x2 dashboard:
  - reports/ramp_ai_spend_dashboard.png
- Generates Markdown briefing report:
  - reports/ramp_ai_latest_report.md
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
from bs4 import BeautifulSoup

from report_branding import REPORT_CREDIT

KST = timezone(timedelta(hours=9))
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
REPORTS_DIR = BASE_DIR / "reports"

RAMP_AI_INDEX_URL = "https://ramp.com/data/ai-index"
CORE_CSV_PATH = DATA_DIR / "ramp_ai_monthly_core.csv"
SECTOR_CSV_PATH = DATA_DIR / "ramp_ai_sector_monthly.csv"
STATE_CSV_PATH = DATA_DIR / "ramp_ai_state_monthly.csv"
PEPM_CURATED_CSV_PATH = DATA_DIR / "ramp_ai_pepm_curated.csv"
WEEKLY_TOKENOMICS_CSV_PATH = DATA_DIR / "ramp_ai_weekly_tokenomics.csv"
SNAPSHOT_JSON_PATH = DATA_DIR / "ramp_ai_snapshot.json"
STATE_PATH = DATA_DIR / "ramp_last_state.json"
CHART_PATH = REPORTS_DIR / "ramp_ai_spend_dashboard.png"
WEEKLY_CHART_PATH = REPORTS_DIR / "ramp_ai_weekly_tokenomics.png"
REPORT_PATH = REPORTS_DIR / "ramp_ai_latest_report.md"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

# Canonical mapping across adoptionIndustry, spendShareData.sector, and spendPerEmployeeCurated
SECTOR_CANONICAL_MAP: Dict[str, str] = {
    "Accommodation & Food": "Accommodation and Food Services",
    "Accommodation and Food Services": "Accommodation and Food Services",
    "Accommodation & Food Services": "Accommodation and Food Services",
    "Finance & Insurance": "Finance and Insurance",
    "Finance and Insurance": "Finance and Insurance",
    "Healthcare": "Health Care and Social Assistance",
    "Health Care & Social Assistance": "Health Care and Social Assistance",
    "Health Care and Social Assistance": "Health Care and Social Assistance",
    "Admin & Support": "Administrative and Support and Waste Management and Remediation Services",
    "Administrative & Support": "Administrative and Support and Waste Management and Remediation Services",
    "Administrative and Support": "Administrative and Support and Waste Management and Remediation Services",
    "Administrative and Support and Waste Management and Remediation Services": "Administrative and Support and Waste Management and Remediation Services",
    "Professional, Scientific & Technical Services": "Professional, Scientific, and Technical Services",
    "Professional, Scientific, and Technical Services": "Professional, Scientific, and Technical Services",
    "Arts, Entertainment & Recreation": "Arts, Entertainment, and Recreation",
    "Arts, Entertainment, and Recreation": "Arts, Entertainment, and Recreation",
    "Transportation & Warehousing": "Transportation and Warehousing",
    "Transportation and Warehousing": "Transportation and Warehousing",
    "Real Estate & Rental": "Real Estate and Rental and Leasing",
    "Real Estate and Rental and Leasing": "Real Estate and Rental and Leasing",
    "Agriculture, Forestry, Fishing & Hunting": "Agriculture, Forestry, Fishing and Hunting",
    "Agriculture, Forestry, Fishing and Hunting": "Agriculture, Forestry, Fishing and Hunting",
    "Mining, Quarrying & Oil/Gas": "Mining, Quarrying, and Oil and Gas Extraction",
    "Mining, Quarrying, and Oil and Gas Extraction": "Mining, Quarrying, and Oil and Gas Extraction",
    "Other Services": "Other Services (except Public Administration)",
    "Other Services (except Public Administration)": "Other Services (except Public Administration)",
}

SECTOR_SHORT_LABELS: Dict[str, str] = {
    "Information": "Information",
    "Professional, Scientific, and Technical Services": "Prof., Sci. & Tech",
    "Administrative and Support and Waste Management and Remediation Services": "Admin & Support",
    "Management of Companies and Enterprises": "Corp. Management",
    "Real Estate and Rental and Leasing": "Real Estate",
    "Manufacturing": "Manufacturing",
    "Finance and Insurance": "Finance & Insurance",
    "Health Care and Social Assistance": "Healthcare",
    "Accommodation and Food Services": "Accommodation & Food",
    "Arts, Entertainment, and Recreation": "Arts & Entertainment",
    "Transportation and Warehousing": "Transportation",
    "Retail Trade": "Retail Trade",
    "Wholesale Trade": "Wholesale Trade",
    "Construction": "Construction",
    "Educational Services": "Education",
    "Utilities": "Utilities",
    "Other Services (except Public Administration)": "Other Services",
    "Public Administration": "Public Admin",
    "Agriculture, Forestry, Fishing and Hunting": "Agriculture",
    "Mining, Quarrying, and Oil and Gas Extraction": "Mining & Energy",
}

VENDOR_COL_MAP = {
    "OpenAI": "vendor_openai_pct",
    "Anthropic": "vendor_anthropic_pct",
    "xAI": "vendor_xai_pct",
    "Mistral AI": "vendor_mistral_pct",
    "DeepSeek": "vendor_deepseek_pct",
}

SIZE_COL_MAP = {
    "1. Micro-SMB (MIC)": "size_micro_smb_pct",
    "2. SMB": "size_smb_pct",
    "3. Mid-Market (MM)": "size_mid_market_pct",
    "4. Enterprise (ENT)": "size_enterprise_pct",
}

FINANCING_COL_MAP = {
    "VC-backed": "pepm_vc_backed_usd",
    "PE-backed": "pepm_pe_backed_usd",
    "Other": "pepm_other_usd",
}


def _to_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, str):
        s = val.strip()
        if not s or s == "$undefined" or s.lower() in ("nan", "null", "none"):
            return None
        try:
            num = float(s)
        except ValueError:
            return None
    else:
        try:
            num = float(val)
        except (TypeError, ValueError):
            return None
    return num if np.isfinite(num) else None


def _canon_sector(name: Any) -> str:
    s = " ".join(str(name or "").split()).strip()
    if s in SECTOR_CANONICAL_MAP:
        return SECTOR_CANONICAL_MAP[s]
    # Light fallback normalization for minor "&" vs "and" variations
    s_norm = s.replace(" & ", " and ")
    return SECTOR_CANONICAL_MAP.get(s_norm, s)


def _short_sector(name: str) -> str:
    return SECTOR_SHORT_LABELS.get(name, name if len(name) <= 22 else name[:20] + "…")


def _extract_rsc_json_value(unescaped_text: str, key: str, expected_prefix: str) -> Any:
    """Locate `"<key>":<prefix>` inside Next.js RSC payload and raw_decode it."""
    decoder = json.JSONDecoder()
    pattern = re.compile(rf'"{re.escape(key)}":\s*{re.escape(expected_prefix)}')
    for match in pattern.finditer(unescaped_text):
        start_idx = match.end() - len(expected_prefix)
        try:
            obj, _ = decoder.raw_decode(unescaped_text, start_idx)
            if obj:
                return obj
        except json.JSONDecodeError:
            continue
    return None


def _parse_metric_number(raw: str) -> Optional[float]:
    s = (raw or "").strip().replace(",", "")
    s = s.replace("$", "").replace("%", "").replace("pts", "").replace("pt", "").replace("+", "").strip()
    if (raw or "").strip().startswith("-"):
        # preserve leading negative sign cleanly if stripped above
        if not s.startswith("-"):
            s = "-" + s
    return _to_float(s)


def _parse_week_header_date(header_text: str) -> Optional[str]:
    m = re.search(r"week\s+ending\s+(.+)$", header_text or "", re.I)
    if not m:
        return None
    dt = pd.to_datetime(m.group(1).strip(), errors="coerce")
    if pd.isna(dt):
        return None
    return dt.strftime("%Y-%m-%d")


def _parse_weekly_tokenomics(raw_html: str) -> Dict[str, Any]:
    """Parse Ramp AI Index's free weekly Tokenomics HTML table + summary MoM %."""
    soup = BeautifulSoup(raw_html, "html.parser")
    target_table = None
    header_cells: List[str] = []

    for tbl in soup.find_all("table"):
        first_tr = tbl.find("tr")
        if not first_tr:
            continue
        hdr = [c.get_text(" ", strip=True) for c in first_tr.find_all(["th", "td"])]
        if len(hdr) >= 4 and "week ending" in " ".join(hdr).lower():
            target_table = tbl
            header_cells = hdr
            break

    if target_table is None:
        return {
            "week_ending_date": None,
            "prev_week_date": None,
            "week_label": None,
            "prev_week_label": None,
            "total_token_spend_mom_pct": None,
            "rows": [],
        }

    week_label = header_cells[1]
    prev_label = header_cells[2]
    week_ending_date = _parse_week_header_date(week_label)
    prev_week_date = _parse_week_header_date(prev_label)

    # Extract summary sentence: "Total token spending rose 0.6% compared with the same week last month."
    page_text = " ".join(soup.get_text(" ", strip=True).split())
    total_mom_pct: Optional[float] = None
    m_tot = re.search(
        r"total\s+token\s+spending\s+(rose|fell|increased|decreased)\s+([\d.]+)\s*%",
        page_text,
        re.I,
    )
    if m_tot:
        direction = m_tot.group(1).lower()
        val = float(m_tot.group(2))
        total_mom_pct = -val if direction in ("fell", "decreased") else val

    rows: List[Dict[str, Any]] = []
    for tr in target_table.find_all("tr")[1:]:
        cells = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
        if len(cells) < 4:
            continue
        metric, cur_raw, prev_raw, chg_raw = cells[0], cells[1], cells[2], cells[3]
        ml = metric.lower()
        if ml.startswith("share of token spend:"):
            category = "token_spend_share_pct"
            unit = "%"
        elif ml.startswith("share of token volume:"):
            category = "token_volume_share_pct"
            unit = "%"
        elif ml.startswith("blended price per million tokens:"):
            category = "token_price_usd_per_1m"
            unit = "USD/1M tokens"
        else:
            category = "other"
            unit = "%" if "%" in cur_raw else ("USD" if "$" in cur_raw else "")

        entity = metric.split(":", 1)[1].strip() if ":" in metric else metric.strip()
        rows.append(
            {
                "week_ending_date": week_ending_date,
                "prev_week_date": prev_week_date,
                "category": category,
                "entity": entity,
                "metric": metric,
                "unit": unit,
                "current_value": _parse_metric_number(cur_raw),
                "prev_value": _parse_metric_number(prev_raw),
                "change_value": _parse_metric_number(chg_raw),
                "change_raw": chg_raw,
                "total_token_spend_mom_pct": total_mom_pct,
            }
        )

    return {
        "week_ending_date": week_ending_date,
        "prev_week_date": prev_week_date,
        "week_label": week_label,
        "prev_week_label": prev_label,
        "total_token_spend_mom_pct": total_mom_pct,
        "rows": rows,
    }


def fetch_ramp_ai_datasets(timeout: int = 25) -> Dict[str, Any]:
    """Fetch and decode embedded public datasets + weekly Tokenomics HTML from ramp.com/data/ai-index."""
    resp = requests.get(RAMP_AI_INDEX_URL, headers=HEADERS, timeout=timeout)
    resp.raise_for_status()
    txt = resp.text.replace('\\"', '"')

    datasets: Dict[str, Any] = {
        "adoptionOverall": _extract_rsc_json_value(txt, "adoptionOverall", "[{"),
        "adoptionVendor": _extract_rsc_json_value(txt, "adoptionVendor", "[{"),
        "adoptionSize": _extract_rsc_json_value(txt, "adoptionSize", "[{"),
        "adoptionIndustry": _extract_rsc_json_value(txt, "adoptionIndustry", "[{"),
        "adoptionState": _extract_rsc_json_value(txt, "adoptionState", "[{"),
        "spendPerEmployee": _extract_rsc_json_value(txt, "spendPerEmployee", "[{"),
        "spendPerEmployeeCurated": _extract_rsc_json_value(txt, "spendPerEmployeeCurated", "[{"),
        "spendShareData": _extract_rsc_json_value(txt, "spendShareData", "{"),
        "weeklyTokenomics": _parse_weekly_tokenomics(resp.text),
    }

    required = ["adoptionOverall", "adoptionVendor", "spendPerEmployee", "spendShareData"]
    missing = [k for k in required if not datasets.get(k)]
    if missing:
        raise RuntimeError(f"Failed to extract required Ramp AI Index datasets: {missing}")

    ss = datasets["spendShareData"]
    if not isinstance(ss, dict) or not ss.get("overall") or not ss.get("sector"):
        raise RuntimeError("spendShareData missing 'overall' or 'sector' arrays.")

    wt = datasets["weeklyTokenomics"]
    print(
        "[RampAI] Extracted datasets: "
        f"overall={len(datasets['adoptionOverall'])}, "
        f"vendor={len(datasets['adoptionVendor'])}, "
        f"size={len(datasets['adoptionSize'] or [])}, "
        f"industry={len(datasets['adoptionIndustry'] or [])}, "
        f"state={len(datasets['adoptionState'] or [])}, "
        f"pepm={len(datasets['spendPerEmployee'])}, "
        f"pepm_curated={len(datasets['spendPerEmployeeCurated'] or [])}, "
        f"tpv_overall={len(ss['overall'])}, "
        f"tpv_sector={len(ss['sector'])}, "
        f"weekly_tokenomics={len(wt['rows'])} (week={wt['week_ending_date']})"
    )
    return datasets


def build_core_dataframe(datasets: Dict[str, Any]) -> pd.DataFrame:
    """Build normalized monthly core dataframe (2023-07-01 to latest)."""
    rows: Dict[str, Dict[str, Any]] = {}

    def ensure_row(dt: str) -> Dict[str, Any]:
        if dt not in rows:
            rows[dt] = {"date_month": dt}
        return rows[dt]

    for item in datasets["adoptionOverall"]:
        dt = str(item.get("date_month") or "").strip()
        if not dt:
            continue
        r = ensure_row(dt)
        r["overall_adoption_pct"] = _to_float(item.get("adoption_rate_pct"))
        r["overall_adoption_mom_pp"] = _to_float(item.get("mom_change_pp"))
        r["overall_adoption_yoy_pp"] = _to_float(item.get("yoy_change_pp"))

    for item in datasets["spendShareData"]["overall"]:
        dt = str(item.get("my_date") or item.get("date_month") or "").strip()
        if not dt:
            continue
        v = _to_float(item.get("ai_share_of_tpv"))
        ensure_row(dt)["ai_share_of_tpv_pct"] = round(v * 100.0, 4) if v is not None else None

    for item in datasets["spendPerEmployee"]:
        dt = str(item.get("date_month") or "").strip()
        if not dt:
            continue
        r = ensure_row(dt)
        r["median_pepm_usd"] = _to_float(item.get("median_pepm"))
        r["top10_pepm_usd"] = _to_float(item.get("top_10_percent_median_pepm"))
        r["top1_pepm_usd"] = _to_float(item.get("top_1_percent_median_pepm"))

    for item in datasets.get("spendPerEmployeeCurated") or []:
        if item.get("dimension_type") != "company_financing_status":
            continue
        dt = str(item.get("date_month") or "").strip()
        label = str(item.get("dimension_label") or item.get("dimension_value") or "").strip()
        col = FINANCING_COL_MAP.get(label)
        if dt and col:
            ensure_row(dt)[col] = _to_float(item.get("median_pepm"))

    for item in datasets["adoptionVendor"]:
        dt = str(item.get("date_month") or "").strip()
        vendor = str(item.get("vendor") or "").strip()
        col = VENDOR_COL_MAP.get(vendor)
        if dt and col:
            ensure_row(dt)[col] = _to_float(item.get("adoption_rate_pct"))

    for item in datasets.get("adoptionSize") or []:
        dt = str(item.get("date_month") or "").strip()
        sz = str(item.get("business_size") or "").strip()
        col = SIZE_COL_MAP.get(sz)
        if dt and col:
            ensure_row(dt)[col] = _to_float(item.get("adoption_rate_pct"))

    core_cols = [
        "date_month",
        "overall_adoption_pct",
        "overall_adoption_mom_pp",
        "overall_adoption_yoy_pp",
        "ai_share_of_tpv_pct",
        "ai_share_of_tpv_mom_pp",
        "median_pepm_usd",
        "top10_pepm_usd",
        "top1_pepm_usd",
        "pepm_vc_backed_usd",
        "pepm_pe_backed_usd",
        "pepm_other_usd",
        "vendor_openai_pct",
        "vendor_anthropic_pct",
        "vendor_xai_pct",
        "vendor_mistral_pct",
        "vendor_deepseek_pct",
        "size_micro_smb_pct",
        "size_smb_pct",
        "size_mid_market_pct",
        "size_enterprise_pct",
    ]

    df = pd.DataFrame(list(rows.values())).sort_values("date_month").reset_index(drop=True)
    if "ai_share_of_tpv_pct" in df.columns:
        df["ai_share_of_tpv_mom_pp"] = df["ai_share_of_tpv_pct"].diff()
    else:
        df["ai_share_of_tpv_mom_pp"] = np.nan

    for col in core_cols:
        if col not in df.columns:
            df[col] = np.nan
    df = df[core_cols]

    # Clean rounding for CSV readability while retaining meaningful precision
    for col in core_cols[1:]:
        if col.endswith("_pct") or col.endswith("_pp"):
            df[col] = pd.to_numeric(df[col], errors="coerce").round(3)
        elif col.endswith("_usd"):
            df[col] = pd.to_numeric(df[col], errors="coerce").round(2)

    return df


def build_sector_dataframe(datasets: Dict[str, Any]) -> pd.DataFrame:
    """Outer-merge adoptionIndustry, spendShareData.sector, and curated sector PEPM."""
    ind_rows = []
    for item in datasets.get("adoptionIndustry") or []:
        dt = str(item.get("date_month") or "").strip()
        sec = _canon_sector(item.get("naics_sector"))
        if dt and sec:
            ind_rows.append(
                {
                    "date_month": dt,
                    "naics_sector": sec,
                    "adoption_rate_pct": _to_float(item.get("adoption_rate_pct")),
                    "adoption_mom_pp": _to_float(item.get("mom_change_pp")),
                }
            )
    ind_df = pd.DataFrame(ind_rows)
    if not ind_df.empty:
        ind_df = ind_df.drop_duplicates(subset=["date_month", "naics_sector"], keep="last")

    tpv_rows = []
    for item in datasets["spendShareData"]["sector"]:
        dt = str(item.get("my_date") or item.get("date_month") or "").strip()
        sec = _canon_sector(item.get("naics_sector"))
        val = _to_float(item.get("ai_share_of_tpv"))
        if dt and sec:
            tpv_rows.append(
                {
                    "date_month": dt,
                    "naics_sector": sec,
                    "ai_share_of_tpv_pct": val * 100.0 if val is not None else np.nan,
                }
            )
    tpv_df = pd.DataFrame(tpv_rows)
    if not tpv_df.empty:
        tpv_df = tpv_df.drop_duplicates(subset=["date_month", "naics_sector"], keep="last")

    pepm_rows = []
    for item in datasets.get("spendPerEmployeeCurated") or []:
        if item.get("dimension_type") != "naics_sector":
            continue
        dt = str(item.get("date_month") or "").strip()
        sec = _canon_sector(item.get("dimension_label") or item.get("dimension_value"))
        if dt and sec:
            pepm_rows.append(
                {
                    "date_month": dt,
                    "naics_sector": sec,
                    "median_pepm_usd": _to_float(item.get("median_pepm")),
                }
            )
    pepm_df = pd.DataFrame(pepm_rows)
    if not pepm_df.empty:
        pepm_df = pepm_df.drop_duplicates(subset=["date_month", "naics_sector"], keep="last")

    if not ind_df.empty and not tpv_df.empty:
        merged = pd.merge(ind_df, tpv_df, on=["date_month", "naics_sector"], how="outer")
    elif not ind_df.empty:
        merged = ind_df.copy()
        merged["ai_share_of_tpv_pct"] = np.nan
    else:
        merged = tpv_df.copy()
        merged["adoption_rate_pct"] = np.nan
        merged["adoption_mom_pp"] = np.nan

    if not pepm_df.empty:
        merged = pd.merge(merged, pepm_df, on=["date_month", "naics_sector"], how="outer")
    else:
        merged["median_pepm_usd"] = np.nan

    merged = (
        merged[
            [
                "date_month",
                "naics_sector",
                "adoption_rate_pct",
                "adoption_mom_pp",
                "ai_share_of_tpv_pct",
                "median_pepm_usd",
            ]
        ]
        .sort_values(["date_month", "naics_sector"])
        .reset_index(drop=True)
    )
    for col in ("adoption_rate_pct", "adoption_mom_pp", "ai_share_of_tpv_pct"):
        merged[col] = pd.to_numeric(merged[col], errors="coerce").round(3)
    merged["median_pepm_usd"] = pd.to_numeric(merged["median_pepm_usd"], errors="coerce").round(2)
    return merged


def build_state_dataframe(datasets: Dict[str, Any]) -> pd.DataFrame:
    """Build monthly state-level AI adoption rate dataframe."""
    rows = []
    for item in datasets.get("adoptionState") or []:
        dt = str(item.get("date_month") or "").strip()
        sc = str(item.get("state_code") or "").strip().upper()
        if dt and sc:
            rows.append(
                {
                    "date_month": dt,
                    "state_code": sc,
                    "adoption_rate_pct": _to_float(item.get("adoption_rate_pct")),
                }
            )
    if not rows:
        return pd.DataFrame(columns=["date_month", "state_code", "adoption_rate_pct"])
    df = pd.DataFrame(rows).drop_duplicates(subset=["date_month", "state_code"], keep="last")
    df["adoption_rate_pct"] = pd.to_numeric(df["adoption_rate_pct"], errors="coerce").round(3)
    return df.sort_values(["date_month", "state_code"]).reset_index(drop=True)


def build_pepm_curated_dataframe(datasets: Dict[str, Any]) -> pd.DataFrame:
    """Build curated PEPM breakdown dataframe (financing, FTE segment, sector, state)."""
    rows = []
    for item in datasets.get("spendPerEmployeeCurated") or []:
        dt = str(item.get("date_month") or "").strip()
        dtype = str(item.get("dimension_type") or "").strip()
        dval = str(item.get("dimension_value") or "").strip()
        dlbl = str(item.get("dimension_label") or dval).strip()
        if dtype == "naics_sector":
            dlbl = _canon_sector(dlbl)
        if dt and dtype and dlbl:
            rows.append(
                {
                    "date_month": dt,
                    "dimension_type": dtype,
                    "dimension_value": dval,
                    "dimension_label": dlbl,
                    "median_pepm_usd": _to_float(item.get("median_pepm")),
                }
            )
    if not rows:
        return pd.DataFrame(
            columns=["date_month", "dimension_type", "dimension_value", "dimension_label", "median_pepm_usd"]
        )
    df = pd.DataFrame(rows).drop_duplicates(
        subset=["date_month", "dimension_type", "dimension_label"], keep="last"
    )
    df["median_pepm_usd"] = pd.to_numeric(df["median_pepm_usd"], errors="coerce").round(2)
    return df.sort_values(["date_month", "dimension_type", "dimension_label"]).reset_index(drop=True)


def upsert_weekly_tokenomics(datasets: Dict[str, Any]) -> pd.DataFrame:
    """Stack latest weekly Tokenomics snapshot into CSV keyed by (week_ending_date, metric)."""
    wt = datasets.get("weeklyTokenomics") or {}
    cols = [
        "week_ending_date",
        "prev_week_date",
        "category",
        "entity",
        "metric",
        "unit",
        "current_value",
        "prev_value",
        "change_value",
        "change_raw",
        "total_token_spend_mom_pct",
    ]
    new_df = pd.DataFrame(wt.get("rows") or [], columns=cols)
    if WEEKLY_TOKENOMICS_CSV_PATH.exists():
        old_df = pd.read_csv(WEEKLY_TOKENOMICS_CSV_PATH, encoding="utf-8-sig")
        combined = pd.concat([old_df, new_df], ignore_index=True) if not new_df.empty else old_df
    else:
        combined = new_df

    if combined.empty:
        return pd.DataFrame(columns=cols)

    combined = (
        combined.drop_duplicates(subset=["week_ending_date", "metric"], keep="last")
        .sort_values(["week_ending_date", "category", "metric"])
        .reset_index(drop=True)
    )
    for c in ("current_value", "prev_value", "change_value", "total_token_spend_mom_pct"):
        combined[c] = pd.to_numeric(combined[c], errors="coerce").round(3)
    combined = combined[cols]
    combined.to_csv(WEEKLY_TOKENOMICS_CSV_PATH, index=False, encoding="utf-8-sig")
    return combined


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
    """Apply footer credit + one subtle watermark per primary panel (avoids twin-axis doubling)."""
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


def _fmt_pp(val: Any) -> str:
    if val is None or pd.isna(val):
        return "—"
    v = round(float(val), 1)
    if v == 0.0:
        return "0.0pp"
    sign = "+" if v > 0 else ""
    return f"{sign}{v:.1f}pp"


def generate_dashboard_chart(core_df: pd.DataFrame, sector_df: pd.DataFrame) -> Path:
    """Render minimalist dark-mode 2x2 Ramp AI corporate spend & adoption dashboard."""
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
    slate = "#94A3B8"

    fig, axes = plt.subplots(2, 2, figsize=(15.5, 9.2), dpi=180)
    fig.patch.set_facecolor(bg_outer)
    ax1, ax2 = axes[0]
    ax3, ax4 = axes[1]

    x_dt = pd.to_datetime(core_df["date_month"])
    latest = core_df.iloc[-1]
    latest_month = str(latest["date_month"])
    latest_ym = latest_month[:7]

    # ── Panel 1 (Top-Left): AI Share of TPV (%) & Overall Adoption (%) ─────────
    _style_axis(ax1, bg_panel, border_col, grid_col, text_muted)
    ax1_r = ax1.twinx()
    _style_twin_axis(ax1_r, border_col, orange)

    tpv = pd.to_numeric(core_df["ai_share_of_tpv_pct"], errors="coerce")
    adopt = pd.to_numeric(core_df["overall_adoption_pct"], errors="coerce")

    (h1_l,) = ax1.plot(
        x_dt,
        tpv,
        color=cyan,
        linewidth=2.3,
        label=f"AI Share of TPV ({tpv.dropna().iloc[-1]:.2f}%)",
        zorder=4,
    )
    ax1.fill_between(x_dt, 0, tpv, color=cyan, alpha=0.10, zorder=2)

    (h1_r,) = ax1_r.plot(
        x_dt,
        adopt,
        color=orange,
        linewidth=2.0,
        linestyle="--",
        label=f"Overall Adoption ({adopt.dropna().iloc[-1]:.1f}%)",
        zorder=3,
    )

    tpv_max = float(tpv.max()) if tpv.notna().any() else 6.0
    adopt_min = float(adopt.min()) if adopt.notna().any() else 0.0
    adopt_max = float(adopt.max()) if adopt.notna().any() else 60.0
    ax1.set_ylim(0, tpv_max * 1.38)
    ax1_r.set_ylim(max(0.0, adopt_min - 8.0), adopt_max * 1.24)
    ax1.yaxis.set_major_formatter(mticker.FormatStrFormatter("%.1f%%"))
    ax1_r.yaxis.set_major_formatter(mticker.FormatStrFormatter("%.0f%%"))
    ax1.tick_params(axis="y", colors=cyan, labelsize=8.8)
    ax1.set_ylabel("AI Share of TPV (%)", color=cyan, fontsize=8.8, labelpad=4)
    ax1_r.set_ylabel("Adoption Rate (%)", color=orange, fontsize=8.8, labelpad=6)
    ax1.xaxis.set_major_formatter(mdates.DateFormatter("%y-%m"))
    ax1.xaxis.set_major_locator(mdates.MonthLocator(interval=6))
    ax1.legend(
        handles=[h1_l, h1_r],
        loc="upper left",
        frameon=True,
        facecolor="#161B26",
        edgecolor=border_col,
        labelcolor=text_main,
        fontsize=8.8,
    )
    ax1.set_title(
        "Corporate AI Spend Share (TPV %) & Adoption Rate (%)",
        loc="left",
        color=text_main,
        fontsize=11.3,
        fontweight="bold",
        pad=10,
        parse_math=False,
    )

    # ── Panel 2 (Top-Right): AI Spend per Employee / Month (PEPM, USD) ─────────
    _style_axis(ax2, bg_panel, border_col, grid_col, text_muted)
    ax2_r = ax2.twinx()
    _style_twin_axis(ax2_r, border_col, orange)

    vc_pepm = pd.to_numeric(core_df["pepm_vc_backed_usd"], errors="coerce")
    all_pepm = pd.to_numeric(core_df["median_pepm_usd"], errors="coerce")
    pe_pepm = pd.to_numeric(core_df["pepm_pe_backed_usd"], errors="coerce")
    top10_pepm = pd.to_numeric(core_df["top10_pepm_usd"], errors="coerce")
    top1_latest = _to_float(latest.get("top1_pepm_usd"))

    (h2_vc,) = ax2.plot(
        x_dt,
        vc_pepm,
        color=emerald,
        linewidth=2.1,
        label=f"VC-Backed Median (${vc_pepm.dropna().iloc[-1]:,.0f})",
        zorder=4,
    )
    (h2_all,) = ax2.plot(
        x_dt,
        all_pepm,
        color=cyan,
        linewidth=2.0,
        label=f"All Adopters Median (${all_pepm.dropna().iloc[-1]:,.1f})",
        zorder=3.8,
    )
    (h2_pe,) = ax2.plot(
        x_dt,
        pe_pepm,
        color=slate,
        linewidth=1.6,
        linestyle=":",
        label=f"PE-Backed Median (${pe_pepm.dropna().iloc[-1]:,.1f})",
        zorder=3.5,
    )
    (h2_t10,) = ax2_r.plot(
        x_dt,
        top10_pepm,
        color=orange,
        linewidth=2.0,
        linestyle="--",
        label=f"Top 10% Heavy Users (${top10_pepm.dropna().iloc[-1]:,.0f}, R)",
        zorder=3.2,
    )

    left_pepm_max = float(pd.concat([vc_pepm, all_pepm, pe_pepm]).max())
    right_pepm_max = float(top10_pepm.max()) if top10_pepm.notna().any() else 800.0
    ax2.set_ylim(0, left_pepm_max * 1.48)
    ax2_r.set_ylim(0, right_pepm_max * 1.45)
    ax2.yaxis.set_major_formatter(mticker.StrMethodFormatter("${x:,.0f}"))
    ax2_r.yaxis.set_major_formatter(mticker.StrMethodFormatter("${x:,.0f}"))
    ax2.tick_params(axis="y", colors=emerald, labelsize=8.8)
    ax2.set_ylabel("Cohort Median PEPM (USD)", color=emerald, fontsize=8.8, labelpad=4)
    ax2_r.set_ylabel("Top 10% PEPM (USD)", color=orange, fontsize=8.8, labelpad=6)
    ax2.xaxis.set_major_formatter(mdates.DateFormatter("%y-%m"))
    ax2.xaxis.set_major_locator(mdates.MonthLocator(interval=6))

    ax2.legend(
        handles=[h2_vc, h2_all, h2_pe, h2_t10],
        loc="upper left",
        frameon=True,
        facecolor="#161B26",
        edgecolor=border_col,
        labelcolor=text_main,
        fontsize=8.2,
    )
    if top1_latest is not None:
        ax2.text(
            0.025,
            0.57,
            f"Top 1% Heavy Users: ${top1_latest:,.0f} / emp / mo",
            transform=ax2.transAxes,
            color="#FDE68A",
            fontsize=8.2,
            fontweight="bold",
            bbox=dict(
                boxstyle="round,pad=0.35",
                facecolor="#1E2330",
                edgecolor="#3B4252",
                linewidth=0.8,
            ),
            zorder=5,
            parse_math=False,
        )
    ax2.set_title(
        "AI Spend per Employee / Month (PEPM, USD)",
        loc="left",
        color=text_main,
        fontsize=11.3,
        fontweight="bold",
        pad=10,
        parse_math=False,
    )

    # ── Panel 3 (Bottom-Left): AI Vendor Adoption Race ─────────────────────────
    _style_axis(ax3, bg_panel, border_col, grid_col, text_muted)
    vendor_specs = [
        ("vendor_anthropic_pct", "Anthropic", orange, 2.3),
        ("vendor_openai_pct", "OpenAI", cyan, 2.2),
        ("vendor_xai_pct", "xAI", purple, 1.9),
    ]
    v_handles = []
    v_max = 0.0
    for col, label, color, lw in vendor_specs:
        s = pd.to_numeric(core_df[col], errors="coerce")
        if s.dropna().empty:
            continue
        last_v = float(s.dropna().iloc[-1])
        mom_pp = float(s.dropna().iloc[-1] - s.dropna().iloc[-2]) if s.dropna().size >= 2 else np.nan
        v_max = max(v_max, float(s.max()))
        (h,) = ax3.plot(
            x_dt,
            s,
            color=color,
            linewidth=lw,
            label=f"{label} {last_v:.1f}% ({_fmt_pp(mom_pp)})",
            zorder=4,
        )
        ax3.fill_between(x_dt, 0, s, color=color, alpha=0.05, zorder=1.5)
        v_handles.append(h)

    ax3.set_ylim(0, max(v_max, 10.0) * 1.32)
    ax3.yaxis.set_major_formatter(mticker.FormatStrFormatter("%.0f%%"))
    ax3.xaxis.set_major_formatter(mdates.DateFormatter("%y-%m"))
    ax3.xaxis.set_major_locator(mdates.MonthLocator(interval=6))
    ax3.legend(
        handles=v_handles,
        loc="upper left",
        frameon=True,
        facecolor="#161B26",
        edgecolor=border_col,
        labelcolor=text_main,
        fontsize=8.8,
    )

    # Subtle note for smaller tracked vendors
    mistral_last = _to_float(latest.get("vendor_mistral_pct"))
    deepseek_last = _to_float(latest.get("vendor_deepseek_pct"))
    minor_parts = []
    if mistral_last is not None:
        minor_parts.append(f"Mistral {mistral_last:.2f}%")
    if deepseek_last is not None:
        minor_parts.append(f"DeepSeek {deepseek_last:.2f}%")
    if minor_parts:
        ax3.text(
            0.98,
            0.95,
            "Also in DB: " + " · ".join(minor_parts),
            transform=ax3.transAxes,
            color=text_muted,
            fontsize=7.9,
            ha="right",
            va="top",
            parse_math=False,
        )

    ax3.set_title(
        "AI Vendor Adoption Race (OpenAI vs Anthropic vs xAI)",
        loc="left",
        color=text_main,
        fontsize=11.3,
        fontweight="bold",
        pad=10,
        parse_math=False,
    )

    # ── Panel 4 (Bottom-Right): Sector TPV Share Top 8 (Latest Month) ──────────
    _style_axis(ax4, bg_panel, border_col, grid_col, text_muted)
    ax4.grid(True, axis="x", linestyle="--", alpha=0.5, color=grid_col, linewidth=0.7)
    ax4.grid(False, axis="y")

    latest_sec = (
        sector_df[(sector_df["date_month"] == latest_month) & sector_df["ai_share_of_tpv_pct"].notna()]
        .sort_values("ai_share_of_tpv_pct", ascending=False)
        .head(8)
        .iloc[::-1]  # reverse so rank #1 sits at top
    )
    labels = [_short_sector(s) for s in latest_sec["naics_sector"]]
    vals = latest_sec["ai_share_of_tpv_pct"].astype(float).values
    bar_colors = [cyan if i >= len(vals) - 2 else "#3B82F6" for i in range(len(vals))]
    y_pos = np.arange(len(vals))

    bars = ax4.barh(y_pos, vals, color=bar_colors, height=0.62, edgecolor="none", zorder=3)
    ax4.set_yticks(y_pos)
    ax4.set_yticklabels(labels, color=text_main, fontsize=8.9)
    max_bar = float(vals.max()) if len(vals) else 15.0
    ax4.set_xlim(0, max_bar * 1.24)
    ax4.xaxis.set_major_formatter(mticker.FormatStrFormatter("%.0f%%"))
    for bar, v in zip(bars, vals):
        ax4.text(
            v + max_bar * 0.02,
            bar.get_y() + bar.get_height() / 2,
            f"{v:.1f}%",
            color=text_main,
            va="center",
            ha="left",
            fontsize=8.8,
            fontweight="bold",
            parse_math=False,
        )

    ax4.set_title(
        f"AI Share of Corporate Spend (TPV %) by Sector — {latest_ym} (Top 8)",
        loc="left",
        color=text_main,
        fontsize=11.3,
        fontweight="bold",
        pad=10,
        parse_math=False,
    )

    fig.suptitle(
        f"Ramp AI Index: US Corporate AI Spend & Adoption Dashboard ({latest_ym})",
        color=text_main,
        fontsize=15.0,
        fontweight="bold",
        x=0.025,
        ha="left",
        y=0.965,
        parse_math=False,
    )
    fig.text(
        0.025,
        0.015,
        f"Source: Ramp Economics Lab (ramp.com/data/ai-index) · Real card/invoice/bill-pay data · "
        f"{core_df['date_month'].iloc[0][:7]} to {latest_ym} ({len(core_df)} months)",
        color=text_muted,
        fontsize=8.5,
        parse_math=False,
    )

    plt.tight_layout(rect=[0.012, 0.038, 0.992, 0.93], w_pad=2.8, h_pad=2.6)
    _add_clean_credits(fig, [ax1, ax2, ax3, ax4], footer_y=0.015)
    plt.savefig(CHART_PATH, dpi=180, facecolor=bg_outer)
    plt.close(fig)
    print(f"[Chart] Saved Ramp AI dashboard to {CHART_PATH}")
    return CHART_PATH


def generate_weekly_tokenomics_chart(
    weekly_df: pd.DataFrame, core_df: pd.DataFrame, state_df: pd.DataFrame
) -> Optional[Path]:
    """Render dark-mode 2x2 Weekly Tokenomics + Company Size & Top States dashboard."""
    if weekly_df.empty:
        print("[Chart] Weekly Tokenomics dataframe is empty; skipping Chart 2.")
        return None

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
    slate_bar = "#475569"

    latest_week = str(weekly_df["week_ending_date"].dropna().max())
    w_latest = weekly_df[weekly_df["week_ending_date"] == latest_week].copy()
    prev_week = str(w_latest["prev_week_date"].dropna().iloc[0]) if w_latest["prev_week_date"].notna().any() else "prev"
    tot_mom = _to_float(w_latest["total_token_spend_mom_pct"].dropna().iloc[0]) if w_latest["total_token_spend_mom_pct"].notna().any() else None

    fig, axes = plt.subplots(2, 2, figsize=(15.5, 9.2), dpi=180)
    fig.patch.set_facecolor(bg_outer)
    ax1, ax2 = axes[0]
    ax3, ax4 = axes[1]

    def _plot_weekly_share_barh(ax, cat: str, title: str, add_total_pill: bool = False) -> None:
        _style_axis(ax, bg_panel, border_col, grid_col, text_muted)
        ax.grid(True, axis="x", linestyle="--", alpha=0.5, color=grid_col, linewidth=0.7)
        ax.grid(False, axis="y")

        sub = w_latest[w_latest["category"] == cat].sort_values("current_value", ascending=False).iloc[::-1]
        if sub.empty:
            ax.text(0.5, 0.5, "No data", color=text_muted, ha="center", va="center", transform=ax.transAxes)
            return

        entities = sub["entity"].tolist()
        cur_vals = sub["current_value"].astype(float).values
        prev_vals = sub["prev_value"].astype(float).values
        chg_vals = sub["change_value"].astype(float).values
        y_pos = np.arange(len(entities))
        bar_h = 0.36

        cur_colors = [orange if i == len(entities) - 1 else cyan for i in range(len(entities))]
        bars_prev = ax.barh(
            y_pos - bar_h / 2, prev_vals, height=bar_h, color=slate_bar, label=f"Prev mo ({prev_week})", zorder=2.8
        )
        bars_cur = ax.barh(
            y_pos + bar_h / 2, cur_vals, height=bar_h, color=cur_colors, label=f"Latest ({latest_week})", zorder=3.2
        )

        max_x = float(max(np.nanmax(cur_vals), np.nanmax(prev_vals), 10.0))
        ax.set_xlim(0, max_x * 1.38)
        ax.set_yticks(y_pos)
        ax.set_yticklabels(entities, color=text_main, fontsize=9.2, fontweight="bold")
        ax.xaxis.set_major_formatter(mticker.FormatStrFormatter("%.0f%%"))

        for idx, (b_cur, cv, dv) in enumerate(zip(bars_cur, cur_vals, chg_vals)):
            pv = prev_vals[idx]
            right_edge = max(cv, pv)
            d_txt = f"{dv:+.1f}pp" if np.isfinite(dv) else ""
            ax.text(
                right_edge + max_x * 0.02,
                b_cur.get_y() + bar_h / 2,
                f"{cv:.1f}% ({d_txt})" if d_txt else f"{cv:.1f}%",
                color=text_main,
                va="center",
                ha="left",
                fontsize=8.6,
                fontweight="bold",
                parse_math=False,
            )

        ax.legend(
            loc="lower right",
            bbox_to_anchor=(0.985, 0.13),
            frameon=True,
            facecolor="#161B26",
            edgecolor=border_col,
            labelcolor=text_main,
            fontsize=8.2,
        )
        if add_total_pill and tot_mom is not None:
            sign = "+" if tot_mom > 0 else ""
            ax.text(
                0.98,
                0.42,
                f"Total Token Spend: {sign}{tot_mom:.1f}% vs prev mo",
                transform=ax.transAxes,
                color="#FDE68A",
                fontsize=8.3,
                fontweight="bold",
                ha="right",
                va="center",
                bbox=dict(
                    boxstyle="round,pad=0.35",
                    facecolor="#1E2330",
                    edgecolor="#3B4252",
                    linewidth=0.8,
                ),
                zorder=5,
                parse_math=False,
            )

        ax.set_title(
            title,
            loc="left",
            color=text_main,
            fontsize=11.1,
            fontweight="bold",
            pad=10,
            parse_math=False,
        )

    # ── Panel 1: Weekly Token Spend Share ──────────────────────────────────────
    _plot_weekly_share_barh(
        ax1,
        "token_spend_share_pct",
        f"Weekly Token Spend Share (%) — {latest_week} vs {prev_week}",
        add_total_pill=True,
    )

    # ── Panel 2: Weekly Token Volume Share ─────────────────────────────────────
    _plot_weekly_share_barh(
        ax2,
        "token_volume_share_pct",
        f"Weekly Token Volume Share (%) — {latest_week} vs {prev_week}",
        add_total_pill=False,
    )

    # ── Panel 3: Effective Blended Price per 1M Tokens ─────────────────────────
    _style_axis(ax3, bg_panel, border_col, grid_col, text_muted)
    ax3.grid(True, axis="y", linestyle="--", alpha=0.5, color=grid_col, linewidth=0.7)
    ax3.grid(False, axis="x")

    price_sub = w_latest[w_latest["category"] == "token_price_usd_per_1m"].copy()
    order_map = {"OpenAI & Anthropic": 0, "OpenAI": 1, "Anthropic": 2}
    price_sub["ord"] = price_sub["entity"].map(lambda e: order_map.get(e, 99))
    price_sub = price_sub.sort_values("ord")

    p_labels = [e.replace(" & ", "\n& ") for e in price_sub["entity"].tolist()]
    p_cur = price_sub["current_value"].astype(float).values
    p_prev = price_sub["prev_value"].astype(float).values
    p_chg = price_sub["change_value"].astype(float).values
    x_pos = np.arange(len(p_labels))
    bar_w = 0.32

    ax3.bar(x_pos - bar_w / 2, p_prev, width=bar_w, color=slate_bar, label=f"Prev mo ({prev_week})", zorder=2.8)
    ax3.bar(x_pos + bar_w / 2, p_cur, width=bar_w, color=cyan, label=f"Latest ({latest_week})", zorder=3.2)

    max_p = float(max(np.nanmax(p_cur), np.nanmax(p_prev), 0.5))
    ax3.set_ylim(0, max_p * 1.48)
    ax3.set_xticks(x_pos)
    ax3.set_xticklabels(p_labels, color=text_main, fontsize=9.1, fontweight="bold")
    ax3.yaxis.set_major_formatter(mticker.StrMethodFormatter("${x:.2f}"))
    ax3.set_ylabel("USD / 1M Tokens", color=text_muted, fontsize=8.8)

    for i, (pv, cv, chg) in enumerate(zip(p_prev, p_cur, p_chg)):
        ax3.text(
            i - bar_w / 2,
            pv + max_p * 0.025,
            f"${pv:.2f}",
            ha="center",
            va="bottom",
            color=text_muted,
            fontsize=8.3,
            parse_math=False,
        )
        ax3.text(
            i + bar_w / 2,
            cv + max_p * 0.025,
            f"${cv:.2f}",
            ha="center",
            va="bottom",
            color=cyan,
            fontsize=8.7,
            fontweight="bold",
            parse_math=False,
        )
        if np.isfinite(chg):
            chg_color = "#F87171" if chg < 0 else emerald
            ax3.text(
                i,
                max(pv, cv) + max_p * 0.135,
                f"{chg:+.1f}%",
                ha="center",
                va="bottom",
                color=chg_color,
                fontsize=8.4,
                fontweight="bold",
                parse_math=False,
            )

    # Dynamic Anthropic / OpenAI price premium badge
    oai_p = price_sub.loc[price_sub["entity"] == "OpenAI", "current_value"]
    ant_p = price_sub.loc[price_sub["entity"] == "Anthropic", "current_value"]
    if not oai_p.empty and not ant_p.empty and float(oai_p.iloc[0]) > 0:
        ratio = float(ant_p.iloc[0]) / float(oai_p.iloc[0])
        ax3.text(
            0.975,
            0.94,
            f"Anthropic / OpenAI price: {ratio:.2f}x",
            transform=ax3.transAxes,
            color="#FDE68A",
            fontsize=8.2,
            fontweight="bold",
            ha="right",
            va="top",
            bbox=dict(boxstyle="round,pad=0.33", facecolor="#1E2330", edgecolor="#3B4252", linewidth=0.8),
            parse_math=False,
        )

    ax3.legend(
        loc="upper left",
        frameon=True,
        facecolor="#161B26",
        edgecolor=border_col,
        labelcolor=text_main,
        fontsize=8.2,
    )
    ax3.set_title(
        "Effective Blended Price per 1M Tokens (USD)",
        loc="left",
        color=text_main,
        fontsize=11.1,
        fontweight="bold",
        pad=10,
        parse_math=False,
    )

    # ── Panel 4: Monthly Adoption by Company Size + Top 3 States ───────────────
    _style_axis(ax4, bg_panel, border_col, grid_col, text_muted)
    x_dt = pd.to_datetime(core_df["date_month"])
    latest_month = str(core_df["date_month"].iloc[-1])

    size_specs = [
        ("size_mid_market_pct", "Mid-Market", orange, 2.2),
        ("size_smb_pct", "SMB", cyan, 2.1),
        ("size_enterprise_pct", "Enterprise", emerald, 2.0),
        ("size_micro_smb_pct", "Micro-SMB", purple, 1.8),
    ]
    s_handles = []
    max_sz = 0.0
    for col, label, color, lw in size_specs:
        s = pd.to_numeric(core_df[col], errors="coerce")
        if s.dropna().empty:
            continue
        last_v = float(s.dropna().iloc[-1])
        max_sz = max(max_sz, float(s.max()))
        (h,) = ax4.plot(x_dt, s, color=color, linewidth=lw, label=f"{label} ({last_v:.1f}%)", zorder=3.5)
        s_handles.append(h)

    ax4.set_ylim(0, max(max_sz, 60.0) * 1.38)
    ax4.yaxis.set_major_formatter(mticker.FormatStrFormatter("%.0f%%"))
    ax4.xaxis.set_major_formatter(mdates.DateFormatter("%y-%m"))
    ax4.xaxis.set_major_locator(mdates.MonthLocator(interval=6))
    ax4.legend(
        handles=s_handles,
        loc="upper left",
        ncol=2,
        frameon=True,
        facecolor="#161B26",
        edgecolor=border_col,
        labelcolor=text_main,
        fontsize=8.1,
    )

    if not state_df.empty:
        top3 = (
            state_df[state_df["date_month"] == latest_month]
            .sort_values("adoption_rate_pct", ascending=False)
            .head(3)
        )
        if not top3.empty:
            st_txt = " · ".join(f"{r['state_code']} {r['adoption_rate_pct']:.1f}%" for _, r in top3.iterrows())
            ax4.text(
                0.98,
                0.15,
                f"Top States ({latest_month[:7]}): {st_txt}",
                transform=ax4.transAxes,
                color=text_muted,
                fontsize=8.0,
                ha="right",
                va="bottom",
                parse_math=False,
            )

    ax4.set_title(
        "AI Adoption by Company Size (Monthly, 2023-07 ~ Latest)",
        loc="left",
        color=text_main,
        fontsize=11.1,
        fontweight="bold",
        pad=10,
        parse_math=False,
    )

    fig.suptitle(
        f"Ramp AI Index: Weekly Tokenomics ({latest_week}) & Cohort Breakdown",
        color=text_main,
        fontsize=15.0,
        fontweight="bold",
        x=0.025,
        ha="left",
        y=0.965,
        parse_math=False,
    )
    fig.text(
        0.025,
        0.015,
        f"Source: Ramp Economics Lab (ramp.com/data/ai-index) · Free public weekly Tokenomics snapshot stacked to CSV "
        f"(weeks stored: {weekly_df['week_ending_date'].nunique()})",
        color=text_muted,
        fontsize=8.5,
        parse_math=False,
    )

    plt.tight_layout(rect=[0.012, 0.038, 0.992, 0.93], w_pad=2.8, h_pad=2.8)
    _add_clean_credits(fig, [ax1, ax2, ax3, ax4], footer_y=0.015)
    plt.savefig(WEEKLY_CHART_PATH, dpi=180, facecolor=bg_outer)
    plt.close(fig)
    print(f"[Chart] Saved Ramp Weekly Tokenomics dashboard to {WEEKLY_CHART_PATH}")
    return WEEKLY_CHART_PATH


def _fmt_num(val: Any, prefix: str = "", suffix: str = "", decimals: int = 1) -> str:
    v = _to_float(val)
    if v is None:
        return "—"
    return f"{prefix}{v:,.{decimals}f}{suffix}"


def _delta_str(cur: Any, ref: Any, unit: str = "pp", prefix: str = "", decimals: int = 1) -> str:
    c = _to_float(cur)
    r = _to_float(ref)
    if c is None or r is None:
        return "—"
    d = c - r
    sign = "+" if d > 0 else ""
    if unit == "pct_change":
        if r == 0:
            return "—"
        pct = d / r * 100.0
        psign = "+" if pct > 0 else ""
        return f"{psign}{pct:.1f}%"
    return f"{sign}{prefix}{d:,.{decimals}f}{unit}"


def generate_markdown_report(
    core_df: pd.DataFrame,
    sector_df: pd.DataFrame,
    weekly_df: pd.DataFrame,
    state_df: pd.DataFrame,
) -> Tuple[str, Dict[str, Any]]:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    latest = core_df.iloc[-1]
    prev = core_df.iloc[-2] if len(core_df) >= 2 else pd.Series(dtype=object)
    yoy_row = core_df.iloc[-13] if len(core_df) >= 13 else pd.Series(dtype=object)
    first = core_df.iloc[0]

    latest_month = str(latest["date_month"])
    prev_month = str(prev.get("date_month", "—"))
    yoy_month = str(yoy_row.get("date_month", "—"))
    first_month = str(first["date_month"])

    latest_week = str(weekly_df["week_ending_date"].dropna().max()) if not weekly_df.empty else "—"
    w_latest = weekly_df[weekly_df["week_ending_date"] == latest_week].copy() if not weekly_df.empty else pd.DataFrame()
    prev_week = (
        str(w_latest["prev_week_date"].dropna().iloc[0])
        if (not w_latest.empty and w_latest["prev_week_date"].notna().any())
        else "—"
    )
    tot_mom = (
        _to_float(w_latest["total_token_spend_mom_pct"].dropna().iloc[0])
        if (not w_latest.empty and w_latest["total_token_spend_mom_pct"].notna().any())
        else None
    )

    lines = [
        f"# Ramp AI Index 기업 AI 지출·도입 브리핑 (주간 `{latest_week}` · 월간 `{latest_month[:7]}`)",
        "",
        f"*{REPORT_CREDIT}*",
        "",
        f"소스: [Ramp Economics Lab — AI Index]({RAMP_AI_INDEX_URL}) (무료 공개 실결제 데이터 · 월간 `{first_month[:7]}`~`{latest_month[:7]}` {len(core_df)}개월 / 주간 Tokenomics `{weekly_df['week_ending_date'].nunique() if not weekly_df.empty else 0}`주차 누적)",
        "",
        f"## 1. 주간 Tokenomics 현행 속보 (`{latest_week}` 마감 vs `{prev_week}`)",
        "",
    ]
    if tot_mom is not None:
        sign = "+" if tot_mom > 0 else ""
        lines.append(f"- **총 토큰 지출 증감 (전월 동주 대비):** **{sign}{tot_mom:.1f}%**")
        lines.append("")
    if not w_latest.empty:
        lines.extend(
            [
                f"| 구분 | 항목 | `{latest_week}` | `{prev_week}` | 변화 |",
                "| :--- | :--- | :---: | :---: | :---: |",
            ]
        )
        cat_label_map = {
            "token_spend_share_pct": "토큰 지출 점유율",
            "token_volume_share_pct": "토큰량 점유율",
            "token_price_usd_per_1m": "실질 단가 (/1M)",
        }
        for cat in ("token_spend_share_pct", "token_volume_share_pct", "token_price_usd_per_1m"):
            sub = w_latest[w_latest["category"] == cat].sort_values("current_value", ascending=False)
            for _, wr in sub.iterrows():
                if cat == "token_price_usd_per_1m":
                    cv = _fmt_num(wr["current_value"], prefix="$", decimals=2)
                    pv = _fmt_num(wr["prev_value"], prefix="$", decimals=2)
                else:
                    cv = _fmt_num(wr["current_value"], suffix="%", decimals=1)
                    pv = _fmt_num(wr["prev_value"], suffix="%", decimals=1)
                lines.append(
                    f"| {cat_label_map.get(cat, cat)} | **{wr['entity']}** | {cv} | {pv} | {wr['change_raw']} |"
                )
        lines.append("")

    lines.extend(
        [
            f"## 2. 핵심 월간 기업 AI 지출 & 도입 지표 (`{latest_month[:7]}`)",
            "",
            f"| 지표 | 최신 (`{latest_month[:7]}`) | 전월 대비 (`{prev_month[:7]}`) | 1년 전 대비 (`{yoy_month[:7]}`) | 초기 대비 (`{first_month[:7]}`) |",
            "| :--- | :---: | :---: | :---: | :---: |",
            f"| **전체 AI 도입률** | {_fmt_num(latest['overall_adoption_pct'], suffix='%', decimals=1)} | {_delta_str(latest['overall_adoption_pct'], prev.get('overall_adoption_pct'), 'pp', decimals=1)} | {_delta_str(latest['overall_adoption_pct'], yoy_row.get('overall_adoption_pct'), 'pp', decimals=1)} | {_delta_str(latest['overall_adoption_pct'], first.get('overall_adoption_pct'), 'pp', decimals=1)} |",
            f"| **총결제액(TPV) 내 AI 비중** | {_fmt_num(latest['ai_share_of_tpv_pct'], suffix='%', decimals=2)} | {_delta_str(latest['ai_share_of_tpv_pct'], prev.get('ai_share_of_tpv_pct'), 'pp', decimals=2)} | {_delta_str(latest['ai_share_of_tpv_pct'], yoy_row.get('ai_share_of_tpv_pct'), 'pp', decimals=2)} | {_delta_str(latest['ai_share_of_tpv_pct'], first.get('ai_share_of_tpv_pct'), 'pp', decimals=2)} |",
            f"| **직원당 월 지출 중앙값 (PEPM)** | {_fmt_num(latest['median_pepm_usd'], prefix='$', decimals=2)} | {_delta_str(latest['median_pepm_usd'], prev.get('median_pepm_usd'), 'pct_change')} | {_delta_str(latest['median_pepm_usd'], yoy_row.get('median_pepm_usd'), 'pct_change')} | {_delta_str(latest['median_pepm_usd'], first.get('median_pepm_usd'), 'pct_change')} |",
            f"| **상위 10% 기업 PEPM** | {_fmt_num(latest['top10_pepm_usd'], prefix='$', decimals=0)} | {_delta_str(latest['top10_pepm_usd'], prev.get('top10_pepm_usd'), 'pct_change')} | {_delta_str(latest['top10_pepm_usd'], yoy_row.get('top10_pepm_usd'), 'pct_change')} | {_delta_str(latest['top10_pepm_usd'], first.get('top10_pepm_usd'), 'pct_change')} |",
            f"| **상위 1% 헤비유저 PEPM** | {_fmt_num(latest['top1_pepm_usd'], prefix='$', decimals=0)} | {_delta_str(latest['top1_pepm_usd'], prev.get('top1_pepm_usd'), 'pct_change')} | {_delta_str(latest['top1_pepm_usd'], yoy_row.get('top1_pepm_usd'), 'pct_change')} | {_delta_str(latest['top1_pepm_usd'], first.get('top1_pepm_usd'), 'pct_change')} |",
            f"| **VC 투자 기업 중앙 PEPM** | {_fmt_num(latest['pepm_vc_backed_usd'], prefix='$', decimals=2)} | {_delta_str(latest['pepm_vc_backed_usd'], prev.get('pepm_vc_backed_usd'), 'pct_change')} | {_delta_str(latest['pepm_vc_backed_usd'], yoy_row.get('pepm_vc_backed_usd'), 'pct_change')} | {_delta_str(latest['pepm_vc_backed_usd'], first.get('pepm_vc_backed_usd'), 'pct_change')} |",
            f"| **PE 투자 기업 중앙 PEPM** | {_fmt_num(latest['pepm_pe_backed_usd'], prefix='$', decimals=2)} | {_delta_str(latest['pepm_pe_backed_usd'], prev.get('pepm_pe_backed_usd'), 'pct_change')} | {_delta_str(latest['pepm_pe_backed_usd'], yoy_row.get('pepm_pe_backed_usd'), 'pct_change')} | {_delta_str(latest['pepm_pe_backed_usd'], first.get('pepm_pe_backed_usd'), 'pct_change')} |",
            "",
            "## 3. AI 벤더별 기업 도입률 & 기업 규모별 도입률",
            "",
            "| 벤더 | 도입률 | 전월 대비 | 1년 전 대비 |",
            "| :--- | :---: | :---: | :---: |",
        ]
    )

    for label, col in [
        ("Anthropic", "vendor_anthropic_pct"),
        ("OpenAI", "vendor_openai_pct"),
        ("xAI", "vendor_xai_pct"),
        ("Mistral AI", "vendor_mistral_pct"),
        ("DeepSeek", "vendor_deepseek_pct"),
    ]:
        lines.append(
            f"| **{label}** | {_fmt_num(latest[col], suffix='%', decimals=2)} | "
            f"{_delta_str(latest[col], prev.get(col), 'pp', decimals=2)} | "
            f"{_delta_str(latest[col], yoy_row.get(col), 'pp', decimals=2)} |"
        )

    lines.extend(
        [
            "",
            "| 기업 규모 | 도입률 | 전월 대비 |",
            "| :--- | :---: | :---: |",
            f"| **Micro-SMB** | {_fmt_num(latest['size_micro_smb_pct'], suffix='%', decimals=1)} | {_delta_str(latest['size_micro_smb_pct'], prev.get('size_micro_smb_pct'), 'pp', decimals=1)} |",
            f"| **SMB** | {_fmt_num(latest['size_smb_pct'], suffix='%', decimals=1)} | {_delta_str(latest['size_smb_pct'], prev.get('size_smb_pct'), 'pp', decimals=1)} |",
            f"| **Mid-Market** | {_fmt_num(latest['size_mid_market_pct'], suffix='%', decimals=1)} | {_delta_str(latest['size_mid_market_pct'], prev.get('size_mid_market_pct'), 'pp', decimals=1)} |",
            f"| **Enterprise** | {_fmt_num(latest['size_enterprise_pct'], suffix='%', decimals=1)} | {_delta_str(latest['size_enterprise_pct'], prev.get('size_enterprise_pct'), 'pp', decimals=1)} |",
            "",
            f"## 4. 업종별 AI 지출 비중(TPV %) Top 8 ({latest_month[:7]})",
            "",
            "| 순위 | 업종 (NAICS) | TPV 내 AI 비중 | 기업 도입률 | 직원당 월 지출 (PEPM) |",
            "| :---: | :--- | :---: | :---: | :---: |",
        ]
    )

    sec_latest = (
        sector_df[(sector_df["date_month"] == latest_month) & sector_df["ai_share_of_tpv_pct"].notna()]
        .sort_values("ai_share_of_tpv_pct", ascending=False)
        .head(8)
    )
    top_sectors_json: List[Dict[str, Any]] = []
    for idx, (_, srow) in enumerate(sec_latest.iterrows(), 1):
        lines.append(
            f"| {idx} | **{srow['naics_sector']}** | "
            f"{_fmt_num(srow['ai_share_of_tpv_pct'], suffix='%', decimals=2)} | "
            f"{_fmt_num(srow['adoption_rate_pct'], suffix='%', decimals=1)} | "
            f"{_fmt_num(srow['median_pepm_usd'], prefix='$', decimals=2)} |"
        )
        top_sectors_json.append(
            {
                "rank": idx,
                "naics_sector": srow["naics_sector"],
                "ai_share_of_tpv_pct": _to_float(srow["ai_share_of_tpv_pct"]),
                "adoption_rate_pct": _to_float(srow["adoption_rate_pct"]),
                "median_pepm_usd": _to_float(srow["median_pepm_usd"]),
            }
        )

    top_states_json: List[Dict[str, Any]] = []
    if not state_df.empty:
        st_latest = (
            state_df[state_df["date_month"] == latest_month]
            .sort_values("adoption_rate_pct", ascending=False)
            .head(5)
        )
        if not st_latest.empty:
            lines.extend(
                [
                    "",
                    f"## 5. 미국 주(State)별 AI 도입률 Top 5 ({latest_month[:7]})",
                    "",
                    "| 순위 | 주 (State) | AI 도입률 |",
                    "| :---: | :---: | :---: |",
                ]
            )
            for idx, (_, strow) in enumerate(st_latest.iterrows(), 1):
                lines.append(f"| {idx} | **{strow['state_code']}** | {_fmt_num(strow['adoption_rate_pct'], suffix='%', decimals=1)} |")
                top_states_json.append(
                    {
                        "rank": idx,
                        "state_code": str(strow["state_code"]),
                        "adoption_rate_pct": _to_float(strow["adoption_rate_pct"]),
                    }
                )

    now_kst = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S KST")
    lines.extend(["", f"- **생성 시각:** {now_kst}"])
    text = "\n".join(lines) + "\n"
    REPORT_PATH.write_text(text, encoding="utf-8")

    snapshot = {
        "updated_at_kst": now_kst,
        "source_url": RAMP_AI_INDEX_URL,
        "latest_month": latest_month,
        "total_months": int(len(core_df)),
        "latest_week_ending": latest_week,
        "total_weekly_snapshots": int(weekly_df["week_ending_date"].nunique()) if not weekly_df.empty else 0,
        "latest_core": {k: (None if pd.isna(v) else v) for k, v in latest.to_dict().items()},
        "latest_weekly_tokenomics": {
            "week_ending_date": latest_week,
            "prev_week_date": prev_week,
            "total_token_spend_mom_pct": tot_mom,
            "rows": json.loads(w_latest.to_json(orient="records")) if not w_latest.empty else [],
        },
        "latest_top_sectors": top_sectors_json,
        "latest_top_states": top_states_json,
        "core_series": json.loads(core_df.to_json(orient="records")),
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


def save_last_state(latest_month: str, latest_week: str) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    state = {
        "last_notified_month": latest_month,
        "last_notified_week_ending": latest_week,
    }
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def detect_new_updates(core_df: pd.DataFrame, weekly_df: pd.DataFrame) -> Tuple[bool, bool, str, str]:
    latest_month = str(core_df["date_month"].iloc[-1]) if not core_df.empty else ""
    latest_week = str(weekly_df["week_ending_date"].dropna().max()) if not weekly_df.empty else ""
    old = load_last_state()
    month_changed = bool(latest_month) and latest_month != old.get("last_notified_month", "")
    week_changed = bool(latest_week) and latest_week != old.get("last_notified_week_ending", "")
    return month_changed, week_changed, latest_month, latest_week


def _send_telegram_photo(token: str, chat_id: str, path: Path, caption: str) -> None:
    if not path.exists():
        return
    with open(path, "rb") as img_f:
        p_resp = requests.post(
            f"https://api.telegram.org/bot{token}/sendPhoto",
            data={"chat_id": chat_id, "caption": caption},
            files={"photo": img_f},
            timeout=30,
        )
        if not p_resp.ok:
            print(f"[Telegram] sendPhoto error {p_resp.status_code}: {p_resp.text}")
            p_resp.raise_for_status()


def send_telegram_briefing(
    core_df: pd.DataFrame,
    weekly_df: pd.DataFrame,
    month_changed: bool,
    week_changed: bool,
    force_notify: bool = False,
) -> None:
    token = (os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
    chat_id = (os.getenv("TELEGRAM_CHAT_ID") or "").strip()
    if not token or not chat_id:
        print("[Telegram] TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID not set; skipping.")
        return

    # IMPORTANT: Do NOT force-send on workflow_dispatch (Apps Script triggers daily via workflow_dispatch).
    should_send_monthly = month_changed or force_notify
    should_send_weekly = week_changed or force_notify
    if not (should_send_monthly or should_send_weekly):
        print("[Telegram] No new Ramp monthly or weekly updates since last notification; skipping.")
        return

    latest = core_df.iloc[-1]
    latest_month = str(latest["date_month"])
    latest_ym = latest_month[:7]
    latest_week = str(weekly_df["week_ending_date"].dropna().max()) if not weekly_df.empty else ""

    if month_changed and week_changed:
        tag = "🆕 월간·주간 신규"
    elif month_changed:
        tag = "🆕 월간 확정 업데이트"
    elif week_changed:
        tag = "🆕 주간 Tokenomics 업데이트"
    else:
        tag = "📊 현황 확인"

    lines = [
        f"🏢 <b>Ramp AI Index 브리핑</b> [{tag}]",
        f"<i>{REPORT_CREDIT}</i>",
    ]

    if should_send_weekly and latest_week:
        w_latest = weekly_df[weekly_df["week_ending_date"] == latest_week]
        prev_week = (
            str(w_latest["prev_week_date"].dropna().iloc[0])
            if w_latest["prev_week_date"].notna().any()
            else "prev"
        )
        tot_mom = (
            _to_float(w_latest["total_token_spend_mom_pct"].dropna().iloc[0])
            if w_latest["total_token_spend_mom_pct"].notna().any()
            else None
        )
        lines.extend(["", f"<b>[주간 Tokenomics · {latest_week} 마감 vs {prev_week}]</b>"])
        if tot_mom is not None:
            sign = "+" if tot_mom > 0 else ""
            lines.append(f"• 총 토큰 지출 증감: <b>{sign}{tot_mom:.1f}%</b> (전월 동주 대비)")

        def _w_val(cat: str, entity: str) -> Optional[float]:
            sub = w_latest[(w_latest["category"] == cat) & (w_latest["entity"] == entity)]
            return _to_float(sub["current_value"].iloc[0]) if not sub.empty else None

        share_parts = []
        for ent in ("Anthropic", "OpenAI", "Google", "xAI"):
            v = _w_val("token_spend_share_pct", ent)
            if v is not None:
                share_parts.append(f"{ent} <b>{v:.1f}%</b>")
        if share_parts:
            lines.append("• 지출 점유율: " + " | ".join(share_parts))

        price_parts = []
        for ent, lbl in (("Anthropic", "Anthropic"), ("OpenAI", "OpenAI"), ("OpenAI & Anthropic", "Blended")):
            v = _w_val("token_price_usd_per_1m", ent)
            if v is not None:
                price_parts.append(f"{lbl} <b>${v:.2f}</b>")
        if price_parts:
            lines.append("• 실질 단가 (/1M): " + " | ".join(price_parts))

    if should_send_monthly:
        lines.extend(
            [
                "",
                f"<b>[월간 기업 AI 지출·도입 · {latest_ym}]</b>",
                f"• 전체 AI 도입률: <b>{_fmt_num(latest['overall_adoption_pct'], suffix='%', decimals=1)}</b> "
                f"(MoM {_fmt_pp(latest['overall_adoption_mom_pp'])})",
                f"• TPV 내 AI 비중: <b>{_fmt_num(latest['ai_share_of_tpv_pct'], suffix='%', decimals=2)}</b> "
                f"(MoM {_fmt_pp(latest['ai_share_of_tpv_mom_pp'])})",
                f"• 중앙 PEPM: <b>{_fmt_num(latest['median_pepm_usd'], prefix='$', decimals=1)}</b> | "
                f"VC-backed <b>{_fmt_num(latest['pepm_vc_backed_usd'], prefix='$', decimals=0)}</b> | "
                f"Top 10% <b>{_fmt_num(latest['top10_pepm_usd'], prefix='$', decimals=0)}</b>",
                f"• 벤더 도입률: Anthropic <b>{_fmt_num(latest['vendor_anthropic_pct'], suffix='%', decimals=1)}</b> | "
                f"OpenAI <b>{_fmt_num(latest['vendor_openai_pct'], suffix='%', decimals=1)}</b> | "
                f"xAI <b>{_fmt_num(latest['vendor_xai_pct'], suffix='%', decimals=1)}</b>",
            ]
        )

    text = "\n".join(lines)
    resp = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={"chat_id": chat_id, "text": text, "parse_mode": "HTML"},
        timeout=15,
    )
    if not resp.ok:
        print(f"[Telegram] sendMessage error {resp.status_code}: {resp.text}")
        resp.raise_for_status()

    if should_send_monthly:
        _send_telegram_photo(
            token,
            chat_id,
            CHART_PATH,
            f"📊 Ramp AI Index Corporate Spend Dashboard ({latest_ym})\n{REPORT_CREDIT}",
        )
    if should_send_weekly and latest_week:
        _send_telegram_photo(
            token,
            chat_id,
            WEEKLY_CHART_PATH,
            f"⚡ Ramp AI Index Weekly Tokenomics ({latest_week})\n{REPORT_CREDIT}",
        )

    save_last_state(latest_month, latest_week)
    print(f"[Telegram] Sent Ramp AI briefing & charts (month={latest_month}, week={latest_week}).")


def main() -> None:
    parser = argparse.ArgumentParser(description="Ramp AI Index Corporate Spend & Adoption Tracker")
    parser.add_argument(
        "--force-notify",
        action="store_true",
        help="Force Telegram briefing even if monthly/weekly dates are unchanged",
    )
    parser.add_argument(
        "--send-telegram",
        action="store_true",
        help="Deprecated alias for --force-notify",
    )
    args = parser.parse_args()

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)

    datasets = fetch_ramp_ai_datasets()
    core_df = build_core_dataframe(datasets)
    sector_df = build_sector_dataframe(datasets)
    state_df = build_state_dataframe(datasets)
    pepm_curated_df = build_pepm_curated_dataframe(datasets)
    weekly_df = upsert_weekly_tokenomics(datasets)

    core_df.to_csv(CORE_CSV_PATH, index=False, encoding="utf-8-sig")
    sector_df.to_csv(SECTOR_CSV_PATH, index=False, encoding="utf-8-sig")
    state_df.to_csv(STATE_CSV_PATH, index=False, encoding="utf-8-sig")
    pepm_curated_df.to_csv(PEPM_CURATED_CSV_PATH, index=False, encoding="utf-8-sig")
    print(f"[DB] Saved {len(core_df)} rows x {len(core_df.columns)} cols to {CORE_CSV_PATH}")
    print(f"[DB] Saved {len(sector_df)} rows x {len(sector_df.columns)} cols to {SECTOR_CSV_PATH}")
    print(f"[DB] Saved {len(state_df)} rows x {len(state_df.columns)} cols to {STATE_CSV_PATH}")
    print(f"[DB] Saved {len(pepm_curated_df)} rows x {len(pepm_curated_df.columns)} cols to {PEPM_CURATED_CSV_PATH}")
    print(f"[DB] Saved {len(weekly_df)} rows x {len(weekly_df.columns)} cols to {WEEKLY_TOKENOMICS_CSV_PATH}")

    generate_dashboard_chart(core_df, sector_df)
    generate_weekly_tokenomics_chart(weekly_df, core_df, state_df)
    report, _ = generate_markdown_report(core_df, sector_df, weekly_df, state_df)
    print(report)

    month_changed, week_changed, _, _ = detect_new_updates(core_df, weekly_df)
    force_notify = bool(
        args.force_notify
        or args.send_telegram
        or os.getenv("ALWAYS_NOTIFY", "").lower() == "true"
    )
    send_telegram_briefing(core_df, weekly_df, month_changed, week_changed, force_notify=force_notify)


if __name__ == "__main__":
    main()
