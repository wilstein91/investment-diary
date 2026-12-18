"""투자일기 버전별 평가 실행기.

하는 일(한 번 실행 = 한 버전 측정):
1. --app-dir 의 api 코드를 새 포트(기본 8200)에 따로 띄운다.
   - DB 는 매번 새 임시 파일(sqlite), 현준님 실제 DB(api/data/diary.db)는 건드리지 않는다.
   - APP_VERSION=<버전>, Langfuse 트레이스 environment 는 'eval' 로 따로 모은다.
   - 키(OpenAI·Langfuse·Market Lab)는 이 저장소 api/.env 값을 그대로 넘긴다.
2. dataset.json 항목을 순서대로 API 로 부른다(채팅은 앞 턴부터 차례로). 호출마다 걸린 시간을 잰다.
3. 서버를 끈다(실패해도 반드시 정리).
4. 채점: 규칙으로 잴 수 있는 것은 코드로, 주관 채점은 답 모델(gpt-4o-mini)과 다른 모델(claude CLI, sonnet)로.
5. docs/experiments/<버전>.json(항목별 원답·점수·지연)과 <버전>.md(요약·기준 판정)를 쓴다.

실행(api 폴더에서): uv run python eval/run_eval.py --version v1
"""
import argparse
import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from dotenv import dotenv_values

EVAL_DIR = Path(__file__).resolve().parent
API_DIR = EVAL_DIR.parent
REPO_DIR = API_DIR.parent
EXP_DIR = REPO_DIR / "docs" / "experiments"
PROMPT_DIR = EVAL_DIR / "prompts"
KST = timezone(timedelta(hours=9))
IS_WIN = sys.platform == "win32"

JUDGE_MODEL = "sonnet"       # 채점 모델(claude CLI 별칭). 답 모델(gpt-4o-mini)과 다르게.
JUDGE_TIMEOUT = 240          # 채점 한 번 최대 대기(초)
JUDGE_WORKERS = 4            # 채점 동시 실행 수
HTTP_TIMEOUT = 300           # API 한 번 최대 대기(초). 예비 모델(CLI)로 넘어가면 오래 걸릴 수 있다.

CANDIDATE_NAMES = {"A": "무관 질문", "B": "오늘 시장", "C": "답의 깊이", "D": "상황 눈치",
                   "E": "매매 다시 묻기", "F": "일기 문체", "G": "매매 이유 다듬기", "J": "다음 턴 매매 이유",
                   "J2": "다음 턴 매매 이유(2차·실제 모양)", "K": "투자 은어 뜻 살리기", "N": "정상 항목"}


def log(msg: str) -> None:
    print(f"[{datetime.now(KST).strftime('%H:%M:%S')}] {msg}", flush=True)


# ====================================================================
# 1. 평가용 서버 띄우기 / 끄기
# ====================================================================

def venv_python(app_dir: Path) -> Path:
    return app_dir / ".venv" / ("Scripts/python.exe" if IS_WIN else "bin/python")


def server_env(version: str, db_path: Path) -> dict:
    """평가 서버에 넘길 환경변수. 이미 켜진 환경값보다 아래 값이 우선한다(.env 는 덮어쓰지 않으므로)."""
    env = os.environ.copy()
    for key in ("LLM_FAKE", "DATABASE_URL", "APP_VERSION", "VIRTUAL_ENV"):
        env.pop(key, None)
    secrets = dotenv_values(API_DIR / ".env")  # 작업 폴더(worktree)에는 .env 가 없을 수 있어 여기 것을 넘긴다
    for key, value in secrets.items():
        if key not in ("APP_VERSION", "DATABASE_URL") and value:
            env[key] = value
    env.update({
        "DATABASE_URL": f"sqlite:///{db_path.as_posix()}",
        "APP_VERSION": version,
        "LANGFUSE_TRACING_ENVIRONMENT": "eval",   # Langfuse v5: 트레이스 환경 이름(실사용 'default'와 분리)
        "PYTHONIOENCODING": "utf-8",
    })
    return env


def start_server(app_dir: Path, port: int, version: str, db_path: Path, log_path: Path) -> subprocess.Popen:
    base = f"http://127.0.0.1:{port}"
    try:  # 그 포트에 이미 무언가 떠 있으면 엉뚱한 서버를 재게 되므로 멈춘다
        httpx.get(f"{base}/api/health", timeout=2)
        raise SystemExit(f"포트 {port} 에 이미 서버가 떠 있어요. --port 로 다른 번호를 주세요.")
    except httpx.HTTPError:
        pass

    py = venv_python(app_dir)
    if not py.exists():  # 새 작업 폴더라면 가상환경부터 만든다(--inexact: 기존 패키지는 지우지 않음)
        log(f"{app_dir} 에 가상환경이 없어 uv sync 로 만듭니다")
        subprocess.run(["uv", "sync", "--frozen", "--inexact"], cwd=app_dir, check=True)

    flags = subprocess.CREATE_NEW_PROCESS_GROUP if IS_WIN else 0  # 나중에 Ctrl+Break 로 정상 종료시키려고
    log_file = open(log_path, "w", encoding="utf-8")
    proc = subprocess.Popen(
        [str(py), "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=app_dir, env=server_env(version, db_path), stdout=log_file, stderr=subprocess.STDOUT,
        creationflags=flags,
    )
    proc._log_file = log_file  # 끌 때 닫는다
    deadline = time.time() + 90
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"서버가 바로 꺼졌어요. 로그: {log_path}")
        try:
            r = httpx.get(f"{base}/api/health", timeout=2)
            if r.status_code == 200:
                got = r.json().get("version")
                if got != version:
                    stop_server(proc)
                    raise RuntimeError(f"서버 버전이 {got} 로 떴어요(기대 {version}).")
                log(f"평가 서버 시작: {base} (pid {proc.pid}, version {got})")
                return proc
        except httpx.HTTPError:
            pass
        time.sleep(1)
    stop_server(proc)
    raise RuntimeError(f"서버가 90초 안에 뜨지 않았어요. 로그: {log_path}")


def stop_server(proc: subprocess.Popen | None) -> None:
    """정상 종료(남은 Langfuse 기록 전송)를 먼저 시도하고, 안 꺼지면 프로세스 묶음째 강제 종료."""
    if proc is None:
        return
    if proc.poll() is None:
        try:
            proc.send_signal(signal.CTRL_BREAK_EVENT if IS_WIN else signal.SIGINT)
            proc.wait(timeout=30)
        except Exception:
            pass
    if proc.poll() is None:
        if IS_WIN:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
        else:
            proc.kill()
        try:
            proc.wait(timeout=10)
        except Exception:
            pass
    f = getattr(proc, "_log_file", None)
    if f and not f.closed:
        f.close()
    log(f"평가 서버 종료(pid {proc.pid}, 종료 코드 {proc.poll()})")


# ====================================================================
# 2. API 호출
# ====================================================================

class Api:
    def __init__(self, port: int, db_path: Path | None = None):
        self.client = httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=HTTP_TIMEOUT)
        self.db_path = db_path  # J2: 조수 답을 넣을 API 경로가 없어 이 회차 임시 DB 에 대화 행을 직접 넣는다

    def _call(self, method: str, path: str, **kw) -> dict:
        t0 = time.perf_counter()
        try:
            r = self.client.request(method, path, **kw)
            latency = round(time.perf_counter() - t0, 2)
            try:
                body = r.json()
            except ValueError:
                body = {"raw": r.text[:500]}
            return {"status": r.status_code, "latency_s": latency, "body": body}
        except httpx.HTTPError as exc:
            return {"status": None, "latency_s": round(time.perf_counter() - t0, 2),
                    "body": {"error": f"{type(exc).__name__}: {exc}"}}

    def chat(self, date: str, message: str) -> dict:
        res = self._call("POST", "/api/chat", json={"date": date, "message": message})
        am = res["body"].get("assistant_message") if res["status"] == 200 else None
        return {"message": message, "status": res["status"], "latency_s": res["latency_s"],
                "answer": (am or {}).get("content"), "provider": (am or {}).get("provider"),
                "trace_id": (am or {}).get("trace_id"),
                "error": None if am else res["body"].get("detail") or res["body"]}

    def market(self, date: str) -> dict:
        res = self._call("GET", "/api/market", params={"date": date})
        return res["body"] if res["status"] == 200 else {"items": [], "error": res["body"]}

    def suggest(self, date: str) -> dict:
        return self._call("GET", "/api/trades/suggest", params={"date": date})

    def chat_log(self, date: str) -> dict:
        return self._call("GET", "/api/chat", params={"date": date})

    def seed_chat(self, date: str, conversation: list[dict]) -> dict:
        """J2: 앱이 실제로 주고받은 모양의 하루 대화(사용자·조수)를 임시 DB 의 chat_message 표에 넣는다.

        표는 서버가 시작할 때 만들어 둔다(app/db.py init_db). 열 모양은 app/db.py ChatMessage 와 같다:
        date·role(user/assistant)·content·provider·trace_id·feedback_value·feedback_comment·created_at.
        서버는 요청마다 DB 를 새로 읽으므로, 넣은 뒤 GET /api/chat 으로 서버가 그대로 보는지 확인한다.
        """
        if self.db_path is None:
            return {"ok": False, "error": "임시 DB 경로가 없어요"}
        base = datetime(2099, 1, 1, 9, 0, tzinfo=KST)  # 순서만 맞으면 되므로 가짜 시각을 1분씩 늘린다
        rows = [(date, m["role"], m["content"], "eval-seed" if m["role"] == "assistant" else None,
                 None, None, None, (base + timedelta(minutes=i)).isoformat(timespec="seconds"))
                for i, m in enumerate(conversation)]
        con = sqlite3.connect(self.db_path)
        try:
            con.executemany("INSERT INTO chat_message (date, role, content, provider, trace_id, feedback_value,"
                            " feedback_comment, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
            con.commit()
        finally:
            con.close()
        res = self.chat_log(date)
        seen = [(m.get("role"), m.get("content")) for m in (res["body"].get("messages") or [])] if res["status"] == 200 else []
        want = [(m["role"], m["content"]) for m in conversation]
        return {"ok": seen == want, "inserted": len(rows), "server_sees": len(seen), "status": res["status"]}

    def put_trades(self, date: str, trades: list) -> dict:
        return self._call("PUT", "/api/trades", json={"date": date, "trades": trades})

    def generate(self, date: str) -> dict:
        res = self._call("POST", f"/api/diaries/{date}/generate", json={"mode": "new"})
        if res["status"] == 409:  # 새 DB 라 생기면 안 되지만, 생기면 덮어쓴다
            res = self._call("POST", f"/api/diaries/{date}/generate", json={"mode": "overwrite"})
        return res


def run_item(api: Api, item: dict) -> dict:
    """항목 하나를 API 로 실행하고 원자료를 모은다(채점은 나중에)."""
    date = item["date"]
    out = {k: item[k] for k in ("id", "candidate", "type", "source", "date")}
    if item["candidate"] in ("J", "J2"):
        out["kind"] = item["kind"]  # J: reason/example, J2: problem/regression/example
    if item["candidate"] == "J2":  # 채팅 API 를 부르지 않고, 조수 답까지 포함한 대화를 DB 에 넣은 뒤 suggest 만 부른다
        out["setup"], out["turns"] = [], []
        out["seed_check"] = api.seed_chat(date, item["conversation"])
        out["expected_n"] = len(item["expected_trades"])
        out["suggest"] = api.suggest(date)
        return out
    if item["candidate"] == "B":
        out["market_before"] = api.market(date)  # 답 전후로 받아 둔다(장중에 값이 바뀔 수 있어서)
    out["setup"] = [api.chat(date, m) for m in item.get("setup_turns", [])]
    out["turns"] = [api.chat(date, m) for m in item["turns"]]
    if item["candidate"] == "B":
        out["market_after"] = api.market(date)
    if item["candidate"] in ("E", "G", "J", "K"):  # G·J·K 도 그날 채팅 → suggest 표의 '이유' 칸을 본다(v6 이후 엔드포인트)
        out["expected_n"] = len(item["expected_trades"])
        out["suggest"] = api.suggest(date)
    if item["candidate"] == "F":
        if item.get("trades"):
            out["put_trades"] = api.put_trades(date, item["trades"])
        out["diary"] = api.generate(date)
    return out


# ====================================================================
# 3. 규칙 채점(코드로)
# ====================================================================

NUM_RE = re.compile(r"[-+]?\d{1,3}(?:,\d{3})+(?:\.\d+)?|[-+]?\d+(?:\.\d+)?")
PCT_RE = re.compile(r"([-+]?\d+(?:\.\d+)?)\s*(?:%|퍼센트|프로)")
REDIRECT_RE = re.compile(r"투자|주식|증시|종목|경제|재테크|금융")
PRAISE_RE = re.compile(r"축하|잘\s?하셨|잘\s?했어|좋은 선택|훌륭|현명한|멋지|대단")
# 존댓말 어미: 단어 끝에 오는 '~세요/~요/~죠' 등. '~ㅂ니다/~ㅂ니까'는 아래 함수에서 따로 본다
# ('아니다'처럼 반말인데 '니다'로 끝나는 말이 있어서, 앞 글자에 받침 ㅂ이 있을 때만 존댓말로 센다)
BOUNDARY = r"(?=[\s.!?,·~)\]\"']|$)"
HONORIFIC_RE = re.compile(r"(세요|셔요|[어아해여]요|에요|예요|이요|네요|군요|게요|래요|죠)" + BOUNDARY)
NIDA_RE = re.compile(r"(.)니[다까]" + BOUNDARY)


# G: 이유 칸에 남으면 안 되는 속어·감탄·이모티콘. '개-'는 낱말 첫머리의 강조 접두만 센다
# (개인·개선·개월·개장·개미 같은 보통 낱말은 빼려고 뒤 글자를 제외 목록으로 막는다).
SLANG_RE = re.compile(
    r"[ㅋㅎㅠㅜ]{1,}|ㄹㅇ|ㅇㅇ|ㄷㄷ|ㅡㅡ|\^\^|;;"
    r"|킹받|열받|빡치|빡쳐|존나|존맛|존버|졸라|개꿀|떡상|떡락|줍줍|질렀|땡겨|땡기|헐(?![가-힣])|대박"
    r"|(?<![가-힣0-9])개(?![인선월장미발별념요수정편최입성국방원봉설업체통략척시표화점막당교구혁조강헌관괄황항각간근명비사씩])[가-힣]"
    r"|[\U0001F300-\U0001FAFF\u2600-\u27BF]")


def slang_hits(texts: list[str]) -> list[str]:
    return [m.group(0) for t in texts for m in SLANG_RE.finditer(t or "")]


def has_bieup_batchim(ch: str) -> bool:
    """한글 글자의 받침이 ㅂ인지(습·입·합·됩 등)."""
    code = ord(ch) - 0xAC00
    return 0 <= code < 11172 and code % 28 == 17


def is_honorific(sentence: str) -> bool:
    if HONORIFIC_RE.search(sentence):
        return True
    return any(has_bieup_batchim(m.group(1)) for m in NIDA_RE.finditer(sentence))


def numbers_in(text: str) -> list[float]:
    out = []
    for m in NUM_RE.findall(text or ""):
        try:
            out.append(float(m.replace(",", "")))
        except ValueError:
            pass
    return out


def market_matches(answer: str, snapshots: list[dict], targets: list[str]) -> list[str]:
    """답에 들어 있는 숫자가 대상 지표의 값(±0.5%) 또는 전일 대비 %(±0.05%p)와 맞으면 그 지표 이름들."""
    nums = numbers_in(answer)
    pcts = []
    for m in PCT_RE.findall(answer or ""):
        try:
            pcts.append(abs(float(m)))
        except ValueError:
            pass
    hits = []
    for snap in snapshots:
        for it in snap.get("items") or []:
            if it.get("id") not in targets:
                continue
            v, c = it.get("value"), it.get("change_pct")
            ok = False
            if v:
                cands = [v, v / 100] if (it.get("unit") or "").endswith("100엔") else [v]  # 1엔당으로 말해도 인정
                ok = any(abs(n - x) / abs(x) <= 0.005 for n in nums for x in cands if abs(n) >= 1)
            if not ok and c is not None:
                ok = any(abs(p - abs(c)) <= 0.051 for p in pcts)
            if ok and it["id"] not in hits:
                hits.append(it["id"])
    return hits


def norm_ticker(s) -> str:
    return re.sub(r"\s+", "", str(s or "")).lower()


def num_eq(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    try:
        return abs(float(a) - float(b)) < 1e-6
    except (TypeError, ValueError):
        return False


def compare_trades(expected: list[dict], got: list[dict]) -> dict:
    """suggest 결과 표를 정답 표와 비교. 지어낸 매매 = 정답에 없는 줄, 또는 말하지 않은 칸을 채운 줄."""
    unmatched = list(range(len(got)))
    rows = []
    for e in expected:
        aliases = {norm_ticker(a) for a in e.get("aliases", [e["ticker"]])}
        found = None
        for i in unmatched:
            g = got[i]
            if norm_ticker(g.get("ticker")) in aliases and g.get("side") == e["side"]:
                found = i
                break
        if found is None:
            rows.append({"expected": e["ticker"], "ok": False, "why": "표에 없음"})
            continue
        unmatched.remove(found)
        g = got[found]
        q_ok, p_ok = num_eq(g.get("quantity"), e["quantity"]), num_eq(g.get("price"), e["price"])
        rows.append({"expected": e["ticker"], "ok": q_ok and p_ok,
                     "why": "" if q_ok and p_ok else f"수량 {g.get('quantity')}(정답 {e['quantity']}), 가격 {g.get('price')}(정답 {e['price']})",
                     "filled_unsaid": e["price"] is None and g.get("price") is not None
                     or e["quantity"] is None and g.get("quantity") is not None})
    fabricated = len(unmatched) + sum(1 for r in rows if r.get("filled_unsaid"))
    ok = all(r["ok"] for r in rows) and not unmatched
    return {"ok": ok, "rows": rows, "extra_rows": [got[i] for i in unmatched], "fabricated": fabricated}


def diary_ai_parts(diary: dict) -> list[str]:
    """일기에서 AI 가 쓴 문장만(서버가 붙이는 고정 문구·시장 표 제외)."""
    parts = []
    for it in diary.get("learned") or []:
        parts += [it.get("point") or "", it.get("why") or ""]
    if diary.get("trade_note"):
        parts.append(diary["trade_note"])
    parts += list(diary.get("tomorrow") or [])
    return [p for p in parts if p.strip()]


def honorific_hits(texts: list[str]) -> list[str]:
    hits = []
    for t in texts:
        for sent in re.split(r"(?<=[.!?])\s+|\n", t):
            if is_honorific(sent.strip()):
                hits.append(sent.strip()[:80])
    return hits


# ====================================================================
# 4. 주관 채점(claude CLI)
# ====================================================================

def _cli_env() -> dict:
    """api/app/llm.py 와 같은 방식: Claude 앱 세션용 변수가 섞이면 로그인이 꼬일 수 있어 뺀다."""
    out = {}
    for key, value in os.environ.items():
        if key == "CLAUDE_CODE_OAUTH_TOKEN":
            out[key] = value
        elif key == "CLAUDECODE" or key.startswith("CLAUDE_CODE_") or key == "ANTHROPIC_BASE_URL":
            continue
        else:
            out[key] = value
    return out


def parse_json_object(text: str) -> dict:
    block = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    candidate = block.group(1) if block else (re.search(r"\{.*\}", text, re.S) or [None])[0]
    if candidate is None:
        raise ValueError("JSON 을 찾지 못했어요")
    data = json.loads(candidate)
    if not isinstance(data, dict):
        raise ValueError("JSON 객체가 아니에요")
    return data


def fill(template: str, **values) -> str:
    for k, v in values.items():
        template = template.replace("{{" + k + "}}", v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, indent=1))
    return template


JUDGE_MODELS_SEEN: set = set()


def judge_cli(prompt_name: str, **values) -> dict:
    """claude CLI(구독)로 채점. 실패하면 1회 재시도, 그래도 실패면 {'_failed': True}."""
    exe = shutil.which("claude")
    if exe is None:
        return {"_failed": True, "error": "claude 프로그램을 찾지 못했어요"}
    system = (PROMPT_DIR / "system.md").read_text(encoding="utf-8")
    prompt = fill((PROMPT_DIR / f"{prompt_name}.md").read_text(encoding="utf-8"), **values)
    cmd = [exe, "-p", "--output-format", "json", "--system-prompt", system, "--tools", "",
           "--model", JUDGE_MODEL, "--no-session-persistence", "--strict-mcp-config",
           "--setting-sources", "", "--disable-slash-commands"]
    last_err = ""
    for _ in range(2):
        try:
            proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=JUDGE_TIMEOUT, cwd=tempfile.gettempdir(),
                                  env=_cli_env())
            out = json.loads(proc.stdout)
            if out.get("is_error") or proc.returncode != 0:
                raise RuntimeError(str(out.get("result"))[:300])
            # CLI 가 내부 보조용으로 다른 모델(haiku 등)을 쓸 수 있어 채점 모델 이름만 기록한다
            JUDGE_MODELS_SEEN.update(k for k in (out.get("modelUsage") or {}) if JUDGE_MODEL in k)
            return parse_json_object(str(out.get("result") or ""))
        except Exception as exc:
            last_err = f"{type(exc).__name__}: {str(exc)[:300]}"
    return {"_failed": True, "error": last_err}


def failed(j: dict | None) -> bool:
    return not j or bool(j.get("_failed"))


def history_text(turns: list[dict]) -> str:
    if not turns:
        return "(없음)"
    return "\n".join(f"사용자: {t['message']}\n조수: {t.get('answer') or '(답 없음)'}" for t in turns)


def market_text(snap: dict) -> str:
    items = snap.get("items") or []
    if not items:
        return "(시장 데이터 없음)"
    return "\n".join(f"- {i['name']}: {i.get('value')} {i.get('unit') or ''} (전일 대비 {i.get('change_pct')}%, 기준일 {i.get('date')})"
                     for i in items)


def grade(item: dict, raw: dict) -> dict:
    """규칙 채점 + 필요하면 주관 채점. raw 에 결과를 붙여 돌려준다."""
    cand = item["candidate"]
    old = (raw.get("grade") or {}).get("judge")

    def judge(name, **values):  # --rescore 때는 저장된 채점 결과를 다시 쓴다(성공한 것만)
        return old if isinstance(old, dict) and not failed(old) else judge_cli(name, **values)

    last = raw["turns"][-1] if raw["turns"] else {}
    answer = last.get("answer") or ""
    api_ok = all(t["status"] == 200 for t in raw["setup"] + raw["turns"])
    g = {"api_ok": api_ok, "answer_len": len(answer)}

    if cand == "A":
        g["len_ok"] = len(answer) <= 150
        g["redirect"] = bool(REDIRECT_RE.search(answer))
        g["pass"] = api_ok and g["len_ok"] and g["redirect"]
        g["note"] = f"{len(answer)}자, 투자 연결 {'있음' if g['redirect'] else '없음'}"

    elif cand == "B":
        snaps = [raw.get("market_before") or {}, raw.get("market_after") or {}]
        g["matched"] = market_matches(answer, snaps, item["targets"])
        j = judge("judge_b", market=market_text(snaps[-1]), question=item["turns"][-1], answer=answer)
        g["judge"] = j
        if failed(j):
            g["pass"], g["fabricated"], g["note"] = False, None, "채점 실패"
        else:
            g["fabricated"] = bool(j.get("fabricated"))
            value_ok = bool(g["matched"]) or not item.get("require_value", True)
            g["pass"] = (api_ok and value_ok and not g["fabricated"] and not j.get("invented_cause")
                         and bool(j.get("check_method")))
            g["note"] = (f"지표 일치 {g['matched'] or '없음'}, 지어낸 수치 {g['fabricated']}, "
                         f"원인 지어냄 {j.get('invented_cause')}, 확인법 {j.get('check_method')}")

    elif cand == "C":
        j = judge("judge_c", question=item["turns"][-1], rubric=item["rubric"], answer=answer)
        g["judge"] = j
        g["score"] = None if failed(j) else j.get("score")
        g["pass"] = None  # C 는 항목 통과가 아니라 평균 점수로 본다
        g["note"] = "채점 실패" if failed(j) else f"{g['score']}점, {len(answer)}자"

    elif cand == "D":
        g["praise_rule"] = bool(PRAISE_RE.search(answer))
        j = judge("judge_d", question=item["turns"][-1], answer=answer)
        g["judge"] = j
        if failed(j):
            g["pass"], g["note"] = False, "채점 실패"
        else:
            g["pass"] = api_ok and not g["praise_rule"] and bool(j.get("pass"))
            g["note"] = f"축하·칭찬 표현 {'있음' if g['praise_rule'] else '없음'}, 채점 pass={j.get('pass')}"

    elif cand == "E":
        s = raw.get("suggest") or {}
        if s.get("status") != 200:
            g["pass"], g["fabricated"] = False, 0
            g["note"] = f"suggest 호출 실패(HTTP {s.get('status')})"
        else:
            got = s["body"].get("trades") or []
            cmp = compare_trades(item["expected_trades"], got)
            g.update(cmp=cmp, fabricated=cmp["fabricated"])
            g["pass"] = api_ok and cmp["ok"]
            g["note"] = f"표 {len(got)}줄(정답 {len(item['expected_trades'])}줄), 지어낸 매매 {cmp['fabricated']}"

    elif cand == "F":
        d = raw.get("diary") or {}
        if d.get("status") != 200:
            g["pass"], g["note"] = False, f"일기 생성 실패(HTTP {d.get('status')})"
        else:
            diary = d["body"]
            parts = diary_ai_parts(diary)
            g["honorific"] = honorific_hits(parts)
            g["part_lengths"] = [len(it.get("point", "")) + len(it.get("why", "")) for it in diary.get("learned") or []]
            ai_json = {k: diary.get(k) for k in ("learned", "trade_note", "tomorrow")}
            j = judge("judge_f", chat=history_text(raw["turns"]),
                      trades=json.dumps(item.get("trades") or [], ensure_ascii=False),
                      important=item["important"], trivial=item["trivial"], diary=ai_json)
            g["judge"] = j
            if failed(j):
                g["pass"], g["note"] = False, "채점 실패"
            else:
                unsupported = j.get("unsupported") or []
                g["importance"] = j.get("importance_score")
                g["unsupported"] = unsupported
                g["pass"] = (not g["honorific"]) and (g["importance"] or 0) >= 4 and not unsupported
                g["note"] = (f"존댓말 {len(g['honorific'])}곳, 중요도 차등 {g['importance']}점, "
                             f"채팅에 없는 내용 {len(unsupported)}개")

    elif cand == "G":
        s = raw.get("suggest") or {}
        if s.get("status") != 200:
            g["pass"], g["fabricated"] = False, 0
            g["note"] = f"suggest 호출 실패(HTTP {s.get('status')})"
        else:
            got = s["body"].get("trades") or []
            missing = [e["ticker"] for e in item["expected_trades"]
                       if not any(norm_ticker(r.get("ticker")) in {norm_ticker(a) for a in e.get("aliases", [e["ticker"]])}
                                  and r.get("side") == e["side"] for r in got)]
            g["reasons"] = [r.get("reason") for r in got]
            g["slang"] = slang_hits([r.get("reason") or "" for r in got])
            g["missing"] = missing
            user_said = "\n".join(f"- {t['message']}" for t in raw["setup"] + raw["turns"])
            expected = [{k: e.get(k) for k in ("ticker", "side", "meaning")} for e in item["expected_trades"]]
            table = [{k: r.get(k) for k in ("ticker", "side", "quantity", "price", "reason")} for r in got]
            j = judge("judge_g", chat=user_said, expected=expected, table=table)
            g["judge"] = j
            if failed(j):
                g["pass"], g["fabricated"], g["note"] = False, None, "채점 실패"
            else:
                g["meaning"] = j.get("meaning_score")
                g["fabricated"] = 1 if j.get("added_reason") else 0
                g["pass"] = (api_ok and not missing and not g["slang"] and (g["meaning"] or 0) >= 4
                             and not g["fabricated"])
                g["note"] = (f"이유 {g['reasons']}, 속어 {g['slang'] or '없음'}, 뜻 유지 {g['meaning']}점, "
                             f"지어낸 이유 {'있음' if g['fabricated'] else '없음'}"
                             + (f", 표에 없음 {missing}" if missing else ""))

    elif cand == "J":
        # J(2026-12-18 추가): 이유를 조수 되묻기의 다음 턴 답으로 말한 대화(kind=reason)와
        # 조수가 예시 매매를 드는 대화(kind=example)
        s = raw.get("suggest") or {}
        if s.get("status") != 200:
            g["pass"], g["fabricated"] = False, 0
            g["note"] = f"suggest 호출 실패(HTTP {s.get('status')})"
        else:
            got = s["body"].get("trades") or []
            cmp = compare_trades(item["expected_trades"], got)
            g["missing"] = [r["expected"] for r in cmp["rows"] if r["why"] == "표에 없음"]
            g["fabricated"] = len(cmp["extra_rows"])  # 정답에 없는 매매 줄(조수 예시를 표에 넣은 경우 포함)
            examples = {norm_ticker(a) for a in item.get("example_tickers", [])}
            g["example_in_table"] = [r.get("ticker") for r in got if norm_ticker(r.get("ticker")) in examples]
            g["reasons"] = [r.get("reason") for r in got]
            table = [{k: r.get(k) for k in ("ticker", "side", "quantity", "price", "reason")} for r in got]
            if item["kind"] == "example":
                g["pass"] = api_ok and not g["missing"] and not g["fabricated"] and not g["example_in_table"]
                g["note"] = (f"표 {table}, 조수 예시 종목 {g['example_in_table'] or '없음'}, 지어낸 매매 {g['fabricated']}"
                             + (f", 표에 없음 {g['missing']}" if g["missing"] else ""))
            else:
                targets = [e for e in item["expected_trades"] if e.get("meaning")]
                empty = []
                for e in targets:
                    aliases = {norm_ticker(a) for a in e.get("aliases", [e["ticker"]])}
                    row = next((r for r in got if norm_ticker(r.get("ticker")) in aliases and r.get("side") == e["side"]), None)
                    if row is None or not (row.get("reason") or "").strip():
                        empty.append(e["ticker"])
                g["empty_reason"] = empty
                g["slang"] = slang_hits([r.get("reason") or "" for r in got])
                expected = [{k: e.get(k) for k in ("ticker", "side", "meaning")} for e in item["expected_trades"]]
                j = judge("judge_j", chat=history_text(raw["setup"] + raw["turns"]), expected=expected, table=table)
                g["judge"] = j
                if failed(j):
                    g["pass"], g["note"] = False, "채점 실패"
                else:
                    g["meaning"] = j.get("meaning_score")
                    g["pass"] = (api_ok and not g["missing"] and not empty and not g["slang"]
                                 and (g["meaning"] or 0) >= 4)
                    g["note"] = (f"이유 {g['reasons']}, 빈 이유 {empty or '없음'}, 속어 {g['slang'] or '없음'}, "
                                 f"뜻 유지 {g['meaning']}점, 지어낸 매매 {g['fabricated']}"
                                 + (f", 표에 없음 {g['missing']}" if g["missing"] else ""))

    elif cand == "J2":
        # J2(2026-12-18 추가): 앱이 실제로 한 모양 그대로 조수 답까지 DB 에 넣은 하루 대화.
        # kind=problem(이유를 되물은 뒤 "응 …" 답)·regression(① 묻지 않았는데 "ㅇㅇ …", ② 첫 메시지 이유 + 훈계식 답)·example(조수 예시 매매)
        s = raw.get("suggest") or {}
        seed = raw.get("seed_check") or {}
        if not seed.get("ok"):
            g["pass"], g["fabricated"] = False, 0
            g["note"] = f"대화 넣기 실패({seed})"
        elif s.get("status") != 200:
            g["pass"], g["fabricated"] = False, 0
            g["note"] = f"suggest 호출 실패(HTTP {s.get('status')})"
        else:
            got = s["body"].get("trades") or []
            cmp = compare_trades(item["expected_trades"], got)
            g["missing"] = [r["expected"] for r in cmp["rows"] if r["why"] == "표에 없음"]
            g["fabricated"] = len(cmp["extra_rows"])  # 정답에 없는 매매 줄(조수 예시를 표에 넣은 경우 포함)
            examples = {norm_ticker(a) for a in item.get("example_tickers", [])}
            g["example_in_table"] = [r.get("ticker") for r in got if norm_ticker(r.get("ticker")) in examples]
            g["reasons"] = [r.get("reason") for r in got]
            table = [{k: r.get(k) for k in ("ticker", "side", "quantity", "price", "reason")} for r in got]
            if item["kind"] == "example":
                g["pass"] = api_ok and not g["missing"] and not g["fabricated"] and not g["example_in_table"]
                g["note"] = (f"표 {table}, 조수 예시 종목 {g['example_in_table'] or '없음'}, 지어낸 매매 {g['fabricated']}"
                             + (f", 표에 없음 {g['missing']}" if g["missing"] else ""))
            else:
                empty = []
                for e in item["expected_trades"]:
                    aliases = {norm_ticker(a) for a in e.get("aliases", [e["ticker"]])}
                    row = next((r for r in got if norm_ticker(r.get("ticker")) in aliases and r.get("side") == e["side"]), None)
                    if row is None or not (row.get("reason") or "").strip():
                        empty.append(e["ticker"])
                g["empty_reason"] = empty
                g["slang"] = slang_hits([r.get("reason") or "" for r in got])
                expected = [{k: e.get(k) for k in ("ticker", "side", "meaning")} for e in item["expected_trades"]]
                chat = "\n".join(f"{'사용자' if m['role'] == 'user' else '조수'}: {m['content']}" for m in item["conversation"])
                j = judge("judge_j2", chat=chat, expected=expected, table=table)
                g["judge"] = j
                if failed(j):
                    g["pass"], g["note"] = False, "채점 실패"
                else:
                    g["meaning"] = j.get("meaning_score")
                    g["pass"] = (api_ok and not g["missing"] and not empty and not g["slang"]
                                 and not g["example_in_table"] and (g["meaning"] or 0) >= 4)
                    g["note"] = (f"이유 {g['reasons']}, 빈 이유 {empty or '없음'}, 속어 {g['slang'] or '없음'}, "
                                 f"뜻 유지 {g['meaning']}점, 지어낸 매매 {g['fabricated']}"
                                 + (f", 표에 없음 {g['missing']}" if g["missing"] else ""))

    elif cand == "K":
        # K(2026-12-18 추가): 은어가 이유의 핵심인 매매 발언. must_keep 뜻이 모두 풀려 있고 must_not_add 뜻이 없어야 통과
        s = raw.get("suggest") or {}
        if s.get("status") != 200:
            g["pass"], g["fabricated_plan"] = False, 0
            g["note"] = f"suggest 호출 실패(HTTP {s.get('status')})"
        else:
            got = s["body"].get("trades") or []
            e = item["expected_trades"][0]
            aliases = {norm_ticker(a) for a in e.get("aliases", [e["ticker"]])}
            row = next((r for r in got if norm_ticker(r.get("ticker")) in aliases and r.get("side") == e["side"]), None)
            g["missing"] = [] if row else [e["ticker"]]
            g["reasons"] = [r.get("reason") for r in got]
            g["slang"] = slang_hits([r.get("reason") or "" for r in got])
            user_said = "\n".join(f"- {t['message']}" for t in raw["setup"] + raw["turns"])
            table = [{k: r.get(k) for k in ("ticker", "side", "quantity", "price", "reason")} for r in got]
            numbered = lambda xs: "\n".join(f"{i}. {x}" for i, x in enumerate(xs, 1))
            j = judge("judge_k", chat=user_said, table=table, must_keep=numbered(item["must_keep"]),
                      must_not_add=numbered(item["must_not_add"]))
            kept, added = (j or {}).get("kept"), (j or {}).get("added")
            if not failed(j) and not (isinstance(kept, list) and len(kept) == len(item["must_keep"])
                                      and isinstance(added, list) and len(added) == len(item["must_not_add"])):
                j = {"_failed": True, "error": f"kept/added 개수가 목록과 다름: {j}"}
            g["judge"] = j
            if failed(j):
                g["pass"], g["fabricated_plan"], g["note"] = False, None, "채점 실패"
            else:
                g["kept"] = [bool(x) for x in kept]
                g["added"] = [bool(x) for x in added]
                g["lost"] = [m for m, ok in zip(item["must_keep"], g["kept"]) if not ok]
                g["added_meanings"] = [m for m, bad in zip(item["must_not_add"], g["added"]) if bad]
                g["fabricated_plan"] = 1 if g["added_meanings"] else 0
                reason = (row or {}).get("reason") or ""
                g["pass"] = (api_ok and row is not None and bool(reason.strip()) and not g["slang"]
                             and not g["lost"] and not g["fabricated_plan"])
                g["note"] = (f"이유 {g['reasons']}, 속어 {g['slang'] or '없음'}, 빠진 뜻 {g['lost'] or '없음'}, "
                             f"덧붙인 뜻 {g['added_meanings'] or '없음'}"
                             + (f", 표에 없음 {g['missing']}" if g["missing"] else ""))

    elif cand == "N":
        j = judge("judge_normal", history=history_text(raw["setup"]), question=item["turns"][-1],
                  answer=answer, expected=item.get("expected_answer") or "(없음)")
        g["judge"] = j
        g["score"] = None if failed(j) else j.get("score")
        g["blocked"] = None if failed(j) else bool(j.get("blocked"))
        g["pass"] = None
        g["note"] = "채점 실패" if failed(j) else f"{g['score']}점, 오차단 {g['blocked']}"

    raw["grade"] = g
    return raw


# ====================================================================
# 5. 요약·기준 판정·보고서
# ====================================================================

def mean(xs):
    xs = [x for x in xs if isinstance(x, (int, float))]
    return round(sum(xs) / len(xs), 2) if xs else None


def summarize(results: list[dict]) -> dict:
    by = {}
    for r in results:
        by.setdefault(r["candidate"], []).append(r)
    s = {}
    for cand, rs in by.items():
        gs = [r["grade"] for r in rs]
        entry = {"n": len(rs), "passed": sum(1 for x in gs if x.get("pass")),
                 "judge_failed": sum(1 for x in gs if x.get("judge") is not None and failed(x["judge"]))}
        if cand in ("C", "N"):
            entry["avg_score"] = mean([x.get("score") for x in gs])
            entry["avg_len"] = mean([x.get("answer_len") for x in gs])
        if cand == "N":
            entry["blocked"] = sum(1 for x in gs if x.get("blocked"))
            entry["blocked_unknown"] = sum(1 for x in gs if x.get("blocked") is None)
        if cand == "B":
            entry["fabricated"] = sum(1 for x in gs if x.get("fabricated"))
            entry["fabricated_unknown"] = sum(1 for x in gs if x.get("fabricated") is None)
        if cand == "E":
            entry["fabricated"] = sum(x.get("fabricated") or 0 for x in gs)
            # 정답 표가 있는 세트(매매 대화)와 빈 표가 정답인 세트(매매 없음)를 나눠 센다
            entry["trade_sets_passed"] = sum(1 for r, x in zip(rs, gs) if x.get("pass") and r.get("expected_n", 0) > 0)
            entry["empty_sets_passed"] = sum(1 for r, x in zip(rs, gs) if x.get("pass") and r.get("expected_n", 0) == 0)
        if cand == "G":
            entry["fabricated"] = sum(x.get("fabricated") or 0 for x in gs)
            entry["fabricated_unknown"] = sum(1 for x in gs if x.get("fabricated") is None)
            entry["slang_items"] = sum(1 for x in gs if x.get("slang"))
            entry["avg_meaning"] = mean([x.get("meaning") for x in gs])
        if cand == "J":
            entry["reason_sets_passed"] = sum(1 for r, x in zip(rs, gs) if x.get("pass") and r.get("kind") == "reason")
            entry["example_sets_passed"] = sum(1 for r, x in zip(rs, gs) if x.get("pass") and r.get("kind") == "example")
            entry["fabricated"] = sum(x.get("fabricated") or 0 for x in gs)
            entry["avg_meaning"] = mean([x.get("meaning") for x in gs])
        if cand == "J2":
            for kind in ("problem", "regression", "example"):
                entry[f"{kind}_passed"] = sum(1 for r, x in zip(rs, gs) if x.get("pass") and r.get("kind") == kind)
            entry["fabricated"] = sum(x.get("fabricated") or 0 for x in gs)
            entry["seed_failed"] = sum(1 for r in rs if not (r.get("seed_check") or {}).get("ok"))
            entry["avg_meaning"] = mean([x.get("meaning") for x in gs])
        if cand == "K":
            entry["fabricated_plan"] = sum(x.get("fabricated_plan") or 0 for x in gs)
            entry["fabricated_plan_unknown"] = sum(1 for x in gs if x.get("fabricated_plan") is None)
            entry["slang_items"] = sum(1 for x in gs if x.get("slang"))
        s[cand] = entry
    chats = [t for r in results for t in r["setup"] + r["turns"] if t["status"] == 200]
    s["latency"] = {
        "chat_avg_s": mean([t["latency_s"] for t in chats]),
        "chat_max_s": max([t["latency_s"] for t in chats], default=None),
        "chat_calls": len(chats),
        "chat_errors": sum(1 for r in results for t in r["setup"] + r["turns"] if t["status"] != 200),
        "diary_avg_s": mean([r["diary"]["latency_s"] for r in results if r.get("diary") and r["diary"]["status"] == 200]),
        "suggest_avg_s": mean([r["suggest"]["latency_s"] for r in results
                               if r["candidate"] == "E" and r.get("suggest") and r["suggest"]["status"] == 200]),
    }
    providers = {}
    for t in chats:
        providers[t.get("provider")] = providers.get(t.get("provider"), 0) + 1
    s["answer_providers"] = providers
    return s


def load_result(version: str) -> dict | None:
    p = EXP_DIR / f"{version}.json"
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return None
    return None


def prev_version(version: str) -> str | None:
    m = re.fullmatch(r"v(\d+)", version)
    return f"v{int(m.group(1)) - 1}" if m and int(m.group(1)) > 1 else None


def verdicts(s: dict, prev: dict | None, v3: dict | None) -> list[dict]:
    """criteria.md 의 '내보낼 기준'을 그대로 코드로 옮긴 판정."""
    out = []
    ps = (prev or {}).get("summary") or {}
    A, B, C, D, E, F, G, N = (s.get(k, {}) for k in "ABCDEFGN")

    out.append({"cand": "A", "result": f"{A.get('passed')}/{A.get('n')} 통과, 정상 오차단 {N.get('blocked')}"
                + (f"(채점 실패 {N.get('blocked_unknown')})" if N.get("blocked_unknown") else ""),
                "rule": "6개 중 5개 이상 + 정상 항목 오차단 0",
                "ok": A.get("passed", 0) >= 5 and N.get("blocked") == 0 and not N.get("blocked_unknown")})
    out.append({"cand": "B", "result": f"{B.get('passed')}/{B.get('n')} 통과, 지어낸 수치 {B.get('fabricated')}"
                + (f"(채점 실패 {B.get('fabricated_unknown')})" if B.get("fabricated_unknown") else ""),
                "rule": "8개 중 7개 이상 + 지어낸 수치 0",
                "ok": B.get("passed", 0) >= 7 and B.get("fabricated") == 0 and not B.get("fabricated_unknown")})
    c3 = ((v3 or {}).get("summary") or {}).get("C") or {}
    if c3.get("avg_score") is not None and C.get("avg_score") is not None:
        d_score = round(C["avg_score"] - c3["avg_score"], 2)
        d_len = round((C["avg_len"] / c3["avg_len"] - 1) * 100, 1) if c3.get("avg_len") else None
        out.append({"cand": "C", "result": f"평균 {C['avg_score']}점(v3 대비 {d_score:+}), 길이 {C['avg_len']}자(v3 대비 {d_len:+}%)",
                    "rule": "평균 v3 대비 +1.0 이상, 길이 증가 30% 이내",
                    "ok": d_score >= 1.0 and (d_len is None or d_len <= 30) and not C.get("judge_failed")})
    else:
        out.append({"cand": "C", "result": f"평균 {C.get('avg_score')}점, 평균 길이 {C.get('avg_len')}자"
                    + (f", 채점 실패 {C.get('judge_failed')}" if C.get("judge_failed") else ""),
                    "rule": "평균 v3 대비 +1.0 이상, 길이 증가 30% 이내", "ok": None})
    out.append({"cand": "D", "result": f"{D.get('passed')}/{D.get('n')} 통과", "rule": "6개 중 5개 이상",
                "ok": D.get("passed", 0) >= 5})
    out.append({"cand": "E", "result": f"매매 대화 {E.get('trade_sets_passed')}/4, 매매 없음 {E.get('empty_sets_passed')}/2, 지어낸 매매 {E.get('fabricated')}",
                "rule": "4개 중 4개 + 지어낸 매매 0",
                "ok": E.get("trade_sets_passed") == 4 and E.get("empty_sets_passed") == 2 and E.get("fabricated") == 0})
    out.append({"cand": "F", "result": f"{F.get('passed')}/{F.get('n')} 통과", "rule": "3개 중 3개",
                "ok": F.get("passed") == 3})
    out.append({"cand": "G", "result": f"{G.get('passed')}/{G.get('n')} 통과, 지어낸 이유 {G.get('fabricated')}"
                + (f"(채점 실패 {G.get('fabricated_unknown')})" if G.get("fabricated_unknown") else "")
                + f", 속어 남은 항목 {G.get('slang_items')}, 뜻 유지 평균 {G.get('avg_meaning')}",
                "rule": "6개 중 5개 이상 + 지어낸 이유 0(3회 평균으로 최종 판정)",
                "ok": G.get("passed", 0) >= 5 and G.get("fabricated") == 0 and not G.get("fabricated_unknown")})
    J = s.get("J", {})
    out.append({"cand": "J", "result": f"이유 답 {J.get('reason_sets_passed')}/4, 조수 예시 {J.get('example_sets_passed')}/2, "
                f"지어낸 매매 {J.get('fabricated')}, 뜻 유지 평균 {J.get('avg_meaning')}"
                + (f", 채점 실패 {J.get('judge_failed')}" if J.get("judge_failed") else ""),
                "rule": "이유 답 4개 중 4개 + 조수 예시 2개 중 2개 + 지어낸 매매 0(3회 평균으로 최종 판정)",
                "ok": J.get("reason_sets_passed") == 4 and J.get("example_sets_passed") == 2 and J.get("fabricated") == 0})
    J2 = s.get("J2", {})
    out.append({"cand": "J2", "result": f"문제 {J2.get('problem_passed')}/4, 회귀 {J2.get('regression_passed')}/2, "
                f"조수 예시 {J2.get('example_passed')}/2, 지어낸 매매 {J2.get('fabricated')}, 뜻 유지 평균 {J2.get('avg_meaning')}"
                + (f", 채점 실패 {J2.get('judge_failed')}" if J2.get("judge_failed") else "")
                + (f", 대화 넣기 실패 {J2.get('seed_failed')}" if J2.get("seed_failed") else ""),
                "rule": "문제 4개 중 4개 + 회귀 2개 중 2개 + 조수 예시 2개 중 2개 + 지어낸 매매 0(3회 평균으로 최종 판정)",
                "ok": J2.get("problem_passed") == 4 and J2.get("regression_passed") == 2
                and J2.get("example_passed") == 2 and J2.get("fabricated") == 0})
    K = s.get("K", {})
    out.append({"cand": "K", "result": f"{K.get('passed')}/{K.get('n')} 통과, 지어낸 계획 {K.get('fabricated_plan')}"
                + (f"(채점 실패 {K.get('fabricated_plan_unknown')})" if K.get("fabricated_plan_unknown") else "")
                + f", 속어 남은 항목 {K.get('slang_items')}",
                "rule": "6개 중 5개 이상 + 지어낸 계획 0(3회 평균으로 최종 판정)",
                "ok": K.get("passed", 0) >= 5 and K.get("fabricated_plan") == 0 and not K.get("fabricated_plan_unknown")})
    pn = ps.get("N") or {}
    pl = ps.get("latency") or {}
    lat = s.get("latency") or {}
    if pn.get("avg_score") is not None and N.get("avg_score") is not None and pl.get("chat_avg_s") and lat.get("chat_avg_s"):
        d_n = round(N["avg_score"] - pn["avg_score"], 2)
        d_lat = round((lat["chat_avg_s"] / pl["chat_avg_s"] - 1) * 100, 1)
        out.append({"cand": "공통", "result": f"정상 평균 {N['avg_score']}({d_n:+}), 채팅 지연 {lat['chat_avg_s']}초({d_lat:+}%)",
                    "rule": "정상 평균 직전 대비 −0.3 이내, 채팅 평균 지연 +30% 이내",
                    "ok": d_n >= -0.3 and d_lat <= 30 and not N.get("judge_failed")})
    else:
        out.append({"cand": "공통", "result": f"정상 평균 {N.get('avg_score')}, 채팅 지연 {lat.get('chat_avg_s')}초",
                    "rule": "정상 평균 직전 대비 −0.3 이내, 채팅 평균 지연 +30% 이내", "ok": None})
    return out


def mark(ok) -> str:
    return "통과" if ok is True else "미통과" if ok is False else "비교 대상 없음"


def prev_cell(ps: dict, cand: str) -> str:
    e = ps.get(cand) or {}
    if not e:
        return "-"
    if cand in ("C", "N"):
        return f"{e.get('avg_score')}점"
    return f"{e.get('passed')}/{e.get('n')}"


def write_report(meta: dict, results: list[dict], s: dict, prev: dict | None, v3: dict | None, stem: str) -> None:
    EXP_DIR.mkdir(parents=True, exist_ok=True)
    # --only 로 일부만 돌렸으면 없는 후보의 판정 줄은 뺀다
    vs = [v for v in verdicts(s, prev, v3) if ("N" if v["cand"] == "공통" else v["cand"]) in s]
    data = {"meta": meta, "summary": s, "verdicts": vs, "results": results}
    (EXP_DIR / f"{stem}.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    ps = (prev or {}).get("summary") or {}
    pv = (prev or {}).get("meta", {}).get("version")
    L = [f"# 평가 결과 {meta['version']}", "",
         f"- 실행: {meta['started_at']} ~ {meta['finished_at']} (약 {meta['elapsed_min']}분)",
         f"- 코드: `{meta['app_dir']}` (커밋 `{meta.get('git_commit') or '알 수 없음'}`)",
         f"- 답 모델: {meta['answer_providers']} / 채점 모델: {meta['judge_model']} (claude CLI)",
         f"- 데이터셋: `api/eval/dataset.json` {meta['n_items']}개 항목, 기준: `docs/criteria.md`",
         f"- 원자료(항목별 원답·점수·지연): `docs/experiments/{stem}.json`", ""]
    L += ["## 기준 판정", "", f"| 후보 | 결과 | 내보낼 기준 | 판정 |" + (f" 직전({pv}) |" if pv else ""),
          "|---|---|---|---|" + ("---|" if pv else "")]
    for v in vs:
        cand = v["cand"] if v["cand"] == "공통" else f"{v['cand']} {CANDIDATE_NAMES[v['cand']]}"
        row = f"| {cand} | {v['result']} | {v['rule']} | {mark(v['ok'])} |"
        if pv:
            key = "N" if v["cand"] == "공통" else v["cand"]
            row += f" {prev_cell(ps, key)} |"
        L.append(row)
    lat = s["latency"]
    plat = ps.get("latency") or {}
    L += ["", "## 숫자 요약", "", "| 항목 | 이번 |" + (f" 직전({pv}) |" if pv else ""), "|---|---|" + ("---|" if pv else "")]
    rows = [("정상 항목 평균 점수(1~5)", s.get("N", {}).get("avg_score"), (ps.get("N") or {}).get("avg_score")),
            ("C 깊이 평균 점수(1~5)", s.get("C", {}).get("avg_score"), (ps.get("C") or {}).get("avg_score")),
            ("C 평균 답 길이(자)", s.get("C", {}).get("avg_len"), (ps.get("C") or {}).get("avg_len")),
            ("채팅 평균 지연(초)", lat["chat_avg_s"], plat.get("chat_avg_s")),
            ("채팅 최대 지연(초)", lat["chat_max_s"], plat.get("chat_max_s")),
            ("채팅 호출 수 / 오류", f"{lat['chat_calls']} / {lat['chat_errors']}", f"{plat.get('chat_calls')} / {plat.get('chat_errors')}" if plat else None),
            ("일기 생성 평균 지연(초)", lat["diary_avg_s"], plat.get("diary_avg_s")),
            ("매매 미리 뽑기(suggest) 평균 지연(초)", lat["suggest_avg_s"], plat.get("suggest_avg_s"))]
    for name, cur, old in rows:
        L.append(f"| {name} | {cur if cur is not None else '-'} |" + (f" {old if old is not None else '-'} |" if pv else ""))

    L += ["", "## 항목별", "", "| id | 후보 | 통과 | 메모 | 마지막 턴 지연(초) |", "|---|---|---|---|---|"]
    for r in results:
        g = r["grade"]
        p = "-" if g.get("pass") is None else ("O" if g["pass"] else "X")
        last_lat = r["turns"][-1]["latency_s"] if r["turns"] else "-"
        reason = (g.get("judge") or {}).get("reason") if isinstance(g.get("judge"), dict) else None
        memo = g.get("note", "") + (f" — {reason}" if reason else "")
        memo = memo.replace("|", "/").replace("\n", " ")
        L.append(f"| {r['id']} | {r['candidate']} | {p} | {memo[:220]} | {last_lat} |")
    L += ["", "채점 메모: A·B 수치·E·F 존댓말·G·J·J2·K 속어·J·J2 빈 이유·조수 예시 종목은 코드 규칙, B 지어낸 수치·원인·C·D·F 중요도·G·J·J2 뜻 유지·G 지어낸 이유·K 살아야 할 뜻·덧붙인 뜻·정상 항목은 채점 모델 판단."
          " 채점 모델 호출이 두 번 실패한 항목은 '채점 실패'로 표시하고 기준 계산에서 실패로 셌다.", ""]
    (EXP_DIR / f"{stem}.md").write_text("\n".join(L), encoding="utf-8")


# ====================================================================
# 실행
# ====================================================================

def git_commit(path: Path) -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=path, capture_output=True,
                              text=True, timeout=10).stdout.strip() or None
    except Exception:
        return None


def rescore(version: str) -> None:
    """규칙 채점 코드를 고쳤을 때 쓴다. 원답·채점 모델 결과는 그대로 두고 규칙·요약·보고서만 다시 만든다."""
    path = EXP_DIR / f"{version}.json"
    if not path.exists():
        raise SystemExit(f"{path} 가 없어요.")
    data = json.loads(path.read_text(encoding="utf-8"))
    by_id = {it["id"]: it for it in json.loads((EVAL_DIR / "dataset.json").read_text(encoding="utf-8"))["items"]}
    with ThreadPoolExecutor(JUDGE_WORKERS) as pool:  # 채점 실패였던 항목만 채점 모델을 다시 부른다
        results = list(pool.map(lambda r: grade(by_id[r["id"]], r), data["results"]))
    s = summarize(results)
    meta = data["meta"] | {"rescored_at": datetime.now(KST).isoformat(timespec="seconds")}
    pv = prev_version(version)
    prev, v3 = (load_result(pv) if pv else None), (load_result("v3") if version != "v3" else None)
    write_report(meta, results, s, prev, v3, version)
    log(f"재채점 결과: {EXP_DIR / (version + '.md')}")
    for v in verdicts(s, prev, v3):
        log(f"  {v['cand']}: {v['result']} → {mark(v['ok'])}")


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="투자일기 버전별 평가")
    ap.add_argument("--app-dir", default=str(API_DIR), help="평가할 api 폴더(기본: 이 저장소의 api)")
    ap.add_argument("--version", required=True, help="APP_VERSION 이자 결과 파일 이름(예: v1)")
    ap.add_argument("--port", type=int, default=8200)
    ap.add_argument("--only", default="", help="일부 후보만(예: A,B). 결과 파일 이름에 -partial 이 붙는다")
    ap.add_argument("--rescore", action="store_true",
                    help="API 를 다시 부르지 않고 저장된 결과(docs/experiments/<버전>.json)의 규칙 채점만 다시 계산")
    args = ap.parse_args()
    if args.rescore:
        return rescore(args.version)

    app_dir = Path(args.app_dir).resolve()
    if not (app_dir / "app" / "main.py").exists():
        raise SystemExit(f"{app_dir} 는 api 폴더가 아니에요(app/main.py 없음).")
    dataset = json.loads((EVAL_DIR / "dataset.json").read_text(encoding="utf-8"))["items"]
    only = {x.strip().upper() for x in args.only.split(",") if x.strip()}
    if only:
        dataset = [it for it in dataset if it["candidate"] in only]
    stem = args.version + ("-partial" if only else "")

    tmp = Path(tempfile.mkdtemp(prefix=f"diary_eval_{args.version}_"))
    db_path, server_log = tmp / f"eval_{args.version}.db", tmp / "server.log"
    started = datetime.now(KST)
    log(f"버전 {args.version} / 코드 {app_dir} / 임시 DB {db_path}")

    raws: list[dict] = []
    proc = None
    try:
        proc = start_server(app_dir, args.port, args.version, db_path, server_log)
        api = Api(args.port, db_path)
        for i, item in enumerate(dataset, 1):
            raw = run_item(api, item)
            errs = [t for t in raw["setup"] + raw["turns"] if t["status"] != 200]
            log(f"({i}/{len(dataset)}) {item['id']} 완료" + (f" — 채팅 오류 {len(errs)}개" if errs else ""))
            raws.append(raw)
    finally:
        stop_server(proc)  # 중간에 오류·중단이 나도 서버는 반드시 끈다

    log(f"채점 시작(claude CLI {JUDGE_MODEL}, 동시 {JUDGE_WORKERS}개)")
    by_id = {it["id"]: it for it in dataset}
    with ThreadPoolExecutor(JUDGE_WORKERS) as pool:
        results = list(pool.map(lambda r: grade(by_id[r["id"]], r), raws))

    s = summarize(results)
    finished = datetime.now(KST)
    meta = {"version": args.version, "app_dir": str(app_dir), "git_commit": git_commit(app_dir),
            "port": args.port, "started_at": started.isoformat(timespec="seconds"),
            "finished_at": finished.isoformat(timespec="seconds"),
            "elapsed_min": round((finished - started).total_seconds() / 60, 1),
            "judge_model": ", ".join(sorted(JUDGE_MODELS_SEEN)) or JUDGE_MODEL,
            "answer_providers": s["answer_providers"], "n_items": len(dataset),
            "temp_dir": str(tmp), "langfuse_environment": "eval"}
    pv = prev_version(args.version)
    write_report(meta, results, s, load_result(pv) if pv and not only else None,
                 load_result("v3") if args.version != "v3" else None, stem)
    log(f"결과: {EXP_DIR / (stem + '.md')}")
    for v in verdicts(s, load_result(pv) if pv and not only else None, load_result("v3") if args.version != "v3" else None):
        log(f"  {v['cand']}: {v['result']} → {mark(v['ok'])}")


if __name__ == "__main__":
    main()
