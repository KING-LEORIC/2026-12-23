# 공통 저장 계층의 검증 유틸리티 로드
# - require : 조건 미충족 시 즉시 예외를 발생시켜 잘못된 입력의 후속 전파 차단
from common.storage import require

"""
Dry Bean 정형 데이터 수신 검증 모듈
- 12/21 전처리 결과의 행 수와 열 수 무결성을 확인하여 조기 필터링이나 스키마 훼손 차단
"""


def check_size(sm):
    """
    정형 전처리 Manifest 기준 원본 보존 및 열 수 규격 검증
    - sample_id 1열 추가 외 임의 행 삭제가 없는 상태인지 확인
    """
    # 원본(13,611행 ) 대비 축소(예: 13,543행) 및 열 수 불일치(17+1열 외) 수신 중단
    # 키 누락 시 KeyError 대신 지정된 검증 메시지를 노출하기 위해 get 사용
    require(
        sm.get("input_rows") == sm.get("processed_rows") == 13611
        and sm.get("processed_columns") == 18,
        "12/21 원천 행 수 또는 18열 불일치",
    )


"""
모듈 평가 및 설계 의도
- 검증 기준을 상수 조건으로 단일 함수에 격리하여 수신 단계 실패 지점 명확화
- 키 누락과 값 불일치를 모두 require 오류로 통합해 예외 처리 일관성 확보
"""
