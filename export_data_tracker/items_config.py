COUNTRY_KO_MAP = {
    "CN": "중국",
    "TW": "대만",
    "US": "미국",
    "SG": "싱가포르",
    "JP": "일본",
    "NL": "네덜란드",
    "DE": "독일",
    "MY": "말레이시아",
    "GB": "영국",
    "AU": "호주",
    "CA": "캐나다",
    "SA": "사우디아라비아",
    "NO": "노르웨이",
    "IN": "인도",
    "PL": "폴란드",
    "HU": "헝가리",
    "CL": "칠레",
    "HK": "홍콩",
    "FR": "프랑스",
    "BR": "브라질",
    "TH": "태국",
    "VN": "베트남",
}

TRACKING_ITEMS = {
    # 1. 메모리 & 비메모리 반도체 (수출)
    "MEMORY_TOTAL": {"name": "메모리_전체", "flow": "EXP", "hsk": ["854232"], "group": "MEMORY"},
    "DRAM_EX_MOD": {"name": "디램(모듈제외)", "flow": "EXP", "hsk": ["8542321010"], "group": "MEMORY"},
    "DRAM_MOD": {"name": "디램모듈", "flow": "EXP", "hsk": ["8473304060"], "group": "MEMORY"},
    "DRAM_ALL": {"name": "디램(모듈포함)", "flow": "EXP", "hsk": ["8542321010", "8473304060"], "group": "MEMORY"},
    "NAND": {"name": "플래시메모리(낸드)", "flow": "EXP", "hsk": ["8542321030"], "group": "MEMORY"},
    "MCP_HBM": {"name": "MCP(HBM)", "flow": "EXP", "hsk": ["8542323000"], "group": "MEMORY"},
    "SSD": {"name": "SSD", "flow": "EXP", "hsk": ["8523511000"], "group": "MEMORY"},
    "SYS_SEMI": {"name": "시스템반도체", "flow": "EXP", "hsk": ["854231", "854233", "854239", "852352"], "group": "NON_MEMORY"},

    # 2. PCB / 기판 / 패키징 소재 / IT부품 (수출)
    "CCL": {"name": "CCL(동박적층판)", "flow": "EXP", "hsk": ["7410211000"], "group": "SUBSTRATE"},
    "PROBE_CARD": {"name": "프로브카드", "flow": "EXP", "hsk": ["9030901000"], "group": "SUBSTRATE"},
    "PCB_RIGID": {"name": "PCB(경성)", "flow": "EXP", "hsk": ["8534009000"], "group": "SUBSTRATE"},
    "FPCB": {"name": "FPCB(연성)", "flow": "EXP", "hsk": ["8534002000"], "group": "SUBSTRATE"},
    "MLCC": {"name": "MLCC", "flow": "EXP", "hsk": ["8532240000"], "group": "IT_PARTS"},
    "LEAD_FRAME": {"name": "리드프레임", "flow": "EXP", "hsk": ["854290"], "group": "SUBSTRATE"},
    "SOLDER_BALL": {"name": "솔더볼", "flow": "EXP", "hsk": ["7106100000"], "group": "SUBSTRATE"},
    "PI_FILM": {"name": "PI필름", "flow": "EXP", "hsk": ["3920999010"], "group": "SUBSTRATE"},
    "CAMERA_MOD": {
        "name": "카메라모듈",
        "flow": "EXP",
        "hsk": ["8525892000", "8525893000", "8525899000", "8525801020", "8525801090"],
        "group": "IT_PARTS",
    },
    "ACTUATOR": {"name": "OIS엑추에이터", "flow": "EXP", "hsk": ["8505909000"], "group": "IT_PARTS"},
    "SMARTPHONE": {"name": "스마트폰", "flow": "EXP", "hsk": ["8517130000", "8517129090", "8517129010"], "group": "IT_SET"},

    # 3. 반도체 장비 수출 (국별 비중 포함)
    "EQ_EXP_TOTAL": {"name": "반도체장비_수출전체", "flow": "EXP", "hsk": ["848620"], "group": "EQUIP_EXP", "countries": ["CN", "TW", "US", "SG", "JP", "NL"]},
    "EQ_EXP_CVD": {"name": "증착장비_수출", "flow": "EXP", "hsk": ["8486204000"], "group": "EQUIP_EXP", "countries": ["CN", "SG", "TW"]},
    "EQ_EXP_DRY_ETCH": {"name": "건식식각장비_수출", "flow": "EXP", "hsk": ["8486208410"], "group": "EQUIP_EXP", "countries": ["CN", "SG"]},
    "EQ_EXP_WET": {"name": "습식공정장비_수출", "flow": "EXP", "hsk": ["8486207000", "8486208420"], "group": "EQUIP_EXP", "countries": ["CN", "US"]},
    "EQ_EXP_OTHER_FE": {"name": "기타전공정장비_수출", "flow": "EXP", "hsk": ["8486209900"], "group": "EQUIP_EXP", "countries": ["US", "CN"]},
    "EQ_EXP_BONDER": {"name": "본더장비_수출", "flow": "EXP", "hsk": ["8486402010"], "group": "EQUIP_EXP", "countries": ["CN", "TW"]},
    "EQ_EXP_OTHER_BE": {"name": "기타후공정장비_수출", "flow": "EXP", "hsk": ["8486402099", "8486403010"], "group": "EQUIP_EXP", "countries": ["CN", "TW"]},
    "EQ_EXP_AFM": {"name": "원자현미경_수출", "flow": "EXP", "hsk": ["9012101090"], "group": "EQUIP_EXP", "countries": ["TW", "DE", "US", "JP", "CN"]},

    # 4. 반도체 장비 수입 (국내 팹 CAPEX 선행지표)
    "EQ_IMP_TOTAL": {"name": "반도체장비_수입전체", "flow": "IMP", "hsk": ["848620"], "group": "EQUIP_IMP", "countries": ["NL", "US", "JP", "MY"]},
    "EQ_IMP_LITHO": {"name": "리소그래피_수입", "flow": "IMP", "hsk": ["8486206010", "8486206020", "8486206091", "8486206099"], "group": "EQUIP_IMP", "countries": ["NL"]},
    "EQ_IMP_CVD": {"name": "증착장비_수입", "flow": "IMP", "hsk": ["8486204000"], "group": "EQUIP_IMP", "countries": ["JP", "MY", "US", "SG"]},
    "EQ_IMP_DRY_ETCH": {"name": "건식식각장비_수입", "flow": "IMP", "hsk": ["8486208410"], "group": "EQUIP_IMP", "countries": ["US", "MY", "JP"]},
    "EQ_IMP_CMP": {"name": "CMP장비_수입", "flow": "IMP", "hsk": ["8486209310"], "group": "EQUIP_IMP", "countries": ["JP", "SG"]},
    "EQ_IMP_TRACK": {"name": "Track장비_수입", "flow": "IMP", "hsk": ["8486209200"], "group": "EQUIP_IMP", "countries": ["JP"]},
    "EQ_IMP_WET": {"name": "습식공정장비_수입", "flow": "IMP", "hsk": ["8486207000", "8486208420"], "group": "EQUIP_IMP", "countries": ["JP", "US"]},

    # 5. 전력기기 / 변압기 (수출)
    "TRF_TOTAL": {"name": "변압기_전체(전력용)", "flow": "EXP", "hsk": ["850421", "850422", "850423", "850434"], "group": "POWER", "countries": ["US", "GB", "MY", "AU", "CA", "SA"]},
    "TRF_UHV": {"name": "초고압변압기(10MVA초과)", "flow": "EXP", "hsk": ["850423"], "group": "POWER", "countries": ["US", "GB", "MY", "NO", "AU", "NL", "CA", "SA"]},
    "TRF_MED": {"name": "중대형변압기(650~10MVA)", "flow": "EXP", "hsk": ["850422"], "group": "POWER", "countries": ["US", "IN", "JP", "SA"]},
    "TRF_DIST": {"name": "배전변압기(650kVA이하)", "flow": "EXP", "hsk": ["850421"], "group": "POWER", "countries": ["US", "JP", "CN"]},
    "TRF_DRY_BIG": {"name": "대형건식변압기(500kVA초과)", "flow": "EXP", "hsk": ["850434"], "group": "POWER", "countries": ["US", "JP", "CN"]},

    # 6. 2차전지 수출입
    "BAT_LIION": {"name": "리튬이온전지_전체", "flow": "EXP", "hsk": ["850760"], "group": "BATTERY", "countries": ["US", "DE", "PL", "HU", "CN", "JP"]},
    "BAT_EV": {"name": "전기차용_배터리", "flow": "EXP", "hsk": ["8507602000"], "group": "BATTERY", "countries": ["US", "DE", "PL", "HU"]},
    "BAT_ESS": {"name": "ESS용_배터리", "flow": "EXP", "hsk": ["8507603000"], "group": "BATTERY", "countries": ["US", "GB", "AU", "DE"]},
    "BAT_CATHODE": {"name": "양극재_전체(NCM+NCA)", "flow": "EXP", "hsk": ["2841909020", "2841909030"], "group": "BATTERY", "countries": ["US", "PL", "HU", "CA", "JP"]},
    "BAT_NCM": {"name": "양극재_NCM", "flow": "EXP", "hsk": ["2841909020"], "group": "BATTERY", "countries": ["US", "PL", "HU", "CA"]},
    "BAT_NCA": {"name": "양극재_NCA", "flow": "EXP", "hsk": ["2841909030"], "group": "BATTERY", "countries": ["US", "HU", "JP"]},
    "BAT_COPPER_FOIL": {"name": "전지박(동박)", "flow": "EXP", "hsk": ["7410110000"], "group": "BATTERY", "countries": ["US", "PL", "HU", "MY"]},
    "BAT_IMP_LIOH": {"name": "수산화리튬_수입", "flow": "IMP", "hsk": ["2825202000"], "group": "BATTERY", "countries": ["CN", "CL", "AU"]},
    "BAT_IMP_ANODE": {"name": "인조흑연_음극재수입", "flow": "IMP", "hsk": ["3801101000"], "group": "BATTERY", "countries": ["CN", "JP"]},
    "BAT_IMP_NGRAPH": {"name": "천연흑연_수입", "flow": "IMP", "hsk": ["2504109000"], "group": "BATTERY", "countries": ["CN"]},

    # 7. 화장품 · 가정용 미용기기 · 에스테틱 (수출)
    "COSMETICS": {"name": "화장품_전체", "flow": "EXP", "hsk": ["3304"], "group": "BEAUTY", "countries": ["US", "CN", "HK", "JP", "NL", "GB", "PL", "AU", "BR"]},
    "COS_BASIC": {"name": "기초화장품", "flow": "EXP", "hsk": ["3304991000"], "group": "BEAUTY", "countries": ["US", "CN", "JP", "NL", "GB", "PL"]},
    "COS_COLOR": {"name": "색조화장품", "flow": "EXP", "hsk": ["330410", "330420", "3304992000"], "group": "BEAUTY", "countries": ["US", "JP", "CN"]},
    "COS_SUN_ETC": {"name": "선케어·필러기타화장품", "flow": "EXP", "hsk": ["3304999000"], "group": "BEAUTY", "countries": ["US", "FR", "JP", "NL", "GB"]},
    "COS_MASK": {"name": "마스크팩", "flow": "EXP", "hsk": ["3307904000"], "group": "BEAUTY", "countries": ["US", "JP", "CN", "NL", "GB"]},
    "COS_HAIR": {"name": "헤어케어", "flow": "EXP", "hsk": ["3305"], "group": "BEAUTY"},
    "COS_BODY": {"name": "바디워시", "flow": "EXP", "hsk": ["340130"], "group": "BEAUTY"},
    "BEAUTY_DEV": {"name": "가정용미용기기(에이피알)", "flow": "EXP", "hsk": ["8543702020"], "group": "BEAUTY", "countries": ["US", "JP", "HK", "GB", "NL"]},
    "TOXIN": {"name": "보툴리눔_톡신", "flow": "EXP", "hsk": ["3002491000", "3002909000"], "group": "BEAUTY", "countries": ["CN", "BR", "US", "TH", "JP"]},

    # 8. AI 광통신 · 통신장비 (수출)
    "OPT_FIBER": {"name": "광섬유_원선", "flow": "EXP", "hsk": ["900110"], "group": "OPTICAL", "countries": ["US", "CN", "JP", "TW"]},
    "OPT_CABLE": {"name": "광케이블", "flow": "EXP", "hsk": ["854470"], "group": "OPTICAL", "countries": ["US", "JP", "GB", "AU"]},
    "OPT_CONN": {"name": "광섬유_커넥터", "flow": "EXP", "hsk": ["853670"], "group": "OPTICAL", "countries": ["US", "CN", "TW", "JP"]},
    "TEL_TRANS": {"name": "광전송·통신변환기기", "flow": "EXP", "hsk": ["851762"], "group": "OPTICAL", "countries": ["US", "JP", "TW", "VN"]},
    "TEL_ANTENNA": {"name": "기지국_안테나", "flow": "EXP", "hsk": ["851771"], "group": "OPTICAL", "countries": ["US", "JP", "IN"]},
    "TEL_BASE": {"name": "이동통신_기지국", "flow": "EXP", "hsk": ["851761"], "group": "OPTICAL", "countries": ["US", "JP", "IN"]},

    # 9. 기타 섹터
    "DISP_EQ": {"name": "디스플레이장비", "flow": "EXP", "hsk": ["848630"], "group": "ETC"},
    "RAMEN": {"name": "라면", "flow": "EXP", "hsk": ["1902301010"], "group": "ETC"},
}

TENTATIVE_ITEMS = [
    # 수출 10대 품목 (10D / 20D 잠정치)
    {"item_key": "TENT_EXP_TOTAL", "name": "전체수출(잠정)", "flow": "EXP", "imex": "E", "field": "itemUsdAmt00"},
    {"item_key": "TENT_EXP_SEMI", "name": "반도체수출(잠정)", "flow": "EXP", "imex": "E", "field": "itemUsdAmt01"},
    {"item_key": "TENT_EXP_STEEL", "name": "철강제품(잠정)", "flow": "EXP", "imex": "E", "field": "itemUsdAmt02"},
    {"item_key": "TENT_EXP_AUTO", "name": "승용차(잠정)", "flow": "EXP", "imex": "E", "field": "itemUsdAmt03"},
    {"item_key": "TENT_EXP_PETRO", "name": "석유제품(잠정)", "flow": "EXP", "imex": "E", "field": "itemUsdAmt04"},
    {"item_key": "TENT_EXP_WIRELESS", "name": "무선통신기기(잠정)", "flow": "EXP", "imex": "E", "field": "itemUsdAmt05"},
    {"item_key": "TENT_EXP_SHIP", "name": "선박(잠정)", "flow": "EXP", "imex": "E", "field": "itemUsdAmt06"},
    {"item_key": "TENT_EXP_AUTOPARTS", "name": "자동차부품(잠정)", "flow": "EXP", "imex": "E", "field": "itemUsdAmt07"},
    {"item_key": "TENT_EXP_COMPUTER", "name": "컴퓨터주변기기(잠정)", "flow": "EXP", "imex": "E", "field": "itemUsdAmt08"},
    {"item_key": "TENT_EXP_PRECISION", "name": "정밀기기(잠정)", "flow": "EXP", "imex": "E", "field": "itemUsdAmt09"},
    {"item_key": "TENT_EXP_APPLIANCE", "name": "가전제품(잠정)", "flow": "EXP", "imex": "E", "field": "itemUsdAmt10"},
    # 수입 주요 품목 (10D / 20D 잠정치)
    {"item_key": "TENT_IMP_TOTAL", "name": "전체수입(잠정)", "flow": "IMP", "imex": "I", "field": "itemUsdAmt00"},
    {"item_key": "TENT_IMP_SEMI", "name": "반도체수입(잠정)", "flow": "IMP", "imex": "I", "field": "itemUsdAmt01"},
    {"item_key": "TENT_IMP_SEMI_EQ", "name": "반도체제조용장비수입(잠정)", "flow": "IMP", "imex": "I", "field": "itemUsdAmt05"},
    {"item_key": "TENT_IMP_PRECISION", "name": "정밀기기수입(잠정)", "flow": "IMP", "imex": "I", "field": "itemUsdAmt06"},
    {"item_key": "TENT_IMP_WIRELESS", "name": "무선통신기기수입(잠정)", "flow": "IMP", "imex": "I", "field": "itemUsdAmt08"},
]

REGIONAL_ITEMS = {
    "REG_CHUNCHEON_TOXIN": {
        "name": "춘천_톡신(휴젤)",
        "region_label": "강원 춘천시",
        "regions": [("51", "200")],
        "flow": "EXP",
        "hsk": ["300249", "300290"],
        "group": "REG_BEAUTY",
    },
    "REG_HWASEONG_TOXIN": {
        "name": "화성_톡신(대웅제약)",
        "region_label": "경기 화성시",
        "regions": [("41", "445")],
        "flow": "EXP",
        "hsk": ["300249", "300290"],
        "group": "REG_BEAUTY",
    },
    "REG_CHEONGJU_TOXIN": {
        "name": "청주_톡신(메디톡스등)",
        "region_label": "충북 청주시",
        "regions": [("43", "360")],
        "flow": "EXP",
        "hsk": ["300249", "300290"],
        "group": "REG_BEAUTY",
    },
    "REG_GANGNEUNG_COS": {
        "name": "강릉_필러화장품(파마리서치)",
        "region_label": "강원 강릉시",
        "regions": [("51", "210")],
        "flow": "EXP",
        "hsk": ["330499"],
        "group": "REG_BEAUTY",
    },
    "REG_ANSAN_RFM": {
        "name": "안산_통신부품(RF머트리얼즈)",
        "region_label": "경기 안산시",
        "regions": [("41", "425")],
        "flow": "EXP",
        "hsk": ["851779", "851770"],
        "group": "REG_OPTICAL",
    },
    "REG_GWANGJU_OE": {
        "name": "광주북구_광트랜시버(오이솔루션)",
        "region_label": "광주 북구",
        "regions": [("29", "500"), ("12", "500")],  # 26.07 전남광주통합 행정개편 자동 연속 합산
        "flow": "EXP",
        "hsk": ["851762"],
        "group": "REG_OPTICAL",
    },
    "REG_HWASEONG_ADS": {
        "name": "화성_광학검사정렬(에이디에스테크등)",
        "region_label": "경기 화성시",
        "regions": [("41", "445")],
        "flow": "EXP",
        "hsk": ["903149"],
        "group": "REG_OPTICAL",
    },
}
