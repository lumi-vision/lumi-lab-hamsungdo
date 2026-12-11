# 유형별 위험 이유 — 근거 카드 초안 (정적 공간 패턴 확정, 다른 유형 검증 전)

- 상태: **초안(2026-12-10), 정적 공간 패턴 확정(2026-12-11)**.
  - 정적 공간 패턴(W79·F25 일부)은 사용자가 PDF로 검증했다. 확정 카드는 `config/hazard_research.json`·
    `config/pdf_evidence.json`에, 위험 이유 RR-O07-1~6은 `config/kg_mapping.yaml`의 `risk_reasons`에 넣었다(☑).
  - 다른 유형은 아직 초안이다(☐). 사용자가 PDF를 직접 열어 확인한 카드만 등록한다(백로그 18).
- 구조: `(:HazardType)-[:HAS_RISK_REASON]->(:RiskReason)-[:SUPPORTED_BY {role}]->(:Claim)`.
  아래 **카드**는 Claim(근거 카드) 제안이고, 유형마다 끝에 **위험 이유 문장(RiskReason) 초안**을 붙였다.
- 챗봇은 "왜 위험해?"를 등록된 위험 이유로만 답한다. 이유가 등록되지 않은 유형에는 "아직 등록된 근거가 없어요"라고 답한다.

## 읽는 법

- PDF 파일은 `data/hazard_subtitles/pdf_rag/papers/`에 있다(git에 없음).
- **PDF 쪽**은 뷰어에서 이동할 번호, **인쇄 쪽**은 지면에 찍힌 번호다.
  JOR은 `17:n`(PDF n쪽), HAR은 PDF 1–4쪽 = 인쇄 504–507, ITU는 PDF 3–12쪽 = 인쇄 1–10, FLA(Binnie-2002)는 인쇄 쪽 표기가 없다.
  W79·F05·F25·W05는 PDF 쪽 = 인쇄 쪽이다.
- **시작 → 끝 문구**는 색인이 읽는 글자 그대로다(줄바꿈은 공백 하나). 구절은 시작 문구부터 끝 문구 **바로 앞**까지다.
  끝 문구는 다음 문장의 첫머리다.
  W79는 스캔본 OCR이라 띄어쓰기가 붙은 곳(`ofparoxysmal`, `ofGrating`)이 있다. 뷰어 검색이 안 되면 앞 낱말 몇 개로 찾는다.
- 모든 시작·끝 문구는 색인과 같은 방식으로 확인했다.
  - 쪽의 글자 블록을 이어 붙여 찾는다.
  - 시작 문구는 그 쪽에서 한 번만 나온다.
  - 시작·끝 문구는 40자 이하다.
- **근거 성격** 분류: 실험 결과 / 저자 해석·가설 / 문헌 종합(리뷰) / 전문가 합의 / 지침·지침 해설 / 사례 보고.
- **역할**(제안):

  | 역할 | 뜻 |
  | --- | --- |
  | 근거(support) | 이유 문장을 원문이 직접 말한다 |
  | 참고(reference) | 관련 있지만 간접적이다 |
  | 대조(contrast) | 이유와 엇갈리는 원문이다 |
  | 해석 주의(caveat) | 이유를 읽을 때 붙일 단서다 |

- **코드 제안**은 기존 카드 다음 번호다.
  - 노션 근거 DB에 같은 번호가 있으면 다음 번호로 바꾼다.
  - 위험 이유 ID는 `RR-규칙ID-번호`다.
  - "재사용"은 이미 등록된 카드의 구절에 같은 내용이 있어 새 카드 없이 그 카드를 이유에 잇자는 제안이다.

## 결정 (2026-12-11 사용자)

1. 역할 `caveat`(해석 주의): 기준(Criterion)에는 쓰지 않고 위험 이유에만 쓰는 지금 방식 그대로.
2. 공통 이유: 유형마다 복사하지 않는다. 공통 RiskReason 노드 하나(`RR-COMMON-1`)를 만들어 모든 위험 유형에서 잇는다.
   공통 카드(§0의 F25-2, JOR-7, F05-2 등)는 아직 검증 전이라 노드는 만들지 않고 구조만 준비했다
   (`config/kg_mapping.yaml`의 `common_risk_reasons: []`). 등록하면 유형별 이유보다 먼저, "(모든 유형 공통)"을 붙여 답한다.
3. 재사용: 기존 카드 요지가 이유를 그대로 말하면 재사용한다(W05-1, W79-2 등). 요지에 없는 해석을 쓰면 새 카드로 한다(W79-4는 새 카드).
4. F05 p. 15의 "Graf et al. (59)" 인용 오류(참고문헌 59번은 De Graaf 외, 남아공 민족별 EEG 반응): 카드를 만들지 않는다.
5. HAR-3, F05-10: 나중에 문장 단위로 카드를 나눈다(HAR-3 대조 / HAR-4 참고, F05-10 참고 / F05-15 대조). 이번엔 넣지 않는다(§4).
6. 문장 수정(초안에만 반영): RR-O04-1은 "…자극한다는 설명이 있어요. 다만 색의 역할은 연구마다 엇갈려요"로,
   RR-O01-1은 "가장 위험해요" 대신 "가장 잘 일으킨다고 알려져 있어요"로.

**등록할 때 정한 것(12-11)**
- 카드 구절은 각 카드의 "시작 → 끝"만 넣었다. "보조" 구절(W79-4 PDF 2, W79-7 PDF 10)은 읽기 도움으로 이 문서에만 남겼다
  (W79-7은 사용자 지시대로 PDF 8의 두 구절). W79-10의 PDF 21 둘째 구절은 한계의 "예비 결과" 근거라 카드 구절로 넣었다(12-11 결정).
- W79-7의 환자 M.T. 재검사 문장은 PDF 8쪽 맨 끝에서 끝나 끝 문구가 없다. 색인은 끝 문구가 빈 문자열이면 그 쪽 끝까지 읽는다.
- F25-10은 `hazard_research.json`의 규칙 출처를 고치지 않고, 매핑의 `added_sources`와 규칙 `reference`로 정적 공간 패턴 참고에
  이었다(기존 규칙 단위 참고 W05-2와 같은 방식, 답에는 "규칙 배경 참고(기준값의 근거 아님)"으로 나온다).
- 새 카드의 구절은 모두 `rules: []`로 표시해 규칙 근거 검색(PDF 검색)에 쓰지 않는다. 위험 이유 답에만 쓴다.

---

## 검증 체크리스트 (논문별)

새 카드만 적었다. 재사용 카드는 이미 등록된 구절이라 확인은 선택이다(각 절에 표시).

### W79 · `Wilkins-1979.pdf` (Brain 102(1), 1979, 스캔본 OCR)
- ☑ W79-3 · Wilkins-1979.pdf · PDF 1 (인쇄 1)
- ☑ W79-4 · Wilkins-1979.pdf · PDF 4 (인쇄 4) — 보조 PDF 2는 카드 구절로 넣지 않음
- ☑ W79-5 · Wilkins-1979.pdf · PDF 7 (인쇄 7)
- ☑ W79-6 · Wilkins-1979.pdf · PDF 8 (인쇄 8)
- ☑ W79-7 · Wilkins-1979.pdf · PDF 8 (인쇄 8) 두 구절 — 수정 후 확정. M.T. 재검사 구절은 12-11 사용자 재확인: 맞음(표현 한정)
- ☑ W79-8 · Wilkins-1979.pdf · PDF 12 (인쇄 12) — 수정 후 확정(환자 2명, 실험마다 1명)
- ☑ W79-9 · Wilkins-1979.pdf · PDF 19 (인쇄 19)
- ☑ W79-10 · Wilkins-1979.pdf · PDF 21 (인쇄 21) 두 구절 — 12-11 결정: 같은 쪽 둘째 구절(예비 결과)도 카드 구절로 넣음
- ☑ W79-11 · Wilkins-1979.pdf · PDF 23 (인쇄 23) — RR-O07-4에서 근거
- ☑ (기전 생략 표시) · Wilkins-1979.pdf · PDF 4–5 (인쇄 4–5) — 카드 없이 W79-4 한계에 적음

### F05 · `Fisher2005.pdf` (Epilepsia 2005 리뷰, 첨부 원고)
- ☐ F05-2 · Fisher2005.pdf · PDF 9 (인쇄 9)
- ☐ F05-3 · Fisher2005.pdf · PDF 9 (인쇄 9)
- ☐ F05-4 · Fisher2005.pdf · PDF 11 (인쇄 11)
- ☐ F05-5 · Fisher2005.pdf · PDF 5 (인쇄 5), PDF 20 (인쇄 20)
- ☐ F05-6 · Fisher2005.pdf · PDF 12 (인쇄 12)
- ☐ F05-7 · Fisher2005.pdf · PDF 12 (인쇄 12)
- ☐ F05-8 · Fisher2005.pdf · PDF 13 (인쇄 13)
- ☐ F05-9 · Fisher2005.pdf · PDF 21 (인쇄 21)
- ☐ F05-10 · Fisher2005.pdf · PDF 20 (인쇄 20) — 결정 5: 문장 단위로 F05-10(참고)·F05-15(대조)로 나눈 뒤 검증
- ☐ F05-11 · Fisher2005.pdf · PDF 11 (인쇄 11)
- ☐ F05-12 · Fisher2005.pdf · PDF 9 (인쇄 9)
- ☐ F05-13 · Fisher2005.pdf · PDF 9 (인쇄 9)
- ☐ F05-14 · Fisher2005.pdf · PDF 8 (인쇄 8)

### F25 · `Fisher-consensus.pdf` (Epilepsia 2025 전문가 합의)
- ☐ F25-2 · Fisher-consensus.pdf · PDF 9 (인쇄 9)
- ☐ F25-3 · Fisher-consensus.pdf · PDF 9 (인쇄 9)
- ☑ F25-4 · Fisher-consensus.pdf · PDF 3 (인쇄 3), PDF 6 (인쇄 6) — 수정 후 확정(모집·검사 조건 복원)
- ☑ F25-5 · Fisher-consensus.pdf · PDF 11 (인쇄 11) — 수정 후 확정(Table 4 내부, "초과"). 이번엔 정적 공간 패턴에만 연결
- ☐ F25-6 · Fisher-consensus.pdf · PDF 9 (인쇄 9)
- ☐ F25-7 · Fisher-consensus.pdf · PDF 9 (인쇄 9)
- ☐ F25-8 · Fisher-consensus.pdf · PDF 9 (인쇄 9)
- ☐ F25-9 · Fisher-consensus.pdf · PDF 9 (인쇄 9)
- ☑ F25-10 · Fisher-consensus.pdf · PDF 10 (인쇄 10) — 수정 후 확정("VPS의 특수한 하위 유형"). 정적 공간 패턴 참고 카드
- ☐ F25-11 · Fisher-consensus.pdf · PDF 6 (인쇄 6)

### W05 · `Wilkins2005.pdf` (Epilepsia 2005, 지침 검토)
- ☐ W05-3 · Wilkins2005.pdf · PDF 3 (인쇄 3)
- ☐ W05-4 · Wilkins2005.pdf · PDF 4 (인쇄 4)
- ☐ W05-5 · Wilkins2005.pdf · PDF 7 (인쇄 7)
- ☐ W05-6 · Wilkins2005.pdf · PDF 8 (인쇄 8)

### JOR · `3694790.pdf` (Jordan & Vanderheiden 2024, ACM TACCESS 17(3))
- ☐ JOR-7 · 3694790.pdf · PDF 3 (인쇄 17:3)
- ☐ JOR-8 · 3694790.pdf · PDF 6 (인쇄 17:6)
- ☐ JOR-9 · 3694790.pdf · PDF 22 (인쇄 17:22)
- ☐ JOR-10 · 3694790.pdf · PDF 8 (인쇄 17:8)
- ☐ JOR-11 · 3694790.pdf · PDF 3 (인쇄 17:3)
- ☐ JOR-12 · 3694790.pdf · PDF 14 (인쇄 17:14)
- ☐ JOR-13 · 3694790.pdf · PDF 25 (인쇄 17:25)
- (선택) JOR-14 · 3694790.pdf · PDF 25 (인쇄 17:25) — JOR-6 재사용 대신 새 카드로 할 때

### HAR · `Harding-2010.pdf` (Applied Ergonomics 41, 2010)
- ☐ HAR-3 · Harding-2010.pdf · PDF 2 (인쇄 505) — 결정 5: 문장 단위로 HAR-3(대조)·HAR-4(참고)로 나눈 뒤 검증

### FLA · `Binnie-2002.pdf` (Binnie 외 2002, 인쇄 쪽 표기 없음)
- ☐ FLA-3 · Binnie-2002.pdf · PDF 2 (표기 없음)
- ☐ FLA-4 · Binnie-2002.pdf · PDF 2 (표기 없음)

### ITU · `ITU.pdf` (Rec. ITU-R BT.1702-3)
- 새 카드 없음(ITU-7·ITU-5 재사용 제안)

---

## 0. 모든 유형에 공통인 이유 후보

#### F25-2 · 강하고 규칙적인 신경 발화가 발작을 일으킨다
- 요지: 시각 자극은 강하고 규칙적인(리듬 있는) 신경 발화를 일으키고, 감수성 있는 사람이 깜빡이는 빛이나 특정 무늬를 보면 발작이 생긴다. 편두통과 달리 발작에는 자극이 규칙적이어야 한다.
- 파일·쪽: `Fisher-consensus.pdf` · PDF 9 · 인쇄 9 · §5.3 앞 문단
- 시작 → 끝: `Visual stimulation gives rise to strong` → `5.3 | Flicker`
- 근거 성격: 전문가 합의(인용 문헌 76·39)
- 한계: 감수성 있는 사람에 대한 설명이다. 발생 확률이나 기준값은 없다.
- 대상 유형: 모든 유형
- 역할: 근거

#### JOR-7 · 발작의 두 조건: 충분한 신경 집단과 동기화
- 요지: 발작을 일으키려면 시각피질의 임계 수 이상 신경세포가 자극돼야 하고(자극받는 시야 면적과 대응), 그 활동이 충분히 규칙적·동기화돼야 한다. 규칙적인 점멸·깜빡임·진동·위상 반전·뚜렷한 정지 무늬가 동기화를 만든다.
- 파일·쪽: `3694790.pdf` · PDF 3 · 인쇄 17:3 · §2
- 시작 → 끝:
  - (1) `Firstly, to precipitate a seizure, a` → `Secondly, the activity of the`
  - (2) `Secondly, the activity of the neurons` → `Television and video games have long`
- 근거 성격: 문헌 종합(지침 비교 논문의 배경 정리, 인용 [111]·[27]·[32])
- 한계: 리뷰의 요약이다. 임계 수는 수치로 주지 않는다.
- 대상 유형: 모든 유형(면적 이유는 O01·O07·O08)
- 역할: 근거

#### F05-2 · 과동기화 가설
- 요지: 너무 많은 세포가 한꺼번에 함께 발화하면(과동기화) 억제 기전이 감당하지 못해 동기화된 발화가 퍼진다고 추정한다.
- 파일·쪽: `Fisher2005.pdf` · PDF 9 · 인쇄 9 · V. Mechanisms
- 시작 → 끝: `It is presumably when excessive` → `The visual cortex is located`
- 근거 성격: 문헌 종합(원문이 "presumably"로 추정임을 밝힘)
- 한계: 추정이다. 어느 자극 조건에서 그렇게 되는지 수치는 없다.
- 대상 유형: 모든 유형
- 역할: 근거(이유 문장에 "추정"이라고 적을 때)

#### F05-3 · 기전은 부분적으로만 알려져 있다
- 요지: 빛 점멸이 왜 발작을 일으키는지는 부분적인 답만 있고, 환자 대상 세포 수준 연구는 윤리·실무 제약으로 어렵다.
- 파일·쪽: `Fisher2005.pdf` · PDF 9 · 인쇄 9 · V. Mechanisms 첫 문단
- 시작 → 끝: `Why does a light flash induce` → `Animal models of photic-induced`
- 근거 성격: 문헌 종합
- 한계: 없음(그 자체가 한계 진술이다)
- 대상 유형: 모든 유형
- 역할: 해석 주의

#### F05-4 · 자극은 발작을 유발할 뿐 뇌전증을 만들지 않는다
- 요지: 빛·무늬 자극이 감수성 있는 사람에게 발작을 유발한다는 근거는 많지만, 자극이 뇌전증(자발적으로 반복되는 발작)을 만든다는 근거는 없다.
- 파일·쪽: `Fisher2005.pdf` · PDF 11 · 인쇄 11 · V절 끝
- 시작 → 끝: `Evidence is substantial from` → `VI. Characteristics of the Stimuli`
- 근거 성격: 문헌 종합
- 대상 유형: 모든 유형
- 역할: 해석 주의

#### F05-5 · 광과민성이 있어도 대부분은 발작을 겪지 않는다
- 요지: 광과민성(EEG 반응)의 유병률은 광유발 발작보다 훨씬 높고, 광과민성이 있는 사람 대부분은 발작을 겪지 않는다.
- 파일·쪽:
  - (1) `Fisher2005.pdf` · PDF 5 · 인쇄 5 · IV. Epidemiology
  - (2) 같은 파일 · PDF 20 · 인쇄 20
- 시작 → 끝:
  - (1) `The prevalence of photosensitivity is` → `For the most part, asymptomatic`
  - (2) `Most people with photosensitivity` → `The prevalence of photoconvulsive`
- 근거 성격: 문헌 종합
- 대상 유형: 모든 유형
- 역할: 해석 주의(F05-1과 함께)

#### F25-4 · PPR은 발작의 위험 요인일 뿐 진단이 아니다 ☑ (12-11 수정 후 확정)
- 요지:
  - PPR은 발작의 위험 요인일 뿐이다.
  - 시각 유발 발작(VPS)이 있는 사람을 EEG 검사실에서 충분히 검사하면 약 90%가 PPR을 보인다.
  - 반대로 EEG 검사를 의뢰받은 PPR 양성자 중 VPS가 있던 사람은 약 3분의 2였다.
  - PPR은 발작 문턱이 낮다는 뜻이고, 상응하는 임상 근거가 없으면 그것만으로 뇌전증 진단이 아니다.
- 파일·쪽:
  - (1) `Fisher-consensus.pdf` · PDF 3 · 인쇄 3
  - (2) 같은 파일 · PDF 6 · 인쇄 6
- 시작 → 끝:
  - (1) `A PPR is only a risk factor` → `A hospital-based survey`
  - (2) `Clinicians should be aware that a PPR` → `A European expert group`
- 근거 성격: 전문가 합의(설명·권고). 새 실험 결과처럼 쓰지 않는다.
- 한계: EEG 검사를 의뢰받은 집단의 비율이라 일반 인구나 시청자의 발작 확률이 아니다.
- 대상 유형: 모든 유형(특히 W79처럼 PPR로 잰 연구를 쓸 때). 등록: RR-O07-1 해석 주의
- 역할: 해석 주의

#### W05-3 · 발작 확률은 EEG 파형으로 추정한다
- 요지: 발작을 일으키지 않고 두피 EEG의 특정 뇌전증형 파형으로 발작 확률을 추정할 수 있다(그래서 실험 근거 대부분이 EEG 반응이다).
- 파일·쪽: `Wilkins2005.pdf` · PDF 3 · 인쇄 3
- 시작 → 끝: `The probability of epileptic seizures` → `The probability of epileptiform`
- 근거 성격: 지침 해설(저자 설명)
- 대상 유형: 모든 유형
- 역할: 해석 주의

#### W05-4 · 조건들은 서로 독립이 아니다(최악 추정)
- 요지: 여러 자극 조건의 효과가 서로 독립이라는 가정은 거의 확실히 틀리다. 한 조건을 볼 때 나머지는 가장 유발하기 쉬운 값에 두었으므로 위험을 곱한 값은 최악의 추정이다.
- 파일·쪽: `Wilkins2005.pdf` · PDF 4 · 인쇄 4
- 시작 → 끝: `The assumption that the various` → `We will now consider in turn`
- 근거 성격: 지침 해설(저자 판단)
- 대상 유형: 모든 유형
- 역할: 해석 주의

#### JOR-8 · 실험은 한 번에 한 조건만 바꿨다
- 요지: 대부분 실험이 다른 조건을 매우 자극적인 값에 두고 한 조건씩만 바꿔, 조건 사이의 관계·상쇄는 실험으로 잘 알려져 있지 않다.
- 파일·쪽: `3694790.pdf` · PDF 6 · 인쇄 17:6
- 시작 → 끝: `In general, these experiments tested` → `Using the 2001 ITC guidelines`
- 근거 성격: 문헌 종합
- 대상 유형: 모든 유형(특히 교집합처럼 조건을 합칠 때)
- 역할: 해석 주의

#### F25-5 · 양눈 시야의 약 25% 초과, 약 0.5초 초과일 때 특히 위험 ☑ (12-11 수정 후 확정)
- 요지: Table 4의 자극(점멸·색 변화·무늬)은 양눈 시야의 약 25%를 넘게, 약 0.5초를 넘게 차지하면 특히 발작을 일으키기 쉽다.
- 파일·쪽: `Fisher-consensus.pdf` · PDF 11 · 인쇄 11 · Table 4 내부 마지막 설명
- 시작 → 끝: `The above stimuli are particularly` → `aMaximum risk`
- 근거 성격: 전문가 합의(설명·권고). 새 실험 결과처럼 쓰지 않는다.
- 한계: 시야 비율은 시청 거리·화면 크기에 따라 화면 비율과 다르다(LUMI 면적 %와 바로 같지 않음).
- 대상 유형: 휘도 플래시, 적색 플래시, 정적·동적 공간 패턴. 등록은 정적 공간 패턴(RR-O07-5 참고)만 했다.
  다른 유형은 그 유형을 검증할 때 잇는다.
- 역할: 참고(면적·지속 이유에)

#### F25-3 · 도시·화면 환경은 자연에 없는 자극이 많다
- 요지: 도시 환경과 컴퓨터 화면에는 자연에 드문 깜빡임, 단색에 가까운 강한 색, 줄무늬가 흔하다.
- 파일·쪽: `Fisher-consensus.pdf` · PDF 9 · 인쇄 9
- 시작 → 끝: `In the urban environment and on a` → `Visual stimulation gives rise to strong`
- 근거 성격: 전문가 합의(배경 서술)
- 대상 유형: 모든 유형
- 역할: 참고

**위험 이유 문장 초안(공통, 결정 2: 노드 하나를 모든 유형에 잇는다. 공통 카드 검증 뒤 등록)**
- RR-COMMON-1: "빛이나 무늬 자극이 시각피질에서 강하고 규칙적인 동기화 발화를 일으키면, 광과민한 사람에게 발작이 일어날 수 있어요."
  - 근거: F25-2, JOR-7, F05-2
  - 해석 주의: F05-3, F05-1, F25-4, F05-5

---

## 1. 정적 공간 패턴 (O07) — W79 먼저 · ☑ 2026-12-11 확정·등록

이 절의 카드(W05-1 재사용 포함)와 RR-O07-1~6은 사용자 검증을 거쳐 그래프에 넣었다. 아래는 확정본이다.

모든 W79 카드에 공통인 한계가 있다(W79-1·W79-2와 같다).
- 발작성 EEG 반응(PPR)이며 임상 발작과 같지 않다.
- 실험의 시야각(도)을 영상 픽셀로 바로 바꿀 수 없다.
- 환자 수가 적다(연구마다 1–8명).
- 해석 주의 카드로 F05-1·F25-4를 함께 붙인다.

#### W79-3 · 많은 세포의 동기화 발화와 자극받는 세포 수
- 요지: 이 연구는 다음 가설의 근거를 모은다.
  - 시각으로 유발되는 발작성 EEG 활동은 일차시각피질에서 많은 세포가 동시에 발화해 촉발된다.
  - 그 확률은 자극받는 세포 수와 관련된다.
- 파일·쪽: `Wilkins-1979.pdf` · PDF 1 · 인쇄 1 · Introduction
- 시작 → 끝: `The present investigation describes the` → `The hypothesis is an extension`
- 근거 성격: 저자 가설(논문 전체가 이를 검증)
- 한계: 가설이다. 1979년 지식(고양이·원숭이 세포 기록)에 기댄 추론이다.
- 대상 유형: 정적 공간 패턴(동적 공간 패턴에도 쓸지 결정)
- 역할: 근거

#### W79-4 · 가장 잘 유발하는 줄 간격 = 시각계가 가장 예민한 대역
- 요지: 모든 환자에서 1–4 cycles/degree가 가장 잘 유발했다. 저자는 이것이 역치 대비에서 시각계가 가장 예민한 대역과 같다고 본다. 사인파 격자 유발전위의 최대 진폭 대역과도 맞는다.
- 파일·쪽: `Wilkins-1979.pdf` · PDF 4 · 인쇄 4 · Study 1 Discussion
- 시작 → 끝: `The spatial frequency optimum for` → `The functions relating probability`
- 보조(배경): PDF 2 · 인쇄 2 · Study 1 도입. 역치에서 사람 시각계의 대비 감도가 약 4 cycles/degree에서 최대라는 문장(Campbell & Robson 1968 인용)이다.
  - 시작 → 끝: `At threshold the contrast sensitivity of` → `Procedure. Prints of square-wave`
- 근거 성격: 실험 결과(8명) + 저자 해석
- 한계:
  - 고대비(0.75)·24° 원형 격자·평균 300 cd/m²에서 얻은 결과다.
  - 공간 주파수 양쪽 끝에서 반응이 줄어드는 기전은 원문이 다루지 않는다(아래 기전 생략 표시, 카드 한계에 적었다).
  - 이 구절은 W79-1의 구절(PDF 4) 안에 있다. 결정 3에 따라 요지에 저자 해석이 있어 새 카드로 했다.
- 등록: 보조 구절(PDF 2)은 카드 구절로 넣지 않았다.
- 대상 유형: 정적 공간 패턴
- 역할: 근거
- 함께 볼 기존 카드: HAR-2(반전 막대 자극 최대 민감도 2–3 cycles/degree) → 참고

#### (기전 생략 표시) 공간 주파수 양쪽 끝의 감소
- 원문: 저주파 쪽 기울기가 구형파 성분 모델에서 기대한 것보다 가파르다고만 적었다. "지금 지식으로는 발작 촉발 위치·성질에 대해 알려 주는 것이 거의 없어 자세히 논의하지 않는다"며 넘어간다.
- 위치: `Wilkins-1979.pdf`
  - PDF 4 · 인쇄 4 마지막 문장 `The slope at the low frequency end is`(쪽 끝까지)
  - 이어서 PDF 5 · 인쇄 5 `a straightforward model based on the` → `Study 2. Effects ofGrating`
- 표시: **원문에서 기전 다루지 않음.** 카드로 만들지 않고 이유를 덧붙이지 않는다. ☑ 12-11 확정(W79-4 한계에 적음).
- 참고: 원문이 언급한 것은 저주파 쪽 기울기뿐이다. 고주파 쪽 감소는 따로 적지도 않았다(역시 기전 없음).

#### W79-5 · 밝기가 같은 적·녹 줄무늬는 반응이 없었다
- 요지: 밝기가 같은 빨강·초록 줄무늬 격자는 7명 모두에서 발작성 EEG 활동을 일으키지 않았다. 같은 환자 중 4명은 흑백 격자(평균 130 cd/m², 대비 0.4)에 반응했다.
- 파일·쪽: `Wilkins-1979.pdf` · PDF 7 · 인쇄 7 · Study 3 Results
- 시작 → 끝: `Results. No paroxysmal activity was` → `Indeed Patients D.E. and M.V.D.H.`
- 근거 성격: 실험 결과(7명)
- 한계:
  - 원인은 아래 W79-6처럼 해석이 갈린다.
  - "휘도 대비가 필수"라고 단정하지 않고 "밝기 차이 없는 색 줄무늬는 반응이 없었다"까지만 쓴다.
- 대상 유형: 정적 공간 패턴
- 역할: 근거

#### W79-6 · 등휘도 무반응의 해석은 추측적이다
- 요지: 저자는 Y 계통 관여로 보는 해석이 "매우 추측적"이라고 밝힌다. 다른 설명도 든다.
  - 빨강·초록 빛은 서로의 원뿔세포도 일부 자극한다.
  - 그래서 색 대비 격자가 줄 수 있는 흥분에는 물리적 한계가 있다.
  - 이 한계가 무반응을 설명할 수 있다.
- 파일·쪽: `Wilkins-1979.pdf` · PDF 8 · 인쇄 8 · Study 3 Discussion
- 시작 → 끝: `Discussion. The failure of patients to` → `Study 4. Checkerboards v. Gratings`
- 근거 성격: 저자 해석(추측적이라고 명시)
- 대상 유형: 정적 공간 패턴
- 역할: 해석 주의(W79-5를 쓸 때)

#### W79-7 · 줄무늬가 체크무늬보다 잘 유발한다 ☑ (12-11 수정 후 확정, M.T. 구절 재확인: 맞음·표현 한정)
- 요지: 선행 연구(Wilkins·Andermann·Ives)에서 체크가 길쭉할수록 유발 확률이 커졌고, 같은 환자 1명을 1년 뒤 다시 검사했을 때
  같은 모양이 재현됐다.
- M.T. 문단(12-11 사용자 확인): 방향("줄무늬에 가까울수록 더 유발")을 직접 말하지 않는다. 1년 뒤 다른 조건(원형 윤곽, 16°,
  체크 너비 8′, 사선, 각 6회)으로 재검사했더니 함수 모양이 선행 연구와 본질적으로 비슷했다는 재현 결과다.
- 파일·쪽: `Wilkins-1979.pdf` · PDF 8 · 인쇄 8 · Study 4 (두 구절)
- 시작 → 끝:
  - (1) 선행연구 요약: `They found that the probability of the` → `In the course of an investigation`
  - (2) 환자 M.T. 재검사(12-11 추가): `Patient M.T., who was also the subject` → (PDF 8쪽 끝까지)
    - 끝 문구가 없다. 이 문단은 PDF 8쪽 마지막 문장 "…but the shape of the function is essentially similar."에서 끝난다.
    - 다음 쪽(PDF 9)은 Fig. 3과 Discussion으로 시작한다.
- 보조(저자 설명, 카드 구절로 넣지 않음): PDF 10 · 인쇄 10 · Study 4 Discussion
  - 체크무늬는 여러 방위의 세포를 자극하지만, 각 방위의 세포는 약하게 자극한다.
  - 시작 → 끝: `Thus a checkerboard differs from a` → `The finding that checkerboards and`
- 근거 성격: 선행연구 결과 + 환자 1명 재검사(재현)
- 한계: 두 가지 해석을 저자도 구분하지 못한다(약한 자극 / 방위 사이 억제).
  재검사는 시행 수가 적어 변동이 더 크다(원문 명시).
- 대상 유형: 정적 공간 패턴
- 역할: 근거

#### W79-8 · 겹친 격자는 빛을 두 배 바꿔도 덜 유발한다
- 요지: 두 격자를 겹치면 빛 변화가 단일 격자의 두 배인데도 덜 유발했다. 저자는 방위 선택 세포가 촉발에 관여한다는 가설을 세운다.
- 파일·쪽: `Wilkins-1979.pdf` · PDF 12 · 인쇄 12 · Study 5 Discussion
- 시작 → 끝: `Discussion. Even though the superimposed` → `The origin of the apparent`
- 근거 성격: 실험 결과 + 저자 가설
- 한계: 환자 2명(실험마다 1명)이다. 억제 상호작용의 원인은 해석하기 어렵다고 저자가 적었다.
  - Study 5 참가자: "The two patients who took part in this study"(PDF 10). 12-11 수정.
- 대상 유형: 정적 공간 패턴
- 역할: 근거

#### W79-9 · 대비 0.3 근처에서 확률이 가파르게 오른다
- 요지: 대비를 높이면 발작성 활동 확률이 0.3 근처에서 매우 가파르게 오른다. 저자는 이렇게 추론하고 잠정적이라고 밝힌다.
  - 확률은 피질 전체 흥분 수준에 비례하지 않는다.
  - 대부분의 세포가 포화 근처로 발화할 때 갑자기 오른다.
- 파일·쪽: `Wilkins-1979.pdf` · PDF 19 · 인쇄 19 · Study 8 Discussion(Fig. 7 요약)
- 시작 → 끝: `Discussion. Fig. 7 provides a summary` → `A more direct way to examine`
- 같은 내용의 요약: W79-2 구절(PDF 23 Summary 3항). OCR이 "0·4"를 "004"로 읽는다.
- 근거 성격: 실험 결과(실험 3개, 각 환자 1명) + 저자 추론(잠정적)
- 한계: 고양이 피질 자료와 비교한 추론이다. LUMI의 대비 계산과 정의·단위가 다르다.
- 대상 유형: 정적 공간 패턴
- 역할: 근거(대비가 클수록 위험). 기전 문장은 해석 주의.

#### W79-10 · 무늬가 클수록 확률이 가파르게 오르고, 세포 수 문턱이 있다
- 요지: 무늬 크기를 키우면 확률이 매우 가파르게 오른다. 저자의 가장 단순한 해석은 이렇다.
  - 일정 수의 시각 세포가 활성화되면 발작성 활동이 생긴다.
  - 그 문턱을 넘는 세포 수에 따라 확률이 커진다.
- 파일·쪽: `Wilkins-1979.pdf` · PDF 21 · 인쇄 21 · Study 9 Discussion
- 시작 → 끝: `This being the case, the simplest` → `If the probability of paroxysmal`
- 둘째 구절(12-11 카드 구절로 넣음, 한계의 "예비 결과" 근거): 같은 쪽 `The results of Study 9 are preliminary` → `(2) Patients have very different`
  - 저자가 예비 결과라고 밝힌다.
  - 크기에 따른 확률 증가가 매우 가파르다고 적었다.
- 요약: W79-2 구절(PDF 23 Summary 4항). 크기를 두 배로 키우면 확률이 거의 0에서 거의 1이 된다.
- 근거 성격: 실험 결과 + 저자 해석(예비 결과)
- 한계: 환자마다 곡선이 매우 다르다. 시야각 반지름을 영상 면적(%)으로 바로 바꿀 수 없다.
- 대상 유형: 정적 공간 패턴
- 역할: 근거

#### W79-11 · 결론: 일차시각피질 촉발, 여러 방위를 자극하는 무늬는 덜 유발
- 요지: 대체로 둘 이상의 방위 계통을 자극하는 무늬는 덜 유발한다. 결과는 일차시각피질 촉발 가설과 맞고, 외측슬상핵에만 한정된 촉발과는 맞지 않는다.
- 파일·쪽: `Wilkins-1979.pdf` · PDF 23 · 인쇄 23 · Summary 끝
- 시작 → 끝:
  - (1) `Patterns other than square-wave` → `The above findings are compatible`
  - (2) `The above findings are compatible with` → `Further evidence against a`
- 근거 성격: 저자 요약·결론
- 대상 유형: 정적 공간 패턴
- 역할: 근거(RR-O07-4, 12-11 사용자 결정: "patterns that stimulate more than one orientation system are less epileptogenic", PDF 23)

#### W05-1 재사용 · 오래 보일수록 위험
- 내용: 무늬 반응은 확률적이라 오래 보일수록 위험이 커진다. 정식 연구는 없다고 원문이 밝힌다.
- 위치: 등록된 W05-1 구절. `Wilkins2005.pdf` · PDF 9 · 인쇄 9 · `Pattern duration The response to` 부근.
- 역할: 근거(재사용, 결정 3)

#### F25-10 · 무늬 민감 환자는 시각 유발 발작(VPS)의 특수한 하위 유형 ☑ (12-11 수정 후 확정)
- 요지: 무늬에 민감한 환자는 시각 유발 발작(VPS)의 특수한 하위 유형이다. 뇌전증형 방전이 후두엽에 더 국한되고, 무늬를 볼 때
  눈 불편·어지럼·두통 같은 증상이 있다.
- 파일·쪽: `Fisher-consensus.pdf` · PDF 10 · 인쇄 10 · §5.4
- 시작 → 끝: `Pattern-sensitive patients are a` → `There are also patients who use`
- 근거 성격: 전문가 합의(설명·권고). 새 실험 결과처럼 쓰지 않는다.
- 대상 유형: 정적·동적 공간 패턴. 등록은 정적 공간 패턴의 참고 카드로만 했다(어느 위험 이유의 근거로도 쓰지 않음).
- 역할: 참고

**위험 이유 문장 (정적 공간 패턴) — ☑ 12-11 확정, `config/kg_mapping.yaml`의 `risk_reasons.O07`에 등록**
- RR-O07-1: "줄무늬는 시각피질의 많은 세포를 한꺼번에 자극하고, 자극받는 세포가 많을수록 발작성 뇌파 반응이 일어날 확률이 커진다는 연구 가설이 있어요."
  - 근거: W79-3, W79-10
  - 해석 주의: F05-1, F25-4
- RR-O07-2: "사람 눈이 가장 예민하게 보는 줄 간격의 줄무늬가 발작성 뇌파 반응을 가장 잘 일으켰어요."
  - 근거: W79-4
  - 참고: HAR-2
  - 해석 주의: F05-1
- RR-O07-3: "밝고 어두운 줄의 대비가 클수록 반응이 늘었어요. 이 연구에서 밝기를 맞춘 빨강·초록 줄무늬는 반응을 일으키지 않았어요."
  - 근거: W79-9, W79-5
  - 참고: W79-2
  - 해석 주의: W79-6, F05-1
  - 12-11 수정: 등휘도 적·녹 결과를 모든 색 줄무늬로 넓히지 않는다.
- RR-O07-4: "한 방향 줄무늬가 체크무늬나 겹친 줄무늬보다 반응을 더 잘 일으켰어요. 저자들은 여러 방향을 함께 자극하는 무늬가 덜 유발한다고 정리했어요."
  - 근거: W79-7, W79-8, W79-11
- RR-O07-5: "무늬가 시야에서 차지하는 면적이 클수록 반응 확률이 가파르게 커졌어요."
  - 근거: W79-10
  - 참고: W79-2, F25-5
- RR-O07-6: "무늬 반응은 확률적이라 오래 보일수록 위험이 커진다고 봐요. 2005년 지침 검토 당시에는 이를 직접 다룬 정식 연구가 없었어요."
  - 근거: W05-1
- F25-10: 정적 공간 패턴의 참고 카드(규칙 단위 참고). 어느 위험 이유의 근거로도 쓰지 않는다.

---

## 2. 휘도 플래시 (O01)

#### F25-6 · 가장 잘 보이는 깜빡임이 가장 강한 발화를 만든다
- 요지: 강한 신경 발화를 일으키는 자극은 대개 가장 잘 보이는 자극이다. 깜빡임은 초당 약 16번일 때 가장 잘 보이고, 이 빈도가 눈부심·발작을 가장 잘 일으킨다. 환자는 초당 3번에서 약 60번까지 민감할 수 있고, 가장 흔한 유발 빈도는 10–20 Hz다.
- 파일·쪽: `Fisher-consensus.pdf` · PDF 9 · 인쇄 9 · §5.3 Flicker
- 시작 → 끝: `The visual stimuli that cause strong` → `The larger the area of the retina`
- 근거 성격: 전문가 합의
- 한계: 이 구절 뒷부분은 F25-1 구절(`Patients can be sensitive to flashes`)과 겹친다.
- 대상 유형: 휘도 플래시(적색 플래시에도 쓸지 결정)
- 역할: 근거

#### F25-7 · 망막 면적이 넓을수록, 시선 중심일수록 위험
- 요지: 깜빡임을 받는 망막 면적이 넓을수록 불편·발작 위험이 크고, 같은 빛도 시선 중심에 있을 때가 주변보다 위험하다.
- 파일·쪽: `Fisher-consensus.pdf` · PDF 9 · 인쇄 9
- 시작 → 끝: `The larger the area of the retina` → `Risk increases with high luminance`
- 근거 성격: 전문가 합의
- 대상 유형: 휘도 플래시
- 역할: 근거

#### F25-8 · 밝을수록, 명암 대비가 클수록 위험
- 요지: 위험은 휘도가 높을수록, 밝은 때와 어두운 때의 대비가 클수록 커진다. 대비가 낮으면 위험이 작다.
- 파일·쪽: `Fisher-consensus.pdf` · PDF 9 · 인쇄 9
- 시작 → 끝: `Risk increases with high luminance` → `A light that keeps a constant`
- 근거 성격: 전문가 합의
- 대상 유형: 휘도 플래시
- 역할: 근거

#### F05-6 · 반복 빈도는 밝기 다음으로 중요하다
- 요지: 점멸·무늬의 반복 빈도는 밝기 다음으로 광유발 발작에 큰 영향을 준다. 유발 범위는 보통 초당 15–25번이고, 일부 환자는 65번까지 민감하다.
- 파일·쪽: `Fisher2005.pdf` · PDF 12 · 인쇄 12 · VI.B
- 시작 → 끝: `Repetition rate of flash or pattern is` → `Flashes at rates up to 45`
- 근거 성격: 문헌 종합
- 대상 유형: 휘도 플래시
- 역할: 근거

#### F05-7 · 밝은 빛·고대비 자극이 더 잘 유발
- 요지: 연구들은 어두운 빛보다 밝은 빛에서 발작이 더 잘 생긴다는 데 일치한다. 고대비 자극이 밝은 배경 위의 밝은 빛보다 잘 유발한다.
- 파일·쪽: `Fisher2005.pdf` · PDF 12 · 인쇄 12 · VI.A
- 시작 → 끝:
  - (1) `The few studies that have addressed` → `A variety of different units`
  - (2) `High-contrast stimuli are more likely` → `Chatrian and associates`
- 근거 성격: 문헌 종합
- 대상 유형: 휘도 플래시
- 역할: 근거

#### FLA-3 · 초당 3번 이하는 드물고 그 위에서 급히 늘어난다
- 요지: 초당 3번 이하 점멸에 민감한 환자는 적고, 그 위로는 민감한 환자 수가 빠르게 늘어난다.
- 파일·쪽: `Binnie-2002.pdf` · PDF 2 · 인쇄 쪽 표기 없음 · 그림 1 아래
- 시작 → 끝: `Note that few patients are sensitive` → `Modulation Depth`
- 근거 성격: 지침 해설(환자 자료 그림 설명)
- 대상 유형: 휘도 플래시
- 역할: 참고

**위험 이유 문장 초안 (휘도 플래시)**
- RR-O01-1: "눈에 가장 잘 보이는 빠르기(초당 십여 번)의 깜빡임이 신경 발화를 가장 강하게 일으켜, 발작을 가장 잘 일으킨다고 알려져 있어요."
  - 12-11 수정: "가장 위험해요" 대신 "가장 잘 일으킨다고 알려져 있어요".
  - 근거: F25-6, F05-6
  - 참고: FLA-3
- RR-O01-2: "밝을수록, 밝고 어두운 차이가 클수록 위험이 커져요."
  - 근거: F25-8, F05-7
- RR-O01-3: "깜빡이는 빛이 눈에 닿는 면적이 넓을수록, 시선 중심에 가까울수록 위험이 커져요."
  - 근거: F25-7
  - 참고: F25-5

---

## 3. 교집합 (O02) · 빠른 장면 전환 (O03)

**교집합(O02): 근거 없음.**
- 휘도 플래시와 빠른 장면 전환이 함께 있을 때 더 위험하다는 원문은 등록된 PDF에 없다.
- 가장 가까운 것은 다음 둘이다.
  - ITU-7: 깜빡임을 만드는 빠른 컷은 플래시와 같은 제약을 받는다.
  - JOR-8: 조건 사이 관계는 잘 모른다.
- 위험 이유를 등록하지 않으면 챗봇은 "아직 등록된 근거가 없어요"라고 답한다.

#### ITU-7 재사용 · 빠른 컷도 깜빡임을 만들면 위험
- 내용: 빠른 컷처럼 급히 바뀌는 화면은 화면 영역이 깜빡이게 되면 유발적이다. 이때 플래시와 같은 제약을 적용한다.
- 위치: 등록된 ITU-7 구절. `ITU.pdf` · PDF 5 · 인쇄 3 · `Rapidly changing image sequences (for` → `It should be noted that the level`.
- 역할: 근거(재사용)

#### JOR-9 · 장면 전환은 화면 대부분이 바뀌는 점멸이다
- 요지:
  - 장면 전환은 화면 대부분이 중간 이상 수준으로 깜빡이는 것과 같다.
  - 일본 지침은 장면 전환을 초당 3번으로 제한한다. 1.5 Hz 점멸에는 환자의 2%만 반응한다는 근거다.
  - 다른 지침보다 보수적이다.
- 파일·쪽: `3694790.pdf` · PDF 22 · 인쇄 17:22 · Table 3 아래
- 시작 → 끝: `Scene changes involve most of the` → `Intermediate flashes in the Japan`
- 근거 성격: 지침 해설
- 대상 유형: 빠른 장면 전환
- 역할: 근거

**위험 이유 문장 초안 (빠른 장면 전환)**
- RR-O03-1: "빠른 장면 전환은 화면 넓은 부분을 한꺼번에 바꿔 깜빡임처럼 작용할 수 있어요."
  - 근거: ITU-7, JOR-9

**카드로 만들지 않음(결정 4)**
- `Fisher2005.pdf` · PDF 15 · 인쇄 15 · `In the study of Graf et al. (59)` → `Internal psychological`
  - 내용: TV 발작은 고강도 반복 점멸, 빠른 움직임, 빠른 장면 전환, 줄무늬와 함께 일어났다.
  - 문제: 인용 번호 59는 참고문헌 목록에서 De Graaf 외(남아공 민족별 EEG 반응)다. 원문 인용이 맞지 않는다.

---

## 4. 적색 플래시 (O04)

#### JOR-10 · 짙은 빨강은 밝기 차이가 작아도 위험할 수 있다
- 요지:
  - 짙은 장파장 빨강을 쓰는 점멸은 두 상태의 밝기 차이가 작아도 위험할 수 있다.
  - 장파장 빨강은 단·중파장 원뿔세포의 억제 없이 장파장 원뿔세포만 자극한다.
  - 그래서 광과민 반응 위험이 커진다.
- 파일·쪽: `3694790.pdf` · PDF 8 · 인쇄 17:8 · §3
- 시작 → 끝: `Flashes that involve a deep` → `All the current guidelines mention`
- 근거 성격: 문헌 종합(인용 [89]·[91]·[15]·[24]·[41])
- 대상 유형: 적색 플래시
- 역할: 근거

#### F05-8 · 빨간 깜빡임이 같은 세기의 파랑·흰색보다 잘 유발
- 요지:
  - 660–720 nm 빨간 깜빡임은 같은 전체 세기의 파랑·흰색보다 발작을 잘 일으킨다.
  - 일부 연구는 색이 큰 차이를 만든다는 데 반대한다.
  - 뇌전증 종류에 따라 밝기나 색의 중요도가 다르다.
- 파일·쪽: `Fisher2005.pdf` · PDF 13 · 인쇄 13 · VI.C
- 시작 → 끝: `Red colored flicker, at wavelengths` → `Individual differences in the effects`
- 근거 성격: 문헌 종합(근거와 반론이 한 구절에)
- 대상 유형: 적색 플래시
- 역할: 근거(반론 문장은 F05-9와 함께 대조로 알린다)

#### F25-9 · 밝기가 같아도 색이 번갈아 바뀌면 위험할 수 있다
- 요지: 조도가 일정해도 색이 번갈아 바뀌는 빛은 위험할 수 있다. 위험은 두 색의 CIE 1976 UCS 색도 차이에 달려 있다.
- 파일·쪽: `Fisher-consensus.pdf` · PDF 9 · 인쇄 9 · §5.3 끝
- 시작 → 끝: `A light that keeps a constant` → `5.4 | Patterns`
- 근거 성격: 전문가 합의
- 대상 유형: 적색 플래시
- 역할: 근거

#### JOR-11 · 포켓몬 사건: 작은 휘도 차의 빨강·파랑 12 Hz 교대
- 요지: 큰 빨강·파랑 화면이 12 Hz로 번갈아 바뀌었고 두 상태의 휘도 차는 25 cd/m²로 비교적 작았다. 이것이 유발 원인으로 밝혀졌다.
- 파일·쪽: `3694790.pdf` · PDF 3 · 인쇄 17:3 · §2
- 시작 → 끝: `A sequence of 12 Hz alternation` → `Guidelines were subsequently updated`
- 근거 성격: 사례 보고(문헌 종합)
- 대상 유형: 적색 플래시
- 역할: 참고

#### JOR-12 · 빨강 효과는 색도 차이로도 설명된다
- 요지: Haigh·Cooper·Wilkins는 빨강이 더 위험하다던 Parra 외의 결과를 색도 차이로 다시 그렸다. PPR 발생은 색도 차이와도 상관이 있었고 분산의 75%를 설명했다. 색도 차이와 장파장 빨강의 효과는 더 연구가 필요하다.
- 파일·쪽: `3694790.pdf` · PDF 14 · 인쇄 17:14 · §6.1.2
- 시작 → 끝: `In Haigh, Cooper, and Wilkins [36]` → `6.1.3 Greater Screen Contrast`
- 근거 성격: 문헌 종합(재분석 소개)
- 대상 유형: 적색 플래시
- 역할: 해석 주의

#### F05-9 · 색의 역할은 논란이다
- 요지: 빨강이나 빨강·파랑 교대가 발작을 일으킨다고 보는 쪽이 있고, 밝기를 맞추면 그렇지 않다고 보는 쪽이 있다.
- 파일·쪽: `Fisher2005.pdf` · PDF 21 · 인쇄 21
- 시작 → 끝: `Color is a controversial factor.` → `Rare patients self-induce PPIS`
- 근거 성격: 문헌 종합
- 대상 유형: 적색 플래시
- 역할: 대조

#### F05-10 · 포켓몬 이후 색 변화 권고, 그러나 등휘도 색은 유발 안 한다고 봄
- 요지: 포켓몬 사건에서 색 교대가 휘도 교대만큼 중요해 보여 초당 3번 넘는 색 변화를 피하라는 권고가 생겼다. 다만 완전히 같은 밝기의 색은 유발하지 않는다고 여겨졌다.
- 파일·쪽: `Fisher2005.pdf` · PDF 20 · 인쇄 20
- 시작 → 끝: `Based upon the Pocket Monster incident` → `Following the Pocket Monster incident`
- 근거 성격: 문헌 종합(권고 배경)
- 대상 유형: 적색 플래시
- 역할: 참고(뒷문장은 F25-9와 엇갈린다 → 대조로 쓸지 결정)
- 결정 5(12-11): 문장 단위로 나눈다. 앞 문장(색 변화 권고)은 F05-10 참고, 뒷 문장(등휘도 색은 유발 안 함)은 F05-15 대조. 이번엔 넣지 않음.

#### HAR-3 · 밝기를 맞추면 색 차이가 없었으나 장파장 빨강은 더 유발
- 요지: 저자 연구에서는 밝기를 비슷하게 하고 필터를 원뿔세포 감도에 맞추면 색에 따른 유의한 차이가 없었다. 그러나 장파장 빨강은 낮은 휘도에서도 더 유발한다고 보고됐다(Takahashi & Tsukahara 1980 인용).
- 파일·쪽: `Harding-2010.pdf` · PDF 2 · 인쇄 505
- 시작 → 끝: `In our studies there was no` → `Patients are, mainly sensitive`
- 근거 성격: 실험 결과 요약 + 문헌 인용(엇갈리는 두 문장이 한 구절에)
- 대상 유형: 적색 플래시
- 역할: 대조(앞 문장) / 참고(뒷 문장). 둘 중 하나로 정해야 한다.
- 결정 5(12-11): 문장 단위로 나눈다. 앞 문장(밝기 맞추면 차이 없음)은 HAR-3 대조, 뒷 문장(장파장 빨강 더 유발)은 HAR-4 참고. 이번엔 넣지 않음.

**위험 이유 문장 초안 (적색 플래시)**
- RR-O04-1: "짙은 붉은빛은 밝기 차이가 작아도 눈의 장파장 원뿔세포만 강하게 자극한다는 설명이 있어요. 다만 색의 역할은 연구마다 엇갈려요."
  - 12-11 수정: 단정 대신 "설명이 있어요"와 엇갈림을 함께 쓴다.
  - 근거: JOR-10, F05-8
  - 대조: F05-9, HAR-3
  - 해석 주의: JOR-12
- RR-O04-2: "밝기가 같아도 색이 빠르게 번갈아 바뀌면 위험할 수 있고, 두 색의 차이가 클수록 위험이 커진다고 봐요."
  - 근거: F25-9
  - 참고: JOR-11
  - 대조: F05-10

---

## 5. 휘도 연장 (O05) · 적색 연장 (O06)

#### ITU-5 재사용 · 오래 이어지는 깜빡임의 누적 위험
- 내용: 긴 시간에 걸친 누적 위험 수준은 알려지지 않았다. 의학 의견대로 깜빡임이 길수록 위험이 커진다면, 지침에 맞아도 5초 넘는 점멸은 위험할 수 있다고 계산됐다.
- 위치: 등록된 ITU-5 구절. `ITU.pdf` · PDF 5 · 인쇄 3 · `It should be noted that the level` → `Guideline 2 Potentially harmful`.
- 역할: 근거(재사용)

#### JOR-6 재사용 · 계속되는 깜빡임은 누적 효과가 있을 수 있다
- 내용: 계속되는 깜빡임은 일부 사람에게 누적 효과가 있다. 처음엔 반응이 없던 깜빡임도 오래 보면 반응을 일으킬 수 있다. 세 표준이 5초 넘는 점멸을 언급하지만 기준값은 없다.
- 위치: 등록된 JOR-6 구절(§6.5.5) 안. `3694790.pdf` · PDF 25 · 인쇄 17:25 · `Continued flashing can have a` → `In the HardingFPA tool`.
- 역할: 근거(재사용. 새 카드로 하려면 JOR-14)

#### FLA-4 · 자극 면적과 깜빡임 지속 시간도 확률에 영향
- 요지: 발작 확률은 자극받는 망막 면적과 깜빡임 지속 시간에도 영향을 받는다.
- 파일·쪽: `Binnie-2002.pdf` · PDF 2 · 인쇄 쪽 표기 없음
- 시작 → 끝: `The probability of seizures is also` → `Frequency The numbers of patients`
- 근거 성격: 지침 해설
- 대상 유형: 휘도 연장(면적은 휘도 플래시에도)
- 역할: 근거

#### F05-11 · 같은 빈도를 반복하면 반응이 커질 수도 작아질 수도 있다
- 요지: 같은 빈도를 반복하면 광발작 반응이 커질 수도(증강) 작아질 수도(습관화) 있다.
- 파일·쪽: `Fisher2005.pdf` · PDF 11 · 인쇄 11
- 시작 → 끝: `The electroencephalographer should be` → `(95)`
- 근거 성격: 문헌 종합(검사 지침)
- 대상 유형: 휘도 연장·적색 연장
- 역할: 해석 주의

**위험 이유 문장 초안 (휘도 연장)**
- RR-O05-1: "깜빡임이 오래 이어지면 처음엔 반응이 없던 사람도 반응할 수 있다고 봐요. 다만 얼마나 길면 위험한지 정한 기준값은 없어요."
  - 근거: JOR-6, ITU-5, FLA-4
  - 해석 주의: F05-11

**적색 연장(O06): 근거 없음.**
- 붉은 깜빡임이 오래 이어질 때의 위험을 따로 다룬 원문은 등록된 PDF에 없다.
- 가장 가까운 것은 사례 보고 둘이다. 둘 다 지속 시간의 효과를 보여 주지 않으므로 카드로 만들지 않았다.
  - 약 4초 동안의 빨강·파랑 교대(포켓몬 사건): `Fisher2005.pdf` · PDF 6 · 인쇄 6 · `In a Pocket Monstor cartoon` → `Subsequent studies suggested`
  - 같은 사건: `Harding-2010.pdf` · PDF 1 · 인쇄 504 · `The episode contained 4 s of material` → `Of these 560 seventy-six`
- 적색 플래시(§4)와 휘도 연장(§5)의 이유를 함께 쓸지는 사용자 결정이다(원문이 결합 효과를 말하지 않음).

---

## 6. 동적 공간 패턴 (O08)

#### F05-12 · 한 방향으로 흐르는 격자는 유발하지 않고, 방향을 바꾸는 격자는 유발
- 요지: 시선 중심으로 계속 흐르는 격자는 뇌전증형 방전을 일으키지 않았다. 같은 속도로 움직여도 방향을 반복해 바꾸는 격자는 일으켰다(Binnie 외 1985 인용).
- 파일·쪽: `Fisher2005.pdf` · PDF 9 · 인쇄 9 · V. Mechanisms
- 시작 → 끝: `Binnie et al. (71) showed that gratings` → `Wilkins and colleagues (80) argued`
- 근거 성격: 문헌 종합(실험 인용)
- 대상 유형: 동적 공간 패턴
- 역할: 근거

#### F05-13 · 흐르는 무늬는 동기화가 없고, 방향·위상이 바뀌면 동기화된다
- 요지:
  - 흐르는 격자의 윤곽은 피질 세포의 수용장을 드나들며 꾸준한 발화를 만들지만 시간적 동기화는 없다.
  - 방향을 바꾸는 격자는 방향 선택성 때문에 세포 집단의 발화를 동시에 바꾼다.
  - 위상을 바꾸는 격자도 많은 세포의 발화를 동기화한다.
  - 원문은 Wilkins 외의 주장으로 소개한다.
- 파일·쪽: `Fisher2005.pdf` · PDF 9 · 인쇄 9
- 시작 → 끝: `Wilkins and colleagues (80) argued` → `It is presumably when excessive`
- 근거 성격: 문헌 종합(저자 주장 인용, 기전 가설)
- 대상 유형: 동적 공간 패턴
- 역할: 근거

#### F05-14 · 정지 무늬 약 30%, 진동 무늬 약 70%
- 요지: 무늬로 인한 발작은 점멸에 민감한 환자 중 정지 무늬에서 약 30%, 진동 무늬에서 약 70%에서 생긴다.
- 파일·쪽: `Fisher2005.pdf` · PDF 8 · 인쇄 8
- 시작 → 끝: `Seizures induced by patterns occur` → `Individual patients may have`
- 근거 성격: 문헌 종합(Wilkins 1995 인용)
- 대상 유형: 동적 공간 패턴(정적 공간 패턴과 비교)
- 역할: 근거

#### F25-11 · 앞뒤로 진동하는 무늬에 대부분 민감, 매끄럽게 흐르면 큰 위험 아님
- 요지: 무늬가 줄을 가로질러 앞뒤로 진동하면 광자극 민감 환자 대부분이 민감하다. 한 방향으로 매끄럽고 계속 흐르는 무늬는 큰 위험이 아니다.
- 파일·쪽: `Fisher-consensus.pdf` · PDF 6 · 인쇄 6
- 시작 → 끝: `If the pattern vibrates to-and-fro` → `A history of pattern sensitivity`
- 근거 성격: 전문가 합의
- 대상 유형: 동적 공간 패턴
- 역할: 근거

#### W05-5 · 위상 반전·진동·깜빡이는 무늬는 정지 무늬의 약 두 배
- 요지: 위상이 뒤집히거나 진동하거나 깜빡이는 무늬는 정지 무늬보다 발작을 일으킬 가능성이 약 두 배다.
- 파일·쪽: `Wilkins2005.pdf` · PDF 7 · 인쇄 7
- 시작 → 끝: `If it were desired to relax the` → `The rule described in the guidelines`
- 근거 성격: 지침 해설(저자 판단)
- 대상 유형: 동적 공간 패턴
- 역할: 근거

#### W05-6 · 흐르는 무늬로 발작이 났을 수 있는 두 사례(불확실)
- 요지:
  - 흐르는 무늬에 제한이 없어, 흐르는 무늬가 발작을 일으켰을 수 있는 두 사례가 있었다.
  - 끝의 짧은 정지 화면이나 크기 변화로 생긴 깜빡임 때문일 수도 있어 불확실하다.
  - 두 사례 모두 가장 유발하기 쉬운 공간 주파수였고, 무늬가 화면을 채웠다.
- 파일·쪽: `Wilkins2005.pdf` · PDF 8 · 인쇄 8
- 시작 → 끝: `The absence of restriction has` → `The similarity between the two`
- 근거 성격: 사례 보고(저자 검토)
- 대상 유형: 동적 공간 패턴
- 역할: 대조("흐르는 무늬는 위험이 작다"와 엇갈림)

#### JOR-13 · 천천히 한 방향으로 흐르는 무늬는 동기화가 훨씬 적다
- 요지: 사람 시각계는 움직임을 깜빡임과 다르게 지각한다. 천천히 한 방향으로 흐르는 무늬는 정지·진동 무늬보다 신경세포의 동기화된 흥분이 훨씬 적다.
- 파일·쪽: `3694790.pdf` · PDF 25 · 인쇄 17:25 · §6.5.6
- 시작 → 끝: `In the human visual system, motion is` → `The ISO and Ofcom guidelines give`
- 근거 성격: 문헌 종합(인용 [16])
- 대상 유형: 동적 공간 패턴
- 역할: 근거

**위험 이유 문장 초안 (동적 공간 패턴)**
- RR-O08-1: "앞뒤로 흔들리거나 위상이 뒤집히는 무늬는 정지한 무늬보다 더 위험해요. 방향이 바뀔 때마다 많은 신경세포가 한꺼번에 발화하기 때문이라고 봐요."
  - 근거: F05-14, W05-5, F25-11, F05-13
- RR-O08-2: "한 방향으로 매끄럽게 흐르는 무늬는 신경세포를 덜 동기화시켜 위험이 작다고 봐요. 다만 흐르는 무늬로 발작이 났을 수 있는 사례도 있어요."
  - 근거: F05-12, JOR-13, F25-11
  - 대조: W05-6

---

## 추가 후보 문헌 (라이브러리에 없음 — 카드로 만들지 않음)

PDF를 등록한 뒤에만 카드로 쓴다. DOI는 Crossref에서 확인했다.

| 문헌 | DOI |
| --- | --- |
| Porciatti, Bonanni, Fiorentini, Guerrini (2000). Lack of cortical contrast gain control in human photosensitive epilepsy. *Nature Neuroscience* 3, 259–263 | 10.1038/72972 |
| Wilkins, Nimmo-Smith, Tait 외 (1984). A neurological basis for visual discomfort. *Brain* 107(4), 989–1017 | 10.1093/brain/107.4.989 |
| Binnie, Findlay, Wilkins (1985). Mechanisms of epileptogenesis in photosensitive epilepsy implied by the effects of moving patterns. *Electroencephalogr Clin Neurophysiol* 61, 1–6 (F05-12의 원 연구) | 10.1016/0013-4694(85)91065-X |
| Wilkins, Binnie, Darby, Kasteleijn-Nolst Trenité (1990). Inferences Regarding the Visual Precipitation of Seizures, Eye Strain, and Headaches. In *Generalized Epilepsy*, Birkhäuser, 314–326 (F05-13의 원 주장) | 10.1007/978-1-4684-6767-3_22 |
| Takahashi, Tsukahara (1976). Influence of color on the photoconvulsive response. *Electroencephalogr Clin Neurophysiol* 41(2), 124–136 (F05-8 인용 105) | 10.1016/0013-4694(76)90040-7 |
| Binnie, Estevez, Kasteleijn-Nolst Trenité, Peters (1984). Colour and photosensitive epilepsy. *Electroencephalogr Clin Neurophysiol* 58(5), 387–391 (F05-8의 반론 인용 107) | 10.1016/0013-4694(84)90134-2 |
