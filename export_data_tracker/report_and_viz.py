import calendar
import html
import json
import os
import platform
import re
import sys
import requests
import pandas as pd
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter
from dotenv import load_dotenv
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

load_dotenv(encoding="utf-8-sig")

DB_PATH = "data/trade_db.csv"
COUNTRY_DB_PATH = "data/trade_country_db.csv"
MANUAL_TENT_PATH = "data/manual_tentative.csv"
DATABOOK_PATH = "data/trade_databook.xlsx"
OUT_DIR = "output"
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

ENABLE_DASHBOARD_CHART = False
THEME_BAR_DEFAULT = "#D9D9D9"
THEME_BAR_LATEST = "#008485"
THEME_LINE_MAIN = "#004C6D"
THEME_PALETTE = ["#008485", "#004C6D", "#4EA5D9", "#F28E2B", "#8E6C8A"]
THEME_OTHER = "#D9D9D9"
BRAND_TAG = "by biyosi research"
CARD_FIGSIZE = (13.5, 8.8)
CARD_RECT = [0, 0.032, 1, 0.945]

sys_os = platform.system()
if sys_os == "Windows":
    plt.rcParams["font.family"] = "Malgun Gothic"
elif sys_os == "Darwin":
    plt.rcParams["font.family"] = "AppleGothic"
else:
    plt.rcParams["font.family"] = "NanumGothic"
plt.rcParams["axes.unicode_minus"] = False
plt.rcParams["text.parse_math"] = False


def shift_ym(ym: str, months_delta: int) -> str:
    y, m = map(int, ym.split("-"))
    total = y * 12 + (m - 1) + months_delta
    ny, nm = divmod(total, 12)
    return f"{ny:04d}-{nm + 1:02d}"


def calc_metrics(df: pd.DataFrame, target_ym: str, period_type: str) -> pd.DataFrame:
    sub = df[df["period_type"] == period_type].copy()
    yoy_ym = shift_ym(target_ym, -12)
    mom_ym = shift_ym(target_ym, -1)

    results = []
    for item_key, grp in sub.groupby("item_key"):
        grp = grp.sort_values("base_ym")
        cur_row = grp[grp["base_ym"] == target_ym]
        if cur_row.empty:
            continue
        cur_amt = float(cur_row["amount_usd"].iloc[0])
        cur_prc = float(cur_row["unit_price_kg"].iloc[0])
        item_name = str(cur_row["item_name"].iloc[0])

        yoy_row = grp[grp["base_ym"] == yoy_ym]
        mom_row = grp[grp["base_ym"] == mom_ym]

        yoy_amt = (
            ((cur_amt / float(yoy_row["amount_usd"].iloc[0])) - 1.0) * 100.0
            if (not yoy_row.empty and float(yoy_row["amount_usd"].iloc[0]) > 0)
            else 0.0
        )
        mom_amt = (
            ((cur_amt / float(mom_row["amount_usd"].iloc[0])) - 1.0) * 100.0
            if (not mom_row.empty and float(mom_row["amount_usd"].iloc[0]) > 0)
            else 0.0
        )
        yoy_prc = (
            ((cur_prc / float(yoy_row["unit_price_kg"].iloc[0])) - 1.0) * 100.0
            if (not yoy_row.empty and float(yoy_row["unit_price_kg"].iloc[0]) > 0 and cur_prc > 0)
            else 0.0
        )
        mom_prc = (
            ((cur_prc / float(mom_row["unit_price_kg"].iloc[0])) - 1.0) * 100.0
            if (not mom_row.empty and float(mom_row["unit_price_kg"].iloc[0]) > 0 and cur_prc > 0)
            else 0.0
        )
        is_ath = cur_amt >= float(grp["amount_usd"].max()) and cur_amt > 0

        results.append({
            "item_key": item_key,
            "item_name": item_name,
            "amt_mn": cur_amt / 1_000_000.0,
            "yoy_amt": yoy_amt,
            "mom_amt": mom_amt,
            "unit_price": cur_prc,
            "yoy_prc": yoy_prc,
            "mom_prc": mom_prc,
            "is_ath": is_ath,
        })
    return pd.DataFrame(results)


def plot_trass_dashboard(df: pd.DataFrame, target_ym: str, out_path: str):
    items = [
        "DRAM_ALL", "NAND", "MCP_HBM", "SSD", "EQ_EXP_TOTAL",
        "MLCC", "RAMEN", "COSMETICS", "DISP_EQ", "PCB_RIGID",
    ]
    sub = df[(df["period_type"] == "MONTH") & (df["base_ym"] >= "2019-01")].copy()
    fig, axes = plt.subplots(5, 2, figsize=(13, 18))
    axes = axes.flatten()

    for idx, key in enumerate(items):
        ax = axes[idx]
        d = sub[sub["item_key"] == key].sort_values("base_ym")
        if d.empty:
            continue
        vals = d["amount_usd"] / 1_000_000.0
        colors = ["#D62728" if ym == target_ym else "#8C8C8C" for ym in d["base_ym"]]
        ax.bar(range(len(d)), vals, color=colors, width=0.72)
        ax.set_title(f"{d['item_name'].iloc[0]} (US$mn)", fontweight="bold", fontsize=11)
        ax.grid(axis="y", linestyle="--", alpha=0.4)
        ticks = list(range(0, len(d), 12))
        labels = [d["base_ym"].iloc[i][2:].replace("-", "/") for i in ticks]
        ax.set_xticks(ticks)
        ax.set_xticklabels(labels, fontsize=8.5)

    fig.suptitle(f"핵심 품목 월간 수출 대시보드 (2019.01 ~ {target_ym.replace('-', '.')})", fontsize=14, fontweight="bold", y=0.995)
    add_brand_footer(fig)
    plt.tight_layout(rect=[0, 0.018, 1, 0.982])
    plt.savefig(out_path, dpi=180)
    plt.close()


def add_brand_footer(fig):
    fig.text(0.012, 0.008, "자료: 관세청 수출입무역통계", fontsize=8.5, color="#777777", ha="left", va="bottom")
    fig.text(0.988, 0.008, BRAND_TAG, fontsize=9.0, fontweight="bold", color=THEME_LINE_MAIN, alpha=0.85, ha="right", va="bottom")


def style_spines(ax, hide_right: bool = True, hide_left: bool = False):
    ax.spines["top"].set_visible(False)
    if hide_right:
        ax.spines["right"].set_visible(False)
    if hide_left:
        ax.spines["left"].set_visible(False)
    for side in ("bottom", "left", "right"):
        if ax.spines[side].get_visible():
            ax.spines[side].set_color("#888888")
            ax.spines[side].set_linewidth(0.8)


def format_monthly_ticks(ax, base_yms, step: int = 6):
    n = len(base_yms)
    if n == 0:
        return
    ticks = list(range(0, n, step))
    if (n - 1) not in ticks and (n - 1 - ticks[-1]) >= 3:
        ticks.append(n - 1)
    labels = [str(base_yms[i])[2:].replace("-", ".") for i in ticks]
    ax.set_xticks(ticks)
    ax.set_xticklabels(labels, fontsize=8)


def extract_monthly_series(m_df: pd.DataFrame, item_key: str, start_ym: str = "2023-01") -> pd.DataFrame:
    d_full = m_df[m_df["item_key"] == item_key].sort_values("base_ym").copy()
    if d_full.empty:
        return d_full
    amt_lookup = dict(zip(d_full["base_ym"], d_full["amount_usd"]))
    d = d_full[d_full["base_ym"] >= start_ym].reset_index(drop=True).copy()
    if d.empty:
        return d
    d["amt_mn"] = d["amount_usd"] / 1_000_000.0
    d["yoy"] = [
        ((r["amount_usd"] / prev) - 1.0) * 100.0 if (prev := amt_lookup.get(shift_ym(r["base_ym"], -12), 0.0)) > 0 else float("nan")
        for _, r in d.iterrows()
    ]
    return d


def set_panel_titles(ax, left_title: str, right_badge: str = ""):
    ax.set_title(left_title, loc="left", fontweight="bold", fontsize=9.8, color="#222222", pad=8)
    if right_badge:
        ax.set_title(right_badge, loc="right", fontweight="bold", fontsize=8.8, color=THEME_BAR_LATEST, pad=8)


def annotate_latest_point(ax, x_idx: int, y_val: float, label: str, color: str = THEME_LINE_MAIN):
    ax.annotate(
        label,
        xy=(x_idx, y_val),
        xytext=(0, 8),
        textcoords="offset points",
        ha="right",
        va="bottom",
        fontsize=8.0,
        fontweight="bold",
        color=color,
        bbox=dict(boxstyle="round,pad=0.2", fc="white", ec=color, lw=0.7, alpha=0.92),
    )


def format_mn(val: float) -> str:
    return f"${val:,.0f}mn" if abs(val) >= 1000 else f"${val:,.1f}mn"


def plot_bar_with_yoy(
    ax,
    d: pd.DataFrame,
    target_ym: str,
    title: str,
    bar_default: str = THEME_BAR_DEFAULT,
    bar_latest: str = THEME_BAR_LATEST,
    line_color: str = THEME_LINE_MAIN,
):
    bar_colors = [bar_latest if ym == target_ym else bar_default for ym in d["base_ym"]]
    ax.bar(range(len(d)), d["amt_mn"], color=bar_colors, width=0.65, zorder=2)

    last_row = d.iloc[-1]
    ym_short = str(last_row["base_ym"])[2:].replace("-", ".")
    yoy_txt = f" ({last_row['yoy']:+.1f}%)" if pd.notna(last_row["yoy"]) else ""
    badge = f"{ym_short}: {format_mn(float(last_row['amt_mn']))}{yoy_txt}"
    set_panel_titles(ax, title, badge)

    ax.grid(axis="y", linestyle=":", alpha=0.5, zorder=0)
    ax.yaxis.set_major_formatter(FuncFormatter(lambda x, _: f"{x:,.0f}"))
    style_spines(ax, hide_right=True)

    ax_r = ax.twinx()
    ax_r.plot(
        range(len(d)),
        d["yoy"],
        color=line_color,
        marker="o",
        markerfacecolor="white",
        markeredgecolor=line_color,
        markeredgewidth=1.3,
        markersize=4.2,
        linewidth=1.7,
        zorder=4,
    )
    ax_r.axhline(0, color="#666666", linestyle="--", linewidth=0.7, zorder=1)
    ax_r.yaxis.set_major_formatter(FuncFormatter(lambda x, _: f"{x:,.0f}%"))
    style_spines(ax_r, hide_right=False, hide_left=True)
    return ax_r


def plot_meritz_detail(df: pd.DataFrame, items: list, target_ym: str, title: str, out_path: str):
    m_df = df[df["period_type"] == "MONTH"].copy()
    fig, axes = plt.subplots(len(items), 2, figsize=CARD_FIGSIZE if len(items) == 2 else (13.5, 3.8 * len(items)))
    if len(items) == 1:
        axes = axes.reshape(1, 2)

    for row_idx, key in enumerate(items):
        ax1 = axes[row_idx, 0]
        ax2 = axes[row_idx, 1]

        d = extract_monthly_series(m_df, key, start_ym="2023-01")
        if d.empty:
            continue

        item_label = d["item_name"].iloc[0]
        plot_bar_with_yoy(
            ax1,
            d,
            target_ym,
            f"{item_label} ($mn, YoY)",
        )

        last_row = d.iloc[-1]
        ym_short = str(last_row["base_ym"])[2:].replace("-", ".")
        last_prc = float(last_row["unit_price_kg"])

        ax2.plot(
            range(len(d)),
            d["unit_price_kg"],
            color=THEME_LINE_MAIN,
            marker="o",
            markerfacecolor="white",
            markeredgecolor=THEME_LINE_MAIN,
            markeredgewidth=1.3,
            markersize=4.2,
            linewidth=1.7,
        )
        set_panel_titles(ax2, f"{item_label} 단가 ($/kg)", f"{ym_short}: ${last_prc:,.1f}/kg")
        ax2.margins(y=0.16)
        ax2.grid(axis="y", linestyle=":", alpha=0.5)
        ax2.yaxis.set_major_formatter(FuncFormatter(lambda x, _: f"{x:,.0f}"))
        style_spines(ax2, hide_right=True)
        annotate_latest_point(ax2, len(d) - 1, last_prc, f"${last_prc:,.1f}")

        base_yms = d["base_ym"].tolist()
        format_monthly_ticks(ax1, base_yms)
        format_monthly_ticks(ax2, base_yms)

    fig.suptitle(f"{title} ({target_ym.replace('-', '.')})", fontsize=13.5, fontweight="bold", y=0.982)
    add_brand_footer(fig)
    plt.tight_layout(rect=CARD_RECT)
    plt.savefig(out_path, dpi=180)
    plt.close()


def _plot_country_stacked(ax, cdf: pd.DataFrame, item_key: str, country_specs: list, months: list, title: str):
    sub = cdf[(cdf["item_key"] == item_key) & (cdf["base_ym"].isin(months))]
    piv = sub.pivot_table(index="base_ym", columns="country", values="share_pct", aggfunc="sum").reindex(months).fillna(0.0)

    x = range(len(months))
    bottom = pd.Series(0.0, index=months)
    latest_shares = []
    for code, label, color in country_specs:
        vals = piv[code] if code in piv.columns else pd.Series(0.0, index=months)
        ax.bar(x, vals.values, bottom=bottom.values, color=color, width=0.72, label=label)
        bottom = bottom + vals
        if len(months) > 0:
            latest_shares.append((label, float(vals.iloc[-1])))

    others = (100.0 - bottom).clip(lower=0.0)
    ax.bar(x, others.values, bottom=bottom.values, color=THEME_OTHER, width=0.72, label="기타")

    badge = ""
    if latest_shares and months:
        top_label, top_val = max(latest_shares, key=lambda item: item[1])
        ym_short = str(months[-1])[2:].replace("-", ".")
        badge = f"{ym_short}: {top_label} {top_val:.1f}%"
    set_panel_titles(ax, title, badge)

    ax.set_ylim(0, 118)
    ax.set_yticks([0, 20, 40, 60, 80, 100])
    ax.yaxis.set_major_formatter(FuncFormatter(lambda y, _: f"{y:.0f}%"))
    ax.grid(axis="y", linestyle=":", alpha=0.45)
    ax.legend(frameon=False, fontsize=8, loc="upper center", ncol=len(country_specs) + 1)
    style_spines(ax, hide_right=True)
    format_monthly_ticks(ax, months)


def _plot_multi_line(ax, m_df: pd.DataFrame, series_specs: list, title: str):
    base_yms = []
    max_val = 0.0
    latest_vals = []
    for key, label, color in series_specs:
        d = extract_monthly_series(m_df, key, start_ym="2023-01")
        if d.empty:
            continue
        if not base_yms:
            base_yms = d["base_ym"].tolist()
        max_val = max(max_val, float(d["amt_mn"].max()))
        latest_vals.append((label, float(d["amt_mn"].iloc[-1])))
        ax.plot(
            range(len(d)),
            d["amt_mn"],
            color=color,
            marker="o",
            markerfacecolor="white",
            markeredgecolor=color,
            markeredgewidth=1.1,
            markersize=3.4,
            linewidth=1.7,
            label=label,
        )

    badge = ""
    if latest_vals and base_yms:
        lead_label, lead_val = max(latest_vals, key=lambda item: item[1])
        ym_short = str(base_yms[-1])[2:].replace("-", ".")
        badge = f"{ym_short}: {lead_label} {format_mn(lead_val)}"
    set_panel_titles(ax, title, badge)

    if max_val > 0:
        ax.set_ylim(0, max_val * 1.24)
    ax.yaxis.set_major_formatter(FuncFormatter(lambda x, _: f"{x:,.0f}"))
    ax.grid(axis="y", linestyle=":", alpha=0.5)
    ax.legend(frameon=False, fontsize=8.5, loc="upper left", ncol=len(series_specs))
    style_spines(ax, hide_right=True)
    format_monthly_ticks(ax, base_yms)


def _plot_litho_panel(ax_l, m_df: pd.DataFrame, cdf: pd.DataFrame, target_ym: str):
    d_litho = extract_monthly_series(m_df, "EQ_IMP_LITHO", start_ym="2023-01")
    if d_litho.empty:
        return
    months_l = d_litho["base_ym"].tolist()
    bar_cols = [THEME_BAR_LATEST if ym == target_ym else THEME_BAR_DEFAULT for ym in months_l]
    ax_l.bar(range(len(d_litho)), d_litho["amt_mn"], color=bar_cols, width=0.65, zorder=2)

    nl_sub = cdf[(cdf["item_key"] == "EQ_IMP_LITHO") & (cdf["country"] == "NL")]
    nl_map = dict(zip(nl_sub["base_ym"], nl_sub["share_pct"]))
    nl_shares = [nl_map.get(ym, float("nan")) for ym in months_l]

    ym_short = str(months_l[-1])[2:].replace("-", ".")
    last_l_amt = float(d_litho["amt_mn"].iloc[-1])
    last_nl = nl_shares[-1]
    nl_txt = f" (NL {last_nl:.1f}%)" if pd.notna(last_nl) else ""
    set_panel_titles(ax_l, "리소그래피 수입 ($mn, NL %)", f"{ym_short}: {format_mn(last_l_amt)}{nl_txt}")

    ax_l.grid(axis="y", linestyle=":", alpha=0.5, zorder=0)
    ax_l.yaxis.set_major_formatter(FuncFormatter(lambda x, _: f"{x:,.0f}"))
    style_spines(ax_l, hide_right=True)
    format_monthly_ticks(ax_l, months_l)

    ax_lr = ax_l.twinx()
    ax_lr.plot(
        range(len(d_litho)),
        nl_shares,
        color=THEME_LINE_MAIN,
        marker="o",
        markerfacecolor="white",
        markeredgecolor=THEME_LINE_MAIN,
        markeredgewidth=1.3,
        markersize=4.2,
        linewidth=1.7,
        zorder=4,
    )
    ax_lr.set_ylim(0, 108)
    ax_lr.yaxis.set_major_formatter(FuncFormatter(lambda x, _: f"{x:.0f}%"))
    style_spines(ax_lr, hide_right=False, hide_left=True)


def plot_hana_equipment_cards(
    df: pd.DataFrame, cdf: pd.DataFrame, target_ym: str, out_imp_path: str, out_exp_path: str
):
    m_df = df[df["period_type"] == "MONTH"].copy()
    ym_title = target_ym.replace("-", ".")

    # Card 1: Equipment Import (CAPEX) 2x2
    fig1, ax1 = plt.subplots(2, 2, figsize=CARD_FIGSIZE)
    d_imp = extract_monthly_series(m_df, "EQ_IMP_TOTAL", start_ym="2023-01")
    if not d_imp.empty:
        plot_bar_with_yoy(ax1[0, 0], d_imp, target_ym, "장비 수입 전체 ($mn, YoY)")
        format_monthly_ticks(ax1[0, 0], d_imp["base_ym"].tolist())
        _plot_country_stacked(
            ax1[0, 1],
            cdf,
            "EQ_IMP_TOTAL",
            [("NL", "네덜란드", THEME_PALETTE[0]), ("JP", "일본", THEME_PALETTE[1]), ("US", "미국", THEME_PALETTE[2]), ("MY", "말레이시아", THEME_PALETTE[3])],
            d_imp["base_ym"].tolist(),
            "장비 수입 국별 비중 (%)",
        )
    _plot_litho_panel(ax1[1, 0], m_df, cdf, target_ym)
    _plot_multi_line(
        ax1[1, 1],
        m_df,
        [("EQ_IMP_CVD", "증착장비", THEME_PALETTE[0]), ("EQ_IMP_DRY_ETCH", "건식식각", THEME_PALETTE[1]), ("EQ_IMP_CMP", "CMP", THEME_PALETTE[2]), ("EQ_IMP_TRACK", "Track", THEME_PALETTE[3])],
        "전공정 핵심장비 수입 ($mn)",
    )
    fig1.suptitle(f"반도체 장비 ① 수입(CAPEX) & 국별 비중 ({ym_title})", fontsize=13.5, fontweight="bold", y=0.982)
    add_brand_footer(fig1)
    plt.tight_layout(rect=CARD_RECT)
    plt.savefig(out_imp_path, dpi=180)
    plt.close(fig1)

    # Card 2: Equipment Export 2x2
    fig2, ax2 = plt.subplots(2, 2, figsize=CARD_FIGSIZE)
    d_exp = extract_monthly_series(m_df, "EQ_EXP_TOTAL", start_ym="2023-01")
    if not d_exp.empty:
        plot_bar_with_yoy(ax2[0, 0], d_exp, target_ym, "장비 수출 전체 ($mn, YoY)")
        format_monthly_ticks(ax2[0, 0], d_exp["base_ym"].tolist())
        _plot_country_stacked(
            ax2[0, 1],
            cdf,
            "EQ_EXP_TOTAL",
            [("CN", "중국", THEME_PALETTE[0]), ("TW", "대만", THEME_PALETTE[1]), ("SG", "싱가포르", THEME_PALETTE[2]), ("US", "미국", THEME_PALETTE[3]), ("JP", "일본", THEME_PALETTE[4])],
            d_exp["base_ym"].tolist(),
            "장비 수출 국별 비중 (%)",
        )
    _plot_multi_line(
        ax2[1, 0],
        m_df,
        [("EQ_EXP_CVD", "증착장비", THEME_PALETTE[0]), ("EQ_EXP_DRY_ETCH", "건식식각", THEME_PALETTE[1]), ("EQ_EXP_WET", "습식공정", THEME_PALETTE[2])],
        "전공정 장비 수출 ($mn)",
    )
    _plot_multi_line(
        ax2[1, 1],
        m_df,
        [("EQ_EXP_BONDER", "본더", THEME_PALETTE[0]), ("EQ_EXP_OTHER_BE", "기타후공정", THEME_PALETTE[1]), ("EQ_EXP_AFM", "원자현미경", THEME_PALETTE[3])],
        "후공정·계측 수출 ($mn)",
    )
    fig2.suptitle(f"반도체 장비 ② 수출 & 국별 비중 ({ym_title})", fontsize=13.5, fontweight="bold", y=0.982)
    add_brand_footer(fig2)
    plt.tight_layout(rect=CARD_RECT)
    plt.savefig(out_exp_path, dpi=180)
    plt.close(fig2)


def plot_power_transformer_cards(
    df: pd.DataFrame, cdf: pd.DataFrame, target_ym: str, out_uhv_path: str, out_med_path: str
):
    m_df = df[df["period_type"] == "MONTH"].copy()
    ym_title = target_ym.replace("-", ".")

    # Card 1: Ultra-High Voltage (>10MVA, 850423) & Sub-item Comparison 2x2
    fig1, ax1 = plt.subplots(2, 2, figsize=CARD_FIGSIZE)
    d_uhv = extract_monthly_series(m_df, "TRF_UHV", start_ym="2023-01")
    if not d_uhv.empty:
        months_u = d_uhv["base_ym"].tolist()
        plot_bar_with_yoy(ax1[0, 0], d_uhv, target_ym, "초고압 변압기(850423) ($mn, YoY)")
        format_monthly_ticks(ax1[0, 0], months_u)

        ym_short = str(months_u[-1])[2:].replace("-", ".")
        last_u_prc = float(d_uhv["unit_price_kg"].iloc[-1])

        ax_prc = ax1[0, 1]
        ax_prc.plot(
            range(len(d_uhv)),
            d_uhv["unit_price_kg"],
            color=THEME_LINE_MAIN,
            marker="o",
            markerfacecolor="white",
            markeredgecolor=THEME_LINE_MAIN,
            markeredgewidth=1.3,
            markersize=4.2,
            linewidth=1.7,
        )
        set_panel_titles(ax_prc, "초고압(850423) 단가 ($/kg)", f"{ym_short}: ${last_u_prc:,.1f}/kg")
        ax_prc.margins(y=0.16)
        ax_prc.grid(axis="y", linestyle=":", alpha=0.5)
        ax_prc.yaxis.set_major_formatter(FuncFormatter(lambda x, _: f"{x:,.1f}"))
        style_spines(ax_prc, hide_right=True)
        annotate_latest_point(ax_prc, len(d_uhv) - 1, last_u_prc, f"${last_u_prc:,.1f}")
        format_monthly_ticks(ax_prc, months_u)

        _plot_country_stacked(
            ax1[1, 0],
            cdf,
            "TRF_UHV",
            [("US", "미국", THEME_PALETTE[0]), ("GB", "영국", THEME_PALETTE[1]), ("MY", "말레이시아", THEME_PALETTE[2]), ("AU", "호주", THEME_PALETTE[3]), ("CA", "캐나다", THEME_PALETTE[4])],
            months_u,
            "초고압(850423) 국별 비중 (%)",
        )

    _plot_multi_line(
        ax1[1, 1],
        m_df,
        [("TRF_UHV", "초고압", THEME_PALETTE[0]), ("TRF_MED", "중대형", THEME_PALETTE[1]), ("TRF_DRY_BIG", "대형건식", THEME_PALETTE[2]), ("TRF_DIST", "배전", THEME_PALETTE[3])],
        "변압기 세부 품목 수출 ($mn)",
    )
    fig1.suptitle(f"변압기·전력기기 ① 초고압(850423) 수출 · 단가 · 국별 비중 ({ym_title})", fontsize=13.5, fontweight="bold", y=0.982)
    add_brand_footer(fig1)
    plt.tight_layout(rect=CARD_RECT)
    plt.savefig(out_uhv_path, dpi=180)
    plt.close(fig1)

    # Card 2: Medium (850422) & Large Dry-type (850434) 2x2
    fig2, ax2 = plt.subplots(2, 2, figsize=CARD_FIGSIZE)
    d_med = extract_monthly_series(m_df, "TRF_MED", start_ym="2023-01")
    if not d_med.empty:
        months_m = d_med["base_ym"].tolist()
        plot_bar_with_yoy(ax2[0, 0], d_med, target_ym, "중대형 변압기(850422) ($mn, YoY)")
        format_monthly_ticks(ax2[0, 0], months_m)
        _plot_country_stacked(
            ax2[0, 1],
            cdf,
            "TRF_MED",
            [("US", "미국", THEME_PALETTE[0]), ("IN", "인도", THEME_PALETTE[1]), ("JP", "일본", THEME_PALETTE[2]), ("SA", "사우디", THEME_PALETTE[3])],
            months_m,
            "중대형(850422) 국별 비중 (%)",
        )

    d_dry = extract_monthly_series(m_df, "TRF_DRY_BIG", start_ym="2023-01")
    if not d_dry.empty:
        plot_bar_with_yoy(ax2[1, 0], d_dry, target_ym, "대형건식 변압기(850434) ($mn, YoY)")
        format_monthly_ticks(ax2[1, 0], d_dry["base_ym"].tolist())

    ax_u = ax2[1, 1]
    u_months = []
    max_u_prc = 0.0
    latest_prcs = []
    for key, label, color in [("TRF_MED", "중대형(850422)", THEME_PALETTE[1]), ("TRF_DRY_BIG", "대형건식(850434)", THEME_PALETTE[0])]:
        d_s = extract_monthly_series(m_df, key, start_ym="2023-01")
        if d_s.empty:
            continue
        if not u_months:
            u_months = d_s["base_ym"].tolist()
        max_u_prc = max(max_u_prc, float(d_s["unit_price_kg"].max()))
        latest_prcs.append((label.split("(")[0], float(d_s["unit_price_kg"].iloc[-1])))
        ax_u.plot(
            range(len(d_s)),
            d_s["unit_price_kg"],
            color=color,
            marker="o",
            markerfacecolor="white",
            markeredgecolor=color,
            markeredgewidth=1.2,
            markersize=3.8,
            linewidth=1.7,
            label=label,
        )

    badge_u = ""
    if latest_prcs and u_months:
        ym_short = str(u_months[-1])[2:].replace("-", ".")
        badge_u = f"{ym_short}: " + " · ".join(f"{lb} ${val:,.1f}" for lb, val in latest_prcs)
    set_panel_titles(ax_u, "중대형 · 대형건식 단가 ($/kg)", badge_u)
    if max_u_prc > 0:
        ax_u.set_ylim(0, max_u_prc * 1.24)
    ax_u.yaxis.set_major_formatter(FuncFormatter(lambda x, _: f"{x:,.1f}"))
    ax_u.grid(axis="y", linestyle=":", alpha=0.5)
    ax_u.legend(frameon=False, fontsize=8.5, loc="upper left", ncol=2)
    style_spines(ax_u, hide_right=True)
    format_monthly_ticks(ax_u, u_months)

    fig2.suptitle(f"변압기·전력기기 ② 중대형 · 대형건식 수출 & 단가 ({ym_title})", fontsize=13.5, fontweight="bold", y=0.982)
    add_brand_footer(fig2)
    plt.tight_layout(rect=CARD_RECT)
    plt.savefig(out_med_path, dpi=180)
    plt.close(fig2)


def _write_excel_sheet(wb: Workbook, sheet_name: str, table: pd.DataFrame):
    ws = wb.create_sheet(title=sheet_name)
    header_fill = PatternFill(start_color="004C6D", end_color="004C6D", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF")
    center_align = Alignment(horizontal="center", vertical="center")

    cols = list(table.columns)
    ws.append(cols)
    for col_idx in range(1, len(cols) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = center_align

    for row_vals in table.itertuples(index=False, name=None):
        clean_row = [None if pd.isna(v) else v for v in row_vals]
        ws.append(clean_row)

    for col_idx, col_name in enumerate(cols, start=1):
        col_letter = ws.cell(row=1, column=col_idx).column_letter
        is_pct = "(%)" in col_name
        is_text = col_name in ("기준월", "구간(10D/20D)", "품목코드", "품목명", "출처", "비고")
        for r_idx in range(2, len(table) + 2):
            c = ws.cell(row=r_idx, column=col_idx)
            if is_text:
                if col_name in ("기준월", "구간(10D/20D)"):
                    c.alignment = center_align
            elif is_pct:
                c.number_format = "0.0"
            else:
                c.number_format = "#,##0.0"
        ws.column_dimensions[col_letter].width = max(len(col_name) + 6, 13)

    ws.oddFooter.left.text = "자료: 관세청 수출입무역통계"
    ws.oddFooter.right.text = BRAND_TAG
    ws.freeze_panes = "A2"


def export_databook_excel(df: pd.DataFrame, cdf: pd.DataFrame, out_path: str):
    """Export wide-format 10-year historical Excel Data Book with sector tabs."""
    m_df = df[df["period_type"] == "MONTH"].copy()
    months = sorted(m_df["base_ym"].unique())
    amt_piv = (m_df.pivot_table(index="base_ym", columns="item_key", values="amount_usd", aggfunc="sum") / 1_000_000.0).reindex(months)
    prc_piv = m_df.pivot_table(index="base_ym", columns="item_key", values="unit_price_kg", aggfunc="first").reindex(months)

    def col_amt(key: str) -> pd.Series:
        return amt_piv[key] if key in amt_piv.columns else pd.Series(float("nan"), index=months)

    def col_prc(key: str) -> pd.Series:
        return prc_piv[key] if key in prc_piv.columns else pd.Series(float("nan"), index=months)

    def col_yoy(key: str) -> pd.Series:
        s = col_amt(key)
        lookup = s.to_dict()
        return pd.Series(
            [
                ((lookup[ym] / prev) - 1.0) * 100.0
                if (pd.notna(lookup.get(ym)) and pd.notna(prev := lookup.get(shift_ym(ym, -12))) and prev > 0)
                else float("nan")
                for ym in months
            ],
            index=months,
        )

    def col_share(item_key: str, country: str) -> pd.Series:
        if cdf.empty:
            return pd.Series(float("nan"), index=months)
        sub = cdf[(cdf["item_key"] == item_key) & (cdf["country"] == country)]
        s = sub.set_index("base_ym")["share_pct"] if not sub.empty else pd.Series(dtype=float)
        return s.reindex(months)

    df_eq_imp = pd.DataFrame({
        "기준월": months,
        "장비수입_전체($mn)": col_amt("EQ_IMP_TOTAL").values,
        "전체_YoY(%)": col_yoy("EQ_IMP_TOTAL").values,
        "리소그래피($mn)": col_amt("EQ_IMP_LITHO").values,
        "리소_NL비중(%)": col_share("EQ_IMP_LITHO", "NL").values,
        "증착장비($mn)": col_amt("EQ_IMP_CVD").values,
        "건식식각($mn)": col_amt("EQ_IMP_DRY_ETCH").values,
        "CMP($mn)": col_amt("EQ_IMP_CMP").values,
        "Track($mn)": col_amt("EQ_IMP_TRACK").values,
        "습식공정($mn)": col_amt("EQ_IMP_WET").values,
        "수입_NL비중(%)": col_share("EQ_IMP_TOTAL", "NL").values,
        "수입_JP비중(%)": col_share("EQ_IMP_TOTAL", "JP").values,
        "수입_US비중(%)": col_share("EQ_IMP_TOTAL", "US").values,
        "수입_MY비중(%)": col_share("EQ_IMP_TOTAL", "MY").values,
    })

    df_eq_exp = pd.DataFrame({
        "기준월": months,
        "장비수출_전체($mn)": col_amt("EQ_EXP_TOTAL").values,
        "전체_YoY(%)": col_yoy("EQ_EXP_TOTAL").values,
        "증착장비($mn)": col_amt("EQ_EXP_CVD").values,
        "건식식각($mn)": col_amt("EQ_EXP_DRY_ETCH").values,
        "습식공정($mn)": col_amt("EQ_EXP_WET").values,
        "기타전공정($mn)": col_amt("EQ_EXP_OTHER_FE").values,
        "본더($mn)": col_amt("EQ_EXP_BONDER").values,
        "기타후공정($mn)": col_amt("EQ_EXP_OTHER_BE").values,
        "원자현미경($mn)": col_amt("EQ_EXP_AFM").values,
        "수출_CN비중(%)": col_share("EQ_EXP_TOTAL", "CN").values,
        "수출_TW비중(%)": col_share("EQ_EXP_TOTAL", "TW").values,
        "수출_SG비중(%)": col_share("EQ_EXP_TOTAL", "SG").values,
        "수출_US비중(%)": col_share("EQ_EXP_TOTAL", "US").values,
        "수출_JP비중(%)": col_share("EQ_EXP_TOTAL", "JP").values,
    })

    df_power = pd.DataFrame({
        "기준월": months,
        "변압기전체($mn)": col_amt("TRF_TOTAL").values,
        "전체_YoY(%)": col_yoy("TRF_TOTAL").values,
        "초고압_10MVA초과($mn)": col_amt("TRF_UHV").values,
        "초고압_YoY(%)": col_yoy("TRF_UHV").values,
        "초고압_단가($/kg)": col_prc("TRF_UHV").values,
        "초고압_US비중(%)": col_share("TRF_UHV", "US").values,
        "초고압_GB비중(%)": col_share("TRF_UHV", "GB").values,
        "초고압_MY비중(%)": col_share("TRF_UHV", "MY").values,
        "중대형_650~10MVA($mn)": col_amt("TRF_MED").values,
        "중대형_단가($/kg)": col_prc("TRF_MED").values,
        "중대형_US비중(%)": col_share("TRF_MED", "US").values,
        "배전_650kVA이하($mn)": col_amt("TRF_DIST").values,
        "대형건식_500kVA초과($mn)": col_amt("TRF_DRY_BIG").values,
    })

    mem_data = {"기준월": months}
    for key, label in [
        ("MEMORY_TOTAL", "메모리전체"), ("DRAM_EX_MOD", "디램모듈제외"), ("DRAM_MOD", "디램모듈"),
        ("DRAM_ALL", "디램모듈포함"), ("NAND", "낸드"), ("MCP_HBM", "MCP_HBM"), ("SSD", "SSD"),
    ]:
        mem_data[f"{label}($mn)"] = col_amt(key).values
        mem_data[f"{label}_단가($/kg)"] = col_prc(key).values
    mem_data["시스템반도체($mn)"] = col_amt("SYS_SEMI").values
    df_memory = pd.DataFrame(mem_data)

    sub_data = {"기준월": months}
    for key, label in [
        ("CCL", "CCL"), ("PROBE_CARD", "프로브카드"), ("PCB_RIGID", "PCB경성"),
        ("FPCB", "FPCB연성"), ("MLCC", "MLCC"), ("LEAD_FRAME", "리드프레임"),
        ("SOLDER_BALL", "솔더볼"), ("PI_FILM", "PI필름"), ("CAMERA_MOD", "카메라모듈"),
        ("ACTUATOR", "OIS엑추에이터"), ("SMARTPHONE", "스마트폰"),
    ]:
        sub_data[f"{label}($mn)"] = col_amt(key).values
        sub_data[f"{label}_단가($/kg)"] = col_prc(key).values
    df_substrate = pd.DataFrame(sub_data)

    t_df = df[(df["period_type"].isin(["10D", "20D"])) & (df["group"] == "TENTATIVE")].copy()
    t_piv = (
        t_df.pivot_table(index=["base_ym", "period_type"], columns="item_key", values="amount_usd", aggfunc="sum")
        / 1_000_000.0
    ).reset_index()
    t_piv["p_rank"] = t_piv["period_type"].map({"10D": 1, "20D": 2})
    t_piv = t_piv.sort_values(["base_ym", "p_rank"]).reset_index(drop=True)
    df_tent = pd.DataFrame({
        "기준월": t_piv["base_ym"],
        "구간(10D/20D)": t_piv["period_type"],
        "전체수출($mn)": t_piv.get("TENT_EXP_TOTAL"),
        "반도체수출($mn)": t_piv.get("TENT_EXP_SEMI"),
        "컴퓨터주변기기($mn)": t_piv.get("TENT_EXP_COMPUTER"),
        "전체수입($mn)": t_piv.get("TENT_IMP_TOTAL"),
        "반도체수입($mn)": t_piv.get("TENT_IMP_SEMI"),
        "반도체제조용장비수입($mn)": t_piv.get("TENT_IMP_SEMI_EQ"),
    })

    man_cols = ["기준월", "구간(10D/20D)", "품목코드", "품목명", "금액($mn)", "월환산추정($mn)", "중량(kg)", "단가($/kg)", "전월대비_단가MoM(%)", "출처", "비고"]
    man_sub = df[(df["period_type"].isin(["10D", "20D"])) & (df["group"] != "TENTATIVE")].copy()
    if man_sub.empty:
        df_manual_tent = pd.DataFrame(columns=man_cols)
    else:
        man_sub["p_rank"] = man_sub["period_type"].map({"10D": 1, "20D": 2})
        man_sub = man_sub.sort_values(["base_ym", "p_rank", "item_key"]).reset_index(drop=True)
        meta_map = {}
        if os.path.exists(MANUAL_TENT_PATH):
            raw_man = pd.read_csv(MANUAL_TENT_PATH)
            for _, mr in raw_man.iterrows():
                meta_map[(str(mr["base_ym"]).strip(), str(mr["period_type"]).strip().upper(), str(mr["item_key"]).strip())] = (
                    "" if pd.isna(mr.get("source")) else str(mr.get("source")),
                    "" if pd.isna(mr.get("note")) else str(mr.get("note")),
                )

        man_rows = []
        for _, mr in man_sub.iterrows():
            ym = str(mr["base_ym"])
            pt = str(mr["period_type"])
            key = str(mr["item_key"])
            y_i, m_i = map(int, ym.split("-"))
            days_in_m = calendar.monthrange(y_i, m_i)[1]
            scale = days_in_m / (10.0 if pt == "10D" else 20.0)
            amt_mn = float(mr["amount_usd"]) / 1_000_000.0
            prc = float(mr["unit_price_kg"])
            prev_ym = shift_ym(ym, -1)
            prev_prc = prc_piv.loc[prev_ym, key] if (prev_ym in prc_piv.index and key in prc_piv.columns) else float("nan")
            prc_mom = ((prc / prev_prc) - 1.0) * 100.0 if (pd.notna(prev_prc) and prev_prc > 0 and prc > 0) else float("nan")
            src_txt, note_txt = meta_map.get((ym, pt, key), ("증권사", ""))
            man_rows.append({
                "기준월": ym,
                "구간(10D/20D)": pt,
                "품목코드": key,
                "품목명": str(mr["item_name"]),
                "금액($mn)": round(amt_mn, 2),
                "월환산추정($mn)": round(amt_mn * scale, 1),
                "중량(kg)": round(float(mr["weight_kg"]), 2),
                "단가($/kg)": round(prc, 2),
                "전월대비_단가MoM(%)": round(prc_mom, 1) if pd.notna(prc_mom) else float("nan"),
                "출처": src_txt,
                "비고": note_txt,
            })
        df_manual_tent = pd.DataFrame(man_rows, columns=man_cols)

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    wb = Workbook()
    wb.properties.creator = "biyosi research"
    wb.properties.title = f"Korea Customs Trade Data Book ({BRAND_TAG})"
    wb.remove(wb.active)
    for name, tbl in [
        ("반도체장비_수입(CAPEX)", df_eq_imp),
        ("반도체장비_수출", df_eq_exp),
        ("변압기_전력기기", df_power),
        ("메모리_반도체", df_memory),
        ("기판_소재_IT부품", df_substrate),
        ("10D_20D_잠정치", df_tent),
        ("10D_20D_세부잠정(수동)", df_manual_tent),
    ]:
        _write_excel_sheet(wb, name, tbl)
    wb.save(out_path)


def format_country_summary(target_ym: str) -> list:
    if not os.path.exists(COUNTRY_DB_PATH):
        return []
    cdf = pd.read_csv(COUNTRY_DB_PATH)
    sub = cdf[cdf["base_ym"] == target_ym]
    if sub.empty:
        return []

    lines = [f"\n*[월간 반도체장비 주요국 비중 ({target_ym})]*"]
    for key, label in [("EQ_EXP_TOTAL", "장비수출"), ("EQ_IMP_TOTAL", "장비수입")]:
        rows = sub[sub["item_key"] == key].sort_values("share_pct", ascending=False).head(4)
        if not rows.empty:
            parts = [f"{r['country']} {r['share_pct']:.1f}%" for _, r in rows.iterrows()]
            lines.append(f"- *{label}*: " + " | ".join(parts))
    return lines


def _to_tg_html(text: str) -> str:
    return re.sub(r"\*([^*\n]+)\*", r"<b>\1</b>", html.escape(text))


def send_telegram_report(summary_text: str, chart_groups: list):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        print("텔레그램 환경변수가 없어 콘솔 출력으로 대체합니다:\n", summary_text)
        return

    resp = requests.post(
        f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
        json={"chat_id": TELEGRAM_CHAT_ID, "text": _to_tg_html(summary_text), "parse_mode": "HTML"},
        timeout=15,
    )
    if not resp.ok:
        raise RuntimeError(f"Telegram API error ({resp.status_code}): {resp.text}")

    sent_imgs = 0
    sent_albums = 0
    for album_caption, paths in chart_groups:
        valid_paths = [p for p in paths if os.path.exists(p)]
        if not valid_paths:
            continue

        if len(valid_paths) == 1:
            with open(valid_paths[0], "rb") as f:
                p_resp = requests.post(
                    f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendPhoto",
                    data={"chat_id": TELEGRAM_CHAT_ID, "caption": _to_tg_html(album_caption), "parse_mode": "HTML"},
                    files={"photo": f},
                    timeout=30,
                )
            if not p_resp.ok:
                raise RuntimeError(f"Telegram API error ({p_resp.status_code}): {p_resp.text}")
            sent_imgs += 1
            sent_albums += 1
            continue

        media = []
        opened = []
        files = {}
        try:
            for idx, path in enumerate(valid_paths):
                key = f"photo{idx}"
                f = open(path, "rb")
                opened.append(f)
                files[key] = f
                item = {"type": "photo", "media": f"attach://{key}"}
                if idx == 0 and album_caption:
                    item["caption"] = _to_tg_html(album_caption)
                    item["parse_mode"] = "HTML"
                media.append(item)

            m_resp = requests.post(
                f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMediaGroup",
                data={"chat_id": TELEGRAM_CHAT_ID, "media": json.dumps(media)},
                files=files,
                timeout=60,
            )
            if not m_resp.ok:
                raise RuntimeError(f"Telegram API error ({m_resp.status_code}): {m_resp.text}")
            sent_imgs += len(valid_paths)
            sent_albums += 1
        finally:
            for f in opened:
                f.close()

    print(f"텔레그램 발송 완료! (요약 메시지 + {sent_albums}개 섹터 앨범, 차트 {sent_imgs}장)")


if __name__ == "__main__":
    os.makedirs(OUT_DIR, exist_ok=True)
    df = pd.read_csv(DB_PATH)

    m_df = df[df["period_type"] == "MONTH"]
    latest_month_ym = str(m_df["base_ym"].max())

    t_df = df[(df["period_type"].isin(["10D", "20D"])) & (df["group"] == "TENTATIVE")].copy()
    t_df["p_rank"] = t_df["period_type"].map({"10D": 1, "20D": 2})
    latest_t_row = t_df.sort_values(["base_ym", "p_rank"]).iloc[-1]
    latest_tent_ym = str(latest_t_row["base_ym"])
    latest_tent_period = str(latest_t_row["period_type"])
    tent_label = "1~10일 잠정" if latest_tent_period == "10D" else "1~20일 잠정"

    tent_metrics = calc_metrics(t_df, latest_tent_ym, latest_tent_period)
    month_metrics = calc_metrics(df, latest_month_ym, "MONTH")
    ath_list = month_metrics[month_metrics["is_ath"]]["item_name"].tolist()

    lines = [
        f"📊 *(관세청) 수출입 트래킹 | 잠정 {latest_tent_ym} ({tent_label}) · 월간 {latest_month_ym}*",
        f"\n*[관세청 {tent_label}치 속보 ({latest_tent_ym})]*",
    ]
    for k in ["TENT_EXP_TOTAL", "TENT_EXP_SEMI", "TENT_EXP_COMPUTER", "TENT_IMP_SEMI_EQ"]:
        r = tent_metrics[tent_metrics["item_key"] == k]
        if r.empty:
            continue
        r = r.iloc[0]
        lines.append(
            f"- *{r['item_name']}*: ${r['amt_mn']:,.1f}mn ({r['yoy_amt']:+.1f}% YoY, {r['mom_amt']:+.1f}% MoM)"
        )

    man_df = df[(df["period_type"].isin(["10D", "20D"])) & (df["group"] != "TENTATIVE") & (df["base_ym"] > latest_month_ym)].copy()
    if not man_df.empty:
        man_df["p_rank"] = man_df["period_type"].map({"10D": 1, "20D": 2})
        latest_man = man_df.sort_values(["base_ym", "p_rank"]).iloc[-1]
        man_ym = str(latest_man["base_ym"])
        man_pt = str(latest_man["period_type"])
        man_sub = man_df[(man_df["base_ym"] == man_ym) & (man_df["period_type"] == man_pt)].copy()

        y_m, m_m = map(int, man_ym.split("-"))
        scale = calendar.monthrange(y_m, m_m)[1] / (10.0 if man_pt == "10D" else 20.0)
        prev_m_ym = shift_ym(man_ym, -1)
        prev_m_rows = m_df[m_df["base_ym"] == prev_m_ym].set_index("item_key")

        order_map = {k: i for i, k in enumerate(["DRAM_EX_MOD", "DRAM_ALL", "MCP_HBM", "NAND", "SSD", "CCL", "PROBE_CARD", "PCB_RIGID", "FPCB", "MLCC", "TRF_UHV"])}
        man_sub["ord"] = man_sub["item_key"].map(lambda x: order_map.get(x, 999))
        man_sub = man_sub.sort_values(["ord", "item_key"])

        lines.append(f"\n*[증권사 세부 잠정치 ({man_ym} {man_pt})]*")
        for _, mr in man_sub.iterrows():
            amt_mn = float(mr["amount_usd"]) / 1_000_000.0
            run_mn = amt_mn * scale
            prc = float(mr["unit_price_kg"])
            prc_diff_txt = ""
            if mr["item_key"] in prev_m_rows.index and prc > 0:
                p_prev = float(prev_m_rows.loc[mr["item_key"], "unit_price_kg"])
                if p_prev > 0:
                    prc_diff_txt = f" (전월비 {((prc / p_prev) - 1.0) * 100.0:+.1f}%)"
            lines.append(
                f"- *{mr['item_name']}*: ${amt_mn:,.1f}mn (월환산 ${run_mn:,.0f}mn) | 단가 ${prc:,.1f}/kg{prc_diff_txt}"
            )

    lines.append(f"\n🔥 *월간 ATH(2016~):* {', '.join(ath_list) if ath_list else '없음'}")
    lines.append(f"\n*[월간 핵심 반도체 & 기판/부품 수출 ({latest_month_ym})]*")
    focus_keys = [
        "DRAM_EX_MOD", "DRAM_ALL", "NAND", "MCP_HBM", "SSD",
        "CCL", "PROBE_CARD", "PCB_RIGID", "FPCB", "MLCC", "LEAD_FRAME", "SOLDER_BALL",
    ]
    for k in focus_keys:
        r = month_metrics[month_metrics["item_key"] == k]
        if r.empty:
            continue
        r = r.iloc[0]
        ath_tag = " *(ATH)*" if r["is_ath"] else ""
        lines.append(
            f"- *{r['item_name']}*: ${r['amt_mn']:,.1f}mn ({r['yoy_amt']:+.1f}% YoY, {r['mom_amt']:+.1f}% MoM) | 단가 ${r['unit_price']:,.1f}/kg ({r['mom_prc']:+.1f}% MoM){ath_tag}"
        )

    cdf = pd.read_csv(COUNTRY_DB_PATH) if os.path.exists(COUNTRY_DB_PATH) else pd.DataFrame()

    lines.append(f"\n*[월간 반도체장비 수입 CAPEX ({latest_month_ym})]*")
    for k in ["EQ_IMP_TOTAL", "EQ_IMP_LITHO", "EQ_IMP_CVD", "EQ_IMP_DRY_ETCH", "EQ_IMP_CMP", "EQ_IMP_TRACK"]:
        r = month_metrics[month_metrics["item_key"] == k]
        if r.empty:
            continue
        r = r.iloc[0]
        lines.append(
            f"- *{r['item_name']}*: ${r['amt_mn']:,.1f}mn ({r['yoy_amt']:+.1f}% YoY, {r['mom_amt']:+.1f}% MoM)"
        )

    lines.append(f"\n*[월간 변압기·전력기기 수출 ({latest_month_ym})]*")
    for k in ["TRF_TOTAL", "TRF_UHV", "TRF_MED", "TRF_DRY_BIG"]:
        r = month_metrics[month_metrics["item_key"] == k]
        if r.empty:
            continue
        r = r.iloc[0]
        extra = ""
        if k == "TRF_UHV" and not cdf.empty:
            us_row = cdf[(cdf["base_ym"] == latest_month_ym) & (cdf["item_key"] == "TRF_UHV") & (cdf["country"] == "US")]
            us_txt = f", 미국비중 {us_row['share_pct'].iloc[0]:.1f}%" if not us_row.empty else ""
            extra = f" | 단가 ${r['unit_price']:,.1f}/kg{us_txt}"
        lines.append(
            f"- *{r['item_name']}*: ${r['amt_mn']:,.1f}mn ({r['yoy_amt']:+.1f}% YoY, {r['mom_amt']:+.1f}% MoM){extra}"
        )

    lines.extend(format_country_summary(latest_month_ym))
    lines.append(f"\n— 자료: 관세청 수출입무역통계 | *{BRAND_TAG}*")
    summary_msg = "\n".join(lines)

    with open(os.path.join(OUT_DIR, "latest_summary.txt"), "w", encoding="utf-8") as f:
        f.write(summary_msg)
    with open(os.path.join(OUT_DIR, "latest_meta.json"), "w", encoding="utf-8") as f:
        json.dump(
            {
                "latest_month_ym": latest_month_ym,
                "latest_tent_ym": latest_tent_ym,
                "latest_tent_period": latest_tent_period,
                "brand": BRAND_TAG,
            },
            f,
            ensure_ascii=False,
            indent=2,
        )

    c01 = os.path.join(OUT_DIR, "chart_01_mem_dram.png")
    c02 = os.path.join(OUT_DIR, "chart_02_mem_hbm_nand.png")
    c03 = os.path.join(OUT_DIR, "chart_03_mem_ssd_total.png")
    c04 = os.path.join(OUT_DIR, "chart_04_sub_ccl_probe.png")
    c05 = os.path.join(OUT_DIR, "chart_05_sub_pcb_fpcb.png")
    c06 = os.path.join(OUT_DIR, "chart_06_sub_mlcc_lead.png")
    c07 = os.path.join(OUT_DIR, "chart_07_sub_solder_pi.png")
    c08 = os.path.join(OUT_DIR, "chart_08_equip_import.png")
    c09 = os.path.join(OUT_DIR, "chart_09_equip_export.png")
    c10 = os.path.join(OUT_DIR, "chart_10_power_uhv.png")
    c11 = os.path.join(OUT_DIR, "chart_11_power_med_dry.png")

    plot_meritz_detail(df, ["DRAM_EX_MOD", "DRAM_MOD"], latest_month_ym, "메모리 반도체 ① 디램 수출 & 단가", c01)
    plot_meritz_detail(df, ["MCP_HBM", "NAND"], latest_month_ym, "메모리 반도체 ② HBM · 낸드 수출 & 단가", c02)
    plot_meritz_detail(df, ["SSD", "MEMORY_TOTAL"], latest_month_ym, "메모리 반도체 ③ SSD · 메모리 전체 수출 & 단가", c03)

    plot_meritz_detail(df, ["CCL", "PROBE_CARD"], latest_month_ym, "기판·소재 ① CCL · 프로브카드 수출 & 단가", c04)
    plot_meritz_detail(df, ["PCB_RIGID", "FPCB"], latest_month_ym, "기판·소재 ② PCB · FPCB 수출 & 단가", c05)
    plot_meritz_detail(df, ["MLCC", "LEAD_FRAME"], latest_month_ym, "기판·소재 ③ MLCC · 리드프레임 수출 & 단가", c06)
    plot_meritz_detail(df, ["SOLDER_BALL", "PI_FILM"], latest_month_ym, "기판·소재 ④ 솔더볼 · PI필름 수출 & 단가", c07)

    plot_hana_equipment_cards(df, cdf, latest_month_ym, c08, c09)
    plot_power_transformer_cards(df, cdf, latest_month_ym, c10, c11)
    export_databook_excel(df, cdf, DATABOOK_PATH)

    chart_groups = [
        (f"📊 *[1/4] 메모리 반도체 수출 & 단가 ({latest_month_ym})* | {BRAND_TAG}", [c01, c02, c03]),
        (f"📦 *[2/4] 기판 · 패키징 소재 · 부품 ({latest_month_ym})* | {BRAND_TAG}", [c04, c05, c06, c07]),
        (f"🏭 *[3/4] 반도체 장비 수출입 & 국별 비중 ({latest_month_ym})* | {BRAND_TAG}", [c08, c09]),
        (f"⚡ *[4/4] 변압기 · 전력기기 수출 & 국별 비중 ({latest_month_ym})* | {BRAND_TAG}", [c10, c11]),
    ]

    if "--no-send" in sys.argv:
        total_cards = sum(len(paths) for _, paths in chart_groups)
        print(f"[--no-send] 2x2 카드 {total_cards}장 ({len(chart_groups)}개 섹터 앨범) 및 엑셀 Data Book 생성 완료 (텔레그램 발송 생략)")
    else:
        send_telegram_report(summary_msg, chart_groups)
