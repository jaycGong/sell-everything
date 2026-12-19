# -*- coding: utf-8 -*-
"""#23 江岸老街 · 结构化史料知识库（人定口径）。

红线：所有事实片段均来自《2026武汉旅游产品手册》公开出版资料，
每条片段绑定唯一出处ID与页码/章节；AI 只做表达层加工，不新增事实。
SPU 分工：史料梳理与口径审核 = 人；检索/生成/翻译/播报 = AI。
"""
from __future__ import annotations

DOC = "《2026武汉旅游产品手册》"

# 出处登记表（来源ID → 文献定位），一键导出出处清单用
SOURCE_REGISTRY = [
    {"sid": "P64", "title": f"{DOC} 第64页「都市漫游·街巷里份·咸安坊」", "type": "公开出版史料"},
    {"sid": "P65", "title": f"{DOC} 第65页「都市漫游·街巷里份·巴公房子/延庆里/泰兴里」", "type": "公开出版史料"},
    {"sid": "P66", "title": f"{DOC} 第66页「都市漫游·街巷里份·保元里」", "type": "公开出版史料"},
    {"sid": "P67", "title": f"{DOC} 第67页「都市漫游·街巷里份·平和打包厂/同兴里」", "type": "公开出版史料"},
    {"sid": "P76", "title": f"{DOC} 第76页「特色街区·黎黄陂路步行街」", "type": "公开出版史料"},
    {"sid": "P19", "title": f"{DOC} 第19页「文博场馆·江汉关博物馆」", "type": "公开出版史料"},
    {"sid": "P87", "title": f"{DOC} 第87页「红色旅游·八七会议会址纪念馆」", "type": "公开出版史料"},
    {"sid": "P89", "title": f"{DOC} 第89页「武汉更多纪念馆·宋庆龄汉口旧居纪念馆」", "type": "公开出版史料"},
    {"sid": "P92", "title": f"{DOC} 第92页「红色旅游·中共中央机关旧址纪念馆」", "type": "公开出版史料"},
    {"sid": "P93", "title": f"{DOC} 第93页「红色旅游·汉口新四军军部旧址纪念馆」", "type": "公开出版史料"},
    {"sid": "PXIAN", "title": f"{DOC}「都市漫游·City Walk 线路」黎黄陂路慢生活区动线", "type": "公开出版史料"},
]
SRC_TITLE = {s["sid"]: s["title"] for s in SOURCE_REGISTRY}

# ---------------------------------------------------------------------------
# 12 栋建筑 / 街区。fragments：逐句事实片段（text + 出处ID），检索与溯源的最小单元。
# quote：路过版记忆点（1分钟版开头金句，人工定稿）。
# ---------------------------------------------------------------------------
BUILDINGS = [
    {
        "id": "B1", "name": "巴公房子", "en": "Bagong House", "addr": "江岸区鄱阳街86号",
        "keywords": ["巴公房子", "巴公邸", "巴诺夫", "bagong", "bagu", "bagov"],
        "quote": "巴公房子，百年前俄商茶王的豪宅，街角一艘红砖砌成的船。",
        "quote_en": "Bagong House — a century-old mansion of Russian tea magnates, a red-brick ship anchored at the street corner.",
        "motif": "ship",
        "fragments": [
            {"t": "巴公房子由俄国茶商巴诺夫兄弟于1910年兴建。", "sid": "P65"},
            {"t": "它是汉口近代建筑中极具俄式风情的典范，曾是汉口“最高档的公寓楼”。", "sid": "P65"},
            {"t": "巴公房子是黎黄陂路最出圈的建筑，三角形的楼体如同一艘航船矗立于街角。", "sid": "PXIAN"},
            {"t": "如今变身武汉风貌巴公邸酒店，内设万里茶道展览馆，通过光影技术讲述巴诺夫兄弟与巴公房子的渊源，游客可免费参观。", "sid": "P65"},
        ],
        "near": ["B11", "B2", "B9"],
    },
    {
        "id": "B2", "name": "咸安坊", "en": "Xian'an Fang", "addr": "江岸区胜利街58号",
        "keywords": ["咸安坊", "xian'an", "xianan"],
        "quote": "咸安坊，汉口高级里份的样板，二十多栋石库门里藏着新旧两重天。",
        "quote_en": "Xian'an Fang — the model of Hankou's high-end lilong lanes, where twenty-odd shikumen houses hold both old and new worlds.",
        "motif": "arches",
        "fragments": [
            {"t": "咸安坊1910年以后建成，是汉口有代表性的高级里份住宅区。", "sid": "P64"},
            {"t": "全坊有两层砖木结构石库门式住宅20余栋。", "sid": "P64"},
            {"t": "如今的咸安坊频繁举办展览、音乐会、街头魔术秀等多元活动。", "sid": "P64"},
            {"t": "老建筑内入驻了小酒馆、服装店、花店、面包店等时髦店铺，复古韵味与现代潮流在此交融。", "sid": "P64"},
        ],
        "near": ["B7", "B1", "B4"],
    },
    {
        "id": "B3", "name": "延庆里", "en": "Yanqing Li", "addr": "江岸区三阳路和胜利街交叉口",
        "keywords": ["延庆里", "yanqing"],
        "quote": "延庆里，1933年的老里份，2025年焕新归来，老巷子里长出了生活美学。",
        "quote_en": "Yanqing Li — a 1933 lane reborn in 2025, where lifestyle aesthetics grow out of old bricks.",
        "motif": "leaf",
        "fragments": [
            {"t": "延庆里修建于1933年，是老里份。", "sid": "P65"},
            {"t": "经过保护性修缮后于2025年焕新亮相。", "sid": "P65"},
            {"t": "如今是集艺术策展、潮流零售、手作家居、轻餐等业态于一体的“生活美学发生地”，是新晋网红打卡地。", "sid": "P65"},
            {"t": "延庆里免费开放，开放时间为10:00—21:00。", "sid": "P65"},
        ],
        "near": ["B5", "B2", "B7"],
    },
    {
        "id": "B4", "name": "泰兴里", "en": "Taixing Li", "addr": "江岸区洞庭街78号附近",
        "keywords": ["泰兴里", "taixing"],
        "quote": "泰兴里，50米长的小巷，法式红坡顶配中式院落，安静得能听见砖墙呼吸。",
        "quote_en": "Taixing Li — a 50-metre lane where French red roofs meet Chinese courtyards, quiet enough to hear the bricks breathe.",
        "motif": "arches",
        "fragments": [
            {"t": "泰兴里长约50米，是一条静谧的里份。", "sid": "P65"},
            {"t": "始建于1907年，由法租界当局规划兴建。", "sid": "P65"},
            {"t": "建筑融合法式风情与中式元素，红色坡屋顶、拱形门窗与清水砖墙是它的标志。", "sid": "P65"},
            {"t": "里份内现有多家茶馆及文创工作室。", "sid": "P65"},
        ],
        "near": ["B7", "B2", "B1"],
    },
    {
        "id": "B5", "name": "保元里", "en": "Baoyuan Li", "addr": "江岸区中山大道与保元街交会处附近",
        "keywords": ["保元里", "baoyuan"],
        "quote": "保元里，1912年立起来的里份，汉口唯一带“保”字的老名字。",
        "quote_en": "Baoyuan Li — raised in 1912, the only surviving Hankou lane whose name keeps the character 'Bao'.",
        "motif": "arches",
        "fragments": [
            {"t": "保元里始建于1912年，是汉口历史风貌区的核心建筑群。", "sid": "P66"},
            {"t": "它是现存唯一以“保”字命名的里份建筑。", "sid": "P66"},
            {"t": "采用新古典主义立面与石库门结构。", "sid": "P66"},
            {"t": "如今是融合历史文化与时尚潮流的创意街区。", "sid": "P66"},
        ],
        "near": ["B3", "B2", "B7"],
    },
    {
        "id": "B6", "name": "平和打包厂", "en": "Heping Packaging Factory", "addr": "江岸区青岛路10号",
        "keywords": ["平和打包厂", "打包厂", "heping", "packaging factory"],
        "quote": "平和打包厂，1905年的红砖工业巨构，汉口最早的钢筋混凝土厂房。",
        "quote_en": "Heping Packaging Factory — a 1905 red-brick industrial giant, Hankou's earliest reinforced-concrete factory.",
        "motif": "wave",
        "fragments": [
            {"t": "平和打包厂始建于1905年，是汉口现存最早的钢筋混凝土结构工厂建筑。", "sid": "P67"},
            {"t": "曾是近代汉口最大的棉花打包厂，见证武汉近代工业发展。", "sid": "P67"},
            {"t": "这是一座巨大的红色砖构工业遗址，阳光在挑高的中庭与裸露的钢梁间交织。", "sid": "PXIAN"},
            {"t": "如今聚集摄影工作室、设计公司与艺术展厅。", "sid": "P67"},
        ],
        "near": ["B2", "B8", "B10"],
    },
    {
        "id": "B7", "name": "同兴里", "en": "Tongxing Li", "addr": "江岸区胜利街与洞庭街之间",
        "keywords": ["同兴里", "tongxing"],
        "quote": "同兴里，1920年富商扎堆的高档里份，如今是咖啡馆与独立书店的文艺巷。",
        "quote_en": "Tongxing Li — once a 1920s enclave for wealthy merchants, now an artsy lane of cafés and indie bookstores.",
        "motif": "leaf",
        "fragments": [
            {"t": "同兴里始建于1920年，最初是汉口富商居住的高档里份。", "sid": "P67"},
            {"t": "如今是汉口里份中极具代表性的文艺聚集地。", "sid": "P67"},
            {"t": "巷内有特色咖啡馆、手作小店与独立书店。", "sid": "P67"},
            {"t": "里份巷弄头顶是“一线天”，身旁是炊烟与晾晒的衣裳，与一墙之外的主街风情形成戏剧性对比。", "sid": "PXIAN"},
        ],
        "near": ["B4", "B2", "B1"],
    },
    {
        "id": "B8", "name": "江汉关大楼", "en": "Jianghanguan Customs House", "addr": "江岸区沿江大道129号",
        "keywords": ["江汉关", "海关大楼", "jianghanguan", "customs house"],
        "quote": "江汉关大楼，1924年落成的花岗岩钟楼，曾是武汉第一高楼。",
        "quote_en": "The Jianghanguan Customs House — a granite clock tower completed in 1924, once the tallest building in Wuhan.",
        "motif": "clock",
        "fragments": [
            {"t": "江汉关大楼1924年建成，是汉口近代建筑的代表作。", "sid": "P19"},
            {"t": "英国古典主义风格，外墙以大件花岗石建造，四面以廊柱装饰。", "sid": "P19"},
            {"t": "曾是“武汉第一高楼”，原为武汉海关办公场所。", "sid": "P19"},
            {"t": "2015年江汉关博物馆入驻开放，参观需提前预约。", "sid": "P19"},
        ],
        "near": ["B10", "B6", "B1"],
    },
    {
        "id": "B9", "name": "八七会议会址纪念馆", "en": "August 7th Meeting Site Memorial", "addr": "江岸区鄱阳街139号",
        "keywords": ["八七会议", "怡和新房", "august 7", "8月7日"],
        "quote": "八七会议会址，1927年8月7日，一间公寓里改写了革命的走向。",
        "quote_en": "The August 7th Meeting Site — on 7 August 1927, one apartment unit redirected the course of a revolution.",
        "motif": "arches",
        "fragments": [
            {"t": "八七会议会址纪念馆依托旧址而建，是1920年英国人建造的一排西式公寓（时称“怡和新房”）中的一个单元。", "sid": "P87"},
            {"t": "1927年8月7日这里召开紧急会议，史称“八七会议”，是革命的重要转折点。", "sid": "P87"},
            {"t": "馆内有八七会议记录、邓小平回忆手迹等1000余件文物资料。", "sid": "P87"},
            {"t": "1978年8月7日会址恢复原貌并建立纪念馆正式开放；1980年5月邓小平在北京题写馆名。", "sid": "P87"},
            {"t": "纪念馆免费，开放时间为09:00—17:00（16:30停止入馆，每周五闭馆，法定节假日除外）。", "sid": "P87"},
        ],
        "near": ["B1", "B11", "B2"],
    },
    {
        "id": "B10", "name": "宋庆龄汉口旧居纪念馆", "en": "Soong Ching Ling's Hankou Residence", "addr": "江岸区沿江大道162号",
        "keywords": ["宋庆龄", "华俄道胜银行", "soong", "qingling"],
        "quote": "宋庆龄汉口旧居，从俄商银行到风云中枢，她在这里工作生活了7个月。",
        "quote_en": "Soong Ching Ling's Hankou Residence — from a Russo-Chinese bank to a political hub; she lived and worked here for seven months.",
        "motif": "wave",
        "fragments": [
            {"t": "宋庆龄汉口旧居小楼始建于1896年，最初是专为俄茶商交易开设的华俄道胜银行。", "sid": "P89"},
            {"t": "大革命时期成为武汉国民政府财政部所在地，后又为民国中央银行武汉分行。", "sid": "P89"},
            {"t": "1926年底至1927年7月，宋庆龄在此工作和生活7个月。", "sid": "P89"},
        ],
        "near": ["B8", "B6", "B1"],
    },
    {
        "id": "B11", "name": "武汉中共中央机关旧址纪念馆", "en": "Memorial of the CPC Central Committee Site in Wuhan", "addr": "江岸区黎黄陂路步行街（原汉口四民街61、62号）",
        "keywords": ["中共中央机关", "四民街", "61号", "唐生智", "cpc central"],
        "quote": "中共中央机关旧址，“61号”曾是一个政党的代名词，藏在黎黄陂路的烟火里。",
        "quote_en": "The CPC Central Committee Site — 'No. 61' was once a code name for a party, tucked into the everyday bustle of Lihuangpi Road.",
        "motif": "arches",
        "fragments": [
            {"t": "武汉中共中央机关旧址纪念馆地处汉口历史风貌街区核心区域、黎黄陂路步行街。", "sid": "P92"},
            {"t": "由武汉中共中央机关旧址、唐生智公馆旧址、怡和洋行公寓旧址三座历史建筑组成。", "sid": "P92"},
            {"t": "1927年4月中共中央机关由上海迁至武汉，选址原汉口四民街61号、62号，是中共中央政治局常委会和中央秘书厅办公的地方。", "sid": "P92"},
            {"t": "“61号”成为当时中共中央机关的代名词，是全国弥足珍贵的红色文化资源。", "sid": "P92"},
            {"t": "馆内有大型原创沉浸式实景剧《探路——中共中央在武汉》，并增设1927年武汉街景元素的沉浸式体验。", "sid": "P92"},
        ],
        "near": ["B9", "B1", "B12"],
    },
    {
        "id": "B12", "name": "汉口新四军军部旧址纪念馆", "en": "Former New Fourth Army Headquarters Memorial (Hankou)", "addr": "江岸区胜利街332-352号",
        "keywords": ["新四军", "军部旧址", "叶挺", "项英", "new fourth army"],
        "quote": "汉口新四军军部旧址，新四军第一个军部，叶挺项英从这里出发。",
        "quote_en": "The Former New Fourth Army Headquarters in Hankou — the army's first headquarters, where Ye Ting and Xiang Ying set out.",
        "motif": "arches",
        "fragments": [
            {"t": "汉口新四军军部旧址纪念馆是新四军首个军部所在地。", "sid": "P93"},
            {"t": "新四军领导人叶挺、项英以及文化巨匠郭沫若都曾在这里工作和生活过。", "sid": "P93"},
            {"t": "馆内复原陈列有叶挺、项英、郭沫若的办公室兼卧室，以及政治部、副官处、参谋处、军需处、军医处等，并举办《汉口新四军军部历史陈列》展览。", "sid": "P93"},
            {"t": "纪念馆位于江岸区胜利街332-352号，免费，09:00—17:00（16:30停止入馆，每周三闭馆，法定节假日除外）。", "sid": "P93"},
        ],
        "near": ["B2", "B11", "B9"],
    },
    # 街区总览（第13条目：黎黄陂路街头博物馆本体，同样全部有出处）
    {
        "id": "S0", "name": "黎黄陂路街头博物馆", "en": "Lihuangpi Road Street Museum", "addr": "江岸区黎黄陂路",
        "keywords": ["黎黄陂路", "街头博物馆", "慢生活", "lihuangpi", "street museum"],
        "quote": "黎黄陂路，604米的街头博物馆，17处老建筑串起老汉口的慢时光。",
        "quote_en": "Lihuangpi Road — a 604-metre open-air museum where 17 heritage buildings thread together old Hankou's slow hours.",
        "motif": "clock",
        "fragments": [
            {"t": "黎黄陂路1900年修建，全长604米。", "sid": "P76"},
            {"t": "两侧保留着17处旧租界时期遗存的欧式建筑及部分红色博物馆，被誉为武汉的“街头博物馆”，也是著名的“慢生活街区”。", "sid": "P76"},
            {"t": "街道上咖啡馆、西餐厅、画廊、民宿等多种商业、文化形态并存，全天开放。", "sid": "P76"},
            {"t": "这条不足600米的路汇集了众多咖啡馆、小酒馆和古着店；动线由“街”转“巷”，可拐入与之交错的同兴里、泰兴里。", "sid": "PXIAN"},
            {"t": "City Walk 推荐动线：从江汉关出发，经青岛路平和打包厂、咸安坊，到胜利街黎黄陂路路口的巴公房子，再深入里份巷弄。", "sid": "PXIAN"},
        ],
        "near": ["B1", "B4", "B7"],
    },
]

BY_ID = {b["id"]: b for b in BUILDINGS}

# 官方英文译法表（专有名词统一口径，英文讲解与出处清单共用）
EN_GLOSSARY = {
    "巴公房子": "Bagong House", "黎黄陂路": "Lihuangpi Road", "咸安坊": "Xian'an Fang",
    "延庆里": "Yanqing Li", "泰兴里": "Taixing Li", "保元里": "Baoyuan Li",
    "平和打包厂": "Heping Packaging Factory", "同兴里": "Tongxing Li",
    "江汉关大楼": "Jianghanguan Customs House", "万里茶道": "Wanli Tea Road",
    "里份": "lilong lane", "石库门": "shikumen", "巴诺夫兄弟": "the Bagov brothers",
    "八七会议": "the August 7th Meeting", "华俄道胜银行": "the Russo-Chinese Bank",
}

# 讲解层级口径（人定）：时长为正常语速估算，供 UI 标注
MODES = {
    "pass": {"name": "路过版", "minutes": 1, "audience": "路过游客·快速了解", "target_chars": (80, 150)},
    "deep": {"name": "深度版", "minutes": 5, "audience": "深度游览·感兴趣的游客", "target_chars": (700, 1000)},
    "fun":  {"name": "趣味版", "minutes": 3, "audience": "年轻人·亲子游客", "target_chars": (350, 550)},
}
LANGS = {"zh": "普通话", "wu": "武汉话", "en": "English"}


def match_building(q: str):
    ql = (q or "").lower()
    best, score = None, 0
    for b in BUILDINGS:
        s = (2 if b["name"].lower() in ql else 0) + \
            sum(1 for k in b["keywords"] if k.lower() in ql)
        if s > score:
            best, score = b, s
    return best if score else None


def fragments_text(b: dict) -> str:
    return "\n".join(f"[{f['sid']}] {f['t']}" for f in b["fragments"])


def source_refs(b: dict) -> list[dict]:
    """该建筑全部出处（去重），含原文片段，点击可展开核验。"""
    out, seen = [], set()
    for f in b["fragments"]:
        if f["sid"] in seen:
            continue
        seen.add(f["sid"])
        out.append({"sid": f["sid"], "title": SRC_TITLE.get(f["sid"], f["sid"]),
                    "excerpt": " ".join(x["t"] for x in b["fragments"] if x["sid"] == f["sid"])})
    return out


def nearby(b: dict) -> list[dict]:
    """周边推荐：同街区建筑，附参考步行时长（按街区尺度估算，非精确导航数据）。"""
    out = []
    for i, nid in enumerate(b.get("near", [])[:3]):
        nb = BY_ID.get(nid)
        if nb:
            out.append({"id": nid, "name": nb["name"], "addr": nb["addr"],
                        "walk_min": 3 + i * 3, "note": "步行约%d分钟（街区尺度估算）" % (3 + i * 3)})
    return out


def rule_layers(b: dict) -> dict:
    """确定性分层讲解（零 LLM 兜底，全部由已审核片段拼装）。"""
    facts = [f["t"] for f in b["fragments"]]
    pas = b["quote"] + facts[0] + (facts[-1] if len(facts) > 1 else "")
    deep = b["quote"] + "".join(facts) + \
        "走读提示：站在建筑正立面先看整体轮廓，再找门楣、窗券与砖缝细节；拍照请在公共人行道，不打扰居民与商户。"
    fun = b["quote"] + "换个角度想——" + "".join(facts[:2]) + \
        "老房子不会说话，但砖缝里的年月都在。" + (facts[2] if len(facts) > 2 else "") + \
        "逛完这里，顺路去" + "、".join(BY_ID[n]["name"] for n in b.get("near", [])[:2] if n in BY_ID) + "看看，一条街的功夫就读完半部老汉口。"
    return {"pass": pas, "deep": deep, "fun": fun}