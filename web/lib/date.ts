// 날짜는 항상 한국 시간 기준 YYYY-MM-DD 문자열로 다룹니다.
export function todayKST(): string {
  return new Date().toLocaleDateString("sv-SE", { timeZone: "Asia/Seoul" });
}

export function monthOf(date: string): string {
  return date.slice(0, 7);
}

// "2026-12" + delta(달) -> "2027-01"
export function shiftMonth(month: string, delta: number): string {
  const [y, m] = month.split("-").map(Number);
  const d = new Date(Date.UTC(y, m - 1 + delta, 1));
  return `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, "0")}`;
}

const WEEK = ["일", "월", "화", "수", "목", "금", "토"];
export function prettyDate(date: string): string {
  const [y, m, d] = date.split("-").map(Number);
  const w = WEEK[new Date(Date.UTC(y, m - 1, d)).getUTCDay()];
  return `${y}년 ${m}월 ${d}일 ${w}요일`;
}
