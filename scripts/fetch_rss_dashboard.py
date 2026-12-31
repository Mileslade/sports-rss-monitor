"""
45 个主流体育媒体官方 RSS 实时聚合列表（纯体育 · 免费过滤 · 严格大中小三级关联 · 拟态「翻译稿件并注入CMS」）

使用：
  python scripts/fetch_rss_dashboard.py --since "2026-12-30T20:00:00+08:00"
  python scripts/fetch_rss_dashboard.py --rebuild-only    # 仅基于已抓取 JSON 重新应用译名/分类并渲染页面
"""
from __future__ import annotations

import argparse
import csv
import email.utils
import html
import json
import os
import re
import shutil
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SOURCES_FILE = PROJECT_ROOT / "config" / "sources.json"
OUT_DIR = PROJECT_ROOT / "data" / "rss_lists"
SHARE_DIR = PROJECT_ROOT / "data" / "share_preview"
CST = timezone(timedelta(hours=8))

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/137.0.0.0 Safari/537.36",
    "Accept": "application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
}

TZ_ABBR_OFFSETS = {
    "CET": "+0100", "MEZ": "+0100",
    "CEST": "+0200", "MESZ": "+0200",
    "WET": "+0000", "WEST": "+0100",
    "GMT": "+0000", "UTC": "+0000",
    "BST": "+0100", "CST": "+0800",
    "EST": "-0500", "EDT": "-0400",
    "PST": "-0800", "PDT": "-0700",
}

# 严格的大项 -> 中项 允许列表（杜绝「足球」下面出现「NBA」等跨项目混杂）
TAXONOMY: dict[str, list[str]] = {
    "足球": [
        "西甲", "英超", "德甲", "法甲", "意甲", "葡超", "巴甲",
        "欧冠", "欧联/欧协联", "国内杯赛", "世界杯/国家队",
        "女足联赛", "沙特联/美职联", "英冠/低级别", "西乙/德乙", "转会市场", "足球综合",
    ],
    "篮球": [
        "NBA", "欧篮联/ACB", "欧洲/巴甲篮球", "女篮/国家队", "篮球综合",
    ],
    "网球": [
        "大满贯", "ATP巡回赛", "WTA巡回赛", "戴维斯杯/联合杯", "网球综合",
    ],
    "高尔夫": [
        "PGA美巡赛", "DP世界巡回赛", "LIV高尔夫", "四大满贯", "高尔夫综合",
    ],
    "板球": [
        "板球国际赛",
    ],
    "其他体育": [
        "NFL橄榄球", "DEL冰球", "飞镖世锦赛", "飞镖综合", "冬季两项/雪上", "F1/MotoGP", "综合其他",
    ],
}

NON_SPORTS_URL_RE = re.compile(
    r"\/(?:actualidad|elotromundo|gente|servicios|loterias|cultura|economia|salud|viajes|tecnologia|sociedad|motor\/coches|television|mascotas)\/",
    re.IGNORECASE,
)

PAYWALL_RE = re.compile(
    r"|".join([
        r"\bbild\s*\+", r"\bbildplus\b", r"\bsport\s*bild\s*\+", r"\bplus\s*:\s*",
        r"\babonn[ée]s?\b", r"\bpaywall\b", r"\bpremium\b", r"\bsuscriptores\b",
        r"\bsolo\s+suscriptores\b", r"\bass[ií]nantes\b", r"\bsolo\s+para\s+abonados\b",
        r"\bexclusivo\s+ass[ií]nantes\b", r"\/bildplus\/", r"\bkicker\+",
        r"\bl['’]equipe\s*abonn", r"\bexclusive\s+for\s+subscribers\b", r"\bsubscriber[- ]only\b",
    ]),
    re.IGNORECASE,
)

# ---------- 严格按大项隔离的规则 ----------
FOOTBALL_LEAGUES = [
    ("西甲", r"\blaliga\b|\bla\s+liga\b|\bprimera\s+divisi[oó]n\b|\bcl[aá]sico\b|\bderbi\s+barcelon"),
    ("英超", r"\bpremier\s+league\b|\bepl\b"),
    ("德甲", r"\bbundesliga\b(?!.*basketball)"),
    ("法甲", r"\bligue\s*1\b|\bligue\s*2\b"),
    ("意甲", r"\bserie\s*a\b|\bcalcio\b"),
    ("葡超", r"\bliga\s+portugal\b|\bprimeira\s+liga\b|\bliga\s+betclic\b"),
    ("巴甲", r"\bbrasileir[aã]o\b|\bcopa\s+do\s+brasil\b|\bpaulist[aã]o\b|\bcarioca\b|\bs[eé]rie\s*a\b.*brasil|\bsantos\b|\bflamengo\b|\bpalmeiras\b|\bcorinthians\b|\bvasco\b|\bs[aã]o\s+paulo\b|\bgr[eê]mio\b|\bcruzeiro\b|\bbotafogo\b|\bfluminense\b"),
    ("欧冠", r"\bchampions\s+league\b|\bligue\s+des\s+champions\b|\bucl\b"),
    ("欧联/欧协联", r"\beuropa\s+league\b|\bconference\s+league\b"),
    ("国内杯赛", r"\bcopa\s+del\s+rey\b|\bfa\s+cup\b|\bcarabao\s+cup\b|\bdfb[- ]pokal\b|\bcoupe\s+de\s+france\b|\btaça\s+de\s+portugal\b|\btaça\s+da\s+liga\b"),
    ("女足联赛", r"\bwsl\b|\bliga\s+f\b|\bfrauen[- ]bundesliga\b|\bwomen'?s\s+super\s+league\b|\bféminine\b|\bfemenino\b|\bfutbolistas\s+espa[ñn]olas\b"),
    ("世界杯/国家队", r"\bmundial\b|\bworld\s+cup\b|\beurocopa\b|\bnations\s+league\b|\bcopa\s+am[eé]rica\b|\bafcon\b|\bselecci[oó]n\b|\bsele[cç][aã]o\b|\bequipe\s+de\s+france\b|\bdfb[- ]star\b|\bnationalmannschaft\b"),
    ("沙特联/美职联", r"\bsaudi\s+pro\s+league\b|\barabia\s+saud[ií]\b|\bal[- ]nassr\b|\bal[- ]hilal\b|\bmls\b|\binter\s+miami\b"),
    ("英冠/低级别", r"\befl\s+championship\b|\bchampionship\b(?!.*(?:darts|golf|tennis|nba|world))|\bleague\s+one\b|\bleague\s+two\b|\bscottish\b|\bspfl\b"),
    ("西乙/德乙", r"\bsegunda\s+divisi[oó]n\b|\bliga\s+hypermotion\b|\b2\.\s*bundesliga\b|\b3\.\s*liga\b|\bkarlsruher\b|\bksc\b|\bcottbus\b|\bracing\b"),
    ("转会市场", r"\bfichaje|\bmercato\b|\btransfer|\bsigning\b|\brefor[cç]o\b|\bvertrag\b"),
]

BASKETBALL_LEAGUES = [
    ("NBA", r"\bnba\b|\blakers\b|\bceltics\b|\bwarriors\b|\bbucks\b|\bnuggets\b|\bknicks\b|\bheat\b|\bmavericks\b|\bsuns\b|\bspurs\b|\bthunder\b|\bcavaliers\b|\brocketes?\b|\brock\s*ets\b|\bclippers\b|\b76ers\b|\bsixers\b|\bpacers\b|\bmagic\b|\btimberwolves\b|\bpelicans\b|\bgrizzlies\b|\bbulls\b|\bhawks\b|\bhornets\b|\bpistons\b|\braptors\b|\bwizards\b|\bnets\b|\btrail\s+blazers\b|\bjazz\b|\bkings\b|\blebron\b|\bcurry\b|\bjokic\b|\bdoncic\b|\bwembanyama\b|\bgiannis\b|\bdurant\b|\btatum\b"),
    ("欧篮联/ACB", r"\beuroleague\b|\beuroliga\b|\beurocup\b|\bacb\b|\bliga\s+endesa\b|\bfiba\b"),
    ("女篮/国家队", r"\bwnba\b|\beurobasket\b|\bselecci[oó]n.*baloncesto\b|\bteam\s+usa\b|\bwomen'?s\s+basketball\b"),
    ("欧洲/巴甲篮球", r"\bbetclic\s+[ée]lite\b|\bnbb\b|\bbbl\b|\bpro\s+a\b|\blnb\b"),
]

TENNIS_LEAGUES = [
    ("大满贯", r"\baustralian\s+open\b|\bopen\s+de\s+australia\b|\bopen\s+d['’]australie\b|\broland[- ]garros\b|\bwimbledon\b|\bus\s+open\b|\bgrand\s+slam\b|\bgrand\s+chelem\b"),
    ("戴维斯杯/联合杯", r"\bdavis\s+cup\b|\bcopa\s+davis\b|\bunited\s+cup\b|\bbillie\s+jean\b|\blaver\s+cup\b"),
    ("WTA巡回赛", r"\bwta\b|\bswiatek\b|\bsabalenka\b|\bgauff\b|\brybakina\b|\bzheng\b|\bbadosa\b|\bosaka\b|\braducanu\b|\bandreeva\b|\bpaolini\b"),
    ("ATP巡回赛", r"\batp\b|\balcaraz\b|\bsinner\b|\bdjokovic\b|\bzverev\b|\bmedvedev\b|\brune\b|\btsitsipas\b|\bfederer\b|\bnadal\b|\bfritz\b|\bdraper\b|\bfonseca\b|\bde\s+minaur\b"),
]

GOLF_LEAGUES = [
    ("四大满贯", r"\bmasters\b|\baugusta\b|\bpga\s+championship\b|\bu\.?s\.?\s+open\b|\bopen\s+championship\b|\bthe\s+open\b|\bmajor\b"),
    ("PGA美巡赛", r"\bpga\s+tour\b|\bpga\b|\bfedex\b|\btgl\b"),
    ("DP世界巡回赛", r"\bdp\s+world\s+tour\b|\beuropean\s+tour\b|\bryder\s+cup\b"),
    ("LIV高尔夫", r"\bliv\s+golf\b|\bliv\b"),
]

# 球队 / 选手（严格按大项分表）
FOOTBALL_TEAMS = [
    ("巴塞罗那（巴萨）", r"\bbarça\b|\bbarca\b|\bfc\s*barcelona\b|\bbarcelona\b|\bblaugrana\b|\bazulgrana\b|\blamine\b|\bferm[ií]n\b", "西甲"),
    ("皇家马德里（皇马）", r"\breal\s+madrid\b|\bmadrid\b(?!\s+(open|masters))|\bmerengues?\b|\bbern[aá]beu\b|\bcourtois\b", "西甲"),
    ("马德里竞技（马竞）", r"\batl[eé]tico\s+(de\s+)?madrid\b|\batl[eé]tico\b|\batleti\b|\bsimeone\b", "西甲"),
    ("西班牙人", r"\bespanyol\b|\bperic[oa]s?\b", "西甲"),
    ("桑坦德竞技", r"\bracing\s+(de\s+santander|santander)\b|\bel\s+racing\b", "西乙/德乙"),
    ("毕尔巴鄂竞技", r"\bathletic\s+(club|de\s+bilbao)\b", "西甲"),
    ("皇家社会", r"\breal\s+sociedad\b", "西甲"),
    ("皇家贝蒂斯", r"\bbetis\b", "西甲"),
    ("塞维利亚", r"\bsevilla\b", "西甲"),
    ("瓦伦西亚", r"\bvalencia\b", "西甲"),
    ("比利亚雷亚尔", r"\bvillarreal\b", "西甲"),
    ("赫罗纳", r"\bgirona\b", "西甲"),
    ("阿森纳", r"\barsenal\b|\bgunners\b|\barteta\b", "英超"),
    ("曼城", r"\bman(chester)?\s+city\b|\bguardiola\b", "英超"),
    ("利物浦", r"\bliverpool\b|\banfield\b|\barne\s+slot\b", "英超"),
    ("曼联", r"\bman(chester)?\s+(united|utd)\b|\bold\s+trafford\b", "英超"),
    ("切尔西", r"\bchelsea\b|\bstamford\s+bridge\b", "英超"),
    ("热刺", r"\btottenham\b|\bspurs\b", "英超"),
    ("纽卡斯尔联", r"\bnewcastle\b", "英超"),
    ("阿斯顿维拉", r"\baston\s+villa\b", "英超"),
    ("布莱顿", r"\bbrighton\b", "英超"),
    ("西汉姆联", r"\bwest\s+ham\b", "英超"),
    ("埃弗顿", r"\beverton\b", "英超"),
    ("诺丁汉森林", r"\bnottingham\s+forest\b", "英超"),
    ("利兹联", r"\bleeds\b", "英超"),
    ("赫尔城", r"\bhull\s+city\b", "英冠/低级别"),
    ("狼队", r"\bwolves\b|\bwolverhampton\b", "英超"),
    ("水晶宫", r"\bcrystal\s+palace\b", "英超"),
    ("富勒姆", r"\bfulham\b", "英超"),
    ("布伦特福德", r"\bbrentford\b", "英超"),
    ("伯恩茅斯", r"\bbournemouth\b", "英超"),
    ("拜仁慕尼黑", r"\bbayern\b", "德甲"),
    ("多特蒙德", r"\bdortmund\b|\bbvb\b", "德甲"),
    ("勒沃库森", r"\bleverkusen\b|\bbayer\s+04\b", "德甲"),
    ("RB莱比锡", r"\brb\s+leipzig\b|\b(?<!lok\s)leipzig\b(?!\s+lok)", "德甲"),
    ("莱比锡火车头", r"\blok\s+leipzig\b", "足球综合"),
    ("斯图加特", r"\bstuttgart\b|\bvfb\b", "德甲"),
    ("法兰克福", r"\beintracht\b|\bfrankfurt\b", "德甲"),
    ("门兴格拉德巴赫", r"\bgladbach\b|\bm[öo]nchengladbach\b|\belvedi\b", "德甲"),
    ("柏林联合", r"\bunion\s+berlin\b|\bunion[- ]wunderkind\b", "德甲"),
    ("柏林赫塔", r"\bhertha\b", "西乙/德乙"),
    ("汉堡", r"\bhsv\b|\bhamburger\s+sv\b", "德甲"),
    ("卡尔斯鲁厄", r"\bkarlsruher\b|\bksc\b", "西乙/德乙"),
    ("科特布斯", r"\bcottbus\b", "西乙/德乙"),
    ("巴黎圣日耳曼", r"\bpsg\b|\bparis\s+saint[- ]germain\b|\bparis\s+sg\b", "法甲"),
    ("马赛", r"\bmarseille\b|\b(?<![a-z])om(?![a-z])\b", "法甲"),
    ("里昂", r"\blyon\b|\b(?<![a-z])ol(?![a-z])\b", "法甲"),
    ("摩纳哥", r"\bmonaco\b", "法甲"),
    ("里尔", r"\blille\b|\blosc\b", "法甲"),
    ("朗斯", r"\blens\b", "法甲"),
    ("尼斯", r"\bogc\s+nice\b|\bnice\b", "法甲"),
    ("南特", r"\bnantes\b", "法甲"),
    ("国际米兰", r"\binter\s+(?:de\s+)?mil[aá]n\b|\binternazionale\b|\bnerazzurri\b", "意甲"),
    ("AC米兰", r"\bac\s+mil[aá]n\b|\brossoneri\b|\bmilan\b", "意甲"),
    ("尤文图斯", r"\bjuventus\b|\bjuve\b", "意甲"),
    ("那不勒斯", r"\bnapoli\b|\bnaples\b", "意甲"),
    ("罗马", r"\bas\s+roma\b|\broma\b", "意甲"),
    ("拉齐奥", r"\blazio\b", "意甲"),
    ("亚特兰大", r"\batalanta\b", "意甲"),
    ("本菲卡", r"\bbenfica\b", "葡超"),
    ("波尔图", r"\bfc\s*porto\b|\bporto\b", "葡超"),
    ("葡萄牙体育", r"\bsporting\b", "葡超"),
    ("布拉加", r"\bbraga\b", "葡超"),
    ("弗拉门戈", r"\bflamengo\b", "巴甲"),
    ("帕尔梅拉斯", r"\bpalmeiras\b", "巴甲"),
    ("科林蒂安", r"\bcorinthians\b", "巴甲"),
    ("圣保罗", r"\bs[aã]o\s+paulo\b", "巴甲"),
    ("瓦斯科达伽马", r"\bvasco\b", "巴甲"),
    ("桑托斯", r"\bsantos\b", "巴甲"),
    ("格雷米奥", r"\bgr[eê]mio\b", "巴甲"),
    ("博塔弗戈", r"\bbotafogo\b", "巴甲"),
    ("弗鲁米嫩塞", r"\bfluminense\b", "巴甲"),
    ("克鲁塞罗", r"\bcruzeiro\b", "巴甲"),
    ("德国国家队", r"\bdfb[- ]star\b|\bdfb[- ]team\b|\bnationalmannschaft\b", "世界杯/国家队"),
    ("西班牙国家队", r"\bselecci[oó]n\s+espa[ñn]ola\b|\bla\s+roja\b", "世界杯/国家队"),
    ("法国国家队", r"\b[ée]quipe\s+de\s+france\b|\bles\s+bleus\b", "世界杯/国家队"),
    ("英格兰国家队", r"\bthree\s+lions\b|\bengland\b", "世界杯/国家队"),
]

BASKETBALL_TEAMS = [
    ("洛杉矶湖人", r"\blakers\b|\blebron\b", "NBA"),
    ("波士顿凯尔特人", r"\bceltics\b|\btatum\b", "NBA"),
    ("金州勇士", r"\bwarriors\b|\bcurry\b", "NBA"),
    ("丹佛掘金", r"\bnuggets\b|\bjokic\b|\bjoki[cć]\b", "NBA"),
    ("密尔沃基雄鹿", r"\bbucks\b|\bgiannis\b", "NBA"),
    ("纽约尼克斯", r"\bknicks\b|\bbrunson\b", "NBA"),
    ("达拉斯独行侠", r"\bmavericks\b|\bmavs\b|\bdoncic\b", "NBA"),
    ("圣安东尼奥马刺", r"\bspurs\b|\bwembanyama\b|\bwemby\b", "NBA"),
    ("俄克拉荷马雷霆", r"\bthunder\b|\bshai\b|\bgilgeous", "NBA"),
    ("菲尼克斯太阳", r"\bsuns\b|\bdurant\b|\bbooker\b", "NBA"),
    ("迈阿密热火", r"\bheat\b", "NBA"),
    ("休斯顿火箭", r"\brock\s*ets\b|\brockets\b", "NBA"),
    ("洛杉矶快船", r"\bclippers\b|\bkwahi\b|\bkawhi\b", "NBA"),
    ("费城76人", r"\b76ers\b|\bsixers\b|\bembiid\b", "NBA"),
    ("克利夫兰骑士", r"\bcavaliers\b|\bcavs\b", "NBA"),
    ("明尼苏达森林狼", r"\btimberwolves\b|\bwolves\b", "NBA"),
    ("芝加哥公牛", r"\bbulls\b", "NBA"),
    ("印第安纳步行者", r"\bpacers\b", "NBA"),
    ("奥兰多魔术", r"\bmagic\b", "NBA"),
    ("皇马男篮", r"\breal\s+madrid\b", "欧篮联/ACB"),
    ("巴萨男篮", r"\bbarça\b|\bbarcelona\b", "欧篮联/ACB"),
    ("帕纳辛奈科斯", r"\bpanathinaikos\b", "欧篮联/ACB"),
    ("奥林匹亚科斯", r"\bolympiacos\b", "欧篮联/ACB"),
    ("费内巴切", r"\bfenerbah[cç]e\b", "欧篮联/ACB"),
]

TENNIS_ITEMS = [
    ("阿尔卡拉斯", r"\balcaraz\b"),
    ("辛纳", r"\bsinner\b"),
    ("德约科维奇", r"\bdjokovic\b"),
    ("兹维列夫", r"\bzverev\b"),
    ("梅德韦杰夫", r"\bmedvedev\b"),
    ("斯瓦泰克", r"\bswiatek\b|\b[sś]wi[aą]tek\b"),
    ("萨巴伦卡", r"\bsabalenka\b"),
    ("高芙", r"\bgauff\b"),
    ("郑钦文", r"\bzheng\b"),
    ("巴多萨", r"\bbadosa\b"),
    ("纳达尔", r"\bnadal\b"),
    ("费德勒", r"\bfederer\b"),
    ("丰塞卡", r"\bfonseca\b"),
    ("德米纳尔", r"\bde\s+minaur\b"),
    ("弗里茨", r"\bfritz\b"),
]

GOLF_ITEMS = [
    ("麦克罗伊", r"\bmcilroy\b|\brory\b"),
    ("舍夫勒", r"\bscheffler\b"),
    ("琼·拉姆", r"\brahm\b"),
    ("泰格·伍兹", r"\btiger\s+woods\b|\bwoods\b"),
    ("德尚博", r"\bdechambeau\b"),
    ("科普卡", r"\bkoepka\b"),
    ("谢奥菲勒", r"\bschauffele\b"),
    ("加西亚", r"\bsergio\s+garc[ií]a\b|\bgarc[ií]a\b"),
    ("弗利特伍德", r"\bfleetwood\b"),
    ("哈顿", r"\bhatton\b"),
]


def strip_tags(text: str) -> str:
    if not text:
        return ""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text))).strip()


def parse_dt_to_cst(raw: str) -> datetime | None:
    if not raw:
        return None
    raw = raw.strip()
    normalized = re.sub(
        r"\b(" + "|".join(TZ_ABBR_OFFSETS.keys()) + r")\b$",
        lambda m: TZ_ABBR_OFFSETS[m.group(1).upper()],
        raw,
        flags=re.IGNORECASE,
    )
    try:
        dt = email.utils.parsedate_to_datetime(normalized)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(CST)
    except Exception:
        pass
    try:
        iso = normalized.replace("Z", "+00:00")
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(CST)
    except Exception:
        return None


def is_paid_item(title: str, desc: str, link: str, categories: list[str], extra_xml: str) -> str | None:
    m = PAYWALL_RE.search(" | ".join([title, desc, link, " ".join(categories)]))
    if m:
        return m.group(0)
    if re.search(r"<[^>]*premium[^>]*>\s*(true|1|yes)\s*<", extra_xml, re.IGNORECASE):
        return "xml_premium_flag"
    if re.search(r"isAccessibleForFree[\"']?\s*[:=]\s*[\"']?false", extra_xml, re.IGNORECASE):
        return "isAccessibleForFree=false"
    return None


def classify(title: str, desc: str, categories: list[str], sport_hint: str, league_hint: str, url: str = "") -> tuple[str, str, str]:
    primary = " | ".join([title, " ".join(categories), url])
    blob = primary + " | " + desc
    cricket_signal = r"/cricket/|\bcricket\b|\bbatting\b|\bbatter\b|\bbowler\b|\bspinner\b|\bwicket\b|\binnings\b|\btest match\b|\bdeciding test\b|\bcape town test\b|\bashes\b|\bodi\b|\bt20\b|\bipl\b"

    # Step 1: 严格判定「大项」
    sport = sport_hint
    if sport_hint in ("综合/待识别", "其他体育"):
        if re.search(r"\bgolf\b|\bpga\b|\bliv\s+golf\b|\bryder\s+cup\b", primary, re.I):
            sport = "高尔夫"
        elif re.search(r"\btenis\b|\btennis\b|\batp\b|\bwta\b|\balcaraz\b|\bsinner\b|\bdjokovic\b|\broland[- ]garros\b|\bwimbledon\b", primary, re.I):
            sport = "网球"
        elif re.search(r"\bbaloncesto\b|\bbasket(ball)?\b|\bnba\b|\beuroleague\b|\beuroliga\b|\bacb\b|\bbasquete\b|\blakers\b|\bceltics\b|\bwarriors\b", primary, re.I):
            sport = "篮球"
        elif re.search(cricket_signal, primary, re.I):
            sport = "板球"
        elif re.search(r"\bnfl\b|\brugby\b|\bdel[- ]|\beis-l[öo]wen\b|\beishockey\b|\bdarts\b|\bdardos\b|\bbiathlon\b|\bskispringen\b|\bf1\b|\bformula\s*1\b|\bfórmula\s*1\b|\bmotogp\b|\bverstappen\b|\balonso\b|\bhamilton\b", primary, re.I):
            sport = "其他体育"
        elif re.search(r"\bfútbol\b|\bfutbol\b|\bfootball\b|\bfußball\b|\bfussball\b|\bfutebol\b|\bsoccer\b|\blaliga\b|\bpremier\s+league\b|\bbundesliga\b|\bligue\s*1\b|\bserie\s*a\b|\bchampions\b|\bbarça\b|\breal\s+madrid\b|\bbayern\b|\bpsg\b|\bhertha\b|\bunion[- ]|\bhsv\b|\bcottbus\b|\btransfer|\bfichaje|\bmercato\b", blob, re.I):
            sport = "足球"
        elif sport_hint == "综合/待识别":
            return "非体育", "非体育", "非体育"
        else:
            sport = "其他体育"
    else:
        # 即使来自足球频道，若标题明确是高尔夫/网球/篮球/飞镖/板球等，也自动纠正大项
        if re.search(r"\bdarts\b|\bdarts-wm\b|\bdardos\b", primary, re.I):
            sport = "其他体育"
        elif re.search(cricket_signal, primary, re.I):
            sport = "板球"
        elif re.search(r"\bf1\b|\bformula\s*1\b|\bfórmula\s*1\b|\bmotogp\b|\bverstappen\b", primary, re.I):
            sport = "其他体育"

    # Step 2: 根据「大项」严格在其子集内匹配「中项 + 小项」
    league = ""
    teams: list[str] = []

    if sport == "足球":
        l_hint_from_team = ""
        for t_name, pat, lh in FOOTBALL_TEAMS:
            if re.search(pat, title, re.I):
                if t_name not in teams:
                    teams.append(t_name)
                if not l_hint_from_team:
                    l_hint_from_team = lh
        if not teams:
            for t_name, pat, lh in FOOTBALL_TEAMS:
                if re.search(pat, desc, re.I):
                    if t_name not in teams:
                        teams.append(t_name)
                    if not l_hint_from_team:
                        l_hint_from_team = lh
                    if len(teams) >= 2:
                        break
        for l_name, pat in FOOTBALL_LEAGUES:
            if re.search(pat, primary, re.I):
                league = l_name
                break
        if not league:
            for l_name, pat in FOOTBALL_LEAGUES:
                if re.search(pat, desc, re.I):
                    league = l_name
                    break
        if not league:
            league = league_hint if league_hint in TAXONOMY["足球"] else (l_hint_from_team or "足球综合")

    elif sport == "篮球":
        l_hint_from_team = ""
        for t_name, pat, lh in BASKETBALL_TEAMS:
            if re.search(pat, primary, re.I):
                if t_name not in teams:
                    teams.append(t_name)
                if not l_hint_from_team:
                    l_hint_from_team = lh
        if not teams:
            for t_name, pat, lh in BASKETBALL_TEAMS:
                if re.search(pat, desc, re.I):
                    if t_name not in teams:
                        teams.append(t_name)
                    if not l_hint_from_team:
                        l_hint_from_team = lh
                    if len(teams) >= 2:
                        break
        for l_name, pat in BASKETBALL_LEAGUES:
            if re.search(pat, primary, re.I):
                league = l_name
                break
        if not league:
            league = league_hint if league_hint in TAXONOMY["篮球"] else (l_hint_from_team or "篮球综合")

    elif sport == "网球":
        for name, pat in TENNIS_ITEMS:
            if re.search(pat, primary, re.I) or (not teams and re.search(pat, desc, re.I)):
                if name not in teams:
                    teams.append(name)
        for l_name, pat in TENNIS_LEAGUES:
            if re.search(pat, blob, re.I):
                league = l_name
                break
        if not league:
            league = "网球综合"

    elif sport == "高尔夫":
        for name, pat in GOLF_ITEMS:
            if re.search(pat, primary, re.I) or (not teams and re.search(pat, desc, re.I)):
                if name not in teams:
                    teams.append(name)
        for l_name, pat in GOLF_LEAGUES:
            if re.search(pat, blob, re.I):
                league = l_name
                break
        if not league:
            league = "高尔夫综合"

    elif sport == "板球":
        cricket_teams = [
            ("英格兰板球队", r"\bengland\b|英格兰"),
            ("南非板球队", r"\bsouth africa\b|南非"),
            ("印度板球队", r"\bindia\b|印度"),
            ("澳大利亚板球队", r"\baustralia\b|澳大利亚"),
            ("巴基斯坦板球队", r"\bpakistan\b|巴基斯坦"),
            ("新西兰板球队", r"\bnew zealand\b|新西兰"),
            ("斯里兰卡板球队", r"\bsri lanka\b|斯里兰卡"),
        ]
        for name, pat in cricket_teams:
            if re.search(pat, blob, re.I) and name not in teams:
                teams.append(name)
        league = "板球国际赛"

    else:  # 其他体育
        sport = "其他体育"
        if re.search(r"\bnfl\b", blob, re.I):
            league = "NFL橄榄球"
        elif re.search(r"\bdel[- ]|\beis-l[öo]wen\b|\beishockey\b", blob, re.I):
            league = "DEL冰球"
        elif re.search(r"\bdarts[- ]wm\b|\bworld\s+darts\b", blob, re.I):
            league = "飞镖世锦赛"
        elif re.search(r"\bdarts\b|\bdardos\b", blob, re.I):
            league = "飞镖综合"
        elif re.search(r"\bbiathlon\b|\bskispringen\b|\bski\b", blob, re.I):
            league = "冬季两项/雪上"
        elif re.search(r"\bf1\b|\bformula\s*1\b|\bfórmula\s*1\b|\bmotogp\b|\bverstappen\b", blob, re.I):
            league = "F1/MotoGP"
        else:
            league = "综合其他"

    # 强制守卫：中项必须属于大项白名单
    if league not in TAXONOMY.get(sport, []):
        league = TAXONOMY[sport][-1]

    team_str = " / ".join(teams[:3]) if teams else "其它/未指明"
    return sport, league, team_str


def parse_rss_items(xml_bytes: bytes) -> list[dict]:
    items: list[dict] = []
    root = ET.fromstring(xml_bytes.lstrip(b"\xef\xbb\xbf \t\r\n"))
    for el in root.iter():
        if el.tag.split("}")[-1].lower() not in ("item", "entry"):
            continue
        title = link = pub = desc = ""
        cats: list[str] = []
        for ch in list(el):
            ct = ch.tag.split("}")[-1].lower()
            txt = (ch.text or "").strip()
            if ct == "title":
                title = strip_tags(txt)
            elif ct == "link":
                link = txt or ch.attrib.get("href", "").strip()
            elif ct in ("pubdate", "published", "updated", "date") and not pub:
                pub = txt
            elif ct in ("description", "summary", "encoded") and len(txt) > len(desc):
                desc = strip_tags(txt)
            elif ct == "category":
                cv = txt or ch.attrib.get("term", "").strip()
                if cv:
                    cats.append(strip_tags(cv))
        if title and link:
            items.append({
                "title": title, "link": link, "pub_raw": pub,
                "desc": desc[:500], "categories": cats,
                "raw_xml": ET.tostring(el, encoding="unicode"),
            })
    return items


def build_html(articles: list[dict], feed_stats: list[dict], skipped_paid: int, skipped_non_sports: int, since_dt: datetime, fetched_at: datetime, out_path: Path) -> None:
    data_json = json.dumps(articles, ensure_ascii=False).replace("</", "<\\/")
    tax_json = json.dumps(TAXONOMY, ensure_ascii=False)
    stats_rows = []
    for fs in feed_stats:
        badge = "ok" if fs["status"] == "200" else "err"
        etag_txt = "支持" if fs.get("etag") else "-"
        stats_rows.append(
            f"<tr><td><strong>{html.escape(fs['site'])}</strong></td>"
            f"<td><span class='lang-chip lang-{html.escape(fs['lang'])}'>{html.escape(fs['lang'])}</span></td>"
            f"<td>{html.escape(fs.get('sport_hint', ''))}</td>"
            f"<td><span class='st {badge}'>{html.escape(fs['status'])}</span></td>"
            f"<td>{etag_txt}</td>"
            f"<td>{fs['total_in_feed']}</td><td>{fs['in_window']}</td>"
            f"<td>{fs['paid_skipped']}</td><td><strong>{fs['kept']}</strong></td></tr>"
        )
    sites_active = len({a["site"] for a in articles})
    zh_done = sum(1 for a in articles if a.get("title_zh"))

    page = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>全球体育官方 RSS 监控台（{since_dt.strftime('%m-%d %H:%M')} 北京时间起）</title>
<style>
  :root {{
    --bg: #eef2f6;
    --card: #ffffff;
    --ink: #0f172a;
    --ink-2: #334155;
    --muted: #64748b;
    --line: #e2e8f0;
    --primary: #1d4ed8;
    --primary-hover: #1e40af;
    --primary-soft: #eff6ff;
    --success: #059669;
    --success-soft: #ecfdf5;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; padding: 12px 8px 56px;
    background: var(--bg); color: var(--ink);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
  }}
  .wrap {{ width: 100%; max-width: none; margin: 0; }}

  /* Hero Header */
  .hero {{
    background: linear-gradient(135deg, #0f172a 0%, #1e3a8a 65%, #1d4ed8 100%);
    color: #fff; border-radius: 14px; padding: 22px 26px; margin-bottom: 16px;
    box-shadow: 0 8px 24px rgba(15, 23, 42, 0.14);
    display: flex; justify-content: space-between; align-items: flex-start; flex-wrap: wrap; gap: 14px;
  }}
  .hero h1 {{ margin: 0 0 8px; font-size: 22px; font-weight: 700; letter-spacing: 0.2px; }}
  .hero .sub {{ margin: 0; font-size: 13px; color: rgba(255,255,255,0.85); line-height: 1.65; }}
  .hero a {{ color: #93c5fd; text-decoration: none; font-weight: 500; }}
  .hero a:hover {{ text-decoration: underline; }}
  .hero-pills {{ display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }}
  .pill-live {{
    background: rgba(16,185,129,0.22); border: 1px solid rgba(52,211,153,0.5);
    color: #a7f3d0; font-size: 12px; font-weight: 600; padding: 5px 11px; border-radius: 999px;
  }}
  .pill-mode {{
    background: rgba(255,255,255,0.14); border: 1px solid rgba(255,255,255,0.28);
    color: #fff; font-size: 12px; padding: 5px 11px; border-radius: 999px;
  }}

  /* KPI Cards */
  .kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(165px, 1fr)); gap: 12px; margin-bottom: 16px; }}
  .kpi {{
    background: var(--card); border: 1px solid var(--line); border-radius: 12px;
    padding: 14px 16px; box-shadow: 0 1px 3px rgba(15,23,42,0.04);
    border-top: 3px solid #cbd5e1;
  }}
  .kpi.k-blue {{ border-top-color: #2563eb; }}
  .kpi.k-emerald {{ border-top-color: #059669; }}
  .kpi.k-amber {{ border-top-color: #d97706; }}
  .kpi.k-indigo {{ border-top-color: #4f46e5; }}
  .kpi.k-rose {{ border-top-color: #e11d48; }}
  .kpi .num {{ font-size: 26px; font-weight: 800; color: var(--ink); line-height: 1.15; }}
  .kpi .lbl {{ font-size: 12px; color: var(--muted); margin-top: 4px; }}

  /* Filter Bar */
  .filters {{
    background: var(--card); border: 1px solid var(--line); border-radius: 12px;
    padding: 14px 16px; margin-bottom: 14px;
    box-shadow: 0 1px 3px rgba(15,23,42,0.04);
    display: flex; flex-wrap: wrap; gap: 10px; align-items: center;
  }}
  .f-group {{ display: flex; align-items: center; gap: 6px; }}
  .f-label {{ font-size: 12px; font-weight: 600; color: var(--ink-2); white-space: nowrap; }}
  .filters select, .filters input {{
    height: 36px; border: 1px solid #cbd5e1; border-radius: 8px;
    padding: 0 10px; font-size: 13px; background: #f8fafc; color: var(--ink);
    outline: none; transition: border-color .15s, box-shadow .15s;
  }}
  .filters select:focus, .filters input:focus {{
    border-color: var(--primary); box-shadow: 0 0 0 3px rgba(37,99,235,0.12); background: #fff;
  }}
  .filters input {{ flex: 1; min-width: 210px; }}
  .btn-reset {{
    height: 36px; padding: 0 14px; border: 1px solid #cbd5e1; border-radius: 8px;
    background: #fff; color: var(--ink-2); font-size: 13px; font-weight: 600; cursor: pointer;
  }}
  .btn-reset:hover {{ background: #f1f5f9; }}

  /* Sport quick tabs */
  .tabs {{ display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 14px; }}
  .tab {{
    padding: 7px 14px; border-radius: 999px; font-size: 13px; font-weight: 600;
    border: 1px solid #cbd5e1; background: #fff; color: var(--ink-2); cursor: pointer;
    transition: all .15s;
  }}
  .tab:hover {{ border-color: #94a3b8; }}
  .tab.active {{ background: #0f172a; color: #fff; border-color: #0f172a; }}
  .tab .cnt {{ font-weight: 500; opacity: 0.78; margin-left: 4px; font-size: 12px; }}

  /* Table */
  .table-card {{
    background: var(--card); border: 1px solid var(--line); border-radius: 12px;
    overflow: hidden; margin-bottom: 16px;
    box-shadow: 0 2px 10px rgba(15,23,42,0.05);
  }}
  .count-bar {{
    padding: 11px 16px; font-size: 12.5px; color: var(--muted);
    background: #f8fafc; border-bottom: 1px solid var(--line);
    display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px;
  }}
  .page-controls {{
    padding: 9px 16px; display: flex; align-items: center; justify-content: flex-end;
    gap: 8px; border-bottom: 1px solid var(--line); background: #fff; font-size: 12.5px; color: var(--ink-2);
  }}
  .page-controls select {{
    height: 30px; border: 1px solid #cbd5e1; border-radius: 7px; padding: 0 7px;
    background: #fff; color: var(--ink); font-size: 12.5px;
  }}
  .page-btn {{
    height: 30px; padding: 0 10px; border: 1px solid #cbd5e1; border-radius: 7px;
    background: #fff; color: var(--ink-2); font-size: 12.5px; cursor: pointer;
  }}
  .page-btn:hover:not(:disabled) {{ background: #f1f5f9; }}
  .page-btn:disabled {{ opacity: .45; cursor: not-allowed; }}
  #pageInfo {{ min-width: 72px; text-align: center; color: var(--muted); }}
  .queue-pill {{
    background: var(--success-soft); color: var(--success); border: 1px solid #a7f3d0;
    padding: 3px 10px; border-radius: 999px; font-weight: 600; font-size: 12px;
  }}
  .table-scroll {{ width: 100%; overflow-x: auto; }}
  table {{ width: 100%; min-width: 1560px; border-collapse: collapse; font-size: 13px; }}
  th, td {{ padding: 13px 12px; border-bottom: 1px solid #eef2f6; text-align: left; vertical-align: top; }}
  th {{
    background: #f1f5f9; color: #1e293b; font-weight: 700; font-size: 12.5px;
    white-space: nowrap; position: sticky; top: 0; z-index: 2;
    border-bottom: 2px solid #cbd5e1;
  }}
  tbody tr {{ transition: background .12s; }}
  tbody tr:hover {{ background: #f8fafc; }}
  tbody tr.selected-row {{ background: #eff6ff; }}
  tbody tr.selected-row:hover {{ background: #dbeafe; }}

  /* Prominent Source Cell */
  .source-wrap {{ display: flex; flex-direction: column; gap: 4px; align-items: flex-start; white-space: nowrap; }}
  .source-name {{
    font-size: 13.5px; font-weight: 700; color: #0f172a;
    padding: 2px 8px; border-radius: 6px; border-left: 3px solid #2563eb; background: #f1f5f9;
  }}
  .source-EN {{ border-left-color: #2563eb; background: #eff6ff; color: #1e3a8a; }}
  .source-ES {{ border-left-color: #dc2626; background: #fef2f2; color: #991b1b; }}
  .source-FR {{ border-left-color: #4f46e5; background: #eef2ff; color: #3730a3; }}
  .source-DE {{ border-left-color: #0f172a; background: #f1f5f9; color: #0f172a; }}
  .source-PT {{ border-left-color: #059669; background: #ecfdf5; color: #065f46; }}
  .source-IT {{ border-left-color: #0d9488; background: #f0fdfa; color: #115e59; }}

  .lang-chip {{ display: inline-block; padding: 1px 6px; border-radius: 4px; font-size: 10.5px; font-weight: 700; letter-spacing: 0.4px; }}
  .lang-EN {{ background: #dbeafe; color: #1d4ed8; }}
  .lang-ES {{ background: #fee2e2; color: #b91c1c; }}
  .lang-FR {{ background: #e0e7ff; color: #4338ca; }}
  .lang-DE {{ background: #e2e8f0; color: #1e293b; }}
  .lang-PT {{ background: #d1fae5; color: #047857; }}
  .lang-IT {{ background: #ccfbf1; color: #0f766e; }}

  /* Prominent Title Cell */
  .title-link {{
    color: #0f172a; text-decoration: none; font-size: 14.5px; font-weight: 700;
    line-height: 1.48; display: inline-block;
  }}
  .title-link:hover {{ color: #1d4ed8; text-decoration: underline; }}
  .title-orig {{ color: #64748b; font-size: 12px; margin-top: 4px; line-height: 1.45; }}

  /* Time Cell */
  .time {{ white-space: nowrap; font-weight: 600; color: #334155; font-variant-numeric: tabular-nums; font-size: 12.5px; }}
  .time-abs {{ font-size: 11px; color: #94a3b8; font-weight: 400; margin-top: 2px; }}

  /* Category Badges (harmonized, softer than title/source) */
  .badge {{ display: inline-block; padding: 3px 8px; border-radius: 6px; font-size: 11.5px; font-weight: 600; white-space: nowrap; }}
  .sp-足球 {{ background: #dcfce7; color: #166534; }}
  .sp-篮球 {{ background: #ffedd5; color: #9a3412; }}
  .sp-网球 {{ background: #fef9c3; color: #854d0e; }}
  .sp-高尔夫 {{ background: #ccfbf1; color: #115e59; }}
  .sp-其他体育 {{ background: #f1f5f9; color: #475569; }}
  .b-league {{ background: #e0f2fe; color: #075985; }}
  .b-team {{ background: #fef3c7; color: #92400e; }}
  .b-none {{ background: #f1f5f9; color: #94a3b8; font-weight: 500; }}

  /* Action Button */
  .btn-cms {{
    display: inline-flex; align-items: center; gap: 5px;
    white-space: nowrap; padding: 7px 12px; border-radius: 8px;
    border: 1px solid #2563eb; background: #fff; color: #1d4ed8;
    font-size: 12px; font-weight: 700; cursor: pointer;
    transition: all .15s;
  }}
  .btn-cms:hover {{ background: #2563eb; color: #fff; box-shadow: 0 2px 8px rgba(37,99,235,0.28); }}
  .btn-cms.queued {{
    border-color: #059669; background: #059669; color: #fff;
  }}
  .btn-cms.queued:hover {{ background: #047857; border-color: #047857; }}
  .translate-cell {{ min-width: 390px; display: flex; align-items: center; gap: 6px; white-space: nowrap; }}
  .full-translate {{ display: inline-flex; align-items: center; gap: 4px; margin: 0; color: #475569; font-size: 11.5px; font-weight: 600; cursor: pointer; }}
  .full-translate input {{ width: 14px; height: 14px; accent-color: #2563eb; cursor: pointer; }}
  .btn-translate {{ display: inline-block; padding: 6px 9px; border-radius: 7px; background: #eff6ff; color: #1d4ed8; font-size: 11.5px; font-weight: 700; text-decoration: none; border: 1px solid #bfdbfe; }}
  .btn-translate:hover {{ background: #dbeafe; }}
  .translate-cell .btn-cms {{ margin: 0; padding: 6px 9px; font-size: 11.5px; }}

  /* 每列轻量色带：保留白底可读性，同时快速区分信息类型。 */
  th:nth-child(1), td:nth-child(1) {{ background: #f8fafc; }}
  th:nth-child(2), td:nth-child(2) {{ background: #eff6ff; }}
  th:nth-child(3), td:nth-child(3) {{ background: #f5f3ff; }}
  th:nth-child(4), td:nth-child(4) {{ background: #fffbeb; }}
  th:nth-child(5), td:nth-child(5) {{ background: #ecfdf5; }}
  th:nth-child(6), td:nth-child(6) {{ background: #ecfeff; }}
  th:nth-child(7), td:nth-child(7) {{ background: #fff7ed; }}
  th:nth-child(8), td:nth-child(8) {{ background: #fff1f2; }}
  tbody tr:hover td {{ filter: brightness(0.985); }}

  details {{
    background: var(--card); border: 1px solid var(--line); border-radius: 12px;
    padding: 14px 18px; box-shadow: 0 1px 3px rgba(15,23,42,0.04);
  }}
  summary {{ cursor: pointer; font-weight: 700; font-size: 13.5px; color: #0f172a; }}
  .st {{ padding: 2px 6px; border-radius: 4px; font-size: 11px; font-weight: 700; }}
  .st.ok {{ background: #d1fae5; color: #065f46; }}
  .st.err {{ background: #fee2e2; color: #991b1b; }}

  /* Modal */
  .modal-mask {{
    display: none; position: fixed; inset: 0; background: rgba(15,23,42,0.52);
    z-index: 100; align-items: center; justify-content: center; padding: 16px;
  }}
  .modal-mask.open {{ display: flex; }}
  .modal {{
    background: #fff; width: 100%; max-width: 640px; border-radius: 14px;
    overflow: hidden; box-shadow: 0 24px 60px rgba(15,23,42,0.28);
  }}
  .modal-head {{
    background: #0f172a; color: #fff; padding: 16px 20px;
    display: flex; justify-content: space-between; align-items: center;
  }}
  .modal-head h3 {{ margin: 0; font-size: 16px; }}
  .modal-close {{ background: transparent; border: none; color: #cbd5e1; font-size: 20px; cursor: pointer; }}
  .modal-body {{ padding: 18px 20px; font-size: 13.5px; line-height: 1.65; color: var(--ink-2); }}
  .notice {{
    background: #fffbeb; border: 1px solid #fde68a; color: #92400e;
    padding: 10px 12px; border-radius: 8px; font-size: 12.5px; margin-bottom: 14px;
  }}
  .step-box {{
    background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px;
    padding: 10px 14px; margin: 10px 0; font-size: 12.5px;
  }}
  .step-box div {{ margin: 4px 0; }}
  .modal-foot {{
    padding: 12px 20px; background: #f8fafc; border-top: 1px solid var(--line);
    display: flex; justify-content: flex-end; gap: 10px;
  }}
  .btn-sec {{
    padding: 8px 14px; border-radius: 8px; border: 1px solid #cbd5e1;
    background: #fff; color: #334155; font-size: 13px; font-weight: 600; cursor: pointer;
  }}
  .btn-pri {{
    padding: 8px 16px; border-radius: 8px; border: none;
    background: #2563eb; color: #fff; font-size: 13px; font-weight: 700; cursor: pointer;
  }}
  .btn-pri:hover {{ background: #1d4ed8; }}
</style>
</head>
<body>
<div class="wrap">
  <div class="hero">
    <div>
      <h1>全球体育官方 RSS 实时监控台</h1>
      <p class="sub">
        覆盖 <strong>45 个官方媒体 RSS 频道</strong>（足球 / 篮球 / 网球 / 高尔夫，不含俱乐部官网）· 北京时间 <strong>{since_dt.strftime('%Y-%m-%d %H:%M')}</strong> 起 · 已过滤付费与非体育资讯<br/>
        策略：<strong>未选中仅译标题</strong> · 点击「翻译全文」后调用后台翻译服务生成译文（当前只展示译文，不自动写入 CMS）<br/>
        抓取时间：{fetched_at.strftime('%Y-%m-%d %H:%M:%S')}（北京时间 UTC+8） · 页面保持打开时每 5 分钟自动刷新 · 导出：<a href="rss_articles_since_2000.csv">CSV 表格</a> ｜ <a href="rss_articles_since_2000.json">JSON 数据</a>
      </p>
    </div>
    <div class="hero-pills">
      <span class="pill-live">● 免费 RSS 链路已通</span>
      <span class="pill-mode">CMS 仅草稿 · 模拟模式</span>
    </div>
  </div>

  <div class="kpis">
    <div class="kpi k-blue"><div class="num">{len(articles)}</div><div class="lbl">纯体育免费文章（≥20:00）</div></div>
    <div class="kpi k-emerald"><div class="num">{sites_active}</div><div class="lbl">本次产出文章媒体数</div></div>
    <div class="kpi k-indigo"><div class="num">{len(feed_stats)}</div><div class="lbl">已接入官方 RSS 频道</div></div>
    <div class="kpi k-amber"><div class="num">{skipped_paid}</div><div class="lbl">已剔除付费/订阅内容</div></div>
    <div class="kpi k-rose"><div class="num">{zh_done}/{len(articles)}</div><div class="lbl">中文标题就绪度</div></div>
  </div>

  <div class="tabs" id="sportTabs"></div>

  <div class="filters">
    <input id="q" type="text" placeholder="搜索中文/原文标题、来源媒体、联赛或球队..." />
    <div class="f-group"><span class="f-label">大项</span><select id="fSport"><option value="">全部大项</option></select></div>
    <div class="f-group"><span class="f-label">中项</span><select id="fLeague"><option value="">全部联赛/赛事</option></select></div>
    <div class="f-group"><span class="f-label">小项</span><select id="fTeam"><option value="">全部球队/选手</option></select></div>
    <div class="f-group"><span class="f-label">来源</span><select id="fSite"><option value="">全部媒体</option></select></div>
    <div class="f-group"><span class="f-label">语种</span><select id="fLang"><option value="">全部</option></select></div>
    <button class="btn-reset" id="btnReset">重置</button>
  </div>

  <div class="table-card">
    <div class="count-bar">
      <span id="shownInfo">显示 0 / {len(articles)} 篇</span>
      <span class="queue-pill" id="queuePill">已模拟勾选「翻译稿件并注入CMS」：0 篇</span>
    </div>
    <div class="page-controls">
      <label for="pageSize">每页</label>
      <select id="pageSize" aria-label="每页显示条数">
        <option value="20" selected>20 条</option>
        <option value="50">50 条</option>
        <option value="100">100 条</option>
      </select>
      <button class="page-btn" id="prevPage" type="button">上一页</button>
      <span id="pageInfo">第 1 / 1 页</span>
      <button class="page-btn" id="nextPage" type="button">下一页</button>
    </div>
    <div class="table-scroll">
      <table>
        <thead>
          <tr>
            <th>#</th>
            <th>来源网站</th>
            <th>发布时间</th>
            <th style="min-width:390px;">内容标题（中文主显）</th>
            <th>大项（球类）</th>
            <th>中项（联赛/赛事）</th>
            <th>小项（球队/选手）</th>
            <th style="min-width:168px;">操作</th>
          </tr>
        </thead>
        <tbody id="tbody"></tbody>
      </table>
    </div>
  </div>

  <details>
    <summary>查看已配置的 {len(feed_stats)} 个官方 RSS 频道抓取明细</summary>
    <div class="table-scroll" style="margin-top:12px;">
      <table>
        <thead><tr><th>来源媒体</th><th>语种</th><th>频道分类</th><th>状态</th><th>ETag</th><th>总条目</th><th>≥20:00</th><th>过滤付费</th><th>收录</th></tr></thead>
        <tbody>{''.join(stats_rows)}</tbody>
      </table>
    </div>
  </details>
</div>

<!-- 模拟提示弹窗 -->
<div class="modal-mask" id="modalMask">
  <div class="modal">
    <div class="modal-head">
      <h3>翻译稿件并注入 CMS（模拟预览）</h3>
      <button class="modal-close" id="modalClose" aria-label="关闭">&times;</button>
    </div>
    <div class="modal-body" id="modalBody"></div>
    <div class="modal-foot">
      <button class="btn-sec" id="modalCancel">取消选择 / 关闭</button>
      <button class="btn-pri" id="modalConfirm">确认标记为待处理（不实际灌入）</button>
    </div>
  </div>
</div>

<script>
const DATA = {data_json};
const TAXONOMY = {tax_json};
const queuedUrls = new Set(JSON.parse(localStorage.getItem('cms_queued_urls') || '[]'));
const fullTranslateUrls = new Set(JSON.parse(localStorage.getItem('cms_full_translate_urls') || '[]'));

const els = {{
  tabs: document.getElementById('sportTabs'),
  q: document.getElementById('q'),
  sport: document.getElementById('fSport'),
  league: document.getElementById('fLeague'),
  team: document.getElementById('fTeam'),
  site: document.getElementById('fSite'),
  lang: document.getElementById('fLang'),
  tbody: document.getElementById('tbody'),
  info: document.getElementById('shownInfo'),
  queuePill: document.getElementById('queuePill'),
  reset: document.getElementById('btnReset'),
  modalMask: document.getElementById('modalMask'),
  modalBody: document.getElementById('modalBody'),
  modalClose: document.getElementById('modalClose'),
  modalCancel: document.getElementById('modalCancel'),
  modalConfirm: document.getElementById('modalConfirm'),
  pageSize: document.getElementById('pageSize'),
  prevPage: document.getElementById('prevPage'),
  nextPage: document.getElementById('nextPage'),
  pageInfo: document.getElementById('pageInfo'),
}};

let activeItem = null;
let currentPage = 1;
let pageSize = 20;

function esc(s) {{
  return String(s || '').replace(/[&<>"']/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
}}

function setOptions(sel, placeholder, values, keepValue) {{
  const prev = keepValue !== undefined ? keepValue : sel.value;
  sel.innerHTML = `<option value="">${{placeholder}}</option>`;
  [...new Set(values)].forEach(v => {{
    const o = document.createElement('option');
    o.value = v; o.textContent = v;
    sel.appendChild(o);
  }});
  sel.value = values.includes(prev) ? prev : '';
}}

// 初始化大项/来源/语种
const sportOrder = Object.keys(TAXONOMY);
const presentSports = sportOrder.filter(s => DATA.some(d => d.sport === s));
setOptions(els.sport, '全部大项', sportOrder, '');
setOptions(els.site, '全部媒体', [...new Set(DATA.map(d => d.site))].sort((a,b)=>a.localeCompare(b,'zh')), '');
setOptions(els.lang, '全部', [...new Set(DATA.map(d => d.lang))].sort(), '');

function rebuildTabs() {{
  const counts = {{}};
  DATA.forEach(d => counts[d.sport] = (counts[d.sport] || 0) + 1);
  const all = [['', '全部', DATA.length], ...sportOrder.map(s => [s, s, counts[s] || 0])];
  els.tabs.innerHTML = all.map(([val, label, cnt]) =>
    `<button class="tab ${{els.sport.value === val ? 'active' : ''}}" data-sport="${{esc(val)}}">${{esc(label)}}<span class="cnt">(${{cnt}})</span></button>`
  ).join('');
  els.tabs.querySelectorAll('.tab').forEach(btn => {{
    btn.addEventListener('click', () => {{
      els.sport.value = btn.dataset.sport;
      syncCascadingFilters(true);
      render();
    }});
  }});
}}

// 严格级联：大项 -> 中项 -> 小项
function syncCascadingFilters(resetChild) {{
  const sp = els.sport.value;
  let allowedLeagues;
  if (sp && TAXONOMY[sp]) {{
    // 只显示当前大项下的联赛/赛事（杜绝跨项目混入）
    const active = new Set(DATA.filter(d => d.sport === sp).map(d => d.league));
    allowedLeagues = TAXONOMY[sp].filter(l => active.has(l));
    if (allowedLeagues.length === 0) allowedLeagues = TAXONOMY[sp];
  }} else {{
    allowedLeagues = [...new Set(DATA.map(d => d.league))];
  }}
  setOptions(els.league, sp ? `全部${{sp}}赛事` : '全部联赛/赛事', allowedLeagues, resetChild ? '' : els.league.value);

  const lg = els.league.value;
  const scoped = DATA.filter(d => (!sp || d.sport === sp) && (!lg || d.league === lg));
  const teams = [...new Set(scoped.flatMap(d => d.team.split(' / ')))].sort((a,b)=>a.localeCompare(b,'zh'));
  setOptions(els.team, '全部球队/选手', teams, resetChild ? '' : els.team.value);
  rebuildTabs();
}}

function formatRelative(isoStr) {{
  const ts = Date.parse(isoStr);
  if (Number.isNaN(ts)) return isoStr || '-';
  const diffMin = Math.floor((Date.now() - ts) / 60000);
  if (diffMin < 1) return '刚刚';
  if (diffMin < 60) return `${{diffMin}}分钟前`;
  const h = Math.floor(diffMin / 60);
  const m = diffMin % 60;
  if (h < 24) return m > 0 ? `${{h}}小时${{m}}分钟前` : `${{h}}小时前`;
  return `${{Math.floor(h / 24)}}天前`;
}}

function saveQueue() {{
  localStorage.setItem('cms_queued_urls', JSON.stringify([...queuedUrls]));
  localStorage.setItem('cms_full_translate_urls', JSON.stringify([...fullTranslateUrls]));
  const fullCount = [...fullTranslateUrls].filter(url => queuedUrls.has(url)).length;
  els.queuePill.textContent = `已模拟加入待处理：${{queuedUrls.size}} 篇（全文 ${{fullCount}} / 标题 ${{queuedUrls.size - fullCount}}）`;
}}

function openModal(item, fullTranslate) {{
  activeItem = item;
  const isQueued = queuedUrls.has(item.url);
  const wantsFull = fullTranslate || (isQueued && fullTranslateUrls.has(item.url));
  const mainTitle = item.title_zh || item.title;
  els.modalBody.innerHTML = `
    <div class="notice"><strong>字面模拟提示：</strong>当前仅做流程演示，<strong>不会实际调用付费 ChatGPT API，也不会实际灌入自研 CMS</strong>。</div>
    <p style="margin:0 0 8px;"><strong>文章：</strong>${{esc(mainTitle)}}</p>
    <p style="margin:0 0 12px;font-size:12.5px;color:#64748b;"><strong>来源：</strong>${{esc(item.site)}}（${{esc(item.lang)}}） ｜ <strong>分类：</strong>${{esc(item.sport)}} → ${{esc(item.league)}} → ${{esc(item.team)}}</p>
    <div class="step-box">
      <div>① 抓取详情页正文 & 严格过滤正文配图（剔除推荐/头像/广告图）</div>
      <div>② ${{wantsFull ? '调用 <strong>ChatGPT API（gpt-5-mini）</strong> 完成全文翻译 + 润色校对 + 生成摘要/标签' : '仅调用 ChatGPT API 翻译中文标题，不处理全文正文'}}</div>
      <div>③ 通过浏览器填表 / 接口<strong>仅保存为自研 CMS 草稿</strong>（绝不自动上线发布）</div>
    </div>
    <p style="margin:10px 0 0;font-size:12px;color:#64748b;">原文链接：<a href="${{esc(item.url)}}" target="_blank" rel="noopener">${{esc(item.url)}}</a></p>
  `;
  els.modalConfirm.textContent = isQueued ? '保持待处理状态' : '确认标记为待处理（不实际灌入）';
  els.modalCancel.textContent = isQueued ? '移出队列' : '关闭';
  els.modalMask.classList.add('open');
}}

function closeModal() {{
  els.modalMask.classList.remove('open');
  activeItem = null;
}}

els.modalClose.addEventListener('click', closeModal);
els.modalMask.addEventListener('click', e => {{ if (e.target === els.modalMask) closeModal(); }});
els.modalCancel.addEventListener('click', () => {{
  if (activeItem && queuedUrls.has(activeItem.url)) {{
    queuedUrls.delete(activeItem.url);
    fullTranslateUrls.delete(activeItem.url);
    saveQueue();
    render();
  }}
  closeModal();
}});
els.modalConfirm.addEventListener('click', () => {{
  if (activeItem) {{
    queuedUrls.add(activeItem.url);
    const toggle = document.querySelector(`.full-translate-toggle[data-idx="${{DATA.indexOf(activeItem)}}"]`);
    if (toggle && toggle.checked) fullTranslateUrls.add(activeItem.url);
    else fullTranslateUrls.delete(activeItem.url);
    saveQueue();
    render();
  }}
  closeModal();
}});

function render() {{
  const q = els.q.value.trim().toLowerCase();
  const sp = els.sport.value, lg = els.league.value, tm = els.team.value;
  const st = els.site.value, ln = els.lang.value;
  const rows = DATA.filter(d => {{
    if (sp && d.sport !== sp) return false;
    if (lg && d.league !== lg) return false;
    if (tm && !d.team.split(' / ').includes(tm)) return false;
    if (st && d.site !== st) return false;
    if (ln && d.lang !== ln) return false;
    if (q) {{
      const hay = ((d.title_zh || '') + ' ' + d.title + ' ' + d.site + ' ' + d.sport + ' ' + d.league + ' ' + d.team).toLowerCase();
      if (!hay.includes(q)) return false;
    }}
    return true;
  }});

  const totalPages = Math.max(1, Math.ceil(rows.length / pageSize));
  if (currentPage > totalPages) currentPage = totalPages;
  const start = (currentPage - 1) * pageSize;
  const visibleRows = rows.slice(start, start + pageSize);
  const end = rows.length ? Math.min(start + visibleRows.length, rows.length) : 0;
  els.info.textContent = rows.length ? `显示 ${{start + 1}}-${{end}} / ${{rows.length}} 篇（总计 ${{DATA.length}}）` : `显示 0 / 0 篇（总计 ${{DATA.length}}）`;
  els.pageInfo.textContent = `第 ${{currentPage}} / ${{totalPages}} 页`;
  els.prevPage.disabled = currentPage <= 1;
  els.nextPage.disabled = currentPage >= totalPages;
  saveQueue();
  els.tbody.innerHTML = visibleRows.map((d, i) => {{
    const queued = queuedUrls.has(d.url);
    const mainTitle = d.title_zh || d.title;
    const origSub = d.title_zh ? `<div class="title-orig">原文：${{esc(d.title)}}</div>` : '';
    const spCls = 'sp-' + d.sport;
    const tmCls = d.team.startsWith('其它') ? 'b-none' : 'b-team';
    return `<tr class="${{queued ? 'selected-row' : ''}}">
      <td style="color:#94a3b8;font-weight:600;">${{start + i + 1}}</td>
      <td>
        <div class="source-wrap">
          <span class="source-name">${{esc(d.site)}}</span>
        </div>
      </td>
      <td class="time" title="北京时间：${{esc(d.pub_cst)}}">
        <div>${{esc(formatRelative(d.pub_iso))}}</div>
        <div class="time-abs">${{esc(d.pub_cst.slice(5))}}</div>
      </td>
      <td>
        <a class="title-link" href="${{esc(d.url)}}" target="_blank" rel="noopener">${{esc(mainTitle)}}</a>
        ${{origSub}}
      </td>
      <td><span class="badge ${{spCls}}">${{esc(d.sport)}}</span></td>
      <td><span class="badge b-league">${{esc(d.league)}}</span></td>
      <td><span class="badge ${{tmCls}}">${{esc(d.team)}}</span></td>
      <td class="translate-cell">
        <label class="full-translate"><input type="checkbox" class="full-translate-toggle" data-idx="${{DATA.indexOf(d)}}" ${{queued && fullTranslateUrls.has(d.url) ? 'checked' : ''}} />翻译全文</label>
        <a class="btn-translate" href="translate.html?url=${{encodeURIComponent(d.url)}}" target="_blank" rel="noopener">打开翻译页</a>
        <button class="btn-cms ${{queued ? 'queued' : ''}}" data-idx="${{DATA.indexOf(d)}}">
          ${{queued ? '✓ 已加入待处理' : '翻译并注入CMS'}}
        </button>
      </td>
    </tr>`;
  }}).join('');

  els.tbody.querySelectorAll('.btn-cms').forEach(btn => {{
    btn.addEventListener('click', () => {{
      const item = DATA[Number(btn.dataset.idx)];
      const toggle = els.tbody.querySelector(`.full-translate-toggle[data-idx="${{btn.dataset.idx}}"]`);
      openModal(item, Boolean(toggle && toggle.checked));
    }});
  }});
  els.tbody.querySelectorAll('.full-translate-toggle').forEach(toggle => toggle.addEventListener('click', e => e.stopPropagation()));
}}

function resetPage() {{ currentPage = 1; }}

els.sport.addEventListener('change', () => {{ resetPage(); syncCascadingFilters(true); render(); }});
els.league.addEventListener('change', () => {{ resetPage(); syncCascadingFilters(false); render(); }});
els.team.addEventListener('change', () => {{ resetPage(); render(); }});
els.site.addEventListener('change', () => {{ resetPage(); render(); }});
els.lang.addEventListener('change', () => {{ resetPage(); render(); }});
els.q.addEventListener('input', () => {{ resetPage(); render(); }});
els.reset.addEventListener('click', () => {{
  resetPage();
  els.q.value = ''; els.sport.value = ''; els.site.value = ''; els.lang.value = '';
  syncCascadingFilters(true);
  render();
}});
els.pageSize.addEventListener('change', () => {{
  pageSize = Number(els.pageSize.value) || 20;
  resetPage();
  render();
}});
els.prevPage.addEventListener('click', () => {{
  if (currentPage > 1) {{ currentPage -= 1; render(); }}
}});
els.nextPage.addEventListener('click', () => {{
  const q = els.q.value.trim().toLowerCase();
  const sp = els.sport.value, lg = els.league.value, tm = els.team.value;
  const st = els.site.value, ln = els.lang.value;
  const count = DATA.filter(d => (!sp || d.sport === sp) && (!lg || d.league === lg) && (!tm || d.team.split(' / ').includes(tm)) && (!st || d.site === st) && (!ln || d.lang === ln) && (!q || ((d.title_zh || '') + ' ' + d.title + ' ' + d.site + ' ' + d.sport + ' ' + d.league + ' ' + d.team).toLowerCase().includes(q))).length;
  if (currentPage < Math.ceil(count / pageSize)) {{ currentPage += 1; render(); }}
}});

syncCascadingFilters(true);
render();
// GitHub Pages receives a newly generated JSON/HTML snapshot every five minutes.
// Reload the open page at the same cadence so the browser picks up that snapshot.
setTimeout(() => location.reload(), 300000);
</script>
</body>
</html>
"""
    out_path.write_text(page, encoding="utf-8")


def save_outputs(articles: list[dict], feed_stats: list[dict], skipped_paid: int, skipped_non_sports: int, since_dt: datetime, fetched_at: datetime) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    articles.sort(key=lambda x: x["pub_iso"], reverse=True)

    json_path = OUT_DIR / "rss_articles_since_2000.json"
    json_path.write_text(json.dumps({
        "since_cst": since_dt.isoformat(),
        "fetched_at_cst": fetched_at.isoformat(),
        "total_articles": len(articles),
        "skipped_paid": skipped_paid,
        "skipped_non_sports": skipped_non_sports,
        "feeds": feed_stats,
        "articles": articles,
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    csv_path = OUT_DIR / "rss_articles_since_2000.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["序号", "来源网站", "语种", "发布时间(北京时间)", "中文标题", "原文标题", "大项(球类)", "中项(联赛/赛事)", "小项(球队/选手)", "原文链接"])
        for i, a in enumerate(articles, 1):
            w.writerow([i, a["site"], a["lang"], a["pub_cst"], a.get("title_zh") or a["title"], a["title"], a["sport"], a["league"], a["team"], a["url"]])

    html_path = OUT_DIR / "rss-list.html"
    build_html(articles, feed_stats, skipped_paid, skipped_non_sports, since_dt, fetched_at, html_path)
    # GitHub Pages 默认从 index.html 提供根地址入口，同时保留 rss-list.html 直链。
    shutil.copy2(html_path, OUT_DIR / "index.html")
    translate_template = PROJECT_ROOT / "web" / "translate.html"
    if translate_template.exists():
        shutil.copy2(translate_template, OUT_DIR / "translate.html")
    translate_config = PROJECT_ROOT / "web" / "translate-config.js"
    if translate_config.exists():
        shutil.copy2(translate_config, OUT_DIR / "translate-config.js")

    if SHARE_DIR.exists():
        for name in ("index.html", "rss-list.html", "rss_articles_since_2000.csv", "rss_articles_since_2000.json", "translate.html", "translate-config.js"):
            try:
                shutil.copy2(OUT_DIR / name, SHARE_DIR / name)
            except OSError as exc:
                # 共享预览目录可能被本地预览程序锁定；主输出已成功生成，不应让整次抓取失败。
                print(f"[WARN] 无法同步 share_preview/{name}: {exc}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--since", default="2026-12-30T20:00:00+08:00")
    # GitHub Actions / VPS 通常可直接出网；本机如需代理请显式传 --proxy。
    parser.add_argument("--proxy", default=os.getenv("HTTPS_PROXY", ""))
    parser.add_argument("--rebuild-only", action="store_true")
    args = parser.parse_args()

    overrides_path = OUT_DIR / "curated_overrides.json"
    overrides = json.loads(overrides_path.read_text(encoding="utf-8-sig")) if overrides_path.exists() else {}

    if args.rebuild_only:
        src = json.loads((OUT_DIR / "rss_articles_since_2000.json").read_text(encoding="utf-8-sig"))
        since_dt = datetime.fromisoformat(src["since_cst"]).astimezone(CST)
        fetched_at = datetime.fromisoformat(src["fetched_at_cst"]).astimezone(CST)
        rebuilt = []
        for a in src["articles"]:
            canon = a["url"].split("?")[0].split("#")[0].rstrip("/")
            ov = overrides.get(a["url"], {}) or overrides.get(canon, {})
            sp, lg, tm = classify(a["title"], a.get("desc", ""), a.get("categories", []), a.get("sport_hint", a["sport"]), "", a.get("url", ""))
            sp = ov.get("sport", sp)
            lg = ov.get("league", lg)
            tm = ov.get("team", tm)
            # 严格确保中项属于大项白名单
            if sp in TAXONOMY and lg not in TAXONOMY[sp]:
                lg = TAXONOMY[sp][-1]
            rebuilt.append({**a, "sport": sp, "league": lg, "team": tm, "title_zh": ov.get("title_zh", a.get("title_zh", ""))})
        save_outputs(rebuilt, src["feeds"], src["skipped_paid"], src.get("skipped_non_sports", 0), since_dt, fetched_at)
        print(f"[REBUILT] {len(rebuilt)} articles rendered.")
        return 0

    cfg = json.loads(SOURCES_FILE.read_text(encoding="utf-8-sig"))
    sources = cfg["sources"]
    since_dt = datetime.fromisoformat(args.since).astimezone(CST)
    fetched_at = datetime.now(CST)

    seen_urls: set[str] = set()
    articles: list[dict] = []
    feed_stats: list[dict] = []
    total_paid = 0
    total_non_sports = 0

    with httpx.Client(proxy=args.proxy or None, headers=HEADERS, timeout=14.0, follow_redirects=True) as client:
        for s in sources:
            stat = {
                "site": s["site"], "lang": s["lang"], "sport_hint": s["sport_hint"],
                "url": s["url"], "etag": bool(s.get("etag")),
                "status": "ERR", "total_in_feed": 0, "in_window": 0, "paid_skipped": 0, "kept": 0,
            }
            try:
                r = client.get(s["url"])
                stat["status"] = str(r.status_code)
                if r.status_code == 200:
                    items = parse_rss_items(r.content)
                    stat["total_in_feed"] = len(items)
                    for it in items:
                        dt_cst = parse_dt_to_cst(it["pub_raw"])
                        if dt_cst is None or dt_cst < since_dt:
                            continue
                        stat["in_window"] += 1
                        canon = it["link"].split("?")[0].split("#")[0].rstrip("/")
                        if canon in seen_urls:
                            continue
                        if is_paid_item(it["title"], it["desc"], it["link"], it["categories"], it["raw_xml"]):
                            stat["paid_skipped"] += 1
                            total_paid += 1
                            continue
                        if NON_SPORTS_URL_RE.search(it["link"]):
                            total_non_sports += 1
                            continue
                        sp, lg, tm = classify(it["title"], it["desc"], it["categories"], s["sport_hint"], s.get("league_hint", ""), it["link"])
                        if sp == "非体育":
                            total_non_sports += 1
                            continue
                        ov = overrides.get(it["link"], {}) or overrides.get(canon, {})
                        sp = ov.get("sport", sp)
                        lg = ov.get("league", lg)
                        tm = ov.get("team", tm)
                        if sp in TAXONOMY and lg not in TAXONOMY[sp]:
                            lg = TAXONOMY[sp][-1]
                        seen_urls.add(canon)
                        articles.append({
                            "site": s["site"], "lang": s["lang"], "sport_hint": s["sport_hint"],
                            "pub_cst": dt_cst.strftime("%Y-%m-%d %H:%M"),
                            "pub_iso": dt_cst.isoformat(),
                            "title_zh": ov.get("title_zh", ""),
                            "title": it["title"], "desc": it["desc"], "url": it["link"],
                            "sport": sp, "league": lg, "team": tm,
                            "categories": it["categories"],
                        })
                        stat["kept"] += 1
            except Exception as exc:
                stat["status"] = f"ERR:{type(exc).__name__}"
            feed_stats.append(stat)
            print(f"[{stat['status']}] {stat['site']} ({stat['lang']}/{stat['sport_hint']}) | total={stat['total_in_feed']} >=20h={stat['in_window']} paid={stat['paid_skipped']} kept={stat['kept']}")
            time.sleep(0.25)

    save_outputs(articles, feed_stats, total_paid, total_non_sports, since_dt, fetched_at)
    missing_zh = sum(1 for a in articles if not a.get("title_zh"))
    print(f"\n[DONE] 45源抓取完成: 收录纯体育免费 {len(articles)} 篇 | 过滤付费 {total_paid} 篇 | 过滤非体育 {total_non_sports} 篇 | 待补中文标题 {missing_zh} 篇")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
