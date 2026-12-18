"""시장 머리말 데이터(코스피·코스닥·미국 지수·금·달러·엔·WTI 등).

현준님 서버의 Market Lab 에서 받아 온다:
  GET {MARKETLAB_URL}/api/diary/market-snapshot   헤더 X-Diary-Token: {MARKETLAB_DIARY_TOKEN}
지표 목록은 Market Lab 쪽 설정에서 늘리면 여기서는 그대로 따라온다.
못 받아 오면 items 를 비우고 error 문구를 넣어 돌려준다(일기 작성은 계속된다).
"""
import logging
import re
import time

import httpx

from app.config import env
from app.diary import fmt_number, fmt_pct  # 일기 본문과 같은 숫자 모양

log = logging.getLogger("diary.market")

MARKET_ERROR = "시장 데이터를 가져오지 못했어요"

# 채팅용 짧은 저장(캐시): 시장 질문마다 Market Lab 을 부르지 않게, 받은 값을 잠깐 들고 있는다.
CHAT_CACHE_SECONDS = 300        # 받아 온 값은 5분 동안 다시 쓴다
CHAT_CACHE_FAIL_SECONDS = 60    # 못 받았을 때는 1분 뒤 다시 시도한다
_chat_cache: dict[str, tuple[float, dict]] = {}  # 날짜 → (받은 시각, Market 모양)

# 채팅 메시지가 '오늘 시장 값'을 묻는지 가려내는 규칙.
# 지표 이름(아래 표) + 시점·움직임 말이 함께 있거나, '요즘 장·증시' 같은 시장 전체 말 + 시점 말이 있을 때만 시장 질문으로 본다.
# ('환율이 오르면 ~?'처럼 개념을 묻는 질문은 시장 질문이 아니다)
INDICATOR_WORDS = [
    (re.compile(r"코스피|kospi", re.I), "kospi"),
    (re.compile(r"코스닥|kosdaq", re.I), "kosdaq"),
    (re.compile(r"나스닥|nasdaq", re.I), "nasdaq"),
    (re.compile(r"s\s?&\s?p|에스앤피", re.I), "sp500"),
    (re.compile(r"다우"), "dow"),
    (re.compile(r"금값|(?<![가-힣])금\s?(?:시세|가격)|국제\s?금"), "gold"),
    (re.compile(r"엔화|원\s?/?\s?엔|엔\s?환율"), "jpykrw"),
    (re.compile(r"원\s?/?\s?달러|달러\s?환율|환율"), "usdkrw"),
    (re.compile(r"(?<!이)유가|wti|원유|기름값", re.I), "wti"),  # '이유가'는 빼고
]
WHEN_WORDS = re.compile(r"오늘|지금|현재|요즘|요새|최근|간밤|어제|어젯밤|이번\s?주")
MOVE_WORDS = re.compile(r"얼마|몇|마감|올랐|내렸|떨어졌|빠졌|움직|어때|어땠|어떻게\s?됐|상승|하락")
WHOLE_MARKET_WORDS = re.compile(r"증시|시장|지수|주식|(?<![가-힣])장(?:에서|은|이|도|\s|$)")
WHOLE_MARKET_IDS = ["kospi", "kosdaq", "sp500", "nasdaq"]  # 시장 전체를 물으면 보여 줄 대표 지수


def _num(value):
    """숫자로 바꿀 수 있으면 float, 아니면 None."""
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def fetch_market(date: str | None = None) -> dict:
    """Market Lab 응답을 규격의 Market 모양 {as_of, items, error} 로 바꿔 돌려준다."""
    base = env("MARKETLAB_URL").rstrip("/")
    token = env("MARKETLAB_DIARY_TOKEN")
    if not base or not token:
        return {"as_of": None, "items": [], "error": MARKET_ERROR}
    try:
        resp = httpx.get(
            f"{base}/api/diary/market-snapshot",
            headers={"X-Diary-Token": token},
            params={"date": date} if date else None,
            timeout=10,
        )
        resp.raise_for_status()
        body = resp.json()
        items = []
        for it in body.get("items") or []:
            value, unit = _num(it.get("value")), it.get("unit")
            # 엔화는 Market Lab이 '원/1엔'으로 주므로, 익숙한 100엔 기준으로 바꿔 보여 준다
            if unit == "원/1엔" and value is not None:
                value, unit = round(value * 100, 2), "원/100엔"
            items.append({
                "id": str(it.get("id") or it.get("symbol") or ""),
                "name": str(it.get("name") or ""),
                "symbol": str(it.get("symbol") or ""),
                "value": value,
                "change_pct": _num(it.get("change_pct")),
                "date": it.get("date"),
                "unit": unit,
            })
        if not items:
            return {"as_of": body.get("as_of"), "items": [], "error": MARKET_ERROR}
        return {"as_of": body.get("as_of"), "items": items, "error": None}
    except Exception as exc:
        log.warning("Market Lab 호출 실패: %s", type(exc).__name__)
        return {"as_of": None, "items": [], "error": MARKET_ERROR}


def market_targets(text: str) -> list[str]:
    """채팅 메시지가 오늘 시장 값을 묻는 질문이면 보여 줄 지표 id 목록, 아니면 빈 목록."""
    named = []
    for pattern, item_id in INDICATOR_WORDS:
        if pattern.search(text) and item_id not in named:
            if item_id == "usdkrw" and "jpykrw" in named:
                continue  # '엔화 환율'은 원/엔만
            named.append(item_id)
    if named and (WHEN_WORDS.search(text) or MOVE_WORDS.search(text)):
        return named
    if not named and WHOLE_MARKET_WORDS.search(text) and WHEN_WORDS.search(text):
        return list(WHOLE_MARKET_IDS)
    return []


def market_for_chat(date: str) -> dict:
    """채팅에 쓸 그날 시장 데이터. 위 캐시 시간 안이면 Market Lab 을 다시 부르지 않는다."""
    now = time.monotonic()
    hit = _chat_cache.get(date)
    if hit is not None:
        saved_at, data = hit
        ttl = CHAT_CACHE_SECONDS if data.get("items") else CHAT_CACHE_FAIL_SECONDS
        if now - saved_at < ttl:
            return data
    data = fetch_market(date)
    _chat_cache[date] = (now, data)
    return data


def market_quote(market: dict, targets: list[str]) -> str | None:
    """시장 질문의 답 맨 앞에 서버가 그대로 붙일 '오늘 값' 줄. AI 가 숫자를 옮기다 틀리지 않게 서버가 쓴다.

    머리말에 있는 값(마감값·전일 대비 %·기준일)만 쓴다. 받아 온 시각(as_of)은 시장 시각이 아니라서 넣지 않는다.
    """
    rows = [it for t in targets for it in market.get("items") or [] if it.get("id") == t]
    if not rows:
        return None
    lines = ["[앱이 받아 온 오늘 시장 값]"]
    for it in rows:
        unit = f" {it['unit']}" if it.get("unit") else ""
        when = f", {it['date']} 기준" if it.get("date") else ""
        lines.append(f"- {it['name']}: {fmt_number(it.get('value'))}{unit} (전일 대비 {fmt_pct(it.get('change_pct'))}{when})")
    return "\n".join(lines)
