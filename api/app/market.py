"""시장 머리말 데이터(코스피·코스닥·미국 지수·금·달러·엔·WTI 등).

현준님 서버의 Market Lab 에서 받아 온다:
  GET {MARKETLAB_URL}/api/diary/market-snapshot   헤더 X-Diary-Token: {MARKETLAB_DIARY_TOKEN}
지표 목록은 Market Lab 쪽 설정에서 늘리면 여기서는 그대로 따라온다.
못 받아 오면 items 를 비우고 error 문구를 넣어 돌려준다(일기 작성은 계속된다).
"""
import logging
import time

import httpx

from app.config import env
from app.diary import fmt_number, fmt_pct  # 일기 본문과 같은 숫자 모양을 쓴다

log = logging.getLogger("diary.market")

MARKET_ERROR = "시장 데이터를 가져오지 못했어요"

# 채팅용 짧은 저장(캐시): 채팅 한 턴마다 Market Lab 을 부르지 않게, 받은 값을 잠깐 들고 있는다.
CHAT_CACHE_SECONDS = 300        # 받아 온 값은 5분 동안 다시 쓴다
CHAT_CACHE_FAIL_SECONDS = 60    # 못 받았을 때는 1분 뒤 다시 시도한다
_chat_cache: dict[str, tuple[float, dict]] = {}  # 날짜 → (받은 시각, Market 모양)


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


def market_for_chat(date: str) -> dict:
    """채팅에 넣을 그날 시장 데이터. 위 캐시 시간 안이면 Market Lab 을 다시 부르지 않는다."""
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


def market_text_for_chat(date: str, market: dict) -> str:
    """채팅 지시문 끝에 붙일 [오늘 시장 머리말] 칸. 못 받았으면 그 사실을 적는다."""
    lines = [f"[오늘 시장 머리말] (날짜 {date})"]
    if not market.get("items"):
        lines.append("받지 못함 — 오늘은 시장 데이터를 가져오지 못했다.")
        return "\n".join(lines)
    lines.append(f"기준 시각: {market.get('as_of') or '알 수 없음'}")
    for it in market["items"]:
        unit = f" {it['unit']}" if it.get("unit") else ""
        when = f", {it['date']} 값" if it.get("date") else ""
        lines.append(f"- {it['name']}: {fmt_number(it.get('value'))}{unit} (전일 대비 {fmt_pct(it.get('change_pct'))}{when})")
    return "\n".join(lines)
