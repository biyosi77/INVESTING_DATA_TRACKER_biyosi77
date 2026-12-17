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
from report_and_viz import BRAND_TAG, COUNTRY_DB_PATH, DB_PATH, OUT_DIR, REGIONAL_DB_PATH, calc_metrics, shift_ym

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

CHART_SECTIONS = [
    (
        "1. 반도체 메모리 수출",
        [
            ("chart_01_mem_dram.png", "01. DRAM (모듈제외 / 모듈)"),
            ("chart_02_mem_hbm_nand.png", "02. MCP(HBM) / NAND"),
            ("chart_03_mem_ssd_total.png", "03. SSD / 메모리 전체"),
        ],
    ),
    (
        "2. 기판 · 패키징 소재 · IT부품 수출",
        [
            ("chart_04_sub_ccl_probe.png", "04. CCL / 프로브카드"),
            ("chart_05_sub_pcb_fpcb.png", "05. PCB(경성) / FPCB(연성)"),
            ("chart_06_sub_mlcc_lead.png", "06. MLCC / 리드프레임"),
            ("chart_07_sub_solder_pi.png", "07. 솔더볼 / PI필름"),
        ],
    ),
    (
        "3. 반도체 장비 수출입 (CAPEX · 국가별 비중)",
        [
            ("chart_08_equip_import.png", "08. 반도체 장비 수입 (국내 CAPEX)"),
            ("chart_09_equip_export.png", "09. 반도체 장비 수출"),
        ],
    ),
    (
        "4. 전력기기 · 변압기 수출",
        [
            ("chart_10_power_uhv.png", "10. 변압기 전체 / 초고압(10,000kVA초과)"),
            ("chart_11_power_med_dry.png", "11. 중대형 유입식 / 건식 대형 변압기"),
        ],
    ),
    (
        "5. 2차전지 수출입 (셀 · 양극재 · 원재료)",
        [
            ("chart_12_bat_cell_cathode.png", "12. 리튬이온전지 · EV/ESS · 양극재(NCM/NCA)"),
            ("chart_13_bat_materials.png", "13. 수산화리튬 수입 · 동박 · 음극재"),
        ],
    ),
    (
        "6. K-뷰티 · 가정용 미용기기 · 에스테틱",
        [
            ("chart_14_cosmetics_global.png", "14. 화장품 전체 · 유럽 물류거점(NL/GB/PL) · 세부 품목"),
            ("chart_15_beauty_dev_toxin.png", "15. 가정용 미용기기(에이피알) · 보툴리눔 톡신"),
            ("chart_16_regional_beauty.png", "16. 지자체 톡신(춘천/화성/청주) · 강릉(파마리서치)"),
        ],
    ),
    (
        "7. AI 광통신 · 통신장비 & 지자체 프록시",
        [
            ("chart_17_optical_telecom.png", "17. 광케이블 · 광섬유 · 광전송 · 기지국 안테나"),
            ("chart_18_regional_optical.png", "18. 지자체 프록시 (안산 RFM · 광주북구 오이 · 화성 광학검사)"),
        ],
    ),
]


def kst_today() -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=9)).strftime("%Y-%m-%d")


def normalize_notion_id(raw: str) -> str:
    if not raw:
        return ""
    clean = raw.strip().split("?")[0].rstrip("/")
    m_uuid = re.findall(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", clean)
    if m_uuid:
        return m_uuid[-1]
    m_hex = re.findall(r"[0-9a-fA-F]{32}", clean)
    return m_hex[-1] if m_hex else clean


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


def resolve_or_create_database(
    headers: dict, target_id: str, default_title: str, required_props: dict
) -> tuple[str, str]:
    """Resolve a Notion database ID (or auto-create an inline DB inside a parent page) and ensure schema."""
    resp = requests.get(f"{NOTION_API_BASE}/databases/{target_id}", headers=headers, timeout=20)
    time.sleep(0.35)
    if resp.ok:
        props = resp.json().get("properties", {})
        title_prop = next((name for name, cfg in props.items() if cfg.get("type") == "title"), "이름")
        missing = {k: v for k, v in required_props.items() if k not in props}
        if missing:
            notion_request("PATCH", f"/databases/{target_id}", headers, {"properties": missing})
        return target_id, title_prop

    if resp.status_code == 400 and "is a page" in resp.text:
        children = notion_request("GET", f"/blocks/{target_id}/children?page_size=100", headers)
        for blk in children.get("results", []):
            if blk.get("type") == "child_database":
                return resolve_or_create_database(headers, blk["id"], default_title, required_props)

        created = notion_request(
            "POST",
            "/databases",
            headers,
            {
                "parent": {"type": "page_id", "page_id": target_id},
                "is_inline": True,
                "title": [{"type": "text", "text": {"content": default_title}}],
                "properties": {"이름": {"title": {}}, **required_props},
            },
        )
        return created["id"], "이름"

    raise RuntimeError(f"Notion API error ({resp.status_code} /databases/{target_id}): {resp.text}")


def build_item_rows(df: pd.DataFrame, cdf: pd.DataFrame, months_limit: int = 1, rdf: pd.DataFrame = None) -> list:
    """Build normalized item-level rows for Notion DB from trade_db.csv, trade_country_db.csv & trade_regional_db.csv."""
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

    t_df = df[(df["period_type"].isin(["10D", "20D"])) & (df["group"] == "TENTATIVE")].copy()
    if not t_df.empty:
        t_df["p_rank"] = t_df["period_type"].map({"10D": 1, "20D": 2})
        latest_t = t_df.sort_values(["base_ym", "p_rank"]).iloc[-1]
        t_ym = str(latest_t["base_ym"])
        t_period = str(latest_t["period_type"])
        t_metrics = calc_metrics(t_df, t_ym, t_period)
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

    man_df = df[(df["period_type"].isin(["10D", "20D"])) & (df["group"] != "TENTATIVE")].copy()
    if not man_df.empty:
        man_df["p_rank"] = man_df["period_type"].map({"10D": 1, "20D": 2})
        latest_man = man_df.sort_values(["base_ym", "p_rank"]).iloc[-1]
        man_ym = str(latest_man["base_ym"])
        man_pt = str(latest_man["period_type"])
        man_sub = man_df[(man_df["base_ym"] == man_ym) & (man_df["period_type"] == man_pt)]
        prev_m_rows = m_df[m_df["base_ym"] == shift_ym(man_ym, -1)].set_index("item_key")

        for _, mr in man_sub.iterrows():
            key = str(mr["item_key"])
            prc = float(mr["unit_price_kg"])
            mom_prc = 0.0
            if key in prev_m_rows.index and prc > 0:
                prev_prc = float(prev_m_rows.loc[key, "unit_price_kg"])
                if prev_prc > 0:
                    mom_prc = ((prc / prev_prc) - 1.0) * 100.0
            rows.append({
                "title": f"{man_ym} | {man_pt} | {mr['item_name']}",
                "base_ym": man_ym,
                "period_type": man_pt,
                "group": str(mr["group"]),
                "flow": str(mr["flow"]),
                "item_key": key,
                "item_name": str(mr["item_name"]),
                "amt_mn": safe_round(float(mr["amount_usd"]) / 1_000_000.0, 2),
                "yoy_amt": None,
                "mom_amt": None,
                "unit_price": safe_round(prc, 1),
                "mom_prc": safe_round(mom_prc, 1),
                "is_ath": False,
                "countries": "",
                "updated_at": str(mr.get("updated_at", kst_today())),
            })

    if rdf is not None and not rdf.empty:
        r_m = rdf[rdf["period_type"] == "MONTH"].copy()
        if "unit_price_kg" not in r_m.columns:
            r_m["unit_price_kg"] = 0.0
        target_reg_months = sorted(r_m["base_ym"].unique())[-months_limit:]
        for ym in target_reg_months:
            r_metrics = calc_metrics(r_m, ym, "MONTH")
            r_meta_sub = r_m[r_m["base_ym"] == ym].set_index("item_key")
            for _, r in r_metrics.iterrows():
                key = r["item_key"]
                meta = r_meta_sub.loc[key]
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
                    "unit_price": 0.0,
                    "mom_prc": 0.0,
                    "is_ath": bool(r["is_ath"]),
                    "countries": str(meta.get("region_label", "")),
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
    resolved_db_id, title_prop = resolve_or_create_database(
        headers, db_id, "관세청 품목별 수출입 DB", ITEM_DB_SCHEMA
    )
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
        page_id = find_page_by_title(headers, resolved_db_id, title_prop, r["title"])
        if page_id:
            notion_request("PATCH", f"/pages/{page_id}", headers, {"properties": props})
            updated += 1
        else:
            notion_request("POST", "/pages", headers, {"parent": {"database_id": resolved_db_id}, "properties": props})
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


def upload_image_to_notion(headers: dict, file_path: str) -> str:
    """Upload a local PNG image to Notion via File Upload API and return its file_upload ID."""
    created = notion_request("POST", "/file_uploads", headers, {"mode": "single_part"})
    upload_id = created["id"]

    upload_headers = {
        "Authorization": headers["Authorization"],
        "Notion-Version": headers["Notion-Version"],
    }
    with open(file_path, "rb") as f:
        resp = requests.post(
            f"{NOTION_API_BASE}/file_uploads/{upload_id}/send",
            headers=upload_headers,
            files={"file": (os.path.basename(file_path), f, "image/png")},
            timeout=60,
        )
    if not resp.ok:
        raise RuntimeError(f"Notion File Upload error ({resp.status_code} {os.path.basename(file_path)}): {resp.text}")
    time.sleep(0.35)
    return upload_id


def build_chart_blocks(headers: dict, out_dir: str) -> tuple[list, int]:
    """Upload rendered chart PNGs in out_dir and build Notion section heading + image blocks."""
    known_names = set()
    active_sections = []
    for section_title, items in CHART_SECTIONS:
        found = []
        for fname, caption in items:
            known_names.add(fname)
            fpath = os.path.join(out_dir, fname)
            if os.path.exists(fpath):
                found.append((fpath, caption))
        if found:
            active_sections.append((section_title, found))

    if os.path.isdir(out_dir):
        extra = [
            (os.path.join(out_dir, fname), os.path.splitext(fname)[0])
            for fname in sorted(os.listdir(out_dir))
            if fname.startswith("chart_") and fname.endswith(".png") and fname not in known_names
        ]
        if extra:
            active_sections.append(("8. 기타 차트", extra))

    total_imgs = sum(len(items) for _, items in active_sections)
    if total_imgs == 0:
        return [], 0

    blocks = [
        {"object": "block", "type": "divider", "divider": {}},
        {
            "object": "block",
            "type": "heading_2",
            "heading_2": {
                "rich_text": [{"type": "text", "text": {"content": f"📊 주요 섹터 차트 (총 {total_imgs}장)"}}]
            },
        },
    ]

    uploaded_count = 0
    for section_title, items in active_sections:
        blocks.append(
            {
                "object": "block",
                "type": "heading_3",
                "heading_3": {"rich_text": [{"type": "text", "text": {"content": section_title}}]},
            }
        )
        for fpath, caption in items:
            upload_id = upload_image_to_notion(headers, fpath)
            uploaded_count += 1
            blocks.append(
                {
                    "object": "block",
                    "type": "image",
                    "image": {
                        "type": "file_upload",
                        "file_upload": {"id": upload_id},
                        "caption": [{"type": "text", "text": {"content": caption}}],
                    },
                }
            )

    return blocks, uploaded_count


def sync_report_to_notion(headers: dict, report_db_id: str, summary_path: str, meta_path: str):
    if not os.path.exists(summary_path) or not os.path.exists(meta_path):
        print("요약 파일이 없어 Notion 리포트 페이지 적재를 건너뜁니다.")
        return

    with open(summary_path, encoding="utf-8") as f:
        summary_text = f.read()
    with open(meta_path, encoding="utf-8") as f:
        meta = json.load(f)

    resolved_db_id, title_prop = resolve_or_create_database(
        headers, report_db_id, "관세청 수출입 리포트 아카이브", REPORT_DB_SCHEMA
    )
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
    chart_blocks, img_count = build_chart_blocks(headers, OUT_DIR)
    blocks.extend(chart_blocks)

    page_id = find_page_by_title(headers, resolved_db_id, title_prop, title_val)
    if page_id:
        notion_request("PATCH", f"/pages/{page_id}", headers, {"properties": props})
        cursor = None
        while True:
            q = f"/blocks/{page_id}/children?page_size=100" + (f"&start_cursor={cursor}" if cursor else "")
            existing = notion_request("GET", q, headers)
            for blk in existing.get("results", []):
                notion_request("DELETE", f"/blocks/{blk['id']}", headers)
            if not existing.get("has_more"):
                break
            cursor = existing.get("next_cursor")
        for i in range(0, len(blocks), 100):
            notion_request("PATCH", f"/blocks/{page_id}/children", headers, {"children": blocks[i : i + 100]})
        print(f"Notion 요약 리포트 갱신 완료: {title_val} (차트 이미지 {img_count}장 첨부)")
    else:
        created = notion_request(
            "POST",
            "/pages",
            headers,
            {"parent": {"database_id": resolved_db_id}, "properties": props, "children": blocks[:100]},
        )
        for i in range(100, len(blocks), 100):
            notion_request("PATCH", f"/blocks/{created['id']}/children", headers, {"children": blocks[i : i + 100]})
        print(f"Notion 요약 리포트 생성 완료: {title_val} (차트 이미지 {img_count}장 첨부)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Sync customs trade DB and summary report to Notion")
    parser.add_argument("--dry-run", action="store_true", help="Build rows locally and preview without calling Notion API")
    parser.add_argument("--months", type=int, default=1, help="Number of latest MONTH periods to sync (default: 1)")
    parser.add_argument("--report-only", action="store_true", help="Sync only the summary report archive page")
    args = parser.parse_args()

    df = pd.read_csv(DB_PATH)
    cdf = pd.read_csv(COUNTRY_DB_PATH) if os.path.exists(COUNTRY_DB_PATH) else pd.DataFrame()
    rdf = pd.read_csv(REGIONAL_DB_PATH) if os.path.exists(REGIONAL_DB_PATH) else pd.DataFrame()
    rows = build_item_rows(df, cdf, months_limit=max(1, args.months), rdf=rdf)

    if args.dry_run:
        print(f"[DRY-RUN] Notion 적재 대상 행: 총 {len(rows)}건")
        for sample in rows[:3] + rows[-2:]:
            print(" ", sample)
        raise SystemExit(0)

    api_key = os.environ.get("NOTION_API_KEY", "").strip()
    item_db_id = normalize_notion_id(os.environ.get("NOTION_DATABASE_ID", ""))
    report_db_id = normalize_notion_id(os.environ.get("NOTION_REPORT_DB_ID", ""))

    if not api_key:
        print("NOTION_API_KEY 미설정 — Notion 적재를 생략합니다.")
        raise SystemExit(0)

    hdrs = notion_headers(api_key)
    if not args.report_only:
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
