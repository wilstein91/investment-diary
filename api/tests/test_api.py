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
    # 가짜 답은 사용자 질문을 따옴표로 인용할 뿐 조수 질문이 아니고, 뒤따르는 사용자 말도 없어서 넣지 않는다
    assert "1. 물타기가 뭐야?" in seen["content"] and "가짜 응답" not in seen["content"]
    assert "[조수 질문]" not in seen["content"]


def suggest_input_for(client, monkeypatch, turns):
    """(사용자 말, 조수 답) 순서의 하루 대화를 채팅으로 넣고, 미리 채우기가 AI 에 보낸 글을 돌려준다."""
    answers = iter(a for _, a in turns)
    seen = {}

    class Scripted(llm.FakeProvider):
        def complete(self, system, messages, json_mode, task):
            if task == "chat-turn":
                return next(answers), None
            if task == "trade-suggest":
                seen["content"] = messages[-1]["content"]
            return super().complete(system, messages, json_mode, task)

    use_providers(monkeypatch, Scripted())
    for said, _ in turns:
        client.post("/api/chat", json={"date": DAY, "message": said})
    out = client.get("/api/trades/suggest", params={"date": DAY}).json()
    return seen["content"].splitlines(), out


def test_trade_suggest_adds_only_last_assistant_question(client, monkeypatch):
    # v16(J 2차): 조수가 이유를 되물은 뒤 "응 …"으로 답한 경우 — 조수 답 중 마지막 질문 문장만 그 답 앞에 넣는다
    lines, _ = suggest_input_for(client, monkeypatch, [
        ("삼성전자 10주 18만원에 팔았어",
         "손절은 손실을 줄이는 방법이에요. 평균 단가는 어떻게 되나요?\n\n어떤 이유로 손절하셨나요?"),
        ("응 사자마자 내리니까 킹받아서", "그러셨군요. 다음엔 손절 기준을 정해 두면 좋아요."),
    ])
    assert lines[2:] == ["[오늘 사용자가 채팅에서 한 말]",
                         "1. 삼성전자 10주 18만원에 팔았어",
                         "   [조수 질문] 어떤 이유로 손절하셨나요?",
                         "2. 응 사자마자 내리니까 킹받아서"]  # 설명·앞 질문·마지막 답(뒤에 사용자 말 없음)은 빠짐


def test_trade_suggest_skips_assistant_answer_without_question(client, monkeypatch):
    # v15 새 실패 ①: 조수가 이유를 묻지 않고 팁만 준 경우 — 조수 줄 없이 v14 와 같은 모양
    lines, _ = suggest_input_for(client, monkeypatch, [
        ("카카오 30주 4만2천원에 팔았어", "손절 뒤에는 감정을 정리하는 게 중요해요. 4.2만원 근처 지지선도 참고해 보세요."),
        ("ㅇㅇ 사자마자 미끄러지니까 열받아서", "충분히 그럴 수 있어요."),
    ])
    assert lines[3:] == ["1. 카카오 30주 4만2천원에 팔았어", "2. ㅇㅇ 사자마자 미끄러지니까 열받아서"]


def test_trade_suggest_keeps_user_reason_after_lecture(client, monkeypatch):
    # v15 새 실패 ②: 첫 메시지에 이유까지 말했는데 조수가 훈계식으로 답한 경우 — 훈계 본문은 넣지 않는다
    lecture = "충동적인 매수는 위험해요. 분할 매수를 권해요. 예를 들어 현대차를 25만원에 10주 샀다면 평균 단가는 이렇게 됩니다."
    lines, _ = suggest_input_for(client, monkeypatch, [
        ("SK하이닉스 5주 샀어 실적 발표 보고 확신 들어서", lecture + " 다음엔 분할 매수도 고려해 보시겠어요?"),
        ("알겠어", "좋아요."),
    ])
    content = "\n".join(lines)
    assert "1. SK하이닉스 5주 샀어 실적 발표 보고 확신 들어서" in lines
    assert "현대차" not in content and "충동적인" not in content
    assert "   [조수 질문] 다음엔 분할 매수도 고려해 보시겠어요?" in lines


def test_trade_suggest_ignores_trade_words_in_assistant_question(client, monkeypatch):
    # 조수 질문에 '샀'이 있어도 매매를 만들지 않는다(가짜 모드는 [조수 질문] 줄을 보지 않는 것으로 흉내)
    lines, out = suggest_input_for(client, monkeypatch, [
        ("물타기가 뭐야", "평균 단가를 낮추는 방법이에요. 예를 들어 현대차를 10주 더 샀다면 어떻게 될까요?"),
        ("그렇구나", "네."),
    ])
    assert "   [조수 질문] 예를 들어 현대차를 10주 더 샀다면 어떻게 될까요?" in lines
    assert out == {"trades": [], "missing_question": None}


def test_last_question_picks_last_real_question():
    from app.diary import SUGGEST_QUESTION_LIMIT, last_question
    assert last_question("설명입니다. 수량은요? 어떤 이유로 **사셨나요?** 😊") == "어떤 이유로 **사셨나요?"
    assert last_question("4.2만원에 사셨나요?") == "4.2만원에 사셨나요?"  # 숫자 사이 점은 문장 끝이 아님
    assert last_question("'물타기가 뭐야?'에 대한 설명입니다.") is None  # 인용한 질문은 조수 질문이 아님
    assert last_question("질문이 없는 설명입니다.") is None
    long_q = "가" * (SUGGEST_QUESTION_LIMIT + 50) + "?"
    assert len(last_question(long_q)) == SUGGEST_QUESTION_LIMIT + 1  # 뒷부분(물음표 쪽)만 남김


def test_last_question_picks_request_without_question_mark():
    # v16c(J 4차): 물음표 없이 부탁하는 말로 이유를 묻는 문장도 조수 질문으로 잡는다
    from app.diary import last_question
    assert last_question("현대모비스를 4.2만원에 파셨네요. 왜 파셨는지 말씀해 주시면 기록해 둘게요.") \
        == "왜 파셨는지 말씀해 주시면 기록해 둘게요."  # 숫자 사이 점에서 문장을 끊지 않음
    assert last_question("매수하셨군요. 어떤 점을 보고 사셨는지 궁금합니다.") == "어떤 점을 보고 사셨는지 궁금합니다."
    assert last_question("좋은 선택이에요. 이유를 여쭤보고 싶어요!") == "이유를 여쭤보고 싶어요!"
    # 물음표 문장이 있으면 부탁형보다 마지막 물음표 문장이 먼저
    assert last_question("몇 주 사셨나요? 이유도 알려 주시면 좋아요.") == "몇 주 사셨나요?"
    # 묻거나 부탁하지 않는 일반 설명문은 잡지 않는다
    assert last_question("수익을 잃을까 불안해지기도 하죠. 마음을 적어 두시면 다음 매매 때 참고가 됩니다.") is None


def test_trade_suggest_request_style_question_line(client, monkeypatch):
    # v16c: 물음표 없는 부탁형 이유 요청도 [조수 질문] 줄로 사용자 답 바로 앞에 붙는다
    lines, _ = suggest_input_for(client, monkeypatch, [
        ("기아 5주 9만원에 팔았어", "기아 5주를 9만원에 파셨네요. 어떤 이유로 파셨는지 알려 주시면 함께 적어 둘게요."),
        ("응 목표가에 닿아서 마음이 편해지더라", "그러셨군요."),
    ])
    assert lines[3:] == ["1. 기아 5주 9만원에 팔았어",
                         "   [조수 질문] 어떤 이유로 파셨는지 알려 주시면 함께 적어 둘게요.",
                         "2. 응 목표가에 닿아서 마음이 편해지더라"]


def test_trade_suggest_prompt_links_reason_to_context():
    system = prompts.TRADE_SUGGEST_SYSTEM
    assert "조수 질문에서는 매매도 이유도 만들지 않는다" in system
    assert "조수의 말과 상관없이 버리지 않는다" in system
    assert "직전 매매와 이어 판단한다" in system


def test_trade_suggest_observation_answer_after_reason_question(client, monkeypatch):
    # v16b(J 3차): 이유를 물은 직후 원인 어미 없이 관찰만 답한 경우 — 질문 줄이 그 답 바로 앞에 붙고,
    # 지시문에는 '이유를 물은 직후의 관찰형 답도 이유'라는 규칙이 있다
    lines, _ = suggest_input_for(client, monkeypatch, [
        ("현대모비스 4주 23만원에 샀어", "현대모비스 4주를 23만원에 사셨네요. 왜 사셨는지 알려 주실래요?"),
        ("음 요새 자동차 부품 수출 기사가 자주 보이던데", "수출 기사를 보셨군요."),
    ])
    assert lines[3:] == ["1. 현대모비스 4주 23만원에 샀어",
                         "   [조수 질문] 왜 사셨는지 알려 주실래요?",
                         "2. 음 요새 자동차 부품 수출 기사가 자주 보이던데"]
    system = prompts.TRADE_SUGGEST_SYSTEM
    assert "관찰·소식·느낌만 말해도 그 매매의 이유로 보고" in system
    assert "조수가 이유를 묻지 않았을 때는 이 규칙을 쓰지 않고" in system


def test_trade_prompts_extract_raw_reason():
    # v14(G 2차): 추출 단계는 이유 원문만 뽑고, 다듬기는 전용 지시문이 따로 맡는다
    for system in (prompts.TRADE_PARSE_SYSTEM, prompts.TRADE_SUGGEST_SYSTEM):
        assert "원문 그대로" in system and "그 말을 짧게 옮긴다" not in system
    assert "덧붙이지 않는다" in prompts.REASON_REWRITE_SYSTEM and "{found}" in prompts.REASON_REWRITE_RETRY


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
