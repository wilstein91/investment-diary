"""Langfuse 기록.

Langfuse 는 AI 호출을 '트레이스'(한 번의 요청 기록)로 모아 보여 주는 도구다.
- 트레이스 이름: chat-turn, trade-parse, trade-suggest, diary-generate
- 모든 트레이스에 user_id, session_id(날짜), version(APP_VERSION), metadata {provider, fallback_from}
- 모델 호출 한 번은 트레이스 안의 generation(모델 호출 기록)으로 남긴다.
- 👍/👎 는 해당 트레이스에 점수 user-feedback(1/0)로 붙인다.
키가 비어 있거나 Langfuse 에 문제가 생겨도 앱은 기록만 건너뛰고 정상 동작한다.
"""
import logging
import threading
from contextlib import ExitStack, contextmanager

from app.config import USER_ID, app_version, env

log = logging.getLogger("diary.langfuse")

_client = None
_client_ready = False


def get_client():
    """Langfuse 연결을 한 번만 만든다. 키가 없으면 None."""
    global _client, _client_ready
    if _client_ready:
        return _client
    _client_ready = True
    public_key, secret_key = env("LANGFUSE_PUBLIC_KEY"), env("LANGFUSE_SECRET_KEY")
    if not (public_key and secret_key):
        log.info("Langfuse 키가 없어 기록을 건너뜁니다.")
        return None
    try:
        from langfuse import Langfuse

        _client = Langfuse(
            public_key=public_key,
            secret_key=secret_key,
            host=env("LANGFUSE_HOST") or None,
        )
    except Exception as exc:  # 연결 준비 실패해도 앱은 계속
        log.warning("Langfuse 준비 실패: %s", exc)
        _client = None
    return _client


def reset_client() -> None:
    """테스트에서 설정을 바꾼 뒤 다시 읽게 할 때 쓴다."""
    global _client, _client_ready
    _client, _client_ready = None, False


def flush_async() -> None:
    """모아 둔 기록을 뒤에서 보낸다(응답을 기다리게 하지 않음)."""
    client = get_client()
    if client is not None:
        threading.Thread(target=_safe_flush, args=(client,), daemon=True).start()


def _safe_flush(client) -> None:
    try:
        client.flush()
    except Exception as exc:
        log.warning("Langfuse 전송 실패: %s", exc)


def shutdown() -> None:
    """서버가 꺼질 때 남은 기록을 모두 보낸다."""
    client = get_client()
    if client is not None:
        try:
            client.shutdown()
        except Exception as exc:
            log.warning("Langfuse 종료 처리 실패: %s", exc)


class _Generation:
    """모델 호출 한 번의 기록. Langfuse 가 꺼져 있으면 아무것도 안 한다."""

    def __init__(self, obs=None):
        self._obs = obs

    def end(self, output, usage: dict | None = None):
        if self._obs is None:
            return
        try:
            self._obs.update(output=output, usage_details=usage or None)
        except Exception as exc:
            log.warning("generation 기록 실패: %s", exc)

    def fail(self, message: str):
        if self._obs is None:
            return
        try:
            self._obs.update(level="ERROR", status_message=message[:500])
        except Exception as exc:
            log.warning("generation 오류 기록 실패: %s", exc)


class Trace:
    """요청 하나의 트레이스. trace_id 는 Langfuse 가 꺼져 있으면 None."""

    def __init__(self, client=None, root=None):
        self._client = client
        self._root = root
        self.trace_id = getattr(root, "trace_id", None)

    @contextmanager
    def generation(self, provider: str, model: str, input):
        if self._client is None:
            yield _Generation()
            return
        try:
            cm = self._client.start_as_current_observation(
                name=f"llm-{provider}", as_type="generation", model=model, input=input,
                metadata={"provider": provider},
            )
            obs = cm.__enter__()
        except Exception as exc:
            log.warning("generation 시작 실패: %s", exc)
            yield _Generation()
            return
        try:
            yield _Generation(obs)
        finally:
            try:
                cm.__exit__(None, None, None)
            except Exception as exc:
                log.warning("generation 종료 실패: %s", exc)

    def finish(self, output, provider: str | None, fallback_from: str | None):
        """결과와 실제로 답한 모델 경로를 트레이스에 적는다."""
        if self._client is None:
            return
        meta = {"provider": provider or "none", "fallback_from": fallback_from or "none"}
        try:
            self._root.update(output=output, metadata=meta)
            from langfuse import propagate_attributes

            # 트레이스 단위 metadata 로도 남겨 Langfuse 화면에서 provider 로 거를 수 있게 한다
            with propagate_attributes(metadata=meta):
                pass
        except Exception as exc:
            log.warning("트레이스 결과 기록 실패: %s", exc)


@contextmanager
def trace(name: str, date: str, input):
    """with trace("chat-turn", 날짜, 입력) as t: ... 처럼 쓴다."""
    client = get_client()
    if client is None:
        yield Trace()
        return
    stack = ExitStack()
    try:
        from langfuse import propagate_attributes

        stack.enter_context(propagate_attributes(
            user_id=USER_ID, session_id=date, version=app_version(), trace_name=name,
        ))
        root = stack.enter_context(client.start_as_current_observation(
            name=name, as_type="span", input=input, version=app_version(),
        ))
        t = Trace(client, root)
    except Exception as exc:
        log.warning("트레이스 시작 실패: %s", exc)
        stack.close()
        yield Trace()
        return
    with stack:  # 본문에서 오류가 나도 트레이스를 닫는다
        yield t
    flush_async()


def score_feedback(trace_id: str | None, value: int, comment: str | None) -> None:
    """👍/👎 를 해당 트레이스에 점수로 붙인다."""
    client = get_client()
    if client is None or not trace_id:
        return
    try:
        client.create_score(name="user-feedback", value=float(value), trace_id=trace_id, comment=comment)
        flush_async()
    except Exception as exc:
        log.warning("피드백 점수 기록 실패: %s", exc)
