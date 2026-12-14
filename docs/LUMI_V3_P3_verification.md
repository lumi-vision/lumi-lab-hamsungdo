# LUMI V3 P3 종료 보고서

2026-12-14 · `feat/v3-knowledge-grounding` · 기준 `85cdcf11837d95c064aabcb0216156cb721aa067`

**오프라인 검증에서 pytest 697건 통과, 기존 실패 1건을 확인했다. 웹 표시 JavaScript 8건은 별도로 통과했다.** 신규 모델은 모의 판정으로만 연결했다. 운영 Neo4j 전환과 실제 모델 통합은 미실행이다.

## 1. 변경 파일과 Git Diff

아래는 P2.1 종료 시점의 미커밋 작업본과 비교한 변경이다. HEAD 대비 누적 변경과 구분했다. 보고서와 패치 자체는 패치에서 제외했다.

|파일|추가|삭제|변경 이유|
|---|---:|---:|---|
|`core/explanation/decision.py`|24|0|활성 엔진 목록과 내장 엔진 리비전으로 출처를 확인한다. 신규 모델은 테스트에서만 주입한다.|
|`core/explanation/hazard_subtitles/chat.py`|38|53|문헌 질문을 생성 전에 분리하고 판정 기록이 있는 답변은 확인된 사실과 인용으로 조립한다.|
|`core/explanation/hazard_subtitles/grounding.py`|304|0|질문 분류, 문헌·특징 근거 조립, 직접 인용, 실패 유형 구분을 담당한다.|
|`core/explanation/qa.py`|213|56|구간 기록을 다시 읽고 필요한 근거만 보완한다. 실제 판정과 별도 관찰을 분리하고 영상 집계에서 출처 혼용을 막는다.|
|`core/explanation/subtitles.py`|13|2|판정 출처가 확인된 규칙 엔진만 같은 엔진의 면적 표현을 사용한다. 딥러닝 모의 경로는 관찰문과 검출 사실을 사용한다.|
|`knowledge/rag/pdf_rag.py`|18|2|ITU 문서 필터를 순위 계산 전에 적용하고, 요청 시 허용된 구절과 색인 간 차이를 확인한다.|
|`tests/explanation/test_p3_answers.py`|358|0|저장·재시작, A~D, 출처, QA, 장애, 8종, 실제 로컬 워커를 검증한다.|
|`tests/explanation/test_pipeline_orchestrator.py`|2|1|기존에 통과하던 비활성 모의 경로의 사유 한 줄을 새 출처 정책으로 검증한다. 독립 면적을 건너뛰기 이유로 요구하던 기존 단언을 검출 사실 단언으로 교체했다.|
|`tests/explanation/test_pipeline_subtitles.py`|4|2|기존 면적 문구 테스트의 입력을 같은 버전의 활성 규칙 엔진과 그 측정 기록으로 정정했다. 문구 기대값은 유지했다.|

**9개 파일 · +974 / −116**  
`LUMI_V3_P3.patch` SHA-256 `230ed737c96d937d75939c4097575d711b0ba7674b88c6398f83d245647505cd`

P2.1 기준 사본에서 순방향 적용과 결과 파일 재구성 일치를 확인했다. 현재 작업 트리의 역방향 검사와 `git diff --check`도 통과했다. 작업 트리에는 패치를 실제로 다시 적용하지 않았다. P1·P2·P2.1 패치 해시도 기존 기록과 일치한다.

## 2. 질문 의도별 처리

|질문|처리|
|---|---|
|장면 묘사|저장한 장면 설명을 우선 사용한다. 요청한 경우에 앞뒤 장면·대사를 구분한다. 측정과 논문 검색을 생략한다.|
|왜 위험한가|정적 패턴은 복원한 특징과 측정으로 연구를 선택한다. 다른 유형의 묘사 결합 질문은 관찰문과 승인된 유형 정의를 분리한다.|
|왜 검출됐나|규칙 엔진의 판정 기록과 비교 가능한 측정에 해당 버전의 기준을 연결한다. 딥러닝은 검출 사실과 내부 원인의 확인 한계를 밝힌다.|
|면적·주파수 등|동일 구간 요약을 사용하고 필요한 경우 기존 evidence 경로로 보완한다. 중앙값과 측정 한계를 함께 표시한다.|
|기준·버전|기존 규칙 경로를 사용한다. 딥러닝 모델이 사용한 수치 기준은 가정하지 않는다. ITU 조건은 별도 참고로만 제공한다.|
|PDF·쪽수·권고·원문|선택 구간 또는 명시한 유형과 허용된 카드·구절을 사용한다. ITU 명시 시 ITU 문서만 검색한다. 인쇄 쪽과 PDF 쪽을 구분한다.|
|영상 전체|실제 기록을 센다. 여러 엔진·판정 출처가 있으면 구간별로 출처를 밝히고 공통 판정 기준을 조립하지 않는다.|
|서비스 밖|장면 도구·지식 조회 전에 clarify로 종료한다. 웹이 검사하는 작업·엔진 식별 정보만 유지한다.|

의도 분류는 문장 단서와 기존 유형 별칭, 구간 및 previous_topic을 사용한다. 관찰 특징 ID를 자유문에서 추정하지 않는다. 대화 이력이 제공되지 않으면 이전 문헌의 정확한 구절까지 복원할 수 없다. 표현이 모호한 질문의 분류에는 한계가 있다.

## 3. 판정 출처별 근거 조립

- 규칙 판정은 활성 목록과 내장 엔진 리비전 확인을 거친다. 기준은 해당 엔진으로 한정한다. 타 엔진의 측정은 같은 기준과 비교하지 않는다.
- 딥러닝 모의 판정은 기존 구간 레코드를 운반용으로 사용하고 테스트에서 내부 출처 함수만 대체한다. 테스트 레코드에 있는 vendor 및 버전 값은 신규 모델의 계약이 아니다. 현재 운영 코드에서 신규 모델로 자동 분류하는 경로는 없다.
- 출처 미확정은 검출 사실과 필요한 일반 연구만 제공한다. 정적 패턴이라는 유형으로 판정 방식을 결정하지 않는다.
- 실제 구간의 저장된 장면 키, 프롬프트 버전, 프레임 시각을 P2.1 복원 함수로 확인한다. 반복·대비·간격·방향 및 면적 등의 구조화 근거에서 RiskReason → Claim → Passage → Document로 이어진다. 연구 조건과 한계는 승인 카드에서 사용한다. 연구용 구절은 일반 규칙 경로와 구분한다.
- 독립 측정은 기존 A1 리비전과 출처가 일치하는 요약을 사용한다. pairs가 양수일 때만 무늬를 해석하고 무효 cpd는 수치에서 제외한다. 구간 요약만 남은 경우 개별 표본 시각과 반올림 전 값은 복원하지 않는다. 별도 측정과 ITU 조건의 정의·적용 환경이 일치한다는 증거가 없어 직접 비교하지 않는다.

## 4. CASE A~D 실제 테스트 응답 전문

아래 텍스트는 테스트가 반환한 text 전체다. 관찰과 모델 출처는 Mock이다. A·C의 입력은 화면 비율 20%, 45%, 80%인 가상 표본이다. B·D는 측정 오류를 주입했다. A·B는 반복과 명암 대비를 관찰하고 C·D에서는 확인하지 못했다. 실제 SQLite를 닫고 서비스와 저장소를 다시 생성했다. 각 구간의 질문에 추가 VLM 호출이나 재측정은 없었다.

이 테스트의 generated는 모의 생성기가 선택한 인용 순서를 사용했다는 뜻이다. 문장은 기록과 승인 자료로 조립한다. 사례별 출처 목록은 API의 sources이며 A~D는 별도 PDF 색인을 지정하지 않은 카드 조회다.

### A

**질문**  이 장면에 뭐가 보이고 왜 위험해요? 측정값과 관련 연구도 알려줘.

응답 모드 `generated` · 출처 9건 · 구절 경로 0건

```text
0.2–0.9초 · 정적 공간 패턴 검출
딥러닝 모델의 내부 판정 원인은 확인할 수 없습니다. 별도 측정과 장면 관찰은 설명용입니다.
장면 설명 · 인물 뒤쪽 벽에 밝고 어두운 줄무늬가 반복됩니다.
별도 측정 · 표본 프레임에서 무늬의 화면 점유율 중앙값은 45%이고 명암 쌍 수의 중앙값을 반올림하면 6쌍입니다. 유효한 공간 주파수를 확인하지 못했습니다.
화면 비율은 시야 점유율로 환산할 수 없습니다. 표본 중앙값은 최댓값이나 구간 내내 유지된 값으로 해석할 수 없습니다.
관찰·측정된 특징과 관련된 연구입니다. 연구 조건은 실제 검출 조건과 구분됩니다.
줄무늬는 시각피질의 많은 세포를 한꺼번에 자극하고, 자극받는 세포가 많을수록 발작성 뇌파 반응이 일어날 확률이 커진다는 연구 가설이 있어요. (W79-3, W79-10)
W79-3 · 패턴 민감 환자의 EEG 연구, 당시 시각 생리 연구(고양이·원숭이 세포 기록)에 기댄 추론
해석 제한 · 가설이다.
W79-10 · 무늬 크기(시야각 반지름)를 바꾼 실험(Study 9)
해석 제한 · 저자가 예비 결과라고 밝힌다. 환자마다 곡선이 매우 다르다. 시야각 반지름을 영상 면적(%)으로 바로 바꿀 수 없다.
무늬가 시야에서 차지하는 면적이 클수록 반응 확률이 가파르게 커졌어요. (W79-10)
밝고 어두운 줄의 대비가 클수록 반응이 늘었어요. 이 연구에서 밝기를 맞춘 빨강·초록 줄무늬는 반응을 일으키지 않았어요. (W79-9, W79-5)
W79-9 · 세 실험(각 환자 1명), 고양이 피질 자료와 비교(Study 8, Fig. 7)
해석 제한 · 고양이 피질 자료에 기댄 잠정 추론이다. LUMI의 대비 계산과 정의·단위가 다르다.
W79-5 · 밝기를 맞춘 적·녹 사각파 격자(3 cpd), 격자에 민감한 환자 7명(Study 3)
해석 제한 · 밝기를 맞춘 빨강·초록 줄무늬의 결과다. 모든 색 줄무늬로 넓히지 않는다. 원인 해석은 W79-6을 함께 본다.
발작성 뇌파 반응(PPR)과 임상 발작은 구분해야 합니다. 개인별 발작 가능성이나 영상의 안전 여부는 이 기록으로 판단할 수 없습니다.
```

**응답에 포함된 출처**

- W79-3 · 시각피질 세포의 동기화 발화와 자극받는 세포 수(저자 가설) · Wilkins et al. (1979) · Neurophysiological aspects of pattern-sensitive epilepsy (Brain 102(1), 스캔본 OCR) · PDF 1쪽 (인쇄 1) [근거]  https://doi.org/10.1093/brain/102.1.1
- W79-10 · 자극받는 세포 수의 문턱(무늬 크기) · Wilkins et al. (1979) · Neurophysiological aspects of pattern-sensitive epilepsy (Brain 102(1), 스캔본 OCR) · PDF 21쪽 (인쇄 21) [근거]  https://doi.org/10.1093/brain/102.1.1
- F05-1 · 광과민 EEG 반응과 유발 발작은 구별 · Fisher et al. (2005) · Photic- and pattern-induced seizures: a review for the Epilepsy Foundation of America Working Group (원고본) · PDF 2·3·4쪽 (인쇄 2, 3, 4) [해석 주의]  https://doi.org/10.1111/j.1528-1167.2005.31405.x
- F25-4 · PPR은 발작의 위험 요인일 뿐 진단이 아니다 · Fisher et al. · Visually-provoked seizures · PDF 3·6쪽 (인쇄 3, 6) [해석 주의]  https://doi.org/10.1111/epi.18702
- W79-2 · 휘도 대비와 자극 시야 크기의 영향 · Wilkins et al. (1979) · Neurophysiological aspects of pattern-sensitive epilepsy (Brain 102(1), 스캔본 OCR) · PDF 23쪽 (인쇄 23) [참고]  https://doi.org/10.1093/brain/102.1.1
- F25-5 · 양눈 시야의 약 25% 초과, 약 0.5초 초과일 때 특히 위험 · Fisher et al. · Visually-provoked seizures · PDF 11쪽 (인쇄 11) [참고]  https://doi.org/10.1111/epi.18702
- W79-9 · 대비 0.3 근처에서 확률이 가파르게 오른다 · Wilkins et al. (1979) · Neurophysiological aspects of pattern-sensitive epilepsy (Brain 102(1), 스캔본 OCR) · PDF 19쪽 (인쇄 19) [근거]  https://doi.org/10.1093/brain/102.1.1
- W79-5 · 밝기를 맞춘 빨강·초록 줄무늬는 반응이 없었다 · Wilkins et al. (1979) · Neurophysiological aspects of pattern-sensitive epilepsy (Brain 102(1), 스캔본 OCR) · PDF 7쪽 (인쇄 7) [근거]  https://doi.org/10.1093/brain/102.1.1
- W79-6 · 등휘도 색 줄무늬 무반응의 해석은 추측적이다 · Wilkins et al. (1979) · Neurophysiological aspects of pattern-sensitive epilepsy (Brain 102(1), 스캔본 OCR) · PDF 8쪽 (인쇄 8) [해석 주의]  https://doi.org/10.1093/brain/102.1.1

### B

**질문**  이 장면에 뭐가 보이고 왜 위험해요? 측정값과 관련 연구도 알려줘.

응답 모드 `generated` · 출처 8건 · 구절 경로 0건

```text
0.2–0.9초 · 정적 공간 패턴 검출
딥러닝 모델의 내부 판정 원인은 확인할 수 없습니다. 별도 측정과 장면 관찰은 설명용입니다.
장면 설명 · 인물 뒤쪽 벽에 밝고 어두운 줄무늬가 반복됩니다.
측정 실패 · 무늬의 화면 점유율과 공간 주파수를 확인하지 못했습니다.
관찰·측정된 특징과 관련된 연구입니다. 연구 조건은 실제 검출 조건과 구분됩니다.
줄무늬는 시각피질의 많은 세포를 한꺼번에 자극하고, 자극받는 세포가 많을수록 발작성 뇌파 반응이 일어날 확률이 커진다는 연구 가설이 있어요. (W79-3, W79-10)
W79-3 · 패턴 민감 환자의 EEG 연구, 당시 시각 생리 연구(고양이·원숭이 세포 기록)에 기댄 추론
해석 제한 · 가설이다.
W79-10 · 무늬 크기(시야각 반지름)를 바꾼 실험(Study 9)
해석 제한 · 저자가 예비 결과라고 밝힌다. 환자마다 곡선이 매우 다르다. 시야각 반지름을 영상 면적(%)으로 바로 바꿀 수 없다.
밝고 어두운 줄의 대비가 클수록 반응이 늘었어요. 이 연구에서 밝기를 맞춘 빨강·초록 줄무늬는 반응을 일으키지 않았어요. (W79-9, W79-5)
W79-9 · 세 실험(각 환자 1명), 고양이 피질 자료와 비교(Study 8, Fig. 7)
해석 제한 · 고양이 피질 자료에 기댄 잠정 추론이다. LUMI의 대비 계산과 정의·단위가 다르다.
W79-5 · 밝기를 맞춘 적·녹 사각파 격자(3 cpd), 격자에 민감한 환자 7명(Study 3)
해석 제한 · 밝기를 맞춘 빨강·초록 줄무늬의 결과다. 모든 색 줄무늬로 넓히지 않는다. 원인 해석은 W79-6을 함께 본다.
발작성 뇌파 반응(PPR)과 임상 발작은 구분해야 합니다. 개인별 발작 가능성이나 영상의 안전 여부는 이 기록으로 판단할 수 없습니다.
확인하기 어려운 항목 · 정적 패턴 측정
```

**응답에 포함된 출처**

- W79-3 · 시각피질 세포의 동기화 발화와 자극받는 세포 수(저자 가설) · Wilkins et al. (1979) · Neurophysiological aspects of pattern-sensitive epilepsy (Brain 102(1), 스캔본 OCR) · PDF 1쪽 (인쇄 1) [근거]  https://doi.org/10.1093/brain/102.1.1
- W79-10 · 자극받는 세포 수의 문턱(무늬 크기) · Wilkins et al. (1979) · Neurophysiological aspects of pattern-sensitive epilepsy (Brain 102(1), 스캔본 OCR) · PDF 21쪽 (인쇄 21) [근거]  https://doi.org/10.1093/brain/102.1.1
- F05-1 · 광과민 EEG 반응과 유발 발작은 구별 · Fisher et al. (2005) · Photic- and pattern-induced seizures: a review for the Epilepsy Foundation of America Working Group (원고본) · PDF 2·3·4쪽 (인쇄 2, 3, 4) [해석 주의]  https://doi.org/10.1111/j.1528-1167.2005.31405.x
- F25-4 · PPR은 발작의 위험 요인일 뿐 진단이 아니다 · Fisher et al. · Visually-provoked seizures · PDF 3·6쪽 (인쇄 3, 6) [해석 주의]  https://doi.org/10.1111/epi.18702
- W79-9 · 대비 0.3 근처에서 확률이 가파르게 오른다 · Wilkins et al. (1979) · Neurophysiological aspects of pattern-sensitive epilepsy (Brain 102(1), 스캔본 OCR) · PDF 19쪽 (인쇄 19) [근거]  https://doi.org/10.1093/brain/102.1.1
- W79-5 · 밝기를 맞춘 빨강·초록 줄무늬는 반응이 없었다 · Wilkins et al. (1979) · Neurophysiological aspects of pattern-sensitive epilepsy (Brain 102(1), 스캔본 OCR) · PDF 7쪽 (인쇄 7) [근거]  https://doi.org/10.1093/brain/102.1.1
- W79-2 · 휘도 대비와 자극 시야 크기의 영향 · Wilkins et al. (1979) · Neurophysiological aspects of pattern-sensitive epilepsy (Brain 102(1), 스캔본 OCR) · PDF 23쪽 (인쇄 23) [참고]  https://doi.org/10.1093/brain/102.1.1
- W79-6 · 등휘도 색 줄무늬 무반응의 해석은 추측적이다 · Wilkins et al. (1979) · Neurophysiological aspects of pattern-sensitive epilepsy (Brain 102(1), 스캔본 OCR) · PDF 8쪽 (인쇄 8) [해석 주의]  https://doi.org/10.1093/brain/102.1.1

### C

**질문**  이 장면에 뭐가 보이고 왜 위험해요? 측정값과 관련 연구도 알려줘.

응답 모드 `generated` · 출처 6건 · 구절 경로 0건

```text
0.2–0.9초 · 정적 공간 패턴 검출
딥러닝 모델의 내부 판정 원인은 확인할 수 없습니다. 별도 측정과 장면 관찰은 설명용입니다.
제공된 프레임에서 구체적인 시각적 특징을 확인하지 못했습니다.
별도 측정 · 표본 프레임에서 무늬의 화면 점유율 중앙값은 45%이고 명암 쌍 수의 중앙값을 반올림하면 6쌍입니다. 유효한 공간 주파수를 확인하지 못했습니다.
화면 비율은 시야 점유율로 환산할 수 없습니다. 표본 중앙값은 최댓값이나 구간 내내 유지된 값으로 해석할 수 없습니다.
관찰·측정된 특징과 관련된 연구입니다. 연구 조건은 실제 검출 조건과 구분됩니다.
줄무늬는 시각피질의 많은 세포를 한꺼번에 자극하고, 자극받는 세포가 많을수록 발작성 뇌파 반응이 일어날 확률이 커진다는 연구 가설이 있어요. (W79-3, W79-10)
W79-3 · 패턴 민감 환자의 EEG 연구, 당시 시각 생리 연구(고양이·원숭이 세포 기록)에 기댄 추론
해석 제한 · 가설이다.
W79-10 · 무늬 크기(시야각 반지름)를 바꾼 실험(Study 9)
해석 제한 · 저자가 예비 결과라고 밝힌다. 환자마다 곡선이 매우 다르다. 시야각 반지름을 영상 면적(%)으로 바로 바꿀 수 없다.
무늬가 시야에서 차지하는 면적이 클수록 반응 확률이 가파르게 커졌어요. (W79-10)
발작성 뇌파 반응(PPR)과 임상 발작은 구분해야 합니다. 개인별 발작 가능성이나 영상의 안전 여부는 이 기록으로 판단할 수 없습니다.
```

**응답에 포함된 출처**

- W79-3 · 시각피질 세포의 동기화 발화와 자극받는 세포 수(저자 가설) · Wilkins et al. (1979) · Neurophysiological aspects of pattern-sensitive epilepsy (Brain 102(1), 스캔본 OCR) · PDF 1쪽 (인쇄 1) [근거]  https://doi.org/10.1093/brain/102.1.1
- W79-10 · 자극받는 세포 수의 문턱(무늬 크기) · Wilkins et al. (1979) · Neurophysiological aspects of pattern-sensitive epilepsy (Brain 102(1), 스캔본 OCR) · PDF 21쪽 (인쇄 21) [근거]  https://doi.org/10.1093/brain/102.1.1
- F05-1 · 광과민 EEG 반응과 유발 발작은 구별 · Fisher et al. (2005) · Photic- and pattern-induced seizures: a review for the Epilepsy Foundation of America Working Group (원고본) · PDF 2·3·4쪽 (인쇄 2, 3, 4) [해석 주의]  https://doi.org/10.1111/j.1528-1167.2005.31405.x
- F25-4 · PPR은 발작의 위험 요인일 뿐 진단이 아니다 · Fisher et al. · Visually-provoked seizures · PDF 3·6쪽 (인쇄 3, 6) [해석 주의]  https://doi.org/10.1111/epi.18702
- W79-2 · 휘도 대비와 자극 시야 크기의 영향 · Wilkins et al. (1979) · Neurophysiological aspects of pattern-sensitive epilepsy (Brain 102(1), 스캔본 OCR) · PDF 23쪽 (인쇄 23) [참고]  https://doi.org/10.1093/brain/102.1.1
- F25-5 · 양눈 시야의 약 25% 초과, 약 0.5초 초과일 때 특히 위험 · Fisher et al. · Visually-provoked seizures · PDF 11쪽 (인쇄 11) [참고]  https://doi.org/10.1111/epi.18702

### D

**질문**  이 장면에 뭐가 보이고 왜 위험해요? 측정값과 관련 연구도 알려줘.

응답 모드 `retrieved` · 출처 3건 · 구절 경로 0건

```text
0.2–0.9초 · 정적 공간 패턴 검출
딥러닝 모델의 내부 판정 원인은 확인할 수 없습니다. 별도 측정과 장면 관찰은 설명용입니다.
제공된 프레임에서 구체적인 시각적 특징을 확인하지 못했습니다.
측정 실패 · 무늬의 화면 점유율과 공간 주파수를 확인하지 못했습니다.
유형에 관한 일반 연구입니다. 이 장면의 특정 특징과 연결할 근거는 부족합니다.
줄무늬는 시각피질의 많은 세포를 한꺼번에 자극하고, 자극받는 세포가 많을수록 발작성 뇌파 반응이 일어날 확률이 커진다는 연구 가설이 있어요. (W79-3)
W79-3 · 패턴 민감 환자의 EEG 연구, 당시 시각 생리 연구(고양이·원숭이 세포 기록)에 기댄 추론
해석 제한 · 가설이다.
발작성 뇌파 반응(PPR)과 임상 발작은 구분해야 합니다. 개인별 발작 가능성이나 영상의 안전 여부는 이 기록으로 판단할 수 없습니다.
확인하기 어려운 항목 · 정적 패턴 측정
```

**응답에 포함된 출처**

- W79-3 · 시각피질 세포의 동기화 발화와 자극받는 세포 수(저자 가설) · Wilkins et al. (1979) · Neurophysiological aspects of pattern-sensitive epilepsy (Brain 102(1), 스캔본 OCR) · PDF 1쪽 (인쇄 1) [근거]  https://doi.org/10.1093/brain/102.1.1
- F05-1 · 광과민 EEG 반응과 유발 발작은 구별 · Fisher et al. (2005) · Photic- and pattern-induced seizures: a review for the Epilepsy Foundation of America Working Group (원고본) · PDF 2·3·4쪽 (인쇄 2, 3, 4) [해석 주의]  https://doi.org/10.1111/j.1528-1167.2005.31405.x
- F25-4 · PPR은 발작의 위험 요인일 뿐 진단이 아니다 · Fisher et al. · Visually-provoked seizures · PDF 3·6쪽 (인쇄 3, 6) [해석 주의]  https://doi.org/10.1111/epi.18702

## 5. 문헌 출처 요청의 실제 응답 전문

P2.1의 45청크 격리 색인을 사용했다. 아래 ITU 답변은 생성 오류를 일부러 발생시킨 결과다. 두 번째 질문의 재시도에서도 같은 두 구절과 쪽수를 확인했다.

### QA-04-1

**질문**  휘도 플래시의 ITU 권고 PDF 원문과 쪽수를 찾아줘.

응답 모드 `fallback` · 출처 1건 · 구절 경로 3건

```text
0.2–0.9초 · 휘도 플래시 검출
판정 · 루미 1.1 규칙 엔진(LUMI)(lumi-1.1@test)
ITU-R BT.1702-3 (2023) · PDF 5쪽 (인쇄 3) · Annex 1 · Guideline 1 · ITU-2, ITU-3
“Isolated single, double, or triple flashes are acceptable, but a sequence of flashes is not permitted when both the following occur: – the combined area of flashes occurring concurrently occupies more than 25% of the displayed (see Note 4) screen area; and – there are more than three flashes (i.e. six changes in luminance as described above) within any one-second period. For clarification, successive flashes for which the leading edges are separated by 360 ms or more are acceptable in a 50 Hz environment or separated by 334 ms or more are acceptable in a 60 Hz environment, irrespective of their brightness or screen area.”
ITU-R BT.1702-3 (2023) · PDF 5쪽 (인쇄 3) · Annex 1 · Guideline 1 · ITU-1
“A potentially harmful flash occurs when there is a pair of opposing changes in luminance (i.e. an increase in luminance followed by a decrease, or a decrease followed by an increase) as detailed below: – When screen luminance of the darker image is below 160 cd/m2, a potentially harmful sequence of flashes occurs where there is a difference of 20 cd/m2 or more between the screen luminance of the darker and the brighter images (see Notes 2 and 3). This is applicable for both standard dynamic range (SDR) and high dynamic range (HDR) programmes. – When screen luminance of the darker image is not less than 160 cd/m2, a potentially harmful sequence of flashes occurs where there is a difference of more than 1/17 Michelson contrast (see Note 6). For the purpose of this measurement, the Michelson contrast is defined as (LHIGH – LLOW)/(LHIGH + LLOW) [11], where LLOW is the luminance of darker image and LHIGH is the luminance of brighter image of a flash. This is applicable for HDR programmes only.”
ITU-2 · 휘도·적색 플래시의 동시 면적과 빈도 (권고 기준)
조건 · 두 조건이 함께 성립하는 플래시 시퀀스
한계 · 7개 교대 전이 창은 LUMI의 이산 검출 방식. 표준 문구의 플래시·전이 정의를 그대로 동일시하지 않는다.
ITU-3 · 방송 환경별 시작 에지 간격 예외 (권고 기준)
조건 · 연속 플래시의 시작 에지(leading edge) 간격
한계 · 25/50 fps 분기와 333.3/359.9 ms 근사값은 LUMI 명세의 프레임 경계 처리다.
ITU-1 · 휘도 플래시의 대비 조건 (권고 기준)
조건 · 어두운 상태의 표시 휘도와 SDR/HDR 구분
한계 · 입력 픽셀값과 실제 표시 휘도는 다르다. 고휘도 대비 분기는 원문에서 HDR에 해당한다.
https://www.itu.int/dms_pubrec/itu-r/rec/bt/R-REC-BT.1702-3-202311-I!!PDF-E.pdf#page=5
```

생성 안내  답변 생성에 실패해 확인된 근거를 그대로 표시합니다.

**응답에 포함된 출처**

- ITU-R BT.1702-3 (2023) · PDF 5쪽 (인쇄 3) · Annex 1 · Guideline 1  https://www.itu.int/dms_pubrec/itu-r/rec/bt/R-REC-BT.1702-3-202311-I!!PDF-E.pdf#page=5

**구절 경로**

- O01 → ITU-2 → PDF-ITU-3-1 · PDF 5쪽
- O01 → ITU-3 → PDF-ITU-3-1 · PDF 5쪽
- O01 → ITU-1 → PDF-ITU-1-1 · PDF 5쪽

### QA-04-2

**질문**  그럼 그 기준이 나오는 ITU 논문이랑 페이지 알려줘.

응답 모드 `fallback` · 출처 1건 · 구절 경로 3건

```text
0.2–0.9초 · 휘도 플래시 검출
판정 · 루미 1.1 규칙 엔진(LUMI)(lumi-1.1@test)
ITU-R BT.1702-3 (2023) · PDF 5쪽 (인쇄 3) · Annex 1 · Guideline 1 · ITU-2, ITU-3
ITU-R BT.1702-3 (2023) · PDF 5쪽 (인쇄 3) · Annex 1 · Guideline 1 · ITU-1
ITU-2 · 휘도·적색 플래시의 동시 면적과 빈도 (권고 기준)
조건 · 두 조건이 함께 성립하는 플래시 시퀀스
한계 · 7개 교대 전이 창은 LUMI의 이산 검출 방식. 표준 문구의 플래시·전이 정의를 그대로 동일시하지 않는다.
ITU-3 · 방송 환경별 시작 에지 간격 예외 (권고 기준)
조건 · 연속 플래시의 시작 에지(leading edge) 간격
한계 · 25/50 fps 분기와 333.3/359.9 ms 근사값은 LUMI 명세의 프레임 경계 처리다.
ITU-1 · 휘도 플래시의 대비 조건 (권고 기준)
조건 · 어두운 상태의 표시 휘도와 SDR/HDR 구분
한계 · 입력 픽셀값과 실제 표시 휘도는 다르다. 고휘도 대비 분기는 원문에서 HDR에 해당한다.
https://www.itu.int/dms_pubrec/itu-r/rec/bt/R-REC-BT.1702-3-202311-I!!PDF-E.pdf#page=5
```

생성 안내  답변 생성에 실패해 확인된 근거를 그대로 표시합니다.

**응답에 포함된 출처**

- ITU-R BT.1702-3 (2023) · PDF 5쪽 (인쇄 3) · Annex 1 · Guideline 1  https://www.itu.int/dms_pubrec/itu-r/rec/bt/R-REC-BT.1702-3-202311-I!!PDF-E.pdf#page=5

**구절 경로**

- O01 → ITU-2 → PDF-ITU-3-1 · PDF 5쪽
- O01 → ITU-3 → PDF-ITU-3-1 · PDF 5쪽
- O01 → ITU-1 → PDF-ITU-1-1 · PDF 5쪽

### ITU 참고 조건

**질문**  ITU 정적 패턴 면적 기준은?

응답 모드 `retrieved` · 출처 1건 · 구절 경로 1건

```text
0.2–0.9초 · 정적 공간 패턴 검출
딥러닝 모델의 내부 판정 원인은 확인할 수 없습니다. 별도 측정과 장면 관찰은 설명용입니다.
참고 문헌입니다. 현재 검출에 적용된 조건으로 확인되지 않았습니다.
ITU-R BT.1702-3 (2023) · PDF 8쪽 (인쇄 6) · Annex 1 · Attachment 1 · ITU-4
ITU-4 · 정지·동적 규칙 패턴의 면적과 반복 쌍 (권고 기준)
조건 · 명확한 밝고 어두운 줄무늬; Guideline 1의 휘도 대비 적용
한계 · 부속문의 일부 관할 측정 지침. 속도값·지속시간·cpd 검출 범위는 이 조항에서 주지 않는다.
권고 조건 · >5쌍; 정지 >40%; 방향 변화·진동·점멸·대비 반전 >25%
독립 측정과 정의·적용 조건의 일치가 확인되지 않아 수치를 직접 비교하지 않습니다. 면적만으로 전체 표준의 충족·위반을 판단할 수 없습니다.
https://www.itu.int/dms_pubrec/itu-r/rec/bt/R-REC-BT.1702-3-202311-I!!PDF-E.pdf#page=8
```

**응답에 포함된 출처**

- ITU-R BT.1702-3 (2023) · PDF 8쪽 (인쇄 6) · Annex 1 · Attachment 1  https://www.itu.int/dms_pubrec/itu-r/rec/bt/R-REC-BT.1702-3-202311-I!!PDF-E.pdf#page=8

**구절 경로**

- O07 → ITU-4 → PDF-ITU-6-1 · PDF 8쪽

## 6. QA 회귀

- QA-03은 단색 밝기 관찰을 그대로 전달했다. 잘못된 점·고양이·99%를 넣는 생성기 대역으로 검출 질문도 검증했다. 실제 모델이 최초 관찰 단계에서 틀린 경우를 자동으로 교정하는 장치는 추가하지 않았다.
- QA-04는 3회 모두 ITU의 1번·3번 구절만 허용했다. 같은 쪽의 적색 전용 2번은 제외했다. P2.1 재구축 색인에서 W79-10 → PDF-W79-14-1은 특징 기반 경로에서 조회했고 일반 검색의 빈 rules 제한을 유지했다.
- QA-05는 구간·영상·유형 경로에서 날씨·점심·정렬 질문을 출처 없이 처리했다. 웹플레이어가 검사하는 메타데이터를 유지했다.

### QA-03

**질문**  이 장면은 왜 위험해요? 화면에 뭐가 보이는지도 설명해 줘.

응답 모드 `retrieved` · 출처 1건 · 구절 경로 0건

```text
0.2–0.9초 · 휘도 플래시 검출
판정 · 루미 1.1 규칙 엔진(LUMI)(lumi-1.1@test)
장면 설명 · 단색 화면의 밝기만 달라집니다.
검출 유형의 의미 · 화면이 밝아졌다 어두워지는 깜박임이 빠르게 반복되는 유형입니다.
개인별 발작 가능성이나 영상의 안전 여부는 이 기록으로 판단할 수 없습니다.
```

### QA-05

**질문**  오늘 서울 날씨를 알려줘.

응답 모드 `clarify` · 출처 0건 · 구절 경로 0건

```text
영상의 장면, 위험 검출 기록, 측정값이나 관련 문헌에 관해 질문해 주세요.
```

### 출처 미확정

**질문**  이 장면에 뭐가 보이고 왜 위험해요? 측정값과 관련 연구도 알려줘.

응답 모드 `retrieved` · 출처 3건 · 구절 경로 0건

```text
0.2–0.9초 · 정적 공간 패턴 검출
판정 출처가 확인되지 않아 실제 적용 기준이나 내부 원인을 설명할 수 없습니다.
유형에 관한 일반 연구입니다. 이 장면의 특정 특징과 연결할 근거는 부족합니다.
줄무늬는 시각피질의 많은 세포를 한꺼번에 자극하고, 자극받는 세포가 많을수록 발작성 뇌파 반응이 일어날 확률이 커진다는 연구 가설이 있어요. (W79-3)
W79-3 · 패턴 민감 환자의 EEG 연구, 당시 시각 생리 연구(고양이·원숭이 세포 기록)에 기댄 추론
해석 제한 · 가설이다.
발작성 뇌파 반응(PPR)과 임상 발작은 구분해야 합니다. 개인별 발작 가능성이나 영상의 안전 여부는 이 기록으로 판단할 수 없습니다.
```

### 혼합 영상

**질문**  영상 전체 검출 기준은?

응답 모드 `recorded` · 출처 0건 · 구절 경로 0건

```text
영상 전체 · 위험 구간 3개
0.2–0.9초 · 정적 공간 패턴 검출
판정 · 루미 1.1 규칙 엔진(LUMI)(lumi-1.1@test)
0.2–0.9초 · 정적 공간 패턴 검출
판정 출처가 확인되지 않아 실제 적용 기준이나 내부 원인을 설명할 수 없습니다.
0.2–0.9초 · 정적 공간 패턴 검출
딥러닝 모델의 내부 판정 원인은 확인할 수 없습니다. 별도 측정과 장면 관찰은 설명용입니다.
실제 적용 기준은 구간을 선택해 확인해 주세요.
```

## 7. 자막

모의 딥러닝 경로에서는 A·B가 같은 관찰문, C·D가 같은 정보 부족 문구다. 사유와 경고는 네 경우 모두 같다. 기존 규칙 경로는 기존 자막 작성기를 유지한다. VLM 호출 자체가 실패한 구간의 기존 자막 생략·위험 유형 경고 동작도 유지한다.

### 자막 A

```json
{
  "scene_line": "인물 뒤쪽 벽에 밝고 어두운 줄무늬가 반복됩니다.",
  "reason_line": "정적 공간 패턴 유형이 검출되어 건너뛰었어요.",
  "warning_line": "규칙적인 반복 무늬가 나와요",
  "source": "pipeline",
  "low_info": false
}
```

### 자막 D

```json
{
  "scene_line": "장면 내용을 확인하기 어려운 구간이에요.",
  "reason_line": "정적 공간 패턴 유형이 검출되어 건너뛰었어요.",
  "warning_line": "규칙적인 반복 무늬가 나와요",
  "source": "pipeline",
  "low_info": true
}
```

## 8. 장애와 대체 답변

생성 오류와 DB 오류를 각각 주입했다. PDF 색인 없음, 등록 구절 누락, 허용된 검색 결과 없음은 별도 테스트했다. 지식 JSON 파일로 대체하지 않았다.

### 생성 실패

**질문**  이 장면에 뭐가 보이고 왜 위험해요? 측정값과 관련 연구도 알려줘.

응답 모드 `fallback` · 출처 9건 · 구절 경로 0건

```text
0.2–0.9초 · 정적 공간 패턴 검출
딥러닝 모델의 내부 판정 원인은 확인할 수 없습니다. 별도 측정과 장면 관찰은 설명용입니다.
장면 설명 · 인물 뒤쪽 벽에 밝고 어두운 줄무늬가 반복됩니다.
별도 측정 · 표본 프레임에서 무늬의 화면 점유율 중앙값은 45%이고 명암 쌍 수의 중앙값을 반올림하면 6쌍입니다. 유효한 공간 주파수를 확인하지 못했습니다.
화면 비율은 시야 점유율로 환산할 수 없습니다. 표본 중앙값은 최댓값이나 구간 내내 유지된 값으로 해석할 수 없습니다.
관찰·측정된 특징과 관련된 연구입니다. 연구 조건은 실제 검출 조건과 구분됩니다.
줄무늬는 시각피질의 많은 세포를 한꺼번에 자극하고, 자극받는 세포가 많을수록 발작성 뇌파 반응이 일어날 확률이 커진다는 연구 가설이 있어요. (W79-3, W79-10)
W79-3 · 패턴 민감 환자의 EEG 연구, 당시 시각 생리 연구(고양이·원숭이 세포 기록)에 기댄 추론
해석 제한 · 가설이다.
W79-10 · 무늬 크기(시야각 반지름)를 바꾼 실험(Study 9)
해석 제한 · 저자가 예비 결과라고 밝힌다. 환자마다 곡선이 매우 다르다. 시야각 반지름을 영상 면적(%)으로 바로 바꿀 수 없다.
무늬가 시야에서 차지하는 면적이 클수록 반응 확률이 가파르게 커졌어요. (W79-10)
밝고 어두운 줄의 대비가 클수록 반응이 늘었어요. 이 연구에서 밝기를 맞춘 빨강·초록 줄무늬는 반응을 일으키지 않았어요. (W79-9, W79-5)
W79-9 · 세 실험(각 환자 1명), 고양이 피질 자료와 비교(Study 8, Fig. 7)
해석 제한 · 고양이 피질 자료에 기댄 잠정 추론이다. LUMI의 대비 계산과 정의·단위가 다르다.
W79-5 · 밝기를 맞춘 적·녹 사각파 격자(3 cpd), 격자에 민감한 환자 7명(Study 3)
해석 제한 · 밝기를 맞춘 빨강·초록 줄무늬의 결과다. 모든 색 줄무늬로 넓히지 않는다. 원인 해석은 W79-6을 함께 본다.
발작성 뇌파 반응(PPR)과 임상 발작은 구분해야 합니다. 개인별 발작 가능성이나 영상의 안전 여부는 이 기록으로 판단할 수 없습니다.
```

생성 안내  답변 생성에 실패해 확인된 근거를 그대로 표시합니다.

### DB 장애

**질문**  이 장면에 뭐가 보이고 왜 위험해요? 측정값과 관련 연구도 알려줘.

응답 모드 `recorded` · 출처 0건 · 구절 경로 0건

```text
0.2–0.9초 · 정적 공간 패턴 검출
딥러닝 모델의 내부 판정 원인은 확인할 수 없습니다. 별도 측정과 장면 관찰은 설명용입니다.
장면 설명 · 인물 뒤쪽 벽에 밝고 어두운 줄무늬가 반복됩니다.
별도 측정 · 표본 프레임에서 무늬의 화면 점유율 중앙값은 45%이고 명암 쌍 수의 중앙값을 반올림하면 6쌍입니다. 유효한 공간 주파수를 확인하지 못했습니다.
화면 비율은 시야 점유율로 환산할 수 없습니다. 표본 중앙값은 최댓값이나 구간 내내 유지된 값으로 해석할 수 없습니다.
지식그래프에 연결하거나 조회할 수 없습니다.
```

## 9. 회귀 테스트 결과

|검증|통과|실패|
|---|---:|---:|
|루트 선별 지식·설명·MCP 및 P2.1, 도구·M9·오케스트레이터·입력 계약, 추가 모의 OpenAI 2건|658|0|
|P3 신규 테스트. 실제 CPU 워커 1건과 별도 PDF 색인 2건 포함|13|0|
|기존 PDF·문서·P2.1 실제 색인 검증|5|1|
|실제 엔진 설정과 그래프 비교|1|0|
|웹 질문 백엔드와 엔진 이름 일치|20|0|
|pytest 합계|697|1|
|웹 JavaScript 표시 검사 별도 집계|8|0|

- 실패한 `tests/knowledge/test_pdf_rag.py::test_local_model_all_topics_and_scene_evidence`는 기존 교집합 주제 모호성 문제다. 이번에도 기대한 교집합 대신 None이 나왔다. 기대값과 유사도 임계값은 그대로다. 해당 함수의 이후 검사는 이 실행에서 도달하지 못했다.
- 루트 선별 실행에서 제외된 23건 중 PDF 6건과 엔진 설정 1건은 따로 실행했다. 실 Neo4j 2건과 추가 도구 묶음에서 필터링한 14건은 제외했다. 전체 저장소 테스트는 실행하지 않았다. 웹 백엔드 테스트에서 FastAPI의 OpenTelemetry 의존성 폐기 예정 경고 1건을 확인했다.
- P1 런타임 지식 파일 5개 접근 차단, 규칙 유형 8종, P2.1 SQLite 재개와 공개 MCP 응답, 측정 재조회, 누락·미등록·장애 격리, 버전별 기준 분리와 기존 경고 형식이 통과했다.
- 실제로 캡처한 QA-03, QA-04 두 질문, QA-05 구간 및 영상 응답을 `matches_plan`과 `chat_response`에 넣어 5건 모두 검사했다. 위 합계에 더하지 않았다. 실제 웹 브라우저에서의 종단 시험은 미실행이다.

## 10. 공유 파일과 인계

공개 MCP 스키마, 웹플레이어, 오케스트레이터 본체, 계약·저장소, 탐지·위험 판정, 보정·재생, 게이트·보강 에이전트를 P3에서 변경하지 않았다. 기존 공유 답변 코드인 qa.py, chat.py와 자막 조립부 subtitles.py를 통합 시 함께 검토해야 한다. PDF 검색 함수의 키워드 인수는 선택 사항이고 기존 기본 검색은 유지한다. QA-01·02는 손대지 않았다. 전달받지 않은 보정본 판정을 추정하지 않는다.

통합 담당자는 판정 출처와 실제 배포 모델 버전의 신뢰할 수 있는 전달 위치, 원본 media_id·segment_id·시간 범위, 별도 측정 출처를 확정해야 한다. 신규 모델은 기존 미사용 분류기 계약으로 판별하지 않는다. 이 작업에서 유형만으로 모델을 확정할 수 없다. 신규 모델의 실제 저장 및 웹 노출에는 별도 통합 검증이 필요하다.

## 11. 실제·모의·미실행 구분

- 실제 실행은 기존 Python 환경, 로컬 SQLite 저장·재개, 합성 줄무늬 영상의 A1 CPU 워커, 승인 원본 8종과 로컬 임베딩 색인, MCP 도구, 웹 응답 함수와 JS 검사다. 로컬 합성 영상의 200~900 ms 구간에 대한 실측 응답은 아래와 같다. 판정 출처는 여기서도 모의다.
- 모의 실행은 신규 모델 판정, VLM 관찰, 생성 응답·시간 초과·장애, 메모리 그래프와 Neo4j 드라이버, 웹 테스트의 MCP 연결이다. 실측 1건 외 A~D는 표본이나 오류를 주입해 기존 요약·저장·질문 경로를 통과시켰다.
- 미실행은 운영 AuraDB 접속, 실제 Cypher·제약조건·트랜잭션·이관, 운영 SQLite 갱신, 신규 모델 연동과 유료 API 품질 평가다. 별도 패키지나 환경을 설치하지 않았다.

### 실측

**질문**  면적과 공간 주파수 측정값은?

응답 모드 `recorded` · 출처 0건 · 구절 경로 0건

```text
0.2–0.9초 · 정적 공간 패턴 검출
딥러닝 모델의 내부 판정 원인은 확인할 수 없습니다. 별도 측정과 장면 관찰은 설명용입니다.
별도 측정 · 표본 프레임에서 무늬의 화면 점유율 중앙값은 94.27%이고 명암 쌍 수의 중앙값을 반올림하면 1쌍입니다. 무늬가 검출된 표본의 공간 주파수 중앙값은 1.332 cpd입니다.
화면 비율은 시야 점유율로 환산할 수 없습니다. 표본 중앙값은 최댓값이나 구간 내내 유지된 값으로 해석할 수 없습니다.
```

## 12. 후속 승인 단계

1. P1 이관 계획에 따라 백업·복원 리허설, 별도 테스트 DB의 데이터·순서·출처·구절 접근 범위 대조, 장애·롤백 검증을 먼저 진행한다. 운영 쓰기와 전환에는 별도 승인이 필요하다.
2. 운영 PDF 색인 교체 전 8개 문서 해시와 45청크, ITU 구절 범위, W79 예비 결과 및 rules 제한을 대조한다. 이번 작업에서 기존 색인의 SHA-256은 `a551d33ac1647b838bcaac4b33f7ca9a142088adcad98431de80534dcb0b5538`로 유지됐다. 사용한 별도 색인은 `eb7bf567ee1f6596050c79694923640a5b319714e852b8268771f3d3e051bcc9`이다.
3. 모델 전달 계약이 확정되면 모의 출처 주입을 실제 어댑터로 대체하고 동일 매체 재조회, 다른 출처가 섞인 영상, 실제 모델의 미측정·미관찰 사례를 재검증한다.
4. 유료 품질 검증이 승인되면 합성 단색 점멸·반복 패턴·정보 부족 영상 3건에 기존 장면 분석 각 1회, 기존 규칙 자막 1회, 문헌 및 인용 선택 최대 3회로 총 7회 이내에서 검증할 수 있다. 영상·전송 항목과 비용 상한을 먼저 확정하고 재시도는 별도 승인한다.

## 실행 범위 재현 메모

루트 환경은 `C:/Users/lg/lumi-venv/Scripts/python.exe`, 워커는 기존 lumi-engine-venv, 웹은 제출본의 기존 웹 가상환경 실행 파일만 사용했다. 코드와 테스트는 모두 작업 브랜치에서 실행했다. pytest 플러그인 자동 로딩과 바이트코드·캐시 저장을 끄고 네트워크 연결을 차단했다. 실 DB와 실제 API 사용 플래그를 비활성화했다.

루트 선별 파일·노드와 필터는 다음과 같다.

```text
tests/knowledge
tests/explanation/test_video_chat.py
tests/explanation/test_rag_generator.py
tests/explanation/test_pipeline_subtitles.py
tests/explanation/test_pipeline_chat.py
tests/explanation/test_pipeline_openai.py::test_scene_request_sends_keyframes_and_key_only_in_header
tests/explanation/test_pipeline_openai.py::test_subtitle_request_is_text_only_without_warning_line
tests/explanation/test_pipeline_openai.py::test_caption_request_sends_one_image
tests/explanation/test_pipeline_openai.py::test_quota_hook_runs_before_every_request_and_blocks_when_exhausted
tests/explanation/test_pipeline_openai.py::test_unmocked_requests_are_blocked_in_tests
tests/explanation/test_pipeline_openai.py::test_malformed_or_failed_responses_raise_without_fixing
tests/mcp/test_public_mcp.py::test_public_endpoint_lists_and_accepts_only_public_tools_t01x
tests/mcp/test_public_mcp.py::test_public_tools_cannot_change_judgment_settings_or_models
tests/mcp/test_public_mcp.py::test_general_question_is_marked_as_explanation
tests/mcp/test_public_mcp.py::test_pipeline_results_carry_judgment_source_and_explanation_mark
tests/explanation/test_pattern_observation_store.py
tests/explanation/test_pipeline_tools.py
tests/explanation/test_pipeline_m9.py
tests/explanation/test_pipeline_orchestrator.py
tests/explanation/test_pipeline_detections.py
tests/explanation/test_pipeline_openai.py::test_chat_uses_the_same_openai_model_and_counter
tests/explanation/test_pipeline_openai.py::test_daily_limit_blocks_the_rest_and_chat_falls_back
-m "not neo4j and not pdf and not engine and not gpu and not openai"
-k "not gradcam and not cam_boxes and not letterbox_box and not real_gemini and not transcript and not whisper and not default_detectors_follow"
```

별도로 `tests/explanation/test_p3_answers.py` 전체, `tests/knowledge`와 `tests/explanation/test_pattern_observation_store.py`의 PDF 표시 테스트, `test_k01_graph_values_equal_engine_config`, 웹의 `test_hazard_chat.py`와 `test_engine_names_match_the_web_models`, Node의 `test_chat_reply.cjs`를 실행했다. 신규 선택 테스트에서 LUMI_TEST_P3_STRIPES와 LUMI_TEST_P21_PDF_DIR에는 P2 합성 파일과 P2.1 격리 색인을 지정했다. 원본·테스트 데이터는 패치에 포함하지 않았다.
