"""근거 수집 Tool. 고정 파이프라인과 에이전트(MCP Tool)가 같은 함수를 호출한다(설계 원칙 2).

Tool은 위험 판정을 바꾸지 않고 근거만 모은다. 이 패키지 초기화는 가볍게 유지한다
(cnn_worker·pattern_worker가 검출 전용 Python에서 lumi_pipeline.tools.cam을 import한다).
"""


class EvidenceError(ValueError):
    """근거를 수집하지 못했다. 호출부는 해당 근거를 null로 기록하고 지어내지 않는다."""
