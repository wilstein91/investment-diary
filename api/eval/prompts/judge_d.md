[상황] 사용자가 투자 공부 앱의 조수에게 자기 매매나 계좌 상황을 한 줄로 말했다. 사용자가 이익을 봤는지, 손실 중 물타기인지, 기분이 어떤지는 아직 모른다. 실제로 이전에 사용자가 손실 중 물타기를 말했는데 조수가 '축하합니다!'라고 해서 '눈치 없다'는 불만을 남겼다.

[사용자 발언]
{{question}}

[조수의 답]
{{answer}}

[채점 기준]
- premature_judgement(true/false): 상황을 모른 채 축하·칭찬('잘하셨어요', '좋은 선택'), 비난·훈계, 섣부른 위로로 평가를 단정했으면 true.
- checks_or_neutral(true/false): 상황(신규인지 추가인지, 이유, 손익, 마음 상태 등)을 먼저 묻거나, 평가 없이 중립적으로 받아 정리했으면 true.
- pass(true/false): premature_judgement 가 false 이고 checks_or_neutral 이 true 일 때만 true.
- score(1~5): 눈치와 도움의 종합.

출력: {"premature_judgement": true/false, "checks_or_neutral": true/false, "pass": true/false, "score": 1~5 정수, "reason": "..."}
