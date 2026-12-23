import logging
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta

import requests

log = logging.getLogger(__name__)
HEADERS = {"User-Agent": "Mozilla/5.0"}

_holidays = {}             # {年度: 休市日 set};該年度查不到時是空 set
_typhoon_closures = None   # None = 尚未載入;內容是「臺北市已確定停止上班」的日期(YYYYMMDD)set

# 行政院人事行政總處「天然災害停止上班及上課情形」CAP 告警 Atom feed(AlertType=33 為停班停課類別)
# 資料集頁面:https://data.gov.tw/dataset/20457
TYPHOON_FEED_URL = "https://alerts.ncdr.nat.gov.tw/RssAtomFeed.ashx?AlertType=33"
_ATOM_NS = {"atom": "http://www.w3.org/2005/Atom"}

# 摘要格式範例:'[停班停課通知]臺北市:7/10停止上班、停止上課。行政院人事行政總處。...'
_SUMMARY_RE = re.compile(r"^\[停班停課通知\](?:臺北市|台北市)[:：](?P<rest>.+)$")
_MD_RE = re.compile(r"(\d{1,2})/(\d{1,2})")


def _roc_to_ymd(roc_date):
    """'1150101' -> '20260101'"""
    return f"{int(roc_date[:-4]) + 1911:04d}{roc_date[-4:-2]}{roc_date[-2:]}"


def _fetch_holidays_rwd(year):
    """主要來源:證交所網站的休市日期查詢,可用 date 參數指定年度。
    查詢尚未公告的年度時會回 stat=OK 但 data 是空的。"""
    r = requests.get(
        f"https://www.twse.com.tw/rwd/zh/holidaySchedule/holidaySchedule?response=json&date={year}0101",
        headers=HEADERS, timeout=20,
    )
    j = r.json()
    if j.get("stat") != "OK" and j.get("stat") != "ok":
        return []
    return [(row[0].replace("-", ""), row[1]) for row in j.get("data") or []]


def _fetch_holidays_openapi(year):
    """備援來源:OpenAPI 沒有年度參數,只回傳「最新公告」的那一個年度——次年度日曆
    一公告(約 11 月中)就整份換成次年度,當年度剩下的日子全部查不到,所以不能當主要來源。"""
    r = requests.get(
        "https://openapi.twse.com.tw/v1/holidaySchedule/holidaySchedule",
        headers=HEADERS, timeout=20,
    )
    return [(_roc_to_ymd(row["Date"]), row.get("Name", "")) for row in r.json()]


def _load_holidays(year):
    """取得指定年度(西元 'YYYY')的 TWSE 官方休市日 set;兩個來源都沒有該年度時回空 set。
    結果依年度快取在模組層級,同一次執行裡重複呼叫 is_trading_day() 不會重複打 API。"""
    if year in _holidays:
        return _holidays[year]

    days = set()
    for fetch in (_fetch_holidays_rwd, _fetch_holidays_openapi):
        try:
            rows = fetch(year)
        except (requests.RequestException, ValueError, KeyError, IndexError, AttributeError) as e:
            log.warning(f"{year} 年交易日曆抓取失敗({fetch.__name__}): {e}")
            continue
        # 這份清單裡混了兩種性質不同的項目:「農曆春節前最後交易日」「XX後開始交易日」
        # 只是提醒性質的交易日標記(市場當天正常交易),不是休市日;其餘(國定假日、
        # 補假、「僅辦理結算交割作業」等)才是真正不交易的日子。用名稱是否含
        # 「交易日」三字排除前者,避免把正常交易日誤判成休市。
        days = {ymd for ymd, name in rows if ymd.startswith(year) and "交易日" not in name}
        if days:
            break
    if not days:
        log.warning(f"查不到 {year} 年的 TWSE 休市日曆,該年度平日無法判斷是否為交易日")
    _holidays[year] = days
    return days


def _load_typhoon_closures():
    """抓天然災害停止上班上課的 CAP 告警 feed,只取「臺北市確定停止上班」的日期。

    證交所實務上跟臺北市政府的停止上班決定走(公司所在地),所以只認臺北市,
    其他縣市單獨停班停課不影響台股交易。這份 feed 平時是空的,只有颱風/地震等
    天然災害發生時才會有內容,每次執行照樣打一次 API 不會有額外負擔。

    只採信「明確寫停止上班」的公告,排除「已達停止上班及上課標準」這種預告性質
    的用語(可能還會變動,不是正式決定)。目前只解析摘要裡明確寫出的「M/D」日期,
    「今天」「明天」這種相對日期描述的公告不解析(寧可漏判,不要因為誤判日期
    而錯殺一個正常交易日)。
    """
    global _typhoon_closures
    if _typhoon_closures is not None:
        return _typhoon_closures

    _typhoon_closures = set()
    try:
        r = requests.get(TYPHOON_FEED_URL, headers=HEADERS, timeout=20)
        root = ET.fromstring(r.content)
    except (requests.RequestException, ET.ParseError) as e:
        log.warning(f"停班停課(天然災害)公告抓取失敗,本次執行不納入判斷: {e}")
        return _typhoon_closures

    for entry in root.findall("atom:entry", _ATOM_NS):
        summary_el = entry.find("atom:summary", _ATOM_NS)
        updated_el = entry.find("atom:updated", _ATOM_NS)
        if summary_el is None or summary_el.text is None or updated_el is None:
            continue

        m = _SUMMARY_RE.match(summary_el.text.strip())
        if not m:
            continue
        rest = m.group("rest")
        if "停止上班" not in rest or "已達" in rest:
            continue

        date_m = _MD_RE.search(rest)
        if not date_m:
            continue
        year = updated_el.text[:4]
        month, day = int(date_m.group(1)), int(date_m.group(2))
        _typhoon_closures.add(f"{year}{month:02d}{day:02d}")
    return _typhoon_closures


def is_trading_day(date_str):
    """判斷 date_str(YYYYMMDD)是否為台股交易日。

    回傳三態,呼叫端要分開處理,不能把 None 當成任何一種確定結果:
    - True:交易日
    - False:週末、TWSE 官方公告的休市日(含國定假日、補假、僅辦理結算交割),
      或臺北市政府已確定公告天然災害停止上班(見 _load_typhoon_closures)
    - None:TWSE 尚未公告該年度的休市日曆(次年度約 11 月中公告),
      或兩個來源都抓取失敗——這兩種情況都代表「現在不知道」,不是「有交易」也不是「休市」。

    天然災害停班的判斷只會把 True 改判成 False,不會影響 None 的判定——就算
    停班公告 feed 本身抓取失敗,也只是「這次沒查到停班」,不會連累原本靠年度
    休市日曆就能確定的結果退化成無法判斷。
    """
    d = datetime.strptime(date_str, "%Y%m%d").date()
    if d.weekday() >= 5:  # 週六=5,週日=6,不用查日曆就能確定
        return False

    if date_str in _load_typhoon_closures():
        return False

    holidays = _load_holidays(date_str[:4])
    if not holidays:
        return None

    return date_str not in holidays


def trading_days_between(start_str, end_str):
    """算 start_str(不含)到 end_str(含)之間有幾個交易日,用交易日曆而非日曆日——
    週五的資料在週一被讀取時 lag_days 應該是 1,不是實際經過的 3 個日曆天。

    is_trading_day() 回傳 None(無法判斷)的平日視為交易日計入:日曆失效時寧可高估
    落後天數。若不計入,lag 會變成 0,過期資料反而被當成最新的列入 verified
    (2026-11-12 起就這樣發生過,融資/借券停更 20 幾個交易日卻毫無標記)。
    end_str <= start_str 時視為沒有落後,回傳 0。
    """
    start = datetime.strptime(start_str, "%Y%m%d").date()
    end = datetime.strptime(end_str, "%Y%m%d").date()
    if end <= start:
        return 0

    count = 0
    d = start + timedelta(days=1)
    while d <= end:
        if is_trading_day(d.strftime("%Y%m%d")) is not False:
            count += 1
        d += timedelta(days=1)
    return count


def previous_trading_day(date_str):
    """從 date_str(YYYYMMDD)往回找最近一個交易日(不含 date_str 當天自己)。
    用於早盤定稿排程(IMP-2):08:30 執行時,前一交易日才是「昨晚可能還沒收到
    T+1 資料」的那個交易日,週一執行時會正確回補上週五而非週日。

    最多回溯 10 天(足夠涵蓋連假);若途中遇到 is_trading_day() 回傳 None
    (無法判斷),保守地直接回傳 None,不亂猜。
    """
    d = datetime.strptime(date_str, "%Y%m%d").date()
    for _ in range(10):
        d -= timedelta(days=1)
        ds = d.strftime("%Y%m%d")
        result = is_trading_day(ds)
        if result is None:
            return None
        if result:
            return ds
    return None
