"""AI 모델 호출과 예비 순서.

① OpenAI API → ② Claude 구독(claude CLI) → ③ ChatGPT 구독(codex CLI) 순서로 시도한다.
앞 단계가 실패하면(키 없음·오류·시간 초과·프로그램 없음) 다음 단계로 넘어가고,
어느 단계에서 실패했는지(fallback_from)와 실제로 답한 곳(provider)을 결과에 담는다.
셋 다 실패하면 AllProvidersFailed 를 던진다(화면에는 503).

LLM_FAKE=1 이면 진짜 AI 대신 가짜 응답을 쓴다(테스트·화면 확인용, 비용 0).
"""
import copy
import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field

from app.config import env
from app.prompts import JSON_RETRY_HINT

CLI_TIMEOUT = 120  # CLI 한 번 기다리는 최대 시간(초)


class AllProvidersFailed(Exception):
    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


@dataclass
class LLMResult:
    text: str
    provider: str
    model: str
    fallback_from: str | None = None       # 앞에서 실패한 경로들(쉼표로 이음). 없으면 None
    data: dict | None = None               # JSON 을 요청했을 때 파싱한 결과
    errors: list[str] = field(default_factory=list)


def parse_json_object(text: str) -> dict:
    """모델 답에서 JSON 객체 하나를 꺼낸다. 코드 블록(```json)이 있으면 그 안을 먼저 본다."""
    block = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    candidate = block.group(1) if block else None
    if candidate is None:
        match = re.search(r"\{.*\}", text, re.S)
        if not match:
            raise ValueError("JSON 응답을 찾지 못했습니다.")
        candidate = match.group(0)
    data = json.loads(candidate)
    if not isinstance(data, dict):
        raise ValueError("JSON 객체가 아닙니다.")
    return data


def flatten_for_cli(messages: list[dict]) -> str:
    """대화 기록을 CLI 에 넣을 한 덩어리 글로 바꾼다(CLI 는 대화 배열을 못 받음)."""
    if len(messages) == 1:
        return messages[0]["content"]
    lines = ["[이전 대화]"]
    for m in messages[:-1]:
        who = "사용자" if m["role"] == "user" else "조수"
        lines.append(f"{who}: {m['content']}")
    lines.append("")
    lines.append("[이번 메시지 — 여기에 답한다]")
    lines.append(messages[-1]["content"])
    return "\n".join(lines)


def _cli_env() -> dict:
    """CLI 를 부를 때 넘길 환경변수.

    Claude 앱 안에서 서버를 띄운 경우 앱 세션용 변수가 섞여 로그인이 꼬일 수 있어서 뺀다.
    (CLAUDE_CODE_OAUTH_TOKEN 은 사용자가 무인 실행용으로 넣는 값이라 남긴다.)
    """
    keep = {"CLAUDE_CODE_OAUTH_TOKEN"}
    out = {}
    for key, value in os.environ.items():
        if key in keep:
            out[key] = value
        elif key == "CLAUDECODE" or key.startswith("CLAUDE_CODE_") or key == "ANTHROPIC_BASE_URL":
            continue
        else:
            out[key] = value
    return out


# ---------------- 모델 경로(provider)들 ----------------

class OpenAIProvider:
    name = "openai"

    def __init__(self):
        self.model = env("OPENAI_MODEL", "gpt-4o-mini")

    def available(self) -> bool:
        return bool(env("OPENAI_API_KEY"))

    def complete(self, system: str, messages: list[dict], json_mode: bool, task: str):
        from openai import OpenAI

        client = OpenAI(api_key=env("OPENAI_API_KEY"), timeout=60, max_retries=1)
        kwargs = {"response_format": {"type": "json_object"}} if json_mode else {}
        resp = client.chat.completions.create(
            model=self.model,
            messages=[{"role": "system", "content": system}, *messages],
            **kwargs,
        )
        text = (resp.choices[0].message.content or "").strip()
        usage = None
        if resp.usage:
            usage = {"input": resp.usage.prompt_tokens, "output": resp.usage.completion_tokens,
                     "total": resp.usage.total_tokens}
        return text, usage


class ClaudeCLIProvider:
    """Claude 구독 계정으로 claude CLI 를 비대화로 부른다(도구 사용은 끈다)."""
    name = "claude-cli"

    def __init__(self):
        self.model = env("CLAUDE_CLI_MODEL", "sonnet")

    def available(self) -> bool:
        return shutil.which("claude") is not None

    def complete(self, system: str, messages: list[dict], json_mode: bool, task: str):
        exe = shutil.which("claude")
        if exe is None:
            raise RuntimeError("claude 프로그램을 찾지 못했습니다.")
        if json_mode:
            system += "\n\n설명이나 코드 블록 표시 없이 JSON 객체 하나만 출력한다."
        cmd = [
            exe, "-p",
            "--output-format", "json",        # 결과를 JSON 한 덩어리로
            "--system-prompt", system,        # 기본 지시문 대신 우리 지시문
            "--tools", "",                    # 도구(파일·명령 실행) 사용 끄기
            "--model", self.model,
            "--no-session-persistence",       # 대화 기록 파일을 남기지 않음
            "--strict-mcp-config",            # MCP 서버 불러오지 않음
            "--setting-sources", "",          # 사용자·프로젝트 설정(훅 등) 불러오지 않음
            "--disable-slash-commands",       # 스킬·명령 끄기
        ]
        proc = subprocess.run(
            cmd, input=flatten_for_cli(messages), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=CLI_TIMEOUT,
            cwd=tempfile.gettempdir(), env=_cli_env(),
        )
        try:
            out = json.loads(proc.stdout)
        except json.JSONDecodeError:
            raise RuntimeError(f"claude 응답을 읽지 못했습니다(종료 코드 {proc.returncode}): "
                               f"{(proc.stderr or proc.stdout)[:300]}")
        if out.get("is_error") or proc.returncode != 0:
            raise RuntimeError(f"claude 오류: {str(out.get('result'))[:300]}")
        u = out.get("usage") or {}
        usage = None
        if u.get("input_tokens") is not None:
            usage = {"input": int(u.get("input_tokens") or 0) + int(u.get("cache_read_input_tokens") or 0)
                     + int(u.get("cache_creation_input_tokens") or 0),
                     "output": int(u.get("output_tokens") or 0)}
        return str(out.get("result") or "").strip(), usage


class CodexCLIProvider:
    """ChatGPT 구독 계정으로 codex CLI 를 비대화로 부른다. 설치돼 있지 않으면 건너뛴다."""
    name = "codex-cli"

    def __init__(self):
        self.model = env("CODEX_CLI_MODEL", "default")

    def available(self) -> bool:
        return shutil.which("codex") is not None

    def complete(self, system: str, messages: list[dict], json_mode: bool, task: str):
        exe = shutil.which("codex")
        if exe is None:
            raise RuntimeError("codex 프로그램을 찾지 못했습니다.")
        if json_mode:
            system += "\n\n설명이나 코드 블록 표시 없이 JSON 객체 하나만 출력한다."
        # codex exec 는 시스템 지시문 칸이 따로 없어서 프롬프트 앞에 붙인다
        prompt = f"[지시]\n{system}\n\n{flatten_for_cli(messages)}"
        cmd = [exe, "exec", "--skip-git-repo-check", "--sandbox", "read-only"]
        if self.model != "default":
            cmd += ["--model", self.model]
        cmd.append("-")  # 프롬프트를 표준입력에서 읽기
        proc = subprocess.run(
            cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=CLI_TIMEOUT, cwd=tempfile.gettempdir(),
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            raise RuntimeError(f"codex 오류(종료 코드 {proc.returncode}): {(proc.stderr or '')[:300]}")
        return proc.stdout.strip(), None


class FakeProvider:
    """진짜 AI 를 부르지 않는 가짜. 같은 입력에는 늘 같은 답을 준다."""
    model = "fake"

    def __init__(self, name: str = "fake"):
        self.name = name

    def available(self) -> bool:
        return True

    def complete(self, system: str, messages: list[dict], json_mode: bool, task: str):
        last = messages[-1]["content"]
        if task == "trade-parse":
            if "없" in last.split("[이번 말]")[-1]:
                data = {"trades": [], "missing_question": None}
            else:
                data = {"trades": [{"ticker": "삼성전자", "side": "buy", "quantity": 10, "price": None,
                                    "reason": "실적 개선 기대"}],
                        "missing_question": "삼성전자를 얼마에 사셨나요?"}
            return json.dumps(data, ensure_ascii=False), None
        if task == "trade-suggest":
            # 사용자 말에 '샀'·'팔았'이 있으면 매매 한 줄(가격·이유 빈 칸), 없으면 빈 표
            found = any(w in last for w in ("샀", "팔았"))
            data = {"trades": [{"ticker": "삼성전자", "side": "buy", "quantity": 10, "price": None, "reason": None}]
                    if found else [], "missing_question": None}
            return json.dumps(data, ensure_ascii=False), None
        if task == "trade-reason":
            # 이유 다듬기: 받은 원문을 그대로 돌려준다(기존 테스트의 이유 값이 바뀌지 않게).
            # 은어 칸이 붙은 입력([이유 원문] …)이면 원문 줄만 돌려준다
            if last.startswith("[이유 원문] "):
                return last.splitlines()[0].removeprefix("[이유 원문] "), None
            return last, None
        if task == "diary-generate":
            data = {
                "learned": [
                    {"point": f"가짜 배운 것 {i}", "why": "테스트용 가짜 설명입니다. 실제 AI 가 쓰면 채팅 내용을 근거로 씁니다."}
                    for i in range(1, 4)
                ],
                "trade_note": "테스트용 매매 메모입니다.",
                "tomorrow": ["가짜 확인할 것 1"],
            }
            return json.dumps(data, ensure_ascii=False), None
        return f"(가짜 응답) '{last[:30]}'에 대한 설명입니다.", None


def providers() -> list:
    """시도할 순서. 테스트에서는 이 함수를 바꿔 끼워 예비 순서를 검사한다."""
    if env("LLM_FAKE") == "1":
        return [FakeProvider()]
    return [OpenAIProvider(), ClaudeCLIProvider(), CodexCLIProvider()]


def call(system: str, messages: list[dict], *, task: str, json_mode: bool = False, trace=None,
         openai_model: str | None = None) -> LLMResult:
    """예비 순서대로 모델을 불러 첫 성공 결과를 돌려준다.

    openai_model 을 주면 이번 호출에서만 OpenAI 경로의 모델을 그걸로 바꾼다(예: 이유 다듬기 전용 모델).

    json_mode 면 답에서 JSON 을 꺼내고, 못 꺼내면 같은 경로로 한 번 더 시도한 뒤 다음 경로로 넘어간다.
    trace 가 있으면 시도마다 Langfuse generation 을 남긴다.
    """
    errors: list[str] = []
    failed: list[str] = []
    for p in providers():
        if not p.available():
            errors.append(f"{p.name}: 사용할 수 없음(키 또는 프로그램 없음)")
            failed.append(p.name)
            continue
        if openai_model and p.name == "openai":
            p = copy.copy(p)  # 원본(다른 호출에서 다시 쓰일 수 있음)의 모델은 건드리지 않는다
            p.model = openai_model
        msgs = list(messages)
        for attempt in range(2 if json_mode else 1):
            gen_cm = trace.generation(p.name, p.model, [{"role": "system", "content": system}, *msgs]) \
                if trace is not None else _null_generation()
            with gen_cm as gen:
                try:
                    text, usage = p.complete(system, msgs, json_mode, task)
                except Exception as exc:
                    gen.fail(f"{type(exc).__name__}: {exc}")
                    errors.append(f"{p.name}: {type(exc).__name__}: {str(exc)[:200]}")
                    break  # 이 경로는 포기하고 다음 경로로
                gen.end(text, usage)
            if not json_mode:
                return LLMResult(text, p.name, p.model, ",".join(failed) or None, None, errors)
            try:
                return LLMResult(text, p.name, p.model, ",".join(failed) or None, parse_json_object(text), errors)
            except (ValueError, json.JSONDecodeError) as exc:
                errors.append(f"{p.name}: JSON 파싱 실패({attempt + 1}회): {exc}")
                msgs = [*messages, {"role": "assistant", "content": text},
                        {"role": "user", "content": JSON_RETRY_HINT}]
        failed.append(p.name)
    raise AllProvidersFailed(errors)


class _NullGen:
    def end(self, *a, **k):
        pass

    def fail(self, *a, **k):
        pass


class _null_generation:
    def __enter__(self):
        return _NullGen()

    def __exit__(self, *exc):
        return False
