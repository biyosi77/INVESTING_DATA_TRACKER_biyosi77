import os
import sys
import time
from datetime import datetime, timedelta, timezone
import requests
import pandas as pd
from items_config import COUNTRY_KO_MAP, REGIONAL_ITEMS, TENTATIVE_ITEMS, TRACKING_ITEMS

DB_PATH = "data/trade_db.csv"
COUNTRY_DB_PATH = "data/trade_country_db.csv"
REGIONAL_DB_PATH = "data/trade_regional_db.csv"

INDEX_URL = "https://tradedata.go.kr/cts/index.do"
TRADE_URL = "https://tradedata.go.kr/cts/hmpg/retrieveTrade.do"
TENTATIVE_URL = "https://tradedata.go.kr/cts/hmpg/retrieveTentativeValues.do"
REGION_URL = "https://tradedata.go.kr/cts/hmpg/retrieveTradeRegion.do"

BASE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Referer": INDEX_URL,
}
AJAX_HEADERS = {
    "Referer": INDEX_URL,
    "X-Requested-With": "XMLHttpRequest",
    "isAjax": "true",
}


class CustomsSession:
    """Manages session cookies and retries for tradedata.go.kr AJAX endpoints."""

    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update(BASE_HEADERS)
        self.warm_up()

    def warm_up(self):
        self.session.get(INDEX_URL, timeout=15).raise_for_status()

    def post_json(self, url: str, data: dict, retries: int = 3) -> dict:
        last_err = None
        for attempt in range(retries):
            try:
                res = self.session.post(url, data=data, headers=AJAX_HEADERS, timeout=20)
                res.raise_for_status()
                payload = res.json()
                if payload.get("error") == "true":
                    raise RuntimeError(payload.get("message", "API returned error"))
                return payload
            except Exception as exc:
                last_err = exc
                time.sleep(0.5 * (attempt + 1))
                try:
                    self.warm_up()
                except Exception:
                    pass
        raise RuntimeError(f"Request failed after {retries} attempts ({url}): {last_err}")


def parse_num(val) -> float:
    if val is None:
        return 0.0
    s = str(val).replace(",", "").strip()
    if not s or s == "-":
        return 0.0
    return float(s)


def kst_now() -> datetime:
    return datetime.now(timezone.utc) + timedelta(hours=9)


def fetch_customs_monthly_range(
    client: CustomsSession,
    hsk_code: str,
    start_ym_compact: str,
    end_ym_compact: str,
    country_codes=None,
):
    """
    Fetch monthly HS statistics from tradedata.go.kr for [start_ym_compact, end_ym_compact] (YYYYMM).
    When country_codes is None, returns { 'YYYY-MM': (exp_usd, exp_kg, imp_usd, imp_kg) }.
    When country_codes is provided, returns { ('YYYY-MM', cnty_cd): (exp_usd, imp_usd) }.
    """
    col = f"HS{len(hsk_code)}_SGN"
    is_country = country_codes is not None
    page = 1
    page_size = 500
    fetched = 0
    total_count = None

    totals_by_ym = {}
    totals_by_country = {}

    while True:
        params = {
            "tradeKind": "ETS_MNK_1020000E" if is_country else "ETS_MNK_1020000A",
            "priodKind": "MON",
            "priodFr": start_ym_compact,
            "priodTo": end_ym_compact,
            "statsBase": "acptDd",
            "ttwgTpcd": "1",
            "selectPaging": str(page),
            "showPagingLine": str(page_size),
            "sortColumn": "",
            "sortOrder": "",
            "hsSgnGrpCol": col,
            "hsSgnWhrCol": col,
            "hsSgn": hsk_code,
            "subHsSgn": "N",
        }
        if is_country:
            params["cntyNm"] = ",".join(COUNTRY_KO_MAP[c] for c in country_codes)

        data = client.post_json(TRADE_URL, params)
        if total_count is None:
            total_count = int(data.get("count", 0) or 0)
        items = data.get("items", [])
        if not items:
            break

        for it in items:
            priod_title = str(it.get("priodTitle", "")).strip()
            if not priod_title or priod_title == "총계" or "." not in priod_title:
                continue
            ym = priod_title.replace(".", "-")
            exp_usd = parse_num(it.get("expUsdAmt")) * 1000.0
            imp_usd = parse_num(it.get("impUsdAmt")) * 1000.0

            if is_country:
                cnty_cd = str(it.get("cntyCd", "")).strip()
                if not cnty_cd or cnty_cd not in country_codes:
                    continue
                prev = totals_by_country.get((ym, cnty_cd), (0.0, 0.0))
                totals_by_country[(ym, cnty_cd)] = (prev[0] + exp_usd, prev[1] + imp_usd)
            else:
                exp_kg = parse_num(it.get("expTtwg"))
                imp_kg = parse_num(it.get("impTtwg"))
                prev = totals_by_ym.get(ym, (0.0, 0.0, 0.0, 0.0))
                totals_by_ym[ym] = (
                    prev[0] + exp_usd,
                    prev[1] + exp_kg,
                    prev[2] + imp_usd,
                    prev[3] + imp_kg,
                )

        fetched += len(items)
        if fetched >= total_count:
            break
        page += 1
        time.sleep(0.05)

    return totals_by_country if is_country else totals_by_ym


def fetch_tentative_range(
    client: CustomsSession,
    start_ym_compact: str,
    end_ym_compact: str,
    period_type: str,
) -> pd.DataFrame:
    """Fetch free 10D ('1') or 20D ('2') tentative top-10 trade data from tradedata.go.kr."""
    priod_date = "1" if period_type == "10D" else "2"
    today_str = kst_now().strftime("%Y-%m-%d")
    records = []

    for imex in ("E", "I"):
        flow_items = [cfg for cfg in TENTATIVE_ITEMS if cfg["imex"] == imex]
        page = 1
        page_size = 200
        fetched = 0
        total_count = None

        while True:
            params = {
                "statsKind": "ETS_MNK_1050000A",
                "imexTpcd": imex,
                "priodKind": "MON",
                "priodFr": start_ym_compact,
                "priodTo": end_ym_compact,
                "priodDate": priod_date,
                "selectPaging": str(page),
                "showPagingLine": str(page_size),
                "sortColumn": "",
                "sortOrder": "",
            }
            data = client.post_json(TENTATIVE_URL, params)
            if total_count is None:
                total_count = int(data.get("count", 0) or 0)
            items = data.get("items", [])
            if not items:
                break

            for it in items:
                priod_mon = str(it.get("priodMon", "")).strip()
                if len(priod_mon) != 6 or not priod_mon.isdigit():
                    continue
                base_ym = f"{priod_mon[:4]}-{priod_mon[4:6]}"
                for cfg in flow_items:
                    amt_usd = parse_num(it.get(cfg["field"])) * 1000.0
                    records.append({
                        "base_ym": base_ym,
                        "period_type": period_type,
                        "item_key": cfg["item_key"],
                        "item_name": cfg["name"],
                        "group": "TENTATIVE",
                        "flow": cfg["flow"],
                        "amount_usd": round(amt_usd, 2),
                        "weight_kg": 0.0,
                        "unit_price_kg": 0.0,
                        "updated_at": today_str,
                    })

            fetched += len(items)
            if fetched >= total_count:
                break
            page += 1
            time.sleep(0.05)

    return pd.DataFrame(records)


def collect_monthly_range(
    client: CustomsSession,
    start_ym_compact: str,
    end_ym_compact: str,
    item_keys: list = None,
):
    """
    Collect TRACKING_ITEMS (or a subset via item_keys) and country shares across a <=12-month window.
    Caches HSK queries within the call so shared codes are only requested once.
    """
    today_str = kst_now().strftime("%Y-%m-%d")
    selected_items = (
        {k: TRACKING_ITEMS[k] for k in item_keys if k in TRACKING_ITEMS}
        if item_keys is not None
        else TRACKING_ITEMS
    )

    hsk_cache = {}
    country_cache = {}
    available_yms = set()

    unique_hsks = sorted({h for cfg in selected_items.values() for h in cfg["hsk"]})
    for hsk in unique_hsks:
        res = fetch_customs_monthly_range(client, hsk, start_ym_compact, end_ym_compact)
        hsk_cache[hsk] = res
        available_yms.update(res.keys())
        time.sleep(0.04)

    hsk_to_countries = {}
    for cfg in selected_items.values():
        if "countries" not in cfg:
            continue
        for h in cfg["hsk"]:
            hsk_to_countries.setdefault(h, set()).update(cfg["countries"])

    for hsk in sorted(hsk_to_countries.keys()):
        res = fetch_customs_monthly_range(
            client, hsk, start_ym_compact, end_ym_compact, country_codes=sorted(hsk_to_countries[hsk])
        )
        country_cache[hsk] = res
        time.sleep(0.04)

    sorted_yms = sorted(available_yms)
    records = []
    country_records = []

    for ym in sorted_yms:
        for item_key, cfg in selected_items.items():
            tot_dlr, tot_wgt = 0.0, 0.0
            for hsk in cfg["hsk"]:
                e_dlr, e_wgt, i_dlr, i_wgt = hsk_cache[hsk].get(ym, (0.0, 0.0, 0.0, 0.0))
                if cfg["flow"] == "EXP":
                    tot_dlr += e_dlr
                    tot_wgt += e_wgt
                else:
                    tot_dlr += i_dlr
                    tot_wgt += i_wgt

            unit_price = (tot_dlr / tot_wgt) if tot_wgt > 0 else 0.0
            records.append({
                "base_ym": ym,
                "period_type": "MONTH",
                "item_key": item_key,
                "item_name": cfg["name"],
                "group": cfg["group"],
                "flow": cfg["flow"],
                "amount_usd": round(tot_dlr, 2),
                "weight_kg": round(tot_wgt, 2),
                "unit_price_kg": round(unit_price, 2),
                "updated_at": today_str,
            })

            if "countries" in cfg and tot_dlr > 0:
                for nat in cfg["countries"]:
                    c_dlr = 0.0
                    for hsk in cfg["hsk"]:
                        e_d, i_d = country_cache[hsk].get((ym, nat), (0.0, 0.0))
                        c_dlr += e_d if cfg["flow"] == "EXP" else i_d
                    country_records.append({
                        "base_ym": ym,
                        "item_key": item_key,
                        "country": nat,
                        "amount_usd": round(c_dlr, 2),
                        "share_pct": round((c_dlr / tot_dlr) * 100, 2),
                    })

    return pd.DataFrame(records), pd.DataFrame(country_records)


def fetch_regional_monthly_range(
    client: CustomsSession,
    sido_cd: str,
    sgg_cd: str,
    hsk_code: str,
    start_ym_compact: str,
    end_ym_compact: str,
) -> dict:
    """
    Fetch municipal-level (시·군·구) monthly HS statistics from tradedata.go.kr.
    Returns { 'YYYY-MM': (exp_usd, imp_usd) }.
    """
    col = f"HS{len(hsk_code)}_SGN"
    page = 1
    page_size = 200
    fetched = 0
    total_count = None
    totals_by_ym = {}

    while True:
        params = {
            "tradeKind": "ETS_MNK_1040000A",
            "sidosggKind": "sgg",
            "priodKind": "MON",
            "priodFr": start_ym_compact,
            "priodTo": end_ym_compact,
            "statsBase": "acptDd",
            "sidoCd": sido_cd,
            "sggCd": sgg_cd,
            "hsSgnGrpCol": col,
            "hsSgnWhrCol": col,
            "hsSgn": hsk_code,
            "subHsSgn": "N",
            "selectPaging": str(page),
            "showPagingLine": str(page_size),
            "sortColumn": "",
            "sortOrder": "",
        }
        data = client.post_json(REGION_URL, params)
        if total_count is None:
            total_count = int(data.get("count", 0) or 0)
        items = data.get("items", [])
        if not items:
            break

        for it in items:
            priod_title = str(it.get("priodTitle", "")).strip()
            if not priod_title or priod_title == "총계" or "." not in priod_title:
                continue
            ym = priod_title.replace(".", "-")
            exp_usd = parse_num(it.get("expUsdAmt")) * 1000.0
            imp_usd = parse_num(it.get("impUsdAmt")) * 1000.0
            prev = totals_by_ym.get(ym, (0.0, 0.0))
            totals_by_ym[ym] = (prev[0] + exp_usd, prev[1] + imp_usd)

        fetched += len(items)
        if fetched >= total_count:
            break
        page += 1
        time.sleep(0.05)

    return totals_by_ym


def collect_regional_range(
    client: CustomsSession,
    start_ym_compact: str,
    end_ym_compact: str,
    item_keys: list = None,
) -> pd.DataFrame:
    """
    Collect REGIONAL_ITEMS (municipal proxies) across a <=12-month window.
    Caches (sido_cd, sgg_cd, hsk) queries to avoid duplicate requests.
    """
    today_str = kst_now().strftime("%Y-%m-%d")
    selected = (
        {k: REGIONAL_ITEMS[k] for k in item_keys if k in REGIONAL_ITEMS}
        if item_keys is not None
        else REGIONAL_ITEMS
    )
    if not selected:
        return pd.DataFrame()

    cache = {}
    available_yms = set()
    unique_queries = sorted({
        (sido_cd, sgg_cd, hsk)
        for cfg in selected.values()
        for sido_cd, sgg_cd in cfg["regions"]
        for hsk in cfg["hsk"]
    })

    for sido_cd, sgg_cd, hsk in unique_queries:
        res = fetch_regional_monthly_range(
            client, sido_cd, sgg_cd, hsk, start_ym_compact, end_ym_compact
        )
        cache[(sido_cd, sgg_cd, hsk)] = res
        available_yms.update(res.keys())
        time.sleep(0.04)

    records = []
    for ym in sorted(available_yms):
        for item_key, cfg in selected.items():
            tot_dlr = 0.0
            for sido_cd, sgg_cd in cfg["regions"]:
                for hsk in cfg["hsk"]:
                    e_dlr, i_dlr = cache[(sido_cd, sgg_cd, hsk)].get(ym, (0.0, 0.0))
                    tot_dlr += e_dlr if cfg["flow"] == "EXP" else i_dlr
            records.append({
                "base_ym": ym,
                "period_type": "MONTH",
                "item_key": item_key,
                "item_name": cfg["name"],
                "region_label": cfg["region_label"],
                "group": cfg["group"],
                "flow": cfg["flow"],
                "amount_usd": round(tot_dlr, 2),
                "updated_at": today_str,
            })

    return pd.DataFrame(records)


def upsert_csv(df_new: pd.DataFrame, path: str, keys: list):
    if df_new.empty:
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):
        df_old = pd.read_csv(path)
        df_merged = pd.concat([df_old, df_new], ignore_index=True)
        df_merged = df_merged.drop_duplicates(subset=keys, keep="last")
    else:
        df_merged = df_new
    df_merged = df_merged.sort_values(by=keys).reset_index(drop=True)
    df_merged.to_csv(path, index=False, encoding="utf-8-sig")


def run_verify_sample():
    client = CustomsSession()
    print("=== [검증 1] 2026-11 월간(MONTH) 정답지 벤치마크 대조 ===")
    df_m, df_c = collect_monthly_range(client, "202611", "202611")
    benchmarks = [
        ("MEMORY_TOTAL", 40308.0, 97026.0),
        ("DRAM_EX_MOD", 21802.0, 97815.0),
        ("NAND", 3140.0, 107913.0),
        ("MCP_HBM", 13974.0, 103366.0),
        ("DRAM_MOD", 16653.0, 60386.0),
        ("MLCC", 157.0, 258.2),
        ("PCB_RIGID", 346.7, 284.8),
        ("FPCB", 198.6, 701.2),
        ("LEAD_FRAME", 45.9, 156.7),
        ("SOLDER_BALL", 8.5, 159.3),
    ]
    print(f"{'ITEM':<14} | {'ACTUAL($mn)':>11} | {'BENCH($mn)':>10} | {'DIFF%':>7} | {'ACTUAL($/kg)':>12} | {'BENCH($/kg)':>11} | {'PDIFF%':>7}")
    print("-" * 92)
    for key, b_mn, b_prc in benchmarks:
        row = df_m[df_m["item_key"] == key].iloc[0]
        act_mn = row["amount_usd"] / 1_000_000.0
        act_prc = row["unit_price_kg"]
        d_mn = ((act_mn / b_mn) - 1.0) * 100.0
        d_prc = ((act_prc / b_prc) - 1.0) * 100.0
        print(f"{key:<14} | {act_mn:11.2f} | {b_mn:10.2f} | {d_mn:+6.2f}% | {act_prc:12.1f} | {b_prc:11.1f} | {d_prc:+6.2f}%")
        assert abs(d_mn) < 5.0, f"{key} 금액 오차 5% 초과: {d_mn:.2f}%"
        assert abs(d_prc) < 5.0, f"{key} 단가 오차 5% 초과: {d_prc:.2f}%"

    print("\n=== [검증 2] 2026-11 반도체장비 수출 국가별 비중 (EQ_EXP_TOTAL) ===")
    c_sub = df_c[df_c["item_key"] == "EQ_EXP_TOTAL"].sort_values("share_pct", ascending=False)
    for _, r in c_sub.iterrows():
        print(f"  {r['country']}: ${r['amount_usd']/1e6:,.2f}mn ({r['share_pct']:.2f}%)")
    assert not c_sub.empty and c_sub["share_pct"].sum() > 50.0, "국가별 비중 조회 실패"

    print("\n=== [검증 3] 2026-12 1~10일(10D) 관세청 무료 잠정치 조회 ===")
    df_t_cur = fetch_tentative_range(client, "202612", "202612", "10D")
    df_t_yoy = fetch_tentative_range(client, "202512", "202512", "10D")
    df_t_mom = fetch_tentative_range(client, "202611", "202611", "10D")
    for key in ["TENT_EXP_TOTAL", "TENT_EXP_SEMI", "TENT_EXP_COMPUTER", "TENT_IMP_SEMI_EQ"]:
        r = df_t_cur[df_t_cur["item_key"] == key].iloc[0]
        r_y = df_t_yoy[df_t_yoy["item_key"] == key].iloc[0]
        r_m = df_t_mom[df_t_mom["item_key"] == key].iloc[0]
        yoy = ((r["amount_usd"] / r_y["amount_usd"]) - 1.0) * 100.0 if r_y["amount_usd"] > 0 else 0.0
        mom = ((r["amount_usd"] / r_m["amount_usd"]) - 1.0) * 100.0 if r_m["amount_usd"] > 0 else 0.0
        print(f"  {r['item_name']}: ${r['amount_usd']/1e6:,.2f}mn ({yoy:+.1f}% YoY, {mom:+.1f}% MoM)")
    assert df_t_cur[df_t_cur["item_key"] == "TENT_EXP_SEMI"]["amount_usd"].iloc[0] > 1e10, "10D 반도체 잠정치 이상"

    print("\n=== [검증 4] Phase 2 (2026-11 월간) & 지자체(2026-10) 벤치마크 대조 ===")
    p2_benchmarks = [
        ("COSMETICS", 1169.4),
        ("BEAUTY_DEV", 43.5),
        ("TOXIN", 42.0),
        ("BAT_NCM", 490.0),
    ]
    for key, b_mn in p2_benchmarks:
        row = df_m[df_m["item_key"] == key].iloc[0]
        act_mn = row["amount_usd"] / 1_000_000.0
        diff_pct = ((act_mn / b_mn) - 1.0) * 100.0
        print(f"  {key:<14}: ${act_mn:8.2f}mn (벤치 ${b_mn:,.1f}mn, 오차 {diff_pct:+.2f}%)")
        assert abs(diff_pct) < 5.0, f"{key} Phase2 오차 5% 초과: {diff_pct:.2f}%"

    df_reg = collect_regional_range(client, "202610", "202610")
    reg_benchmarks = [
        ("REG_CHUNCHEON_TOXIN", 21.0),
        ("REG_GANGNEUNG_COS", 15.0),
    ]
    for key, b_mn in reg_benchmarks:
        row = df_reg[df_reg["item_key"] == key].iloc[0]
        act_mn = row["amount_usd"] / 1_000_000.0
        diff_pct = ((act_mn / b_mn) - 1.0) * 100.0
        print(f"  {key:<20}: ${act_mn:6.2f}mn (벤치 ${b_mn:,.1f}mn, 오차 {diff_pct:+.2f}%)")
        assert abs(diff_pct) < 5.0, f"{key} 지자체 오차 5% 초과: {diff_pct:.2f}%"

    print("\n모든 샘플 검증 통과!")


def run_backfill_regional(start_ym: str = "2018-01", client: CustomsSession = None):
    """Backfill municipal-level proxy metrics from start_ym to present."""
    client = client or CustomsSession()
    now = kst_now()
    start_year = int(start_ym.split("-")[0])
    cur_year, cur_month = now.year, now.month

    for year in range(start_year, cur_year + 1):
        start_m = int(start_ym.split("-")[1]) if year == start_year else 1
        end_m = cur_month if year == cur_year else 12
        s_ym = f"{year:04d}{start_m:02d}"
        e_ym = f"{year:04d}{end_m:02d}"
        print(f"=== Backfill 지자체 수집 중: {year}년 ({s_ym}~{e_ym}) ===", flush=True)
        df_reg = collect_regional_range(client, s_ym, e_ym)
        upsert_csv(df_reg, REGIONAL_DB_PATH, ["base_ym", "period_type", "item_key"])
    print("지자체 백필 완료!", flush=True)


def run_backfill(start_ym: str = "2016-01"):
    client = CustomsSession()
    now = kst_now()
    start_year = int(start_ym.split("-")[0])
    cur_year, cur_month = now.year, now.month

    for year in range(start_year, cur_year + 1):
        start_m = int(start_ym.split("-")[1]) if year == start_year else 1
        end_m = cur_month if year == cur_year else 12
        s_ym = f"{year:04d}{start_m:02d}"
        e_ym = f"{year:04d}{end_m:02d}"
        print(f"=== Backfill MONTH 수집 중: {year}년 ({s_ym}~{e_ym}) ===", flush=True)
        df_main, df_nat = collect_monthly_range(client, s_ym, e_ym)
        upsert_csv(df_main, DB_PATH, ["base_ym", "period_type", "item_key"])
        upsert_csv(df_nat, COUNTRY_DB_PATH, ["base_ym", "item_key", "country"])

    start_compact = start_ym.replace("-", "")
    end_compact = now.strftime("%Y%m")
    for p_type in ("10D", "20D"):
        print(f"=== Backfill {p_type} 잠정치 수집 중 ({start_compact}~{end_compact}) ===", flush=True)
        df_t = fetch_tentative_range(client, start_compact, end_compact, p_type)
        upsert_csv(df_t, DB_PATH, ["base_ym", "period_type", "item_key"])

    run_backfill_regional("2018-01", client=client)
    print("전체 백필 완료!", flush=True)


def run_incremental_update():
    """Refresh latest 2 months of MONTH, 10D, 20D, and municipal regional data."""
    client = CustomsSession()
    now = kst_now()
    prev_month_end = now.replace(day=1) - timedelta(days=1)
    start_compact = prev_month_end.strftime("%Y%m")
    end_compact = now.strftime("%Y%m")

    print(f"정기 수집 실행: 구간={start_compact}~{end_compact} (MONTH / 10D / 20D / 지자체)", flush=True)
    if prev_month_end.year == now.year:
        df_main, df_nat = collect_monthly_range(client, start_compact, end_compact)
        upsert_csv(df_main, DB_PATH, ["base_ym", "period_type", "item_key"])
        upsert_csv(df_nat, COUNTRY_DB_PATH, ["base_ym", "item_key", "country"])
        df_reg = collect_regional_range(client, start_compact, end_compact)
        upsert_csv(df_reg, REGIONAL_DB_PATH, ["base_ym", "period_type", "item_key"])
    else:
        for ym_c in (start_compact, end_compact):
            df_m, df_n = collect_monthly_range(client, ym_c, ym_c)
            upsert_csv(df_m, DB_PATH, ["base_ym", "period_type", "item_key"])
            upsert_csv(df_n, COUNTRY_DB_PATH, ["base_ym", "item_key", "country"])
            df_reg = collect_regional_range(client, ym_c, ym_c)
            upsert_csv(df_reg, REGIONAL_DB_PATH, ["base_ym", "period_type", "item_key"])

    for p_type in ("10D", "20D"):
        df_t = fetch_tentative_range(client, start_compact, end_compact, p_type)
        upsert_csv(df_t, DB_PATH, ["base_ym", "period_type", "item_key"])
    print("DB 저장 완료.", flush=True)


def run_backfill_items(item_keys: list, start_ym: str = "2016-01"):
    """Incrementally backfill only the specified TRACKING_ITEMS keys from start_ym to present."""
    valid_keys = [k for k in item_keys if k in TRACKING_ITEMS]
    if not valid_keys:
        raise ValueError(f"유효한 item_key가 없습니다: {item_keys}")

    client = CustomsSession()
    now = kst_now()
    start_year = int(start_ym.split("-")[0])
    cur_year, cur_month = now.year, now.month

    for year in range(start_year, cur_year + 1):
        start_m = int(start_ym.split("-")[1]) if year == start_year else 1
        end_m = cur_month if year == cur_year else 12
        s_ym = f"{year:04d}{start_m:02d}"
        e_ym = f"{year:04d}{end_m:02d}"
        print(f"=== Backfill Items ({','.join(valid_keys)}) 수집 중: {year}년 ({s_ym}~{e_ym}) ===", flush=True)
        df_main, df_nat = collect_monthly_range(client, s_ym, e_ym, item_keys=valid_keys)
        upsert_csv(df_main, DB_PATH, ["base_ym", "period_type", "item_key"])
        upsert_csv(df_nat, COUNTRY_DB_PATH, ["base_ym", "item_key", "country"])
    print("선택 품목 백필 완료!", flush=True)


if __name__ == "__main__":
    arg = sys.argv[1] if len(sys.argv) > 1 else ""
    if arg == "--test":
        run_verify_sample()
    elif arg == "--backfill-regional":
        run_backfill_regional("2018-01")
    elif arg == "--backfill-items" and len(sys.argv) > 2:
        keys = [k.strip() for k in sys.argv[2].split(",") if k.strip()]
        run_backfill_items(keys, "2016-01")
    elif arg == "--backfill" or not os.path.exists(DB_PATH):
        run_backfill("2016-01")
    else:
        run_incremental_update()
