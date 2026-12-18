"""일기·매매 정리에 쓰는 도우미 함수.

- AI 에게 보낼 글(그날 채팅·매매·시장 데이터)을 만든다.
- AI 가 준 재료(JSON)를 다듬는다.
- 재료를 일기 본문(마크다운) 한 장으로 조립한다:
  시장 머리말 표 → 오늘 배운 것 → 매매 표·이유 → 내일 확인할 것
"""
import json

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


def trade_suggest_user_content(date: str, said: list[str]) -> str:
    """매매 초안 때 AI 에게 보낼 그날 사용자 말 목록(번호를 붙여 순서를 알 수 있게)."""
    lines = [f"[날짜] {date}", "", "[오늘 사용자가 채팅에서 한 말]"]
    for i, text in enumerate(said, 1):
        lines.append(f"{i}. {text if len(text) <= 1000 else text[:1000] + ' …(생략)'}")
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
        n = 0
        for m in chats:
            if m.role == "user":
                n += 1
                who = f"사용자(질문 {n})"  # 일기의 배운 것마다 어느 질문에서 나왔는지 적게 하려고 번호를 붙인다
            else:
                who = "조수"
            content = m.content if len(m.content) <= 2000 else m.content[:2000] + " …(생략)"
            lines.append(f"{who}: {content}")
    else:
        lines.append("(오늘 채팅 없음)")
    lines += ["", "[오늘 매매]"]
    lines += [trade_line(t) for t in trades] if trades else ["(오늘 매매 없음)"]
    return "\n".join(lines)


def _is_deep(item: dict) -> bool:
    """깊게 다룬 주제인지: 여러 질문(2개 이상)에 걸쳤거나, AI 가 importance 를 high 로 줬으면."""
    qs = item.get("questions")
    many = isinstance(qs, list) and len({str(q) for q in qs}) >= 2
    return many or str(item.get("importance") or "").strip().lower() == "high"


def clean_diary_parts(data: dict) -> tuple[list[dict], str | None, list[str]]:
    """AI 가 준 일기 재료를 다듬는다. 배운 것 최대 5개, 내일 할 것 최대 3개.

    중요도에 따른 길이는 서버가 정한다: 깊게 다룬 주제와 가볍게 스친 주제가 섞여 있으면,
    깊은 주제는 앞에 두고 질문마다 쓴 details 를 이어 why 로 만들고(details 가 없으면 why),
    가벼운 주제는 point 한 줄만 남긴다(why 를 비움).
    모두 같은 무리면 차이를 두지 않는다.
    """
    items = [it for it in data.get("learned") or [] if isinstance(it, dict) and str(it.get("point") or "").strip()]
    mixed = len({_is_deep(it) for it in items}) == 2
    items.sort(key=lambda it: not _is_deep(it))  # 깊게 다룬 것부터(같은 무리 안에서는 원래 순서)
    learned, rechecks = [], []
    for item in items:
        light = mixed and not _is_deep(item)
        details = item.get("details") if isinstance(item.get("details"), list) else []
        why = " ".join(str(x).strip() for x in details if str(x).strip()) or str(item.get("why") or "").strip()
        learned.append({"point": str(item["point"]).strip(), "why": "" if light else why})
        recheck = str(item.get("recheck") or "").strip()
        if recheck and recheck.lower() != "null" and not light:  # 내일 확인할 것은 깊게 다룬 주제에서만
            rechecks.append(recheck)
    tomorrow = rechecks or [str(x).strip() for x in (data.get("tomorrow") or []) if str(x).strip()]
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
