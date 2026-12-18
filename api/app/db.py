"""저장소(DB) 정의.

SQLModel 로 표를 정의한다. 지금은 SQLite 파일 하나(api/data/diary.db)에 저장하고,
나중에 DATABASE_URL 만 Postgres 주소로 바꾸면 같은 코드로 옮겨 갈 수 있다.
목록처럼 생긴 값(배운 것, 시장 데이터 등)은 JSON 글자로 한 칸에 넣는다.
"""
from pathlib import Path
from typing import Optional

from sqlalchemy import Column, Text
from sqlmodel import Field, Session, SQLModel, create_engine

from app.config import API_DIR, env

_engine = None


class ChatMessage(SQLModel, table=True):
    __tablename__ = "chat_message"
    id: Optional[int] = Field(default=None, primary_key=True)
    date: str = Field(index=True)                       # YYYY-MM-DD
    role: str                                           # user / assistant
    content: str = Field(sa_column=Column(Text))
    provider: Optional[str] = None                      # 답한 모델 경로(assistant 만)
    trace_id: Optional[str] = None                      # Langfuse 트레이스 id
    feedback_value: Optional[int] = None                # 1=👍, 0=👎
    feedback_comment: Optional[str] = None
    created_at: str


class Trade(SQLModel, table=True):
    __tablename__ = "trade"
    id: Optional[int] = Field(default=None, primary_key=True)
    date: str = Field(index=True)
    ticker: str
    side: str                                           # buy / sell
    quantity: Optional[float] = None
    price: Optional[float] = None
    reason: Optional[str] = None


class Diary(SQLModel, table=True):
    """하루에 하나뿐인 일기. 날짜가 기본키라서 같은 날 두 개가 생기지 않는다."""
    __tablename__ = "diary"
    date: str = Field(primary_key=True)
    market_json: str = Field(sa_column=Column(Text))    # 만들 때 받은 시장 머리말(그날 값 그대로 보관)
    learned_json: str = Field(sa_column=Column(Text))
    trades_json: str = Field(sa_column=Column(Text))    # 만들 때의 매매 표
    trade_note: Optional[str] = None
    tomorrow_json: str = Field(sa_column=Column(Text))
    body_markdown: str = Field(sa_column=Column(Text))
    provider: str
    trace_id: Optional[str] = None
    version: str
    feedback_value: Optional[int] = None
    feedback_comment: Optional[str] = None
    created_at: str


class DiaryArchive(SQLModel, table=True):
    """'이전 것 보관 후 새로 쓰기'를 골랐을 때 옮겨 두는 예전 일기."""
    __tablename__ = "diary_archive"
    id: Optional[int] = Field(default=None, primary_key=True)
    date: str = Field(index=True)
    market_json: str = Field(sa_column=Column(Text))
    learned_json: str = Field(sa_column=Column(Text))
    trades_json: str = Field(sa_column=Column(Text))
    trade_note: Optional[str] = None
    tomorrow_json: str = Field(sa_column=Column(Text))
    body_markdown: str = Field(sa_column=Column(Text))
    provider: str
    trace_id: Optional[str] = None
    version: str
    feedback_value: Optional[int] = None
    feedback_comment: Optional[str] = None
    created_at: str
    archived_at: str


def database_url() -> str:
    default = f"sqlite:///{(API_DIR / 'data' / 'diary.db').as_posix()}"
    return env("DATABASE_URL", default)


def init_db() -> None:
    """엔진을 만들고 표가 없으면 만든다. 앱 시작 때 한 번 부른다."""
    global _engine
    url = database_url()
    if url.startswith("sqlite:///"):
        # SQLite 파일이 들어갈 폴더가 없으면 만든다
        Path(url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
        _engine = create_engine(url, connect_args={"check_same_thread": False})
    else:
        _engine = create_engine(url, pool_pre_ping=True)
    SQLModel.metadata.create_all(_engine)


def get_session():
    """FastAPI 가 요청마다 DB 연결을 하나 빌려주고 끝나면 돌려받게 하는 함수."""
    if _engine is None:
        init_db()
    with Session(_engine) as session:
        yield session
