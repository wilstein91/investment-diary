"""테스트 공통 준비.

진짜 AI·Langfuse·Market Lab 에 닿지 않게 환경변수를 비우고(LLM_FAKE=1),
테스트마다 임시 폴더에 새 DB 를 만든다.
"""
import os

# app 을 불러오기 전에 넣어야 .env 값보다 먼저 적용된다(.env 는 이미 있는 값을 덮어쓰지 않음)
os.environ.update({
    "LLM_FAKE": "1",
    "OPENAI_API_KEY": "",
    "LANGFUSE_PUBLIC_KEY": "",
    "LANGFUSE_SECRET_KEY": "",
    "MARKETLAB_URL": "",
    "MARKETLAB_DIARY_TOKEN": "",
    "APP_VERSION": "test",
})

import pytest
from fastapi.testclient import TestClient

from app import observability
from app.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    observability.reset_client()
    with TestClient(app) as c:  # with 로 열어야 앱 시작 처리(DB 만들기)가 돈다
        yield c
