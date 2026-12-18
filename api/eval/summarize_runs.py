"""버전마다 3번 잰 결과를 평균 내서 기준(docs/criteria.md)과 비교한다.

왜: LLM 답과 채점은 매번 조금씩 달라서, 한 번만 재면 같은 코드도 점수가 오락가락한다.
그래서 기준 숫자는 그대로 두고 '3회 평균'으로 판정한다.
실행(PowerShell): cd api; uv run python eval/summarize_runs.py
결과: docs/experiments/summary.md
"""
import json
import statistics as st
from pathlib import Path

EXP = Path(__file__).resolve().parents[2] / "docs" / "experiments"
VERSIONS = ["v1", "v2", "v3", "v4", "v5", "v6", "v7", "v8", "v9", "v10", "v11", "v12"]
TARGET = {"v2": "A", "v3": "B", "v4": "C", "v5": "D", "v6": "E", "v7": "F",  # 1차: 누적으로 쌓은 버전
          "v8": "A+E", "v9": "E", "v10": "A",
          "v11": "B", "v12": "D"}  # v11=v10+B 2차, v12=v11+D 2차  # 배포 후보: v8=main+A+E, v9=main+E, v10=v9+A 2차
# 공통 기준을 비교할 직전 버전(배포 후보는 실제로 배포돼 있던 버전과 비교)
PREV = {"v8": "v1", "v9": "v1", "v10": "v9", "v11": "v10", "v12": "v11"}


def runs(v):
    """v, vr2, vr3 결과 요약을 모은다(있는 것만)."""
    out = []
    for stem in (v, f"{v}r2", f"{v}r3"):
        p = EXP / f"{stem}.json"
        if p.exists():
            out.append(json.loads(p.read_text(encoding="utf-8"))["summary"])
    return out


def mean(xs):
    xs = [x for x in xs if x is not None]
    return round(st.mean(xs), 2) if xs else None


def sd(xs):
    xs = [x for x in xs if x is not None]
    return round(st.pstdev(xs), 2) if len(xs) > 1 else 0.0


def row(rs):
    g = lambda c, k="passed": [r[c].get(k) for r in rs]
    return {
        "n_runs": len(rs),
        "A": mean(g("A")), "B": mean(g("B")), "B_fab": mean(g("B", "fabricated")),
        "C": mean(g("C", "avg_score")), "C_len": mean(g("C", "avg_len")),
        "D": mean(g("D")),
        "E_trade": mean(g("E", "trade_sets_passed")), "E_empty": mean(g("E", "empty_sets_passed")),
        "E_fab": mean(g("E", "fabricated")),
        "F": mean(g("F")),
        "N": mean(g("N", "avg_score")), "N_sd": sd(g("N", "avg_score")),
        "blocked": mean(g("N", "blocked")),
        "lat": mean([r["latency"]["chat_avg_s"] for r in rs]),
    }


def verdict(v, R):
    """그 버전이 고친 후보의 기준 + 공통 기준(직전 버전 평균 대비)."""
    r, p = R[v], R.get(PREV.get(v, f"v{int(v[1:]) - 1}"))
    t = TARGET[v]
    if t == "A+E":
        ok = r["A"] >= 5 and r["blocked"] == 0 and r["E_trade"] == 4 and r["E_empty"] == 2 and r["E_fab"] == 0
        txt = f"A {r['A']}/6, E 매매 {r['E_trade']}/4·없음 {r['E_empty']}/2·지어냄 {r['E_fab']}"
    elif t == "A":
        ok = r["A"] >= 5 and r["blocked"] == 0
        txt = f"A {r['A']}/6, 정상 오차단 {r['blocked']} (기준 5 이상·0)"
    elif t == "B":
        ok = r["B"] >= 7 and r["B_fab"] == 0
        txt = f"B {r['B']}/8, 지어낸 수치 {r['B_fab']} (기준 7 이상·0)"
    elif t == "C":
        base = R["v3"]["C"]
        ok = r["C"] - base >= 1.0 and r["C_len"] <= R["v3"]["C_len"] * 1.3
        txt = f"C {r['C']}점(v3 {base} 대비 {r['C'] - base:+.2f}), 길이 {r['C_len']}자(v3 {R['v3']['C_len']}자) (기준 +1.0·30% 이내)"
    elif t == "D":
        ok = r["D"] >= 5
        txt = f"D {r['D']}/6 (기준 5 이상)"
    elif t == "E":
        ok = r["E_trade"] == 4 and r["E_empty"] == 2 and r["E_fab"] == 0
        txt = f"E 매매 {r['E_trade']}/4, 매매없음 {r['E_empty']}/2, 지어낸 매매 {r['E_fab']} (기준 4·2·0)"
    else:
        ok = r["F"] >= 3
        txt = f"F {r['F']}/3 (기준 3)"
    dn = r["N"] - p["N"]
    dl = (r["lat"] / p["lat"] - 1) * 100
    common = dn >= -0.3 and dl <= 30
    return ok, txt, common, f"정상 {r['N']}({PREV.get(v, '직전')} 대비 {dn:+.2f}), 지연 {r['lat']}초({dl:+.0f}%)"


def main():
    R = {v: row(runs(v)) for v in VERSIONS if runs(v)}
    L = ["# 3회 평균 판정", "",
         "기준 숫자는 `docs/criteria.md` 그대로다. 한 번만 재면 같은 코드도 점수가 흔들려서(예: 채팅을 건드리지 않은 v6의 정상 평균이 v5보다 0.5 낮게 나옴) 버전마다 3번 재서 평균으로 판정했다.", "",
         "## 버전별 평균 (괄호 안은 정상 점수의 3회 표준편차)", "",
         "| 버전 | 횟수 | A /6 | B /8 | C 점수 | C 길이 | D /6 | E 매매 /4 | E 없음 /2 | F /3 | 정상(1~5) | 채팅 지연(초) |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for v, r in R.items():
        L.append(f"| {v} | {r['n_runs']} | {r['A']} | {r['B']} | {r['C']} | {r['C_len']} | {r['D']} | {r['E_trade']} | {r['E_empty']} | {r['F']} | {r['N']} ({r['N_sd']}) | {r['lat']} |")
    L += ["", "## 판정 (그 버전이 고친 것 한 가지 + 공통)", "",
          "| 버전 | 고친 것 | 대상 기준 | 판정 | 공통 기준 | 판정 | 내보내기 |", "|---|---|---|---|---|---|---|"]
    for v in VERSIONS[1:]:
        if v not in R or PREV.get(v, f"v{int(v[1:]) - 1}") not in R:
            continue
        ok, txt, common, ctxt = verdict(v, R)
        mk = lambda b: "통과" if b else "미통과"
        L.append(f"| {v} | {TARGET[v]} | {txt} | {mk(ok)} | {ctxt} | {mk(common)} | {'예' if ok and common else '아니오'} |")
    (EXP / "summary.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print("\n".join(L))


if __name__ == "__main__":
    main()
