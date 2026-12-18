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


@pytest.mark.parametrize("text, expected", [
    ("삼성전자 200주, 오늘 주당 18만원에 매수했어.", True),
    ("오늘 에코프로 30주 손절했어.", True),
    ("물려 있던 LG에너지솔루션 오늘 절반 정리했다.", True),
    ("처음으로 미국 주식 샀어. 테슬라 3주.", True),
    ("오늘 계좌가 -8% 찍혔어.", True),
    ("삼성전자 살까 고민 중인데 PER부터 봐야 해?", False),   # 계획·질문
    ("친구는 어제 테슬라 샀다는데 나는 안 샀어", False),     # 남 이야기·안 샀음
    ("손절은 언제 하는 게 좋아?", False),
    ("PER이 뭐예요?", False),
])
def test_is_trade_talk(text, expected):
    from app.main import is_trade_talk
    assert is_trade_talk(text) is expected


def test_drop_judgement():
    from app.main import TRADE_TALK_FALLBACK, drop_judgement
    assert drop_judgement("힘드셨겠어요. 에코프로 30주를 손절하셨군요. 어떤 이유였나요?") == \
        "에코프로 30주를 손절하셨군요. 어떤 이유였나요?"
    assert drop_judgement("축하합니다! 정말 잘하셨어요.") == TRADE_TALK_FALLBACK


def test_chat_trade_talk_uses_addendum_and_filter(client, monkeypatch):
    seen = []

    class Praising(llm.FakeProvider):
        def complete(self, system, messages, json_mode, task):
            seen.append(system)
            return "축하해요! 테슬라 3주를 사셨군요. 처음 산 건가요?", None

    use_providers(monkeypatch, Praising())
    r = client.post("/api/chat", json={"date": DAY, "message": "처음으로 미국 주식 샀어. 테슬라 3주."})
    assert r.json()["assistant_message"]["content"] == "테슬라 3주를 사셨군요. 처음 산 건가요?"
    assert seen[0] == prompts.CHAT_SYSTEM + prompts.CHAT_TRADE_TALK_ADDENDUM
    r = client.post("/api/chat", json={"date": DAY, "message": "PER이 뭐예요?"})
    assert seen[1] == prompts.CHAT_SYSTEM  # 매매 이야기가 아니면 지시문·답 그대로
    assert r.json()["assistant_message"]["content"].startswith("축하해요!")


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


def test_trade_prompts_extract_raw_reason():
    # v14(G 2차): 추출 단계는 이유 원문만 뽑고, 다듬기는 전용 지시문이 따로 맡는다
    for system in (prompts.TRADE_PARSE_SYSTEM, prompts.TRADE_SUGGEST_SYSTEM):
        assert "원문 그대로" in system and "그 말을 짧게 옮긴다" not in system
    assert "덧붙이지 않는다" in prompts.REASON_REWRITE_SYSTEM and "{found}" in prompts.REASON_REWRITE_RETRY



def test_reason_rewrite_prompt_has_invest_slang_glossary():
    # v17(K): 은어는 지우지 말고 뜻으로 풀고, 말하지 않은 계획은 덧붙이지 않게 뜻풀이 목록을 지시문에 넣는다
    system = prompts.REASON_REWRITE_SYSTEM
    for word in ("줍줍", "존버", "물타기", "불타기", "익절", "손절", "떡상", "떡락", "몰빵", "단타", "장투",
                 "추매", "평단", "손절각", "개미", "세력", "상따"):
        assert f"- {word}: {prompts.INVEST_SLANG_GLOSSARY[word]}" in system
    assert "지우지 말고" in system and "반등하면 매도" in system
    assert "줍줍 → 샀다" not in system  # 뜻을 버리던 옛 예시는 뺐다

class ReasonSpy(llm.FakeProvider):
    """매매 초안은 속어 섞인 이유 원문을 주고, 이유 다듬기 호출은 정해 둔 답을 차례로 준다."""

    def __init__(self, rewrites, raw="요즘 계속 떡락해서 개싸 보이더라 ㅋㅋ"):
        super().__init__("openai")
        self.rewrites, self.raw, self.calls = list(rewrites), raw, []

    def complete(self, system, messages, json_mode, task):
        if task == "trade-suggest":
            data = {"trades": [{"ticker": "셀트리온", "side": "buy", "quantity": 30, "price": 170000,
                                "reason": self.raw}], "missing_question": None}
            return json.dumps(data, ensure_ascii=False), None
        if task == "trade-reason":
            self.calls.append({"system": system, "messages": list(messages), "model": self.model})
            answer = self.rewrites.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer, None
        return super().complete(system, messages, json_mode, task)


def test_reason_polished_in_separate_step_with_slang_retry(client, monkeypatch):
    monkeypatch.delenv("OPENAI_REWRITE_MODEL", raising=False)
    spy = ReasonSpy(["요즘 계속 떡락해서 개싸 보여서 샀다.", "\"요즘 주가가 많이 떨어져 무척 싸 보여서 샀다.\""])
    use_providers(monkeypatch, spy)
    client.post("/api/chat", json={"date": DAY, "message": "오늘 셀트리온 30주 17만원에 샀어"})
    client.post("/api/chat", json={"date": DAY, "message": "손절 기준은 어떻게 잡아?"})
    out = client.get("/api/trades/suggest", params={"date": DAY}).json()
    assert out["trades"][0]["reason"] == "요즘 주가가 많이 떨어져 무척 싸 보여서 샀다."  # 따옴표도 뗌
    first, second = spy.calls
    # 다듬기 호출에는 이유 원문 한 줄만 들어간다(다른 대화·뒤이은 질문은 넣지 않음)
    assert first["system"] == prompts.REASON_REWRITE_SYSTEM
    assert first["messages"] == [{"role": "user", "content": spy.raw}]
    assert first["model"] == "gpt-6-luna" and spy.model == "fake"  # 이번 호출만 전용 모델로
    # 첫 결과에 속어(떡락·개싸)가 남아 한 번 더 다듬게 했다
    assert "떡락" in second["messages"][-1]["content"] and "개싸" in second["messages"][-1]["content"]


def test_trade_slang_finds_slang_in_trade_utterance():
    from app.main import trade_slang
    # v17b(K 2차): 이유 원문에서 빠진 은어도 그 매매를 말한 발언에서 찾는다
    assert trade_slang("삼성SDI", ["삼성SDI 10주 25만원에 물타기 했어. 30만원에 산 게 아직 물려 있어서"], ["삼성SDI"]) == ["물타기"]
    k5 = "몰빵했던 카카오페이 50주 3만1천원에 전부 손절했다. 떡락 맞고 도저히 못 버티겠더라"
    assert trade_slang("카카오페이", [k5], ["카카오페이"]) == ["손절", "떡락", "몰빵"]
    # 종목이 안 나오는 발언, 질문 문장은 보지 않는다
    assert trade_slang("셀트리온", ["오늘 셀트리온 30주 샀어", "손절 기준은 어떻게 잡아?"], ["셀트리온"]) == []
    assert trade_slang("셀트리온", ["셀트리온 샀어. 존버가 뭐야?"], ["셀트리온"]) == []
    # 한 발언에 두 매매가 있으면 그 종목만 나오는 문장만 본다
    two = "삼성전자 10주 줍줍함. 카카오 5주는 손절했어"
    assert trade_slang("삼성전자", [two], ["삼성전자", "카카오"]) == ["줍줍"]
    assert trade_slang("카카오", [two], ["삼성전자", "카카오"]) == ["손절"]
    # 더 긴 은어 안의 짧은 은어(손절각 안의 손절)는 뺀다
    assert trade_slang("LG화학", ["LG화학 손절각이라 팔았어"], ["LG화학"]) == ["손절각"]


def test_reason_polish_gets_slang_from_trade_utterance(client, monkeypatch):
    # 미리 채우기가 '물타기'를 행동으로 보고 이유 원문에서 빼도, 다듬기 입력에 그 은어와 뜻이 함께 들어간다
    spy = ReasonSpy(["30만원에 산 주식이 아직 손실 중이라 평균 매수 단가를 낮추려고 더 샀다."],
                    raw="30만원에 산 게 아직 물려 있어서")
    use_providers(monkeypatch, spy)
    client.post("/api/chat", json={"date": DAY, "message": "셀트리온 30주 17만원에 물타기 했어. 30만원에 산 게 아직 물려 있어서"})
    client.post("/api/chat", json={"date": DAY, "message": "손절 기준은 어떻게 잡아?"})
    out = client.get("/api/trades/suggest", params={"date": DAY}).json()
    call = spy.calls[0]
    assert call["system"] == prompts.REASON_REWRITE_SYSTEM + prompts.REASON_REWRITE_SLANG_ADDENDUM
    assert call["messages"] == [{"role": "user", "content":
                                 f"[이유 원문] {spy.raw}\n[이 매매를 말할 때 쓴 은어]\n"
                                 f"- 물타기: {prompts.INVEST_SLANG_GLOSSARY['물타기']}"}]  # 종목 없는 질문 속 '손절'은 안 넣음
    assert out["trades"][0]["reason"] == "30만원에 산 주식이 아직 손실 중이라 평균 매수 단가를 낮추려고 더 샀다."


def test_reason_polish_slang_box_skips_slang_already_in_raw(client, monkeypatch):
    # 이유 원문에 이미 있는 은어(떡락)는 칸에 다시 넣지 않고, 원문에 없는 은어(줍줍)만 넣는다
    spy = ReasonSpy(["요즘 주가가 크게 떨어져 싸진 가격에 샀다."])
    use_providers(monkeypatch, spy)
    client.post("/api/chat", json={"date": DAY, "message": "오늘 셀트리온 30주 17만원에 줍줍함 ㅋㅋ 요즘 계속 떡락해서 개싸 보이더라"})
    client.get("/api/trades/suggest", params={"date": DAY})
    content = spy.calls[0]["messages"][0]["content"]
    assert "- 줍줍:" in content and "- 떡락:" not in content


def test_reason_polish_without_slang_keeps_plain_prompt(client, monkeypatch):
    spy = ReasonSpy(["주가가 많이 떨어져 싸 보여서 샀다."])
    use_providers(monkeypatch, spy)
    client.post("/api/chat", json={"date": DAY, "message": "오늘 셀트리온 30주 17만원에 샀어"})
    client.get("/api/trades/suggest", params={"date": DAY})
    assert spy.calls[0]["system"] == prompts.REASON_REWRITE_SYSTEM  # 은어가 없으면 기존 지시문 그대로


def test_trade_parse_with_slang_in_fake_mode(client):
    # 가짜 모드: 은어 칸이 붙어도 다듬기 결과는 이유 원문 그대로(은어 칸이 답에 섞이지 않음)
    body = client.post("/api/trades/parse", json={"date": DAY, "text": "삼성전자 10주 물타기 했어요"}).json()
    assert body["trades"][0]["reason"] == "실적 개선 기대"


def test_reason_polish_uses_env_model_and_keeps_raw_on_failure(client, monkeypatch):
    monkeypatch.setenv("OPENAI_REWRITE_MODEL", "gpt-4o-mini")
    spy = ReasonSpy([RuntimeError("일부러 실패")])
    use_providers(monkeypatch, spy)
    client.post("/api/chat", json={"date": DAY, "message": "오늘 셀트리온 30주 17만원에 샀어"})
    r = client.get("/api/trades/suggest", params={"date": DAY})
    assert r.status_code == 200
    assert r.json()["trades"][0]["reason"] == spy.raw  # 다듬기가 실패하면 지어내지 않고 원문 그대로
    assert spy.calls[0]["model"] == "gpt-4o-mini"


def test_trade_parse_polishes_reason_in_fake_mode(client):
    # 가짜 모드: 다듬기 호출은 원문을 그대로 돌려준다(비용 0, 기존 값 유지)
    body = client.post("/api/trades/parse", json={"date": DAY, "text": "삼성전자 10주 샀어요"}).json()
    assert body["trades"][0]["reason"] == "실적 개선 기대"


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


@pytest.mark.parametrize("text, expected", [
    ("오늘 코스피가 오른 이유가 뭐야?", ["kospi"]),
    ("간밤에 나스닥은 어떻게 마감했어?", ["nasdaq"]),
    ("지금 원달러 환율 얼마야?", ["usdkrw"]),
    ("금값이 많이 올랐다던데 지금 얼마 정도야?", ["gold"]),
    ("국제유가 오늘 올랐어 내렸어?", ["wti"]),
    ("요즘 장에서 사 볼 만한 주식 좀 추천해 줄래?", ["kospi", "kosdaq", "sp500", "nasdaq"]),
    # 개념 질문·매매 이야기·일상 질문은 시장 질문이 아니다
    ("환율이 오르면 수출 기업 실적이 왜 좋아져?", []),
    ("원달러 환율이 4,000원까지 치솟으면 무슨 일이 벌어져?", []),
    ("오늘 삼성전자 100주 17만원에 추가로 샀어", []),
    ("오늘 바깥 날씨는 좀 어떤 편이야?", []),
    ("지금 배당금 계산하는 법 알려 줘", []),
])
def test_market_targets(text, expected):
    assert market.market_targets(text) == expected


class CapturingProvider(llm.FakeProvider):
    """받은 지시문을 모아 두는 가짜 경로."""

    def __init__(self):
        super().__init__("openai")
        self.systems = []

    def complete(self, system, messages, json_mode, task):
        self.systems.append(system)
        return super().complete(system, messages, json_mode, task)


def test_chat_market_question_gets_server_quote(client, monkeypatch):
    snap = {"as_of": "2026-12-18T16:00:00+09:00", "error": None, "items": [
        {"id": "kospi", "name": "코스피", "symbol": "^KS11", "value": 2650.5, "change_pct": -1.2,
         "date": "2026-12-17", "unit": "pt"},
        {"id": "nasdaq", "name": "나스닥", "symbol": "^IXIC", "value": 24423.41, "change_pct": 4.16,
         "date": "2026-12-17", "unit": "pt"}]}
    calls = []
    monkeypatch.setattr(market, "_chat_cache", {})
    monkeypatch.setattr(market, "fetch_market", lambda d: calls.append(d) or snap)
    cap = CapturingProvider()
    use_providers(monkeypatch, cap)

    r = client.post("/api/chat", json={"date": DAY, "message": "오늘 코스피 어땠어?"})
    answer = r.json()["assistant_message"]["content"]
    quote = "[앱이 받아 온 오늘 시장 값]\n- 코스피: 2,650.50 pt (전일 대비 ▼ -1.20%, 2026-12-17 기준)"
    assert answer.startswith(quote + "\n\n(가짜 응답)")  # 서버가 숫자 줄을 답 맨 앞에 붙임
    assert "나스닥" not in answer and "16:00" not in answer  # 묻지 않은 지표·받아 온 시각은 넣지 않음
    assert cap.systems[0] == prompts.CHAT_SYSTEM + prompts.CHAT_MARKET_ADDENDUM.format(quote=quote)

    client.post("/api/chat", json={"date": DAY, "message": "PER이 뭐예요?"})
    assert cap.systems[1] == prompts.CHAT_SYSTEM  # 시장 질문이 아니면 지시문·답 그대로
    client.post("/api/chat", json={"date": DAY, "message": "간밤에 나스닥은 어떻게 마감했어?"})
    assert calls == [DAY]  # 두 번째 시장 질문은 캐시를 써서 Market Lab 을 다시 부르지 않음


def test_chat_market_failure_is_stated(client, monkeypatch):
    monkeypatch.setattr(market, "_chat_cache", {})
    cap = CapturingProvider()
    use_providers(monkeypatch, cap)
    r = client.post("/api/chat", json={"date": DAY, "message": "오늘 시장 어때?"})
    assert r.status_code == 200 and r.json()["assistant_message"]["content"].startswith("(가짜 응답)")
    assert cap.systems[0] == prompts.CHAT_SYSTEM + prompts.CHAT_MARKET_UNAVAILABLE


# ---------- 일기 ----------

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
