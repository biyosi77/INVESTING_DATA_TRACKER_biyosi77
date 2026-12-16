import argparse
import json
import math
import os
import re
import time
from datetime import datetime, timedelta, timezone
import pandas as pd
import requests
from dotenv import load_dotenv
from report_and_viz import BRAND_TAG, COUNTRY_DB_PATH, DB_PATH, OUT_DIR, calc_metrics

load_dotenv(encoding="utf-8-sig")

NOTION_API_BASE = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"

TENTATIVE_FOCUS_KEYS = [
    "TENT_EXP_TOTAL",
    "TENT_EXP_SEMI",
    "TENT_EXP_COMPUTER",
    "TENT_IMP_TOTAL",
    "TENT_IMP_SEMI",
    "TENT_IMP_SEMI_EQ",
]

ITEM_DB_SCHEMA = {
    "기준월": {"rich_text": {}},
    "구간": {"select": {}},
    "섹터": {"select": {}},
    "구분": {"select": {}},
    "품목코드": {"rich_text": {}},
    "품목명": {"rich_text": {}},
    "금액($mn)": {"number": {"format": "number"}},
    "YoY(%)": {"number": {"format": "number"}},
    "MoM(%)": {"number": {"format": "number"}},
    "단가($/kg)": {"number": {"format": "number"}},
    "단가_MoM(%)": {"number": {"format": "number"}},
    "ATH": {"checkbox": {}},
    "주요국비중": {"rich_text": {}},
    "업데이트일": {"date": {}},
}

REPORT_DB_SCHEMA = {
    "기준월": {"rich_text": {}},
    "구간": {"select": {}},
    "작성일": {"date": {}},
    "출처": {"rich_text": {}},
}


def kst_today() -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=9)).strftime("%Y-%m-%d")


def safe_round(val, digits: int = 2):
    if val is None:
        return None
    f = float(val)
    if not math.isfinite(f):
        return None
    return round(f, digits)


def notion_headers(api_key: str) -> dict:
    return {
        "Authorization": f"Bearer {api_key}",
        "Notion-Version": NOTION_VERSION,
        "Content-Type": "application/json",
    }


def notion_request(method: str, path: str, headers: dict, payload: dict = None) -> dict:
    url = f"{NOTION_API_BASE}{path}"
    resp = requests.request(method, url, headers=headers, json=payload, timeout=20)
    if not resp.ok:
        raise RuntimeError(f"Notion API error ({resp.status_code} {path}): {resp.text}")
    time.sleep(0.35)
    return resp.json()


def ensure_db_schema(headers: dict, db_id: str, required_props: dict) -> str:
    """Detect the DB title column name and patch any missing properties."""
    db_info = notion_request("GET", f"/databases/{db_id}", headers)
    props = db_info.get("properties", {})
    title_prop = next((name for name, cfg in props.items() if cfg.get("type") == "title"), "이름")
    missing = {k: v for k, v in required_props.items() if k not in props}
    if missing:
        notion_request("PATCH", f"/databases/{db_id}", headers, {"properties": missing})
    return title_prop


def build_item_rows(df: pd.DataFrame, cdf: pd.DataFrame, months_limit: int = 1) -> list:
    """Build normalized item-level rows for Notion DB from trade_db.csv & trade_country_db.csv."""
    rows = []
    m_df = df[df["period_type"] == "MONTH"]
    target_months = sorted(m_df["base_ym"].unique())[-months_limit:]

    for ym in target_months:
        metrics = calc_metrics(df, ym, "MONTH")
        meta_sub = m_df[m_df["base_ym"] == ym].set_index("item_key")
        for _, r in metrics.iterrows():
            key = r["item_key"]
            meta = meta_sub.loc[key]
            top_countries = ""
            if not cdf.empty:
                c_sub = cdf[(cdf["base_ym"] == ym) & (cdf["item_key"] == key)].sort_values("share_pct", ascending=False).head(3)
                if not c_sub.empty:
                    top_countries = " | ".join(f"{cr['country']} {cr['share_pct']:.1f}%" for _, cr in c_sub.iterrows())

            rows.append({
                "title": f"{ym} | MONTH | {r['item_name']}",
                "base_ym": ym,
                "period_type": "MONTH",
                "group": str(meta["group"]),
                "flow": str(meta["flow"]),
                "item_key": key,
                "item_name": str(r["item_name"]),
                "amt_mn": safe_round(r["amt_mn"], 2),
                "yoy_amt": safe_round(r["yoy_amt"], 1),
                "mom_amt": safe_round(r["mom_amt"], 1),
                "unit_price": safe_round(r["unit_price"], 1),
                "mom_prc": safe_round(r["mom_prc"], 1),
                "is_ath": bool(r["is_ath"]),
                "countries": top_countries,
                "updated_at": str(meta.get("updated_at", kst_today())),
            })

    t_df = df[df["period_type"].isin(["10D", "20D"])].copy()
    if not t_df.empty:
        t_df["p_rank"] = t_df["period_type"].map({"10D": 1, "20D": 2})
        latest_t = t_df.sort_values(["base_ym", "p_rank"]).iloc[-1]
        t_ym = str(latest_t["base_ym"])
        t_period = str(latest_t["period_type"])
        t_metrics = calc_metrics(df, t_ym, t_period)
        t_meta_sub = t_df[(t_df["base_ym"] == t_ym) & (t_df["period_type"] == t_period)].set_index("item_key")

        for key in TENTATIVE_FOCUS_KEYS:
            sub_r = t_metrics[t_metrics["item_key"] == key]
            if sub_r.empty:
                continue
            r = sub_r.iloc[0]
            meta = t_meta_sub.loc[key]
            rows.append({
                "title": f"{t_ym} | {t_period} | {r['item_name']}",
                "base_ym": t_ym,
                "period_type": t_period,
                "group": str(meta["group"]),
                "flow": str(meta["flow"]),
                "item_key": key,
                "item_name": str(r["item_name"]),
                "amt_mn": safe_round(r["amt_mn"], 2),
                "yoy_amt": safe_round(r["yoy_amt"], 1),
                "mom_amt": safe_round(r["mom_amt"], 1),
                "unit_price": 0.0,
                "mom_prc": 0.0,
                "is_ath": False,
                "countries": "",
                "updated_at": str(meta.get("updated_at", kst_today())),
            })

    return rows


def _rt(text: str) -> dict:
    return {"rich_text": [{"type": "text", "text": {"content": str(text)[:2000]}}]}


def find_page_by_title(headers: dict, db_id: str, title_prop: str, title_val: str):
    res = notion_request(
        "POST",
        f"/databases/{db_id}/query",
        headers,
        {"filter": {"property": title_prop, "title": {"equals": title_val}}, "page_size": 1},
    )
    results = res.get("results", [])
    return results[0]["id"] if results else None


def sync_items_to_notion(headers: dict, db_id: str, rows: list):
    title_prop = ensure_db_schema(headers, db_id, ITEM_DB_SCHEMA)
    created, updated = 0, 0
    for r in rows:
        props = {
            title_prop: {"title": [{"type": "text", "text": {"content": r["title"]}}]},
            "기준월": _rt(r["base_ym"]),
            "구간": {"select": {"name": r["period_type"]}},
            "섹터": {"select": {"name": r["group"]}},
            "구분": {"select": {"name": r["flow"]}},
            "품목코드": _rt(r["item_key"]),
            "품목명": _rt(r["item_name"]),
            "금액($mn)": {"number": r["amt_mn"]},
            "YoY(%)": {"number": r["yoy_amt"]},
            "MoM(%)": {"number": r["mom_amt"]},
            "단가($/kg)": {"number": r["unit_price"]},
            "단가_MoM(%)": {"number": r["mom_prc"]},
            "ATH": {"checkbox": r["is_ath"]},
            "주요국비중": _rt(r["countries"]),
            "업데이트일": {"date": {"start": r["updated_at"]}},
        }
        page_id = find_page_by_title(headers, db_id, title_prop, r["title"])
        if page_id:
            notion_request("PATCH", f"/pages/{page_id}", headers, {"properties": props})
            updated += 1
        else:
            notion_request("POST", "/pages", headers, {"parent": {"database_id": db_id}, "properties": props})
            created += 1
    print(f"Notion 품목 DB 적재 완료: 신규 {created}건, 갱신 {updated}건")


def _line_to_notion_rich_text(line: str) -> list:
    parts = re.split(r"(\*[^*\n]+\*)", line[:2000])
    rich = []
    for p in parts:
        if not p:
            continue
        if p.startswith("*") and p.endswith("*") and len(p) >= 2:
            rich.append({"type": "text", "text": {"content": p[1:-1]}, "annotations": {"bold": True}})
        else:
            rich.append({"type": "text", "text": {"content": p}})
    return rich or [{"type": "text", "text": {"content": ""}}]


def sync_report_to_notion(headers: dict, report_db_id: str, summary_path: str, meta_path: str):
    if not os.path.exists(summary_path) or not os.path.exists(meta_path):
        print("요약 파일이 없어 Notion 리포트 페이지 적재를 건너뜁니다.")
        return

    with open(summary_path, encoding="utf-8") as f:
        summary_text = f.read()
    with open(meta_path, encoding="utf-8") as f:
        meta = json.load(f)

    title_prop = ensure_db_schema(headers, report_db_id, REPORT_DB_SCHEMA)
    title_val = (
        f"[관세청 트래킹] 잠정 {meta['latest_tent_ym']}({meta['latest_tent_period']})"
        f" · 월간 {meta['latest_month_ym']} | {meta.get('brand', BRAND_TAG)}"
    )
    props = {
        title_prop: {"title": [{"type": "text", "text": {"content": title_val}}]},
        "기준월": _rt(meta["latest_month_ym"]),
        "구간": {"select": {"name": meta["latest_tent_period"]}},
        "작성일": {"date": {"start": kst_today()}},
        "출처": _rt(f"관세청 수출입무역통계 | {meta.get('brand', BRAND_TAG)}"),
    }
    blocks = [
        {
            "object": "block",
            "type": "paragraph",
            "paragraph": {"rich_text": _line_to_notion_rich_text(line)},
        }
        for line in summary_text.splitlines()
        if line.strip()
    ]

    page_id = find_page_by_title(headers, report_db_id, title_prop, title_val)
    if page_id:
        notion_request("PATCH", f"/pages/{page_id}", headers, {"properties": props})
        existing = notion_request("GET", f"/blocks/{page_id}/children?page_size=100", headers)
        for blk in existing.get("results", []):
            notion_request("DELETE", f"/blocks/{blk['id']}", headers)
        for i in range(0, len(blocks), 100):
            notion_request("PATCH", f"/blocks/{page_id}/children", headers, {"children": blocks[i : i + 100]})
        print(f"Notion 요약 리포트 갱신 완료: {title_val}")
    else:
        notion_request(
            "POST",
            "/pages",
            headers,
            {"parent": {"database_id": report_db_id}, "properties": props, "children": blocks[:100]},
        )
        print(f"Notion 요약 리포트 생성 완료: {title_val}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Sync customs trade DB and summary report to Notion")
    parser.add_argument("--dry-run", action="store_true", help="Build rows locally and preview without calling Notion API")
    parser.add_argument("--months", type=int, default=1, help="Number of latest MONTH periods to sync (default: 1)")
    args = parser.parse_args()

    df = pd.read_csv(DB_PATH)
    cdf = pd.read_csv(COUNTRY_DB_PATH) if os.path.exists(COUNTRY_DB_PATH) else pd.DataFrame()
    rows = build_item_rows(df, cdf, months_limit=max(1, args.months))

    if args.dry_run:
        print(f"[DRY-RUN] Notion 적재 대상 행: 총 {len(rows)}건")
        for sample in rows[:3] + rows[-2:]:
            print(" ", sample)
        raise SystemExit(0)

    api_key = os.environ.get("NOTION_API_KEY", "").strip()
    item_db_id = os.environ.get("NOTION_DATABASE_ID", "").strip()
    report_db_id = os.environ.get("NOTION_REPORT_DB_ID", "").strip()

    if not api_key:
        print("NOTION_API_KEY 미설정 — Notion 적재를 생략합니다.")
        raise SystemExit(0)

    hdrs = notion_headers(api_key)
    if item_db_id:
        sync_items_to_notion(hdrs, item_db_id, rows)
    else:
        print("NOTION_DATABASE_ID 미설정 — 품목 DB 적재를 생략합니다.")

    if report_db_id:
        sync_report_to_notion(
            hdrs,
            report_db_id,
            os.path.join(OUT_DIR, "latest_summary.txt"),
            os.path.join(OUT_DIR, "latest_meta.json"),
        )
    else:
        print("NOTION_REPORT_DB_ID 미설정 — 요약 리포트 페이지 적재를 생략합니다.")
