"""엔드포인트 검사(가짜 AI 사용)."""
import json

import httpx
import pytest

from app import llm, market, observability, prompts

DAY = "2026-12-18"


class FailingProvider:
    """항상 실패하는 가짜 경로(예: OpenAI 오류 흉내)."""
    model = "fail"

    def __init__(self, name):
        self.name = name

    def available(self):
        return True

    def complete(self, *a, **k):
        raise RuntimeError("일부러 실패")


def use_providers(monkeypatch, *items):
    monkeypatch.setattr(llm, "providers", lambda: list(items))


# ---------- 기본 ----------

def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"ok": True, "version": "test"}


def test_bad_date_is_400(client):
    r = client.get("/api/chat", params={"date": "2026/12/18"})
    assert r.status_code == 400
    assert "YYYY-MM-DD" in r.json()["detail"]


# ---------- 채팅 ----------

def test_chat_saves_both_messages_without_langfuse(client):
    r = client.post("/api/chat", json={"date": DAY, "message": "PER이 뭐예요?"})
    assert r.status_code == 200
    body = r.json()
    assert body["user_message"]["role"] == "user"
    a = body["assistant_message"]
    assert a["role"] == "assistant" and a["provider"] == "fake"
    assert a["trace_id"] is None and a["feedback"] is None  # Langfuse 키 없음 → 기록 없이 정상
    msgs = client.get("/api/chat", params={"date": DAY}).json()
    assert msgs["date"] == DAY and [m["role"] for m in msgs["messages"]] == ["user", "assistant"]


def test_chat_default_date_is_today(client):
    from app.config import today_kst

    r = client.post("/api/chat", json={"message": "안녕"})
    assert r.json()["user_message"]["date"] == today_kst()


def test_chat_fallback_records_provider(client, monkeypatch):
    use_providers(monkeypatch, FailingProvider("openai"), llm.FakeProvider("claude-cli"))
    r = client.post("/api/chat", json={"date": DAY, "message": "ETF가 뭐예요?"})
    assert r.status_code == 200
    assert r.json()["assistant_message"]["provider"] == "claude-cli"


def test_call_reports_fallback_from(monkeypatch):
    use_providers(monkeypatch, FailingProvider("openai"), FailingProvider("claude-cli"), llm.FakeProvider("codex-cli"))
    result = llm.call("sys", [{"role": "user", "content": "질문"}], task="chat-turn")
    assert result.provider == "codex-cli"
    assert result.fallback_from == "openai,claude-cli"


def test_unavailable_openai_skips_to_next(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "")
    use_providers(monkeypatch, llm.OpenAIProvider(), llm.FakeProvider("claude-cli"))
    result = llm.call("sys", [{"role": "user", "content": "질문"}], task="chat-turn")
    assert result.provider == "claude-cli" and result.fallback_from == "openai"


def test_all_fail_is_503_and_nothing_saved(client, monkeypatch):
    use_providers(monkeypatch, FailingProvider("openai"), FailingProvider("claude-cli"), FailingProvider("codex-cli"))
    r = client.post("/api/chat", json={"date": DAY, "message": "질문"})
    assert r.status_code == 503
    assert "AI" in r.json()["detail"]
    assert client.get("/api/chat", params={"date": DAY}).json()["messages"] == []


def test_json_retry_once_on_same_provider(monkeypatch):
    class Flaky:
        name, model = "openai", "x"
        calls = 0

        def available(self):
            return True

        def complete(self, system, messages, json_mode, task):
            Flaky.calls += 1
            return ("JSON 아님" if Flaky.calls == 1 else '답: ```json\n{"trades": []}\n```'), None

    use_providers(monkeypatch, Flaky())
    result = llm.call("sys", [{"role": "user", "content": "x"}], task="trade-parse", json_mode=True)
    assert result.provider == "openai" and result.data == {"trades": []} and Flaky.calls == 2


# ---------- 피드백 ----------

def test_feedback_chat_and_missing(client):
    a = client.post("/api/chat", json={"date": DAY, "message": "질문"}).json()["assistant_message"]
    r = client.post("/api/feedback", json={"target": "chat", "target_id": a["id"], "value": 0, "comment": "너무 길어요"})
    assert r.status_code == 200 and r.json() == {"ok": True}
    m = client.get("/api/chat", params={"date": DAY}).json()["messages"][1]
    assert m["feedback"] == {"value": 0, "comment": "너무 길어요"}
    assert client.post("/api/feedback", json={"target": "chat", "target_id": 999, "value": 1}).status_code == 404
    assert client.post("/api/feedback", json={"target": "diary", "target_id": DAY, "value": 1}).status_code == 404


# ---------- 매매 ----------

def test_trade_parse_none(client):
    r = client.post("/api/trades/parse", json={"date": DAY, "text": "오늘은 매매 없어요"})
    assert r.status_code == 200
    assert r.json() == {"trades": [], "missing_question": None}


def test_trade_parse_with_question_and_previous(client):
    prev = [{"ticker": "카카오", "side": "sell", "quantity": 3, "price": 40000, "reason": "손절"}]
    r = client.post("/api/trades/parse", json={"date": DAY, "text": "삼성전자 10주 샀어요", "trades": prev})
    body = r.json()
    assert r.status_code == 200
    assert body["trades"][0]["ticker"] == "삼성전자" and body["trades"][0]["side"] == "buy"
    assert body["missing_question"]
    assert client.get("/api/trades", params={"date": DAY}).json()["trades"] == []  # parse 는 저장 안 함


def test_trades_put_replaces_day(client):
    first = [{"ticker": "삼성전자", "side": "buy", "quantity": 10, "price": 70000, "reason": "실적"}]
    client.put("/api/trades", json={"date": DAY, "trades": first})
    second = [{"ticker": "SK하이닉스", "side": "sell", "quantity": 2, "price": None, "reason": None}]
    r = client.put("/api/trades", json={"date": DAY, "trades": second})
    assert r.status_code == 200
    trades = client.get("/api/trades", params={"date": DAY}).json()["trades"]
    assert len(trades) == 1 and trades[0]["ticker"] == "SK하이닉스" and trades[0]["id"]


def test_trades_put_rejects_bad_side(client):
    r = client.put("/api/trades", json={"date": DAY, "trades": [{"ticker": "A", "side": "hold"}]})
    assert r.status_code == 422


def test_trade_suggest_from_chat(client, monkeypatch):
    # 대화가 없으면 AI 를 부르지 않고 빈 표
    use_providers(monkeypatch, FailingProvider("openai"))
    assert client.get("/api/trades/suggest", params={"date": DAY}).json() == {"trades": [], "missing_question": None}

    use_providers(monkeypatch, llm.FakeProvider())
    client.post("/api/chat", json={"date": DAY, "message": "PER이 뭐예요?"})
    r = client.get("/api/trades/suggest", params={"date": DAY})
    assert r.status_code == 200 and r.json() == {"trades": [], "missing_question": None}  # 매매 말이 없으면 빈 표

    client.post("/api/chat", json={"date": DAY, "message": "오늘 삼성전자 10주 샀어"})
    out = client.get("/api/trades/suggest", params={"date": DAY}).json()
    assert out["trades"] == [{"ticker": "삼성전자", "side": "buy", "quantity": 10.0, "price": None, "reason": None}]
    assert out["missing_question"] == "삼성전자 매수의 가격·이유도 알려 주시겠어요?"  # 빈 칸만 되묻기
    assert client.get("/api/trades", params={"date": DAY}).json()["trades"] == []  # 저장하지 않음


def test_trade_suggest_sends_only_user_messages(client, monkeypatch):
    seen = {}

    class Spy(llm.FakeProvider):
        def complete(self, system, messages, json_mode, task):
            if task == "trade-suggest":
                seen.update(system=system, content=messages[-1]["content"])
            return super().complete(system, messages, json_mode, task)

    use_providers(monkeypatch, Spy())
    client.post("/api/chat", json={"date": DAY, "message": "물타기가 뭐야?"})
    client.get("/api/trades/suggest", params={"date": DAY})
    assert seen["system"] == prompts.TRADE_SUGGEST_SYSTEM
    assert "1. 물타기가 뭐야?" in seen["content"] and "가짜 응답" not in seen["content"]


def test_trade_suggest_all_fail_is_503(client, monkeypatch):
    client.post("/api/chat", json={"date": DAY, "message": "오늘 삼성전자 샀어"})
    use_providers(monkeypatch, FailingProvider("openai"))
    assert client.get("/api/trades/suggest", params={"date": DAY}).status_code == 503


# ---------- 시장 데이터 ----------

def test_market_not_configured(client):
    r = client.get("/api/market", params={"date": DAY})
    assert r.json() == {"as_of": None, "items": [], "error": "시장 데이터를 가져오지 못했어요"}


def test_market_unreachable(monkeypatch):
    monkeypatch.setenv("MARKETLAB_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("MARKETLAB_DIARY_TOKEN", "x")
    out = market.fetch_market(DAY)
    assert out["items"] == [] and out["error"] == "시장 데이터를 가져오지 못했어요"


def test_market_converts_items(monkeypatch):
    monkeypatch.setenv("MARKETLAB_URL", "http://marketlab.test")
    monkeypatch.setenv("MARKETLAB_DIARY_TOKEN", "tok")
    seen = {}

    def fake_get(url, headers=None, params=None, timeout=None):
        seen.update(url=url, headers=headers)
        payload = {"as_of": "2026-12-18T16:00:00+09:00", "items": [
            {"id": "kospi", "name": "코스피", "symbol": "^KS11", "value": 2650.5, "previous_close": 2600,
             "change_pct": 1.94, "date": "2026-12-18", "unit": "pt"}]}
        return httpx.Response(200, json=payload, request=httpx.Request("GET", url))

    monkeypatch.setattr(market.httpx, "get", fake_get)
    out = market.fetch_market(DAY)
    assert seen["url"] == "http://marketlab.test/api/diary/market-snapshot"
    assert seen["headers"] == {"X-Diary-Token": "tok"}
    assert out["error"] is None and out["as_of"].startswith("2026-12-18")
    assert out["items"][0] == {"id": "kospi", "name": "코스피", "symbol": "^KS11", "value": 2650.5,
                               "change_pct": 1.94, "date": "2026-12-18", "unit": "pt"}


# ---------- 일기 ----------

def test_clean_diary_parts_length_by_importance():
    from app.diary import clean_diary_parts
    data = {"learned": [
        {"questions": [4], "point": "ETF는 여러 종목을 묶은 펀드다", "why": "가볍게 물어봤다."},
        {"questions": [1, 2, 3], "point": "PER만으로 싸다고 볼 수 없다", "why": "업종마다 PER 수준이 다르다."},
    ], "trade_note": None, "tomorrow": ["은행주 PBR 다시 보기"]}
    learned, note, tomorrow = clean_diary_parts(data)
    # 여러 질문에 걸친 주제가 앞에 오고 why 가 남는다. 한 번 스친 주제는 point 한 줄만
    assert learned == [{"point": "PER만으로 싸다고 볼 수 없다", "why": "업종마다 PER 수준이 다르다."},
                       {"point": "ETF는 여러 종목을 묶은 펀드다", "why": ""}]
    # 모든 주제가 한 번씩이면 차이를 두지 않는다
    flat = clean_diary_parts({"learned": [{"questions": [1], "point": "a", "why": "x"},
                                          {"questions": [2], "point": "b", "why": "y"}]})[0]
    assert [it["why"] for it in flat] == ["x", "y"]
    # 질문 하나짜리라도 AI 가 importance high 로 준 주제는 깊은 주제로 본다
    tagged = clean_diary_parts({"learned": [{"questions": [3], "importance": "low", "point": "c", "why": "z"},
                                            {"questions": [1], "importance": "high", "point": "a", "why": "x"}]})[0]
    assert tagged == [{"point": "a", "why": "x"}, {"point": "c", "why": ""}]
    # 내일 확인할 것은 깊게 다룬 주제의 recheck 만(가볍게 스친 주제의 recheck·따로 준 tomorrow 는 버림)
    rc = clean_diary_parts({"learned": [{"questions": [1, 2], "point": "a", "why": "x", "recheck": "PBR 다시 보기"},
                                        {"questions": [3], "point": "c", "why": "z", "recheck": "ETF 종류 알아보기"}],
                            "tomorrow": ["새 계획"]})[2]
    assert rc == ["PBR 다시 보기"]
    # 깊은 주제의 why 는 질문마다 쓴 details 를 이어 만든다
    dt = clean_diary_parts({"learned": [{"questions": [1, 2], "point": "a", "details": ["첫째다.", "둘째다."]},
                                        {"questions": [3], "point": "c", "details": ["가볍다."]}]})[0]
    assert dt == [{"point": "a", "why": "첫째다. 둘째다."}, {"point": "c", "why": ""}]


def test_diary_user_content_numbers_user_questions():
    from types import SimpleNamespace as M
    from app.diary import diary_user_content
    chats = [M(role="user", content="PER이 뭐야?"), M(role="assistant", content="주가÷주당순이익"),
             M(role="user", content="ETF는?")]
    text = diary_user_content(DAY, chats, [], {"items": []})
    assert "사용자(질문 1): PER이 뭐야?\n조수: 주가÷주당순이익\n사용자(질문 2): ETF는?" in text


def test_generate_needs_material(client):
    r = client.post(f"/api/diaries/{DAY}/generate", json={"mode": "new"})
    assert r.status_code == 400


def test_diary_flow_409_overwrite_archive(client):
    client.post("/api/chat", json={"date": DAY, "message": "PER이 뭐예요?"})
    client.put("/api/trades", json={"date": DAY, "trades": [
        {"ticker": "삼성전자", "side": "buy", "quantity": 10, "price": 70000, "reason": "실적"}]})

    r = client.post(f"/api/diaries/{DAY}/generate", json={"mode": "new"})
    assert r.status_code == 200
    d = r.json()
    assert d["date"] == DAY and d["provider"] == "fake" and d["version"] == "test"
    assert 3 <= len(d["learned"]) <= 5 and 1 <= len(d["tomorrow"]) <= 3
    assert d["trades"][0]["ticker"] == "삼성전자"
    assert d["market"]["error"] == "시장 데이터를 가져오지 못했어요"  # 시장 데이터 실패해도 일기는 만들어짐
    md = d["body_markdown"]
    order = [md.index(h) for h in ("## 오늘의 시장", "## 오늘 배운 것", "## 오늘의 매매", "## 내일 확인할 것")]
    assert order == sorted(order) and "시장 데이터를 가져오지 못했어요" in md

    # 같은 날 다시 new → 409
    r = client.post(f"/api/diaries/{DAY}/generate", json={"mode": "new"})
    assert r.status_code == 409 and r.json() == {"detail": "이 날의 일기가 이미 있어요.", "exists": True}

    # 피드백 후 overwrite → 피드백 초기화, 보관본 없음
    client.post("/api/feedback", json={"target": "diary", "target_id": DAY, "value": 1})
    assert client.get(f"/api/diaries/{DAY}").json()["feedback"] == {"value": 1, "comment": None}
    r = client.post(f"/api/diaries/{DAY}/generate", json={"mode": "overwrite"})
    assert r.status_code == 200 and r.json()["feedback"] is None
    assert client.get(f"/api/diaries/{DAY}/archives").json() == {"archives": []}

    # archive → 기존 것이 보관본으로
    old_created = client.get(f"/api/diaries/{DAY}").json()["created_at"]
    r = client.post(f"/api/diaries/{DAY}/generate", json={"mode": "archive"})
    assert r.status_code == 200
    archives = client.get(f"/api/diaries/{DAY}/archives").json()["archives"]
    assert len(archives) == 1 and archives[0]["created_at"] == old_created and archives[0]["date"] == DAY


def test_diary_list_calendar_and_404(client):
    for day in ("2026-12-01", "2026-12-18", "2026-11-30"):
        client.post("/api/chat", json={"date": day, "message": "질문"})
        assert client.post(f"/api/diaries/{day}/generate", json={"mode": "new"}).status_code == 200
    diaries = client.get("/api/diaries").json()["diaries"]
    assert [d["date"] for d in diaries] == ["2026-12-18", "2026-12-01", "2026-11-30"]
    assert diaries[0]["title"] == "가짜 배운 것 1"
    assert client.get("/api/calendar", params={"month": "2026-12"}).json() == {
        "month": "2026-12", "days": ["2026-12-01", "2026-12-18"]}
    assert client.get("/api/calendar", params={"month": "2026-13"}).status_code == 400
    assert client.get("/api/diaries/2026-12-02").status_code == 404


def test_generate_stores_market_snapshot(client, monkeypatch):
    snap = {"as_of": "2026-12-18", "items": [{"id": "kospi", "name": "코스피", "symbol": "^KS11", "value": 2650.0,
                                             "change_pct": -0.5, "date": "2026-12-18", "unit": None}], "error": None}
    monkeypatch.setattr("app.main.fetch_market", lambda d: snap)
    client.post("/api/chat", json={"date": DAY, "message": "질문"})
    d = client.post(f"/api/diaries/{DAY}/generate", json={"mode": "new"}).json()
    assert d["market"] == snap and "▼ -0.50%" in d["body_markdown"]
    # 나중에 시장 값이 바뀌어도 저장된 그날 값이 그대로 나온다
    monkeypatch.setattr("app.main.fetch_market", lambda d: {"as_of": None, "items": [], "error": "x"})
    assert client.get(f"/api/diaries/{DAY}").json()["market"] == snap


def test_diary_all_fail_is_503(client, monkeypatch):
    client.post("/api/chat", json={"date": DAY, "message": "질문"})
    use_providers(monkeypatch, FailingProvider("openai"))
    r = client.post(f"/api/diaries/{DAY}/generate", json={"mode": "new"})
    assert r.status_code == 503
    assert client.get(f"/api/diaries/{DAY}").status_code == 404


# ---------- Langfuse ----------

def test_langfuse_off_is_noop():
    observability.reset_client()
    assert observability.get_client() is None
    with observability.trace("chat-turn", DAY, {"q": 1}) as t:
        with t.generation("openai", "m", []) as g:
            g.end("out", {"input": 1})
        t.finish("out", "openai", None)
    assert t.trace_id is None
    observability.score_feedback("abc", 1, None)  # 아무 일도 안 일어나야 함
