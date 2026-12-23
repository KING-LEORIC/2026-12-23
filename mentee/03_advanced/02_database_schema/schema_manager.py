# DB 연결, 스키마 검증·생성, 결과 파일 저장 등 공통 데이터베이스 유틸리티 일괄 로드
# - * : connect, check_db, ensure_schema, write_json, write_csv 활용
from common.database import *

"""
2교시 DB 연결 확인 및 스키마 인벤토리 기록 모듈
- 실제 DB 연결 상태와 DDL 적용 결과를 점검해 JSON 요약과 CSV 컬럼 명세 파일로 저장
"""


def prepare_schema(conn, out):
    """
    열린 DB 커넥션 기준 연결 정보·스키마 상태 점검 및 리포트 산출
    - 중복 컬럼 행을 제외한 고유 테이블 수를 집계해 후속 적재 전 스키마 준비 상태 확인
    """
    # 실제 접속 대상 DB 메타데이터 확보
    info = check_db(conn)
    # 필수 DDL 존재 여부 확인 및 미적용 스키마 보정
    inv = ensure_schema(conn)
    # 컬럼 단위 행 목록에서 테이블명 집합으로 고유 테이블 수 계산
    report = {
        "db_status": "connected",
        "database": info,
        "table_count": len({r["table"] for r in inv}),
        "schema_status": "checked",
    }
    # 점검 요약은 JSON으로, 테이블·컬럼 상세 명세는 CSV로 분리 저장
    write_json(out / "dbcheck.json", report)
    write_csv(
        out / "schema_inventory.csv",
        inv,
        ["table", "column", "type", "udt", "nullable"],
    )
    return report


def run(out):
    """
    컨텍스트 매니저로 DB 커넥션을 안전하게 열고 스키마 점검 실행
    - 예외 발생 시에도 커넥션 자동 종료·정리 보장
    """
    with connect() as conn:
        return prepare_schema(conn, out)


"""
모듈 평가 및 설계 의도
- 커넥션 생명주기 관리(run)와 점검·저장 로직(prepare_schema)을 분리해 테스트 시 외부 커넥션 주입 용이
- 요약(dbcheck.json)과 상세 명세(schema_inventory.csv) 이원화로 자동 검증과 사람 검토 모두 대응
"""
