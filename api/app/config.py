"""설정 읽기.

api/.env 파일의 값을 환경변수로 불러온다. 이미 환경변수에 있는 값은 덮어쓰지 않는다
(테스트나 배포 환경에서 따로 넣은 값이 우선).
값은 필요할 때마다 env()로 읽는다. 그래야 테스트에서 값을 바꿔 끼우기 쉽다.
"""
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv

API_DIR = Path(__file__).resolve().parent.parent  # api 폴더
load_dotenv(API_DIR / ".env", override=False)

# 한국 시간(UTC+9). 한국은 서머타임이 없어서 고정 시차로 충분하다.
KST = timezone(timedelta(hours=9))

# Langfuse 트레이스에 붙는 사용자 이름(로그인이 없어서 한 사람으로 고정)
USER_ID = "hyunjoon"


def env(name: str, default: str = "") -> str:
    """환경변수 하나를 앞뒤 공백 없이 읽는다. 비어 있으면 default."""
    value = os.environ.get(name, "").strip()
    return value or default


def app_version() -> str:
    """앱 버전 문자열. Langfuse 트레이스 version 에 그대로 찍힌다(전후 비교용)."""
    return env("APP_VERSION", "v1")


def today_kst() -> str:
    """한국 시간 기준 오늘 날짜(YYYY-MM-DD)."""
    return datetime.now(KST).date().isoformat()


def now_iso() -> str:
    """한국 시간 기준 지금 시각(ISO 문자열)."""
    return datetime.now(KST).isoformat(timespec="seconds")


def check_date(value: str | None) -> str:
    """날짜 문자열을 확인한다. 비어 있으면 오늘, 형식이 틀리면 ValueError."""
    if not value:
        return today_kst()
    return date.fromisoformat(value).isoformat()
