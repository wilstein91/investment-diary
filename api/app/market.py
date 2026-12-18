"""시장 머리말 데이터(코스피·코스닥·미국 지수·금·달러·엔·WTI 등).

현준님 서버의 Market Lab 에서 받아 온다:
  GET {MARKETLAB_URL}/api/diary/market-snapshot   헤더 X-Diary-Token: {MARKETLAB_DIARY_TOKEN}
지표 목록은 Market Lab 쪽 설정에서 늘리면 여기서는 그대로 따라온다.
못 받아 오면 items 를 비우고 error 문구를 넣어 돌려준다(일기 작성은 계속된다).
"""
import logging

import httpx

from app.config import env

log = logging.getLogger("diary.market")

MARKET_ERROR = "시장 데이터를 가져오지 못했어요"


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
