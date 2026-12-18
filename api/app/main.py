# TODO: 로그인(현준님 결정으로 보류, 2026-12-18)
"""투자일기 서버(FastAPI).

화면(web/)과 주고받는 약속은 docs/API.md 에 있다. 경로·필드 이름은 그 문서를 그대로 따른다.
실행(api 폴더에서): uv run uvicorn app.main:app --host 127.0.0.1 --port 8100
"""
import json
import logging
import re
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlmodel import Session, select

from app import llm, observability, prompts
from app.config import app_version, check_date, env, now_iso
from app.db import ChatMessage, Diary, DiaryArchive, Trade, get_session, init_db
from app.diary import (build_body_markdown, clean_diary_parts, clean_trades, diary_user_content,
                       missing_question_for, trade_parse_user_content, trade_suggest_user_content)
from app.market import fetch_market, market_for_chat, market_quote, market_targets

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("diary")

LLM_FAILED = "AI 모델이 모두 응답하지 않아요(OpenAI → Claude → ChatGPT 순서로 시도). 잠시 뒤 다시 시도해 주세요."
CHAT_HISTORY_LIMIT = 20  # 채팅 때 함께 보내는 그날의 이전 메시지 수


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield
    observability.shutdown()  # 꺼질 때 남은 Langfuse 기록을 보낸다


app = FastAPI(title="투자일기 API", lifespan=lifespan)


# ---------------- 요청 모양 ----------------

class TradeIn(BaseModel):
    id: int | None = None
    ticker: str
    side: Literal["buy", "sell"]
    quantity: float | None = None
    price: float | None = None
    reason: str | None = None


class ChatIn(BaseModel):
    date: str | None = None
    message: str


class FeedbackIn(BaseModel):
    target: Literal["chat", "diary"]
    target_id: int | str
    value: Literal[0, 1]
    comment: str | None = None


class TradeParseIn(BaseModel):
    date: str | None = None
    text: str
    trades: list[TradeIn] | None = None  # 이전 표(되묻기 답을 보낼 때 함께 보내면 합친다)


class TradesPutIn(BaseModel):
    date: str
    trades: list[TradeIn]


class GenerateIn(BaseModel):
    mode: Literal["new", "overwrite", "archive"] = "new"


# ---------------- 변환 도우미 ----------------

def day(value: str | None) -> str:
    """날짜를 확인한다. 비면 오늘(한국 시간), 형식이 틀리면 400."""
    try:
        return check_date(value)
    except ValueError:
        raise HTTPException(400, "날짜는 YYYY-MM-DD 형식으로 보내 주세요.")


def feedback_of(row) -> dict | None:
    if row.feedback_value is None:
        return None
    return {"value": row.feedback_value, "comment": row.feedback_comment}


def message_out(m: ChatMessage) -> dict:
    return {"id": m.id, "date": m.date, "role": m.role, "content": m.content, "provider": m.provider,
            "trace_id": m.trace_id, "feedback": feedback_of(m), "created_at": m.created_at}


def trade_out(t: Trade) -> dict:
    return {"id": t.id, "ticker": t.ticker, "side": t.side, "quantity": t.quantity, "price": t.price,
            "reason": t.reason}


def diary_out(d: Diary | DiaryArchive) -> dict:
    out = {
        "date": d.date, "market": json.loads(d.market_json), "learned": json.loads(d.learned_json),
        "trades": json.loads(d.trades_json), "trade_note": d.trade_note, "tomorrow": json.loads(d.tomorrow_json),
        "body_markdown": d.body_markdown, "provider": d.provider, "trace_id": d.trace_id, "version": d.version,
        "feedback": feedback_of(d), "created_at": d.created_at,
    }
    if isinstance(d, DiaryArchive):
        out["archived_at"] = d.archived_at
    return out


# 사용자가 자기 매매·계좌 상황을 말했는지(D): 이미 한 일(샀어·손절했어·-8% 찍혔어)만, 질문·계획·남 이야기는 빼고
TRADE_TALK_RE = re.compile(r"샀|팔았|매수했|매도했|손절|익절|정리했|물탔|담았|찍혔|팔아\s?버렸")
NOT_TRADE_TALK_RE = re.compile(r"[?？]\s*$|안\s?샀|안\s?팔|못\s?샀|못\s?팔|샀대|샀다는|팔았대|팔았다는|살까|팔까")
# 상황을 모른 채 하는 축하·위로·평가 표현. 이런 문장은 답에서 뺀다
JUDGEMENT_RE = re.compile(r"축하|잘\s?하셨|잘\s?했|좋은 선택|훌륭|현명|멋지|대단|힘드|힘든|힘들|고생|안타깝|속상|아쉬|"
                          r"걱정되|다행|용기|필요한 선택|잘 고려")
# 매매 이유를 다듬은 뒤에도 남은 속어·감탄·이모티콘(v14, G 2차). 평가 도구(eval/run_eval.py)의 SLANG_RE 와 같은 목록
REASON_SLANG_RE = re.compile(
    r"[ㅋㅎㅠㅜ]{1,}|ㄹㅇ|ㅇㅇ|ㄷㄷ|ㅡㅡ|\^\^|;;"
    r"|킹받|열받|빡치|빡쳐|존나|존맛|존버|졸라|개꿀|떡상|떡락|줍줍|질렀|땡겨|땡기|헐(?![가-힣])|대박"
    r"|(?<![가-힣0-9])개(?![인선월장미발별념요수정편최입성국방원봉설업체통략척시표화점막당교구혁조강헌관괄황항각간근명비사씩])[가-힣]"
    r"|[\U0001F300-\U0001FAFF\u2600-\u27BF]")
REWRITE_DEFAULT_MODEL = "gpt-6-luna"  # 이유 다듬기 전용 OpenAI 모델(OPENAI_REWRITE_MODEL 로 바꿀 수 있음)
TRADE_TALK_FALLBACK = "말씀하신 매매를 기록해 둘게요. 처음 산 것인지 추가로 산 것인지, 어떤 이유였는지 알려 주시겠어요?"


def is_trade_talk(text: str) -> bool:
    return bool(TRADE_TALK_RE.search(text)) and not NOT_TRADE_TALK_RE.search(text)


def drop_judgement(answer: str) -> str:
    """답에서 축하·위로·평가 문장을 뺀다. 남는 게 없으면 상황을 묻는 고정 문장."""
    lines = []
    for line in answer.splitlines():
        sentences = re.split(r"(?<=[.!?])\s+", line)
        kept = [s for s in sentences if not JUDGEMENT_RE.search(s)]
        if line.strip() == "" or kept:
            lines.append(" ".join(kept))
    out = "\n".join(lines).strip()
    return out or TRADE_TALK_FALLBACK


def day_trades(session: Session, date: str) -> list[Trade]:
    return list(session.exec(select(Trade).where(Trade.date == date).order_by(Trade.id)))


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text).lower()


def trade_slang(ticker: str, said: list[str], tickers: list[str]) -> list[str]:
    """그 매매를 말한 사용자 발언에서 투자 은어(INVEST_SLANG_GLOSSARY)를 찾는다(v17b, K 2차).

    종목 이름이 들어간 발언만 본다. 한 발언에 다른 매매 종목도 나오면 이 종목만 나오는 문장만 본다.
    질문 문장(물음표로 끝남)은 빼고, '손절각' 안의 '손절'처럼 더 긴 은어에 들어 있는 짧은 은어는 뺀다.
    """
    me = _squash(ticker)
    others = [o for o in {_squash(x) for x in tickers} if o and o != me]
    if not me:
        return []
    parts = []
    for msg in said:
        flat = _squash(msg)
        if me not in flat:
            continue
        sentences = [s for s in re.split(r"(?<=[.!?。\n])\s*", msg) if s.strip()]
        sentences = [s for s in sentences if not re.search(r"[?？]\s*$", s)]
        if any(o in flat for o in others):
            sentences = [s for s in sentences if me in _squash(s) and not any(o in _squash(s) for o in others)]
        parts.extend(sentences)
    text = " ".join(parts)
    found = [w for w in prompts.INVEST_SLANG_GLOSSARY if w in text]
    return [w for w in found if not any(w != o and w in o for o in found)]


def polish_reasons(trades: list[dict], trace, said: list[str] | None = None) -> None:
    """매매 표의 이유 원문을 하나씩 따로 일기 문장으로 다듬는다(v14, G 2차).

    다듬기 호출에는 이유 원문만 넣는다(다른 대화가 섞여 이유를 지어내지 않게).
    said(그 매매를 말한 사용자 발언들)에 투자 은어가 있으면 그 은어와 뜻을 입력 칸으로 함께 넣는다(v17b, K 2차).
    결과에 속어가 남으면 한 번 더 다듬게 하고, 호출이 실패하면 원문을 그대로 두고 로그만 남긴다.
    """
    model = env("OPENAI_REWRITE_MODEL", REWRITE_DEFAULT_MODEL)
    tickers = [str(t.get("ticker") or "") for t in trades]
    for t in trades:
        raw = t.get("reason")
        if not raw:
            continue
        system, content = prompts.REASON_REWRITE_SYSTEM, raw
        # 이유 원문에 이미 있는 은어는 지시문의 [투자 은어 뜻]이 맡으므로 칸에는 원문에 없는 은어만 넣는다
        slang = [w for w in trade_slang(str(t.get("ticker") or ""), said or [], tickers) if w not in raw]
        if slang:
            listed = "\n".join(f"- {w}: {prompts.INVEST_SLANG_GLOSSARY[w]}" for w in slang)
            system += prompts.REASON_REWRITE_SLANG_ADDENDUM
            content = prompts.REASON_REWRITE_SLANG_INPUT.format(raw=raw, slang=listed)
        messages = [{"role": "user", "content": content}]
        try:
            for attempt in range(2):
                result = llm.call(system, messages, task="trade-reason",
                                  trace=trace, openai_model=model)
                text = " ".join(result.text.split()).strip("\"'“”‘’ ")
                if not text:
                    raise ValueError("다듬은 이유가 비어 있음")
                found = [m.group(0) for m in REASON_SLANG_RE.finditer(text)]
                if not found or attempt == 1:
                    break
                messages = [*messages, {"role": "assistant", "content": text},
                            {"role": "user", "content": prompts.REASON_REWRITE_RETRY.format(found=", ".join(found))}]
        except (llm.AllProvidersFailed, ValueError) as exc:
            log.warning("이유 다듬기 실패, 원문 유지(%s): %s", raw, exc)
            continue
        if found:
            log.warning("이유를 다시 다듬었는데도 속어가 남음: %s → %s", found, text)
        t["reason"] = text


# ---------------- 엔드포인트 ----------------

@app.get("/api/health")
def health():
    return {"ok": True, "version": app_version()}


@app.get("/api/chat")
def get_chat(date: str | None = None, session: Session = Depends(get_session)):
    d = day(date)
    rows = session.exec(select(ChatMessage).where(ChatMessage.date == d).order_by(ChatMessage.id))
    return {"date": d, "messages": [message_out(m) for m in rows]}


@app.post("/api/chat")
def post_chat(body: ChatIn, session: Session = Depends(get_session)):
    d = day(body.date)
    text = body.message.strip()
    if not text:
        raise HTTPException(400, "질문을 입력해 주세요.")
    history = list(session.exec(
        select(ChatMessage).where(ChatMessage.date == d).order_by(ChatMessage.id.desc()).limit(CHAT_HISTORY_LIMIT)
    ))[::-1]
    messages = [{"role": m.role, "content": m.content} for m in history] + [{"role": "user", "content": text}]
    # 매매·계좌 상황을 말하면(D) 상황을 먼저 묻는 답 모양을 지시하고, 답에 남은 축하·위로·평가 문장은 서버가 뺀다
    trade_talk = is_trade_talk(text)
    system = prompts.CHAT_SYSTEM + (prompts.CHAT_TRADE_TALK_ADDENDUM if trade_talk else "")

    # 오늘 시장 값을 묻는 질문이면(B) 서버가 그 지표의 값 줄을 만들어 답 맨 앞에 붙이고, AI 에게는 숫자를 다시 쓰지 말라고 한다
    quote = None
    targets = market_targets(text)
    if targets:
        quote = market_quote(market_for_chat(d), targets)
        system += prompts.CHAT_MARKET_ADDENDUM.format(quote=quote) if quote else prompts.CHAT_MARKET_UNAVAILABLE

    with observability.trace("chat-turn", d, {"message": text, "market_targets": targets, "trade_talk": trade_talk}) as t:
        try:
            result = llm.call(system, messages, task="chat-turn", trace=t)
        except llm.AllProvidersFailed as exc:
            log.warning("채팅 모델 모두 실패: %s", exc)
            t.finish({"error": exc.errors}, None, "all")
            raise HTTPException(503, LLM_FAILED)
        # 축하·위로 문장 빼기(D)는 AI 답에만 하고, 서버가 만든 시장 값 줄(B)은 그 앞에 그대로 붙인다
        answer = drop_judgement(result.text) if trade_talk else result.text
        answer = f"{quote}\n\n{answer}" if quote else answer
        t.finish(answer, result.provider, result.fallback_from)

    # 성공했을 때만 질문과 답을 함께 저장한다(실패하면 다시 보내면 됨)
    user_msg = ChatMessage(date=d, role="user", content=text, created_at=now_iso())
    bot_msg = ChatMessage(date=d, role="assistant", content=answer, provider=result.provider,
                          trace_id=t.trace_id, created_at=now_iso())
    session.add(user_msg)
    session.add(bot_msg)
    session.commit()
    session.refresh(user_msg)
    session.refresh(bot_msg)
    return {"user_message": message_out(user_msg), "assistant_message": message_out(bot_msg)}


@app.post("/api/feedback")
def post_feedback(body: FeedbackIn, session: Session = Depends(get_session)):
    comment = (body.comment or "").strip() or None
    if body.target == "chat":
        try:
            row = session.get(ChatMessage, int(body.target_id))
        except (TypeError, ValueError):
            row = None
    else:
        row = session.get(Diary, day(str(body.target_id)))
    if row is None:
        raise HTTPException(404, "피드백을 남길 대상을 찾지 못했어요.")
    row.feedback_value, row.feedback_comment = body.value, comment
    session.add(row)
    session.commit()
    observability.score_feedback(row.trace_id, body.value, comment)
    return {"ok": True}


@app.get("/api/trades")
def get_trades(date: str | None = None, session: Session = Depends(get_session)):
    d = day(date)
    return {"date": d, "trades": [trade_out(t) for t in day_trades(session, d)]}


@app.post("/api/trades/parse")
def parse_trades(body: TradeParseIn):
    d = day(body.date)
    text = body.text.strip()
    if not text:
        raise HTTPException(400, "매매 내용을 입력해 주세요.")
    previous = [t.model_dump(exclude={"id"}) for t in (body.trades or [])]
    user_content = trade_parse_user_content(text, previous)

    with observability.trace("trade-parse", d, {"text": text, "previous_trades": previous}) as t:
        try:
            result = llm.call(prompts.TRADE_PARSE_SYSTEM, [{"role": "user", "content": user_content}],
                              task="trade-parse", json_mode=True, trace=t)
        except llm.AllProvidersFailed as exc:
            log.warning("매매 정리 모델 모두 실패: %s", exc)
            t.finish({"error": exc.errors}, None, "all")
            raise HTTPException(503, LLM_FAILED)
        trades = clean_trades(result.data.get("trades"))
        polish_reasons(trades, t, [text])
        question = result.data.get("missing_question")
        question = str(question).strip() if question not in (None, "") else None
        if trades and question is None:
            question = missing_question_for(trades)
        if not trades:
            question = None
        out = {"trades": trades, "missing_question": question}
        t.finish(out, result.provider, result.fallback_from)
    return out


@app.get("/api/trades/suggest")
def suggest_trades(date: str | None = None, session: Session = Depends(get_session)):
    """그날 채팅에서 사용자가 말한 매매를 찾아 표 초안을 만든다. 저장하지 않는다."""
    d = day(date)
    # 사용자 말만 본다(조수가 든 예시 매매를 실제 매매로 착각하지 않게)
    said = [m.content for m in session.exec(
        select(ChatMessage).where(ChatMessage.date == d, ChatMessage.role == "user").order_by(ChatMessage.id))]
    if not said:  # 그날 대화가 없으면 AI 를 부르지 않는다
        return {"trades": [], "missing_question": None}

    with observability.trace("trade-suggest", d, {"date": d, "user_message_count": len(said)}) as t:
        try:
            result = llm.call(prompts.TRADE_SUGGEST_SYSTEM,
                              [{"role": "user", "content": trade_suggest_user_content(d, said)}],
                              task="trade-suggest", json_mode=True, trace=t)
        except llm.AllProvidersFailed as exc:
            log.warning("매매 초안 모델 모두 실패: %s", exc)
            t.finish({"error": exc.errors}, None, "all")
            raise HTTPException(503, LLM_FAILED)
        trades = clean_trades(result.data.get("trades"))
        polish_reasons(trades, t, said)
        question = result.data.get("missing_question")
        question = str(question).strip() if question not in (None, "") else None
        if trades and question is None:
            question = missing_question_for(trades)
        if not trades:
            question = None
        out = {"trades": trades, "missing_question": question}
        t.finish(out, result.provider, result.fallback_from)
    return out


@app.put("/api/trades")
def put_trades(body: TradesPutIn, session: Session = Depends(get_session)):
    d = day(body.date)
    for old in day_trades(session, d):  # 그날 매매를 통째로 바꾼다
        session.delete(old)
    for t in body.trades:
        ticker = t.ticker.strip()
        if not ticker:
            raise HTTPException(400, "종목 이름이 빈 줄이 있어요.")
        session.add(Trade(date=d, ticker=ticker, side=t.side, quantity=t.quantity, price=t.price,
                          reason=(t.reason or "").strip() or None))
    session.commit()
    return {"date": d, "trades": [trade_out(t) for t in day_trades(session, d)]}


@app.get("/api/market")
def get_market(date: str | None = None):
    return fetch_market(day(date))


@app.get("/api/diaries")
def list_diaries(session: Session = Depends(get_session)):
    rows = session.exec(select(Diary).order_by(Diary.date.desc()))
    out = []
    for d in rows:
        learned = json.loads(d.learned_json)
        out.append({"date": d.date, "title": learned[0]["point"] if learned else f"{d.date} 투자일기"})
    return {"diaries": out}


@app.get("/api/calendar")
def calendar(month: str | None = Query(default=None), session: Session = Depends(get_session)):
    m = month or day(None)[:7]
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", m):
        raise HTTPException(400, "달은 YYYY-MM 형식으로 보내 주세요.")
    rows = session.exec(select(Diary.date).where(Diary.date.startswith(m + "-")).order_by(Diary.date))
    return {"month": m, "days": list(rows)}


@app.get("/api/diaries/{date}")
def get_diary(date: str, session: Session = Depends(get_session)):
    row = session.get(Diary, day(date))
    if row is None:
        raise HTTPException(404, "이 날의 일기가 없어요.")
    return diary_out(row)


@app.get("/api/diaries/{date}/archives")
def get_archives(date: str, session: Session = Depends(get_session)):
    d = day(date)
    rows = session.exec(select(DiaryArchive).where(DiaryArchive.date == d).order_by(DiaryArchive.id.desc()))
    return {"archives": [diary_out(a) for a in rows]}


@app.post("/api/diaries/{date}/generate")
def generate_diary(date: str, body: GenerateIn | None = None, session: Session = Depends(get_session)):
    d = day(date)
    mode = body.mode if body else "new"
    existing = session.get(Diary, d)
    if existing is not None and mode == "new":
        # 화면이 "덮어쓰기 / 기존 유지 / 이전 것 보관 후 새로 쓰기" 를 묻게 한다
        return JSONResponse(status_code=409, content={"detail": "이 날의 일기가 이미 있어요.", "exists": True})

    chats = list(session.exec(select(ChatMessage).where(ChatMessage.date == d).order_by(ChatMessage.id)))
    trades = [trade_out(t) for t in day_trades(session, d)]
    for t in trades:
        t.pop("id")
    if not chats and not trades:
        raise HTTPException(400, "이 날은 채팅도 매매 기록도 없어서 일기를 만들 수 없어요.")
    market = fetch_market(d)  # 만드는 시점의 시장 값을 일기와 함께 저장한다

    with observability.trace("diary-generate", d, {"date": d, "mode": mode, "chat_count": len(chats),
                                                   "trade_count": len(trades)}) as t:
        try:
            result = llm.call(prompts.DIARY_SYSTEM,
                              [{"role": "user", "content": diary_user_content(d, chats, trades, market)}],
                              task="diary-generate", json_mode=True, trace=t)
        except llm.AllProvidersFailed as exc:
            log.warning("일기 생성 모델 모두 실패: %s", exc)
            t.finish({"error": exc.errors}, None, "all")
            raise HTTPException(503, LLM_FAILED)
        learned, note, tomorrow = clean_diary_parts(result.data)
        if not trades:
            note = None  # 매매가 없는데 AI 가 메모를 지어내지 않게
        body_md = build_body_markdown(d, market, learned, trades, note, tomorrow)
        t.finish(body_md, result.provider, result.fallback_from)

    fields = dict(
        date=d, market_json=json.dumps(market, ensure_ascii=False),
        learned_json=json.dumps(learned, ensure_ascii=False), trades_json=json.dumps(trades, ensure_ascii=False),
        trade_note=note, tomorrow_json=json.dumps(tomorrow, ensure_ascii=False), body_markdown=body_md,
        provider=result.provider, trace_id=t.trace_id, version=app_version(),
        feedback_value=None, feedback_comment=None, created_at=now_iso(),
    )
    if existing is not None:
        if mode == "archive":  # 기존 일기를 보관본으로 옮긴다
            old = {k: getattr(existing, k) for k in Diary.model_fields}
            session.add(DiaryArchive(**old, archived_at=now_iso()))
        for k, v in fields.items():  # overwrite·archive 모두 오늘 칸은 새 일기로 바꾼다
            setattr(existing, k, v)
        row = existing
    else:
        row = Diary(**fields)
    session.add(row)
    session.commit()
    session.refresh(row)
    return diary_out(row)
