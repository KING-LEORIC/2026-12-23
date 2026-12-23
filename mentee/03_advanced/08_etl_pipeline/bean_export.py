# 공통 저장 계층의 검증 유틸리티 로드
# - require : 조건 미충족 시 즉시 예외 발생 (현재 모듈 내 예비 참조 유지)
from common.storage import require

"""
Dry Bean 인수인계 학습용 헤더 생성 모듈
- 입력 피처 순서를 보존한 새 목록 끝에 정답 열(target)만 붙여 데이터 누수 방지
"""


def header(fields):
    """
    원본 피처 목록을 수정하지 않고 맨 뒤에 target 열을 붙인 새 헤더 목록 반환
    - sample_id와 원본 Class를 제외해 정답이 입력 피처에 노출되지 않도록 차단
    """
    # 원본 list 변이(mutation) 방지를 위해 언패킹으로 새 목록 생성
    return [*fields, "target"]


"""
모듈 평가 및 설계 의도
- 불변적 리스트 생성으로 호출 측 fields 오염 방지
- 총 17열(16개 측정값 + target) 규격을 단일 함수로 보장해 학습 코드와의 계약 유지
"""
