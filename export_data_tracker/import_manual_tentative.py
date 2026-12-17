import argparse
import os
import re
from datetime import datetime, timedelta, timezone
import pandas as pd
from collect_trade import DB_PATH, upsert_csv
from items_config import TRACKING_ITEMS

MANUAL_CSV_PATH = "data/manual_tentative.csv"
MANUAL_COLUMNS = ["base_ym", "period_type", "item_key", "amount_mn", "unit_price_kg", "source", "note"]

ITEM_ALIASES = {
    "디램모듈제외": "DRAM_EX_MOD",
    "디램(모듈제외)": "DRAM_EX_MOD",
    "디램모듈포함": "DRAM_ALL",
    "디램(모듈포함)": "DRAM_ALL",
    "디램모듈": "DRAM_MOD",
    "낸드": "NAND",
    "플래시메모리": "NAND",
    "플래시메모리낸드": "NAND",
    "HBM": "MCP_HBM",
    "MCP": "MCP_HBM",
    "MCP(HBM)": "MCP_HBM",
    "프로브카드": "PROBE_CARD",
    "동박적층판": "CCL",
    "경성PCB": "PCB_RIGID",
    "연성PCB": "FPCB",
    "초고압변압기": "TRF_UHV",
    "중대형변압기": "TRF_MED",
    "대형건식변압기": "TRF_DRY_BIG",
    "배전변압기": "TRF_DIST",
    "변압기전체": "TRF_TOTAL",
    "리튬이온전지": "BAT_LIION",
    "리튬이온전지전체": "BAT_LIION",
    "전기차배터리": "BAT_EV",
    "전기차용배터리": "BAT_EV",
    "ESS배터리": "BAT_ESS",
    "ESS용배터리": "BAT_ESS",
    "양극재": "BAT_CATHODE",
    "양극재전체": "BAT_CATHODE",
    "NCM": "BAT_NCM",
    "NCM양극재": "BAT_NCM",
    "NCA": "BAT_NCA",
    "NCA양극재": "BAT_NCA",
    "동박": "BAT_COPPER_FOIL",
    "전지박": "BAT_COPPER_FOIL",
    "수산화리튬": "BAT_IMP_LIOH",
    "인조흑연": "BAT_IMP_ANODE",
    "음극재": "BAT_IMP_ANODE",
    "화장품": "COSMETICS",
    "화장품전체": "COSMETICS",
    "기초화장품": "COS_BASIC",
    "색조화장품": "COS_COLOR",
    "마스크팩": "COS_MASK",
    "미용기기": "BEAUTY_DEV",
    "가정용미용기기": "BEAUTY_DEV",
    "톡신": "TOXIN",
    "보툴리눔톡신": "TOXIN",
    "광섬유": "OPT_FIBER",
    "광케이블": "OPT_CABLE",
    "광커넥터": "OPT_CONN",
    "광전송기기": "TEL_TRANS",
    "기지국안테나": "TEL_ANTENNA",
}


def _norm(s: str) -> str:
    return re.sub(r"[\s_()]+", "", str(s)).upper()


def resolve_item_key(raw_item: str) -> str:
    token = str(raw_item).strip()
    if token in TRACKING_ITEMS:
        return token
    norm_tok = _norm(token)
    for alias, key in ITEM_ALIASES.items():
        if _norm(alias) == norm_tok:
            return key
    for key, cfg in TRACKING_ITEMS.items():
        if _norm(key) == norm_tok or _norm(cfg["name"]) == norm_tok:
            return key
    raise ValueError(f"알 수 없는 품목 키/이름입니다: {raw_item}")


def kst_today() -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=9)).strftime("%Y-%m-%d")


def append_manual_row(
    base_ym: str,
    period_type: str,
    raw_item: str,
    amount_mn: float,
    unit_price_kg: float,
    source: str = "증권사",
    note: str = "",
):
    if not re.fullmatch(r"\d{4}-\d{2}", base_ym):
        raise ValueError(f"기준월 형식은 YYYY-MM 이어야 합니다: {base_ym}")
    p_type = period_type.strip().upper()
    if p_type not in ("10D", "20D"):
        raise ValueError(f"구간은 10D 또는 20D 이어야 합니다: {period_type}")
    item_key = resolve_item_key(raw_item)

    new_row = pd.DataFrame([{
        "base_ym": base_ym,
        "period_type": p_type,
        "item_key": item_key,
        "amount_mn": float(amount_mn),
        "unit_price_kg": float(unit_price_kg),
        "source": source,
        "note": note,
    }])
    upsert_csv(new_row, MANUAL_CSV_PATH, ["base_ym", "period_type", "item_key"])
    print(f"manual_tentative.csv 추가/갱신: {base_ym} {p_type} {item_key} (${amount_mn}mn, ${unit_price_kg}/kg)")


def sync_manual_to_trade_db() -> int:
    if not os.path.exists(MANUAL_CSV_PATH):
        print(f"{MANUAL_CSV_PATH} 파일이 없어 동기화를 생략합니다.")
        return 0

    df_m = pd.read_csv(MANUAL_CSV_PATH)
    if df_m.empty:
        print("manual_tentative.csv에 입력된 행이 없습니다.")
        return 0

    today_str = kst_today()
    records = []
    for _, r in df_m.iterrows():
        base_ym = str(r["base_ym"]).strip()
        p_type = str(r["period_type"]).strip().upper()
        if not re.fullmatch(r"\d{4}-\d{2}", base_ym) or p_type not in ("10D", "20D"):
            raise ValueError(f"잘못된 행 발견: {r.to_dict()}")

        item_key = resolve_item_key(str(r["item_key"]))
        cfg = TRACKING_ITEMS[item_key]
        amt_mn = float(r["amount_mn"])
        unit_prc = float(r["unit_price_kg"]) if pd.notna(r["unit_price_kg"]) else 0.0
        amt_usd = round(amt_mn * 1_000_000.0, 2)
        weight_kg = round(amt_usd / unit_prc, 2) if unit_prc > 0 else 0.0

        records.append({
            "base_ym": base_ym,
            "period_type": p_type,
            "item_key": item_key,
            "item_name": cfg["name"],
            "group": cfg["group"],
            "flow": cfg["flow"],
            "amount_usd": amt_usd,
            "weight_kg": weight_kg,
            "unit_price_kg": round(unit_prc, 2),
            "updated_at": today_str,
        })

    df_out = pd.DataFrame(records)
    upsert_csv(df_out, DB_PATH, ["base_ym", "period_type", "item_key"])
    print(f"수동 잠정치 {len(df_out)}건 역산(중량 kg) 및 {DB_PATH} 반영 완료!")
    return len(df_out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Import brokerage 10D/20D tentative figures into trade_db.csv")
    parser.add_argument(
        "--add",
        nargs="+",
        metavar="ARG",
        help="--add YYYY-MM 10D|20D ITEM AMOUNT_MN UNIT_PRICE [SOURCE] [NOTE]",
    )
    args = parser.parse_args()

    if args.add:
        if len(args.add) < 5 or len(args.add) > 7:
            raise SystemExit("사용법: python import_manual_tentative.py --add YYYY-MM 10D|20D ITEM AMOUNT_MN UNIT_PRICE [SOURCE] [NOTE]")
        ym, pt, it, amt, prc = args.add[:5]
        src = args.add[5] if len(args.add) >= 6 else "증권사"
        note = args.add[6] if len(args.add) >= 7 else ""
        append_manual_row(ym, pt, it, float(amt), float(prc), src, note)

    sync_manual_to_trade_db()
