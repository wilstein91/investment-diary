"""일기·매매 정리에 쓰는 도우미 함수.

- AI 에게 보낼 글(그날 채팅·매매·시장 데이터)을 만든다.
- AI 가 준 재료(JSON)를 다듬는다.
- 재료를 일기 본문(마크다운) 한 장으로 조립한다:
  시장 머리말 표 → 오늘 배운 것 → 매매 표·이유 → 내일 확인할 것
"""
import json
import re

SIDE_KO = {"buy": "매수", "sell": "매도"}
SIDE_ALIASES = {"buy": "buy", "매수": "buy", "샀다": "buy", "sell": "sell", "매도": "sell", "팔았다": "sell"}


def _num(value):
    try:
        if value is None or value == "":
            return None
        if isinstance(value, str):
            value = value.replace(",", "").replace("원", "").strip()
        return float(value)
    except (TypeError, ValueError):
        return None


def fmt_number(value) -> str:
    """1234.5 → '1,234.5', 70000.0 → '70,000'."""
    if value is None:
        return "-"
    if float(value).is_integer():
        return f"{int(value):,}"
    return f"{value:,.2f}"


def fmt_pct(value) -> str:
    """전일 대비 %: 오르면 ▲ +0.53%, 내리면 ▼ -1.20%."""
    if value is None:
        return "-"
    if value > 0:
        return f"▲ +{value:.2f}%"
    if value < 0:
        return f"▼ {value:.2f}%"
    return "0.00%"


def clean_trades(raw) -> list[dict]:
    """AI 가 준 매매 목록을 규격 모양으로 다듬는다. 종목이 없거나 매수/매도를 모르면 버린다."""
    out = []
    for t in raw or []:
        if not isinstance(t, dict):
            continue
        ticker = str(t.get("ticker") or "").strip()
        side = SIDE_ALIASES.get(str(t.get("side") or "").strip().lower())
        if not ticker or side is None:
            continue
        reason = t.get("reason")
        out.append({
            "ticker": ticker, "side": side,
            "quantity": _num(t.get("quantity")), "price": _num(t.get("price")),
            "reason": str(reason).strip() if reason not in (None, "") else None,
        })
    return out


def missing_question_for(trades: list[dict]) -> str | None:
    """AI 가 되묻는 문장을 안 줬는데 빈 칸이 남았을 때 서버가 대신 만든다."""
    labels = {"quantity": "수량", "price": "가격", "reason": "이유"}
    parts = []
    for t in trades:
        empty = [labels[k] for k in ("quantity", "price", "reason") if t.get(k) in (None, "")]
        if empty:
            parts.append(f"{t['ticker']} {SIDE_KO[t['side']]}의 {'·'.join(empty)}")
    if not parts:
        return None
    return f"{', '.join(parts)}도 알려 주시겠어요?"


def trade_parse_user_content(text: str, previous: list[dict]) -> str:
    lines = []
    if previous:
        lines.append("[이전 표]")
        lines.append(json_dumps(previous))
        lines.append("")
    lines.append("[이번 말]")
    lines.append(text)
    return "\n".join(lines)


# 조수 답에서 질문 문장 찾기: 물음표로 끝나는 문장. 숫자 사이 점(4.2만원)은 문장 끝으로 보지 않고,
# 따옴표로 인용한 질문('물타기가 뭐야?'라는)처럼 물음표 바로 뒤에 글자가 이어지면 질문으로 보지 않는다.
QUESTION_RE = re.compile(r"(?:[^.!?？\n]|(?<=\d)\.(?=\d))*[?？](?![\'\"’”」』]?[가-힣A-Za-z0-9])")
SUGGEST_QUESTION_LIMIT = 150  # 미리 채우기에 넣는 조수 질문 한 문장의 최대 글자 수
# v16c(J 4차): 물음표 없이 부탁하는 말로 묻는 문장("…알려 주시면 정리해 둘게요.")도 질문으로 본다.
# 문장 나누기는 QUESTION_RE 와 같은 예외(숫자 사이 점, 인용한 질문 뒤 물음표)를 지킨다.
SENTENCE_RE = re.compile(r"(?:[^.!?？\n]|(?<=\d)\.(?=\d)|[?？](?=[\'\"’”」』]?[가-힣A-Za-z0-9]))+[.!?？]?")
REQUEST_RE = re.compile(r"(?:알려|말씀해|말해|얘기해|이야기해|들려)\s?주(?:시|세|실|셔)|여쭤|여쭈|궁금(?:합니다|해요|하네요|한데요)")


def last_question(answer: str) -> str | None:
    """조수 답에서 마지막 질문 문장 하나만 뽑는다(v16, J 2차). 질문이 없으면 None.

    물음표 문장이 있으면 그중 마지막을 쓰고, 없으면 부탁형으로 묻는 마지막 문장을 쓴다(v16c).
    """
    found = [" ".join(m.group(0).split()).strip(" *#>-_`") for m in QUESTION_RE.finditer(answer)]
    found = [q for q in found if len(q) > 1]
    if not found:
        found = [" ".join(m.group(0).split()).strip(" *#>-_`") for m in SENTENCE_RE.finditer(answer)
                 if REQUEST_RE.search(m.group(0))]
        found = [q for q in found if len(q) > 1]
    if not found:
        return None
    q = found[-1]
    return q if len(q) <= SUGGEST_QUESTION_LIMIT else "…" + q[-SUGGEST_QUESTION_LIMIT:]


def trade_suggest_user_content(date: str, chat: list[tuple[str, str]]) -> str:
    """매매 초안 때 AI 에게 보낼 그날 사용자 말 목록(번호를 붙여 순서를 알 수 있게).

    chat 은 그날 대화 (role, content) 목록. v16(J 2차): 조수 답 전체는 넣지 않고, 사용자 말 바로 앞
    조수 답의 마지막 질문 문장만 '[조수 질문]' 줄로 넣는다(되물음에 대한 "응 …" 답을 이유로 잇기 위해).
    """
    lines = [f"[날짜] {date}", "", "[오늘 사용자가 채팅에서 한 말]"]
    question, n = None, 0
    for role, text in chat:
        if role != "user":
            question = last_question(text)
            continue
        if question:
            lines.append(f"   [조수 질문] {question}")
            question = None
        n += 1
        lines.append(f"{n}. {text if len(text) <= 1000 else text[:1000] + ' …(생략)'}")
    return "\n".join(lines)


def json_dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def trade_line(t: dict) -> str:
    qty = f"{fmt_number(t.get('quantity'))}주" if t.get("quantity") is not None else "수량 미상"
    price = f"{fmt_number(t.get('price'))}원" if t.get("price") is not None else "가격 미상"
    reason = t.get("reason") or "이유 없음"
    return f"- {t['ticker']} {SIDE_KO.get(t['side'], t['side'])} {qty} @ {price} / 이유: {reason}"


def diary_user_content(date: str, chats: list, trades: list[dict], market: dict) -> str:
    """일기 생성 때 AI 에게 보낼 그날의 재료."""
    lines = [f"[날짜] {date}", "", "[시장 머리말]"]
    if market.get("items"):
        for it in market["items"]:
            lines.append(f"- {it['name']}: {fmt_number(it.get('value'))} {it.get('unit') or ''} ({fmt_pct(it.get('change_pct'))})")
    else:
        lines.append("(시장 데이터 없음)")
    lines += ["", "[오늘 채팅]"]
    if chats:
        for m in chats:
            who = "사용자" if m.role == "user" else "조수"
            content = m.content if len(m.content) <= 2000 else m.content[:2000] + " …(생략)"
            lines.append(f"{who}: {content}")
    else:
        lines.append("(오늘 채팅 없음)")
    lines += ["", "[오늘 매매]"]
    lines += [trade_line(t) for t in trades] if trades else ["(오늘 매매 없음)"]
    return "\n".join(lines)


def clean_diary_parts(data: dict) -> tuple[list[dict], str | None, list[str]]:
    """AI 가 준 일기 재료를 다듬는다. 배운 것 최대 5개, 내일 할 것 최대 3개."""
    learned = []
    for item in data.get("learned") or []:
        if isinstance(item, dict) and str(item.get("point") or "").strip():
            learned.append({"point": str(item["point"]).strip(), "why": str(item.get("why") or "").strip()})
    tomorrow = [str(x).strip() for x in (data.get("tomorrow") or []) if str(x).strip()]
    note = data.get("trade_note")
    note = str(note).strip() if note not in (None, "") else None
    return learned[:5], note, tomorrow[:3]


def build_body_markdown(date: str, market: dict, learned: list[dict], trades: list[dict],
                        trade_note: str | None, tomorrow: list[str]) -> str:
    """일기 한 장(마크다운)을 조립한다."""
    out = [f"# {date} 투자일기", "", "## 오늘의 시장"]
    if market.get("items"):
        out += ["| 지표 | 마감값 | 전일 대비 |", "|---|---:|---:|"]
        for it in market["items"]:
            unit = f" {it['unit']}" if it.get("unit") else ""
            out.append(f"| {it['name']} | {fmt_number(it.get('value'))}{unit} | {fmt_pct(it.get('change_pct'))} |")
        if market.get("as_of"):
            out.append(f"\n기준: {market['as_of']}")
    else:
        out.append(f"> {market.get('error') or '시장 데이터를 가져오지 못했어요'}")

    out += ["", "## 오늘 배운 것"]
    if learned:
        for i, item in enumerate(learned, 1):
            out.append(f"{i}. **{item['point']}**")
            if item.get("why"):
                out.append(f"   {item['why']}")
    else:
        out.append("오늘 채팅에서 정리할 만한 내용이 없었어요.")

    out += ["", "## 오늘의 매매"]
    if trades:
        out += ["| 종목 | 구분 | 수량 | 가격 | 이유 |", "|---|---|---:|---:|---|"]
        for t in trades:
            out.append(f"| {t['ticker']} | {SIDE_KO.get(t['side'], t['side'])} | {fmt_number(t.get('quantity'))} "
                       f"| {fmt_number(t.get('price'))} | {t.get('reason') or '-'} |")
        if trade_note:
            out += ["", trade_note]
    else:
        out.append("오늘은 매매가 없었어요.")
        if trade_note:
            out += ["", trade_note]

    out += ["", "## 내일 확인할 것"]
    out += [f"- [ ] {x}" for x in tomorrow] if tomorrow else ["- [ ] (없음)"]
    return "\n".join(out)
