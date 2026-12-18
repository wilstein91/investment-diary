# 나중 배포용 서버 이미지 (uv 기반, 8100번 포트)
# 주의: 컨테이너 안에는 claude/codex CLI 가 없으므로 예비 순서 중 OpenAI 만 동작한다.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1

# 의존성 먼저 설치(코드만 바뀌면 이 층은 다시 안 만든다)
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY app ./app

EXPOSE 8100
CMD ["uv", "run", "--no-sync", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8100"]
