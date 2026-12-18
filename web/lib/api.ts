// 서버 호출 한 곳 모음. 화면은 상대 경로 /api/... 만 부릅니다.
// NEXT_PUBLIC_USE_MOCK=1 이면 서버 없이 mocks/handler.ts 의 고정 데이터로 동작합니다.
export class ApiError extends Error {
  status: number;
  body: { detail?: string; exists?: boolean } | null;
  constructor(status: number, message: string, body: ApiError["body"]) {
    super(message);
    this.status = status;
    this.body = body;
  }
}

type Opts = { method?: "GET" | "POST" | "PUT"; body?: unknown };

export async function api<T>(path: string, opts: Opts = {}): Promise<T> {
  const method = opts.method ?? "GET";

  if (process.env.NEXT_PUBLIC_USE_MOCK === "1") {
    const { mockRequest } = await import("@/mocks/handler");
    return (await mockRequest(method, path, opts.body)) as T;
  }

  let res: Response;
  try {
    res = await fetch(path, {
      method,
      headers: opts.body !== undefined ? { "Content-Type": "application/json" } : undefined,
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
      cache: "no-store",
    });
  } catch {
    throw new ApiError(0, "서버에 연결하지 못했어요. 서버가 켜져 있는지 확인해 주세요.", null);
  }
  if (!res.ok) {
    let body: ApiError["body"] = null;
    try {
      body = await res.json();
    } catch {
      /* 본문이 JSON이 아니면 무시 */
    }
    const detail = typeof body?.detail === "string" ? body.detail : `요청이 실패했어요 (${res.status})`;
    throw new ApiError(res.status, detail, body);
  }
  return (await res.json()) as T;
}

export function errorText(e: unknown): string {
  return e instanceof Error ? e.message : "알 수 없는 오류가 났어요.";
}
