# 타 교시 모듈 동적 로드를 위한 공통 설정 유틸리티 로드
# - module : 7교시 validator.verify_db를 커밋 직전에 호출해 저장값 재검증
from common.config import module

# DB 테이블 목록, 검증, 실행 이력·통계·실패 기록 유틸리티 일괄 로드
# - * : TABLES, require, new_run, record_stats, finish_run, record_failure, run_items 활용
from common.database import *

"""
3교시 관계형 데이터 적재 모듈
- 동일한 매핑 계약으로 단건 INSERT(basic), 다중 VALUES Batch(intermediate), 임시 Staging+COPY(advanced) 전략 비교
- 외래키 부모 순서 적재, ON CONFLICT 기반 멱등 처리, COMMIT 직전 실제 저장값 재검증 수행
"""


def _parts(table, records):
    """
    허용된 테이블과 레코드 스키마를 검증하고 안전한 SQL 식별자·바인딩 값 생성
    - SQL 인젝션 방지 및 dict·list 컬럼의 JSONB 직렬화 일괄 처리
    """
    # psycopg SQL 조립·JSONB 타입 래퍼를 실제 적재 호출 시점에만 지연 로드
    # - sql : 식별자와 값 바인딩을 분리해 동적 SQL 인젝션 차단
    from psycopg import sql

    # - Jsonb : dict·list 값을 PostgreSQL jsonb 타입으로 안전하게 직렬화
    from psycopg.types.json import Jsonb

    # 화이트리스트 외 임의 테이블명 유입 차단
    require(table in TABLES, "허용되지 않은 테이블")
    keys = list(records[0])
    pk = keys[0]
    # 배치 내 레코드 간 컬럼 구성·순서 불일치로 인한 값 밀림 방지
    require(all(list(r) == keys for r in records), "레코드별 컬럼 구조 불일치")
    cols = sql.SQL(",").join(map(sql.Identifier, keys))
    values = [
        [Jsonb(r[k]) if isinstance(r[k], (dict, list)) else r[k] for k in keys]
        for r in records
    ]
    return sql, keys, pk, cols, values


def insert_rows(cur, table, records, level="basic"):
    """
    지정된 난이도 전략으로 레코드를 적재하고 시도·신규·건너뜀 건수 반환
    - ON CONFLICT DO NOTHING RETURNING으로 재실행 시 실제 신규 삽입 건수만 정확 집계
    """
    # 빈 입력 시 불필요한 SQL 조립 및 DB 왕복 생략
    if not records:
        return {"attempted": 0, "inserted": 0, "skipped": 0}
    sql, keys, pk, cols, values = _parts(table, records)
    target = sql.Identifier("day04_lab", table)
    placeholders = (
        sql.SQL("(") + sql.SQL(",").join(sql.Placeholder() for _ in keys) + sql.SQL(")")
    )
    # 중복 키는 건너뛰고 실제 삽입된 행의 PK만 반환시켜 멱등 집계 보장
    conflict = sql.SQL(" ON CONFLICT ({}) DO NOTHING RETURNING {}").format(
        sql.Identifier(pk), sql.Identifier(pk)
    )
    inserted = 0
    # basic: 단건 INSERT 실행으로 동작 원리 명확화
    if level == "basic":
        stmt = (
            sql.SQL("INSERT INTO {} ({}) VALUES ").format(target, cols)
            + placeholders
            + conflict
        )
        for v in values:
            cur.execute(stmt, v)
            # ON CONFLICT로 생략된 행은 반환되지 않으므로 실제 반환 여부로만 신규 건수 누적
            inserted += int(cur.fetchone() is not None)
    # intermediate: 100행 단위 다중 VALUES로 묶어 DB 왕복 횟수 절감
    elif level == "intermediate":
        for start in range(0, len(values), 100):
            batch = values[start : start + 100]
            # 마지막 배치가 100행 미만이어도 플레이스홀더 수와 바인딩 값 수 일치 유지
            stmt = (
                sql.SQL("INSERT INTO {} ({}) VALUES ").format(target, cols)
                + sql.SQL(",").join([placeholders] * len(batch))
                + conflict
            )
            cur.execute(stmt, [v for row in batch for v in row])
            # 마지막 배치 덮어쓰기 방지를 위해 실제 RETURNING 행 수를 누적 합산
            inserted += len(cur.fetchall())
    # advanced: 트랜잭션 종료 시 자동 삭제되는 임시 Staging 테이블 + COPY 고속 적재
    else:
        name = "day04_stage_" + table
        stage = sql.Identifier("pg_temp", name)
        cur.execute(
            sql.SQL(
                "CREATE TEMP TABLE {} (LIKE {} INCLUDING DEFAULTS) ON COMMIT DROP"
            ).format(sql.Identifier(name), target)
        )
        with cur.copy(sql.SQL("COPY {} ({}) FROM STDIN").format(stage, cols)) as copy:
            for row in values:
                copy.write_row(row)
        # WHERE TRUE로 SELECT와 ON CONFLICT 절 경계를 명확히 분리해 충돌 행 생략
        cur.execute(
            sql.SQL("INSERT INTO {} ({}) SELECT {} FROM {} WHERE TRUE").format(
                target, cols, cols, stage
            )
            + conflict
        )
        inserted = len(cur.fetchall())
    return {
        "attempted": len(records),
        "inserted": inserted,
        "skipped": len(records) - inserted,
    }


def load_relational(conn, rows, level):
    """
    단일 트랜잭션으로 전체 관계형 테이블을 FK 순서대로 적재하고 커밋 전 저장값 검증
    - 검증 실패나 예외 발생 시 전체 롤백 후 별도 트랜잭션에 실패 이력 기록
    """
    rid = new_run(conn, "relational")
    stats = {}
    try:
        with conn.transaction(), conn.cursor() as cur:
            # FK 부모 테이블을 먼저 적재해 참조 무결성 오류 방지
            for table in TABLES:
                stats[table] = insert_rows(cur, table, rows[table], level)
                record_stats(cur, rid, table, stats[table])
            # 동일 키 내용 변조 또는 DB 저장값 불일치 시 커밋 전 트랜잭션 중단
            module(7, "validator").verify_db(conn, rows)
            finish_run(cur, rid, "completed")
    # 본문 적재 롤백 이후 별도 트랜잭션으로 실패 이력을 남기고 원본 예외 재전파
    except Exception as exc:
        record_failure(conn, rid, "relational", exc)
        raise
    return {"run_id": rid, "stats": stats, "evidence": run_items(conn, [rid])}


"""
모듈 평가 및 설계 의도
- 식별자 화이트리스트·파라미터 바인딩·JSONB 래핑을 _parts에 집중시켜 적재 전략 간 보안 일관성 유지
- 단건·배치·Staging 세 방식 모두 ON CONFLICT RETURNING을 사용해 재실행 멱등성과 집계 정확성 보장
- 적재 완료 직후 커밋 전 verify_db 재검증과 실패 이력 분리 기록으로 원자성과 감사 추적성 동시 확보
"""
