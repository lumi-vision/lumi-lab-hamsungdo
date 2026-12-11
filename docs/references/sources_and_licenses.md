# 공개 전 라이선스 재확인 목록

명세 13 §4.4: 서비스 테스트 단계에서는 원문을 링크와 위치(쪽·절·짧은 시작·끝 문구)로만 쓴다. 정식 공개 전에
문서마다 라이선스, 특히 유료 학술지 PDF의 재배포 가능 여부를 다시 확인한다. 이 목록은 그 확인 대상을 모은 것이다.
처음 만든 날: 2026-12-10(W79 등록과 함께).

## 지금 쓰는 방식 (테스트 단계)

- PDF 파일은 저장소에 넣지 않는다(`data/`와 `*.pdf`는 Git 제외). 각자 로컬 `data/hazard_subtitles/pdf_rag/papers/`에 둔다.
- 저장소(`knowledge/sources/pdf_evidence.json`, `knowledge/sources/kg_snapshot.json`)와 Neo4j에는 문서 제목, DOI 또는 공식 URL, 파일 sha256,
  구절 위치(PDF 쪽·인쇄 쪽·절·40자 이하 시작·끝 문구)만 넣는다. 본문은 넣지 않는다.
- 로컬 검색 색인(`evidence.sqlite3`)에는 구절 본문이 들어간다. 색인은 로컬에서 만들고 커밋하지 않는다.
- 챗봇 답변과 화면은 원문을 길게 인용하지 않고 링크(DOI·공식 URL과 쪽)를 건다.

## 문서별 확인할 것

라이선스 상태는 아직 확인하지 않았다. 아래 "확인할 것"은 공개 전에 할 일이고, 현재 상태를 뜻하지 않는다.

| 코드 | 문서 | 링크 | 우리가 가진 판본 | 확인할 것 |
| --- | --- | --- | --- | --- |
| W79 | Wilkins, Darby & Binnie (1979), Brain 102(1) 1–25 | https://doi.org/10.1093/brain/102.1.1 | 노션 자료 모음 첨부본(스캔본에 OCR) | 학술지 논문의 스캔본이다. 스캔본 재배포 가능 여부, 짧은 위치 문구 인용 범위, 그림 쪽(Fig. 1 등) 표시 방식 |
| F05 | Fisher et al. (2005) 리뷰, Epilepsia | https://doi.org/10.1111/j.1528-1167.2005.31405.x | 원고본(manuscript) | 원고본 재배포 가능 여부(출판사·저장소 정책), 원고 쪽과 출판본 쪽의 차이를 화면에 어떻게 알릴지 |
| F25 | Fisher et al. 합의문, Epilepsia | https://doi.org/10.1111/epi.18702 | 노션 첨부본 | 첨부본의 출처와 재배포 조건 |
| W05 | Wilkins et al. (2005), Epilepsia | https://doi.org/10.1111/j.1528-1167.2005.01405.x | 원고본 | 원고본 재배포 가능 여부 |
| HAR | Harding & Harding (2010), Applied Ergonomics | https://doi.org/10.1016/j.apergo.2008.08.005 | 학술지 PDF | 학술지 PDF 재배포 가능 여부 |
| FLA | Binnie et al. (2002), SMPTE | https://doi.org/10.5594/J15330 | 학술지 PDF | 학술지 PDF 재배포 가능 여부 |
| JOR | Jordan & Vanderheiden (2024), ACM TACCESS | https://doi.org/10.1145/3694790 | 학술지 PDF | 논문의 이용 조건(공개 접근 여부 포함) |
| ITU | ITU-R BT.1702-3 (2023) | ITU 공식 다운로드 주소(`knowledge/sources/pdf_evidence.json`) | ITU 공식 PDF | ITU 문서의 재배포·인용 조건 |

웹 문서·코드 출처(W3C 이해 문서 사본, IRIS 설정 파일, LUMI 코드)는 PDF가 아니어서 이 표에 넣지 않았다. 공개 전에
같이 볼 때는 `knowledge/sources/hazard_research.json`의 `evidence`(web_snapshot·code)를 본다.

## 새 문서를 등록할 때

- 이 표에 한 줄을 더한다(코드, 문서, 링크, 판본, 확인할 것).
- 유료 논문은 테스트 단계 동안 링크·위치만 쓰는 방식을 유지한다.
