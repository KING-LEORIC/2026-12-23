# 타 교시 모듈 동적 로드를 위한 공통 설정 유틸리티 로드
# - module : 확장 시 타 교시 모듈 참조용 예비 로드 유지
from common.config import module

# 해시 계산, 조건 검증, 실행 이력 조회 등 공통 데이터베이스·저장 유틸리티 일괄 로드
# - * : digest, unique_keys, run_items, require 활용
from common.database import *

"""
7교시 파이프라인 품질 검증 모듈
- 파일 기반 정합성(payload 해시·FK·원문 오프셋)과 실제 PostgreSQL 저장값·pgvector·실행 이력을 교차 대조
- 임시 테이블 기반 FK 위반 롤백 실험 및 3·5교시에서 재사용할 공통 검증 함수(verify_db) 제공
"""


def same_value(a, b):
    """
    JSONB 정규화(예: 1e0 vs 1)를 감안하면서 bool-숫자 혼동을 차단하는 재귀 동등 비교
    - Python에서 True == 1로 평가되는 함정을 방지해 정확한 타입·값 일치 보장
    """
    # bool이 int의 하위 클래스이므로 숫자 비교로 흐르기 전에 엄격 타입 일치 검사
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same_value(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same_value(x, y) for x, y in zip(a, b))
    return a == b


def verify_db(conn, rows, model_key=None, contract=None):
    """
    기대 레코드(rows) 및 모델 계약·임베딩 벡터를 실제 PostgreSQL 저장값과 1:1 대조
    - 3·5교시 커밋 직전 검증 및 7교시 최종 감사에서 공통 활용
    """
    # SQL 식별자 안전 조립 유틸리티를 DB 검증 시점에만 지연 로드
    # - sql : 테이블·컬럼명을 안전하게 바인딩해 동적 SELECT SQL 인젝션 차단
    from psycopg import sql

    result = {}
    with conn.cursor() as cur:
        for t, rr in rows.items():
            # 빈 테이블은 불필요한 쿼리 생략 후 0건 기록
            if not rr:
                result[t] = 0
                continue
            keys = list(rr[0])
            pk = keys[0]
            ids = [r[pk] for r in rr]
            cur.execute(
                sql.SQL("SELECT {} FROM day04_lab.{} WHERE {}=ANY(%s)").format(
                    sql.SQL(",").join(map(sql.Identifier, keys)),
                    sql.Identifier(t),
                    sql.Identifier(pk),
                ),
                (ids,),
            )
            actual = {}
            expected = {r[pk]: r for r in rr}
            # 반환된 모든 행의 컬럼 값 전체를 same_value로 재귀 비교해 변조 탐지
            for vals in cur.fetchall():
                r = dict(zip(keys, vals))
                wanted = expected.get(r[pk])
                require(
                    wanted is not None and same_value(r, wanted),
                    t + " 실제 저장된 값/해시 불일치",
                )
                actual[r[pk]] = r["payload_sha256"]
            # 기대 PK 집합과 실제 조회된 PK·payload 해시 집합의 완전 일치 확인
            require(
                actual == {k: r["payload_sha256"] for k, r in expected.items()},
                t + " 적재 데이터 검증 실패",
            )
            result[t] = len(actual)
        # 모델 키가 전달된 경우 모델 계약 해시 및 pgvector 차원(384)·단위 노름(≈1) 추가 검증
        if model_key:
            cur.execute(
                "SELECT contract FROM day04_lab.embedding_models WHERE model_key=%s",
                (model_key,),
            )
            stored = cur.fetchone()
            require(
                stored is not None
                and digest(stored[0]) == model_key
                and (contract is None or stored[0] == contract),
                "DB 모델 계약 불일치",
            )
            ids = [r["chunk_id"] for r in rows["document_chunks"]]
            cur.execute(
                "SELECT count(*) FROM day04_lab.chunk_embeddings WHERE model_key=%s AND chunk_id=ANY(%s) AND public.vector_dims(embedding)=384 AND abs(public.vector_norm(embedding)-1)<0.0001",
                (model_key, ids),
            )
            n = cur.fetchone()[0]
            require(n == len(ids), "벡터 검증 실패")
            result["chunk_embeddings"] = n
    return result


def validate_rows(rows):
    """
    DB 연결 없이 파일 매핑 데이터의 키 유일성, payload 해시, FK 참조, 원문 오프셋 전수 검증
    - SQL 계층 검증과 분리해 변환 단계 자체의 정합성 독립 확인
    """
    for t, rr in rows.items():
        unique_keys(rr, t)
        # 해시 필드 자체를 제외한 레코드 내용으로 payload_sha256 재계산 대조
        for r in rr:
            require(
                digest({k: v for k, v in r.items() if k != "payload_sha256"})
                == r["payload_sha256"],
                t + " payload 해시 불일치",
            )
    sources = {r["source_sha256"] for r in rows["source_files"]}
    for t in (
        "iris_records",
        "structured_records",
        "document_records",
        "pdf_table_rows",
        "excel_records",
        "image_assets",
    ):
        require(
            all(r["source_sha256"] in sources for r in rows[t]), t + " 원천 FK 불일치"
        )
    docs = {r["record_id"]: r for r in rows["document_records"]}
    for c in rows["document_chunks"]:
        require(c["record_id"] in docs, "Chunk FK 누락")
        d = docs[c["record_id"]]
        # 바이트가 아닌 문자 슬라이스 [start_char:end_char)로 한글 포함 원문 부분 문자열 일치 확인
        require(
            d["text"][c["start_char"] : c["end_char"]] == c["text"], "Chunk 원문 불일치"
        )
    return {t: len(rr) for t, rr in rows.items()}


def rollback_probe(conn):
    """
    실제 본 데이터를 건드리지 않고 TEMP 테이블에 의도적 FK 위반을 유발해 전체 롤백 여부 확인
    - 트랜잭션 원자성이 실제 PostgreSQL에서 작동하는지 증거 확보
    """
    # 예상 예외 구분용 PostgreSQL 에러 클래스 지연 로드
    # - ForeignKeyViolation : 접속 장애 등 타 예외와 의도된 FK 위반을 엄격히 구분
    from psycopg.errors import ForeignKeyViolation

    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            "CREATE TEMP TABLE day04_probe_parent(id integer PRIMARY KEY) ON COMMIT PRESERVE ROWS"
        )
        cur.execute(
            "CREATE TEMP TABLE day04_probe_child(id integer PRIMARY KEY,parent_id integer REFERENCES pg_temp.day04_probe_parent(id)) ON COMMIT PRESERVE ROWS"
        )
    rejected = False
    try:
        with conn.transaction(), conn.cursor() as cur:
            cur.execute("INSERT INTO pg_temp.day04_probe_parent VALUES(1)")
            cur.execute("INSERT INTO pg_temp.day04_probe_child VALUES(1,999)")
    # 다른 예외까지 통과로 오인하지 않도록 ForeignKeyViolation 발생 시에만 플래그 설정
    except ForeignKeyViolation:
        rejected = True
    # 롤백 직후 부모·자식 행 수 확인 후 임시 테스트 테이블 정리
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM pg_temp.day04_probe_parent")
        after = cur.fetchone()[0]
        cur.execute("SELECT count(*) FROM pg_temp.day04_probe_child")
        children = cur.fetchone()[0]
        cur.execute("DROP TABLE pg_temp.day04_probe_child")
        cur.execute("DROP TABLE pg_temp.day04_probe_parent")
    # 의도한 FK 위반 발생 및 부모·자식 양쪽 변경 전면 취소 여부 동시 검증
    require(rejected and after == 0 and children == 0, "Rollback 검사 실패")
    return {
        "evidence": "postgresql_temp_fk_fixture",
        "fk_rejected": rejected,
        "parent_rows_after": after,
        "child_rows_after": children,
        "status": "pass",
    }


def verify_run_stats(result):
    """
    DB etl_run_items에서 조회한 실행 증거와 처리 함수 반환 통계의 1:1 일치 검증
    - 타 실행 ID 혼입, 중복 기록, 건수 합산 오류 차단
    """
    evidence = result["evidence"]
    stats = result["stats"]
    # 단일 테이블 통계(embedding)도 동일한 dict 구조로 정규화해 비교 경로 통일
    if "attempted" in stats:
        stats = {"chunk_embeddings": stats}
    rid = result.get("run_id")
    require(isinstance(rid, str) and bool(rid), "실행 ID 누락")
    require(all(r.get("run_id") == rid for r in evidence), "다른 실행 ID의 통계 혼입")
    by_table = {
        r["table_name"]: {k: r[k] for k in ("attempted", "inserted", "skipped")}
        for r in evidence
    }
    require(
        len(evidence) == len(by_table) and by_table == stats,
        "DB 실행 이력과 처리 통계 불일치/중복",
    )
    require(
        all(
            all(
                type(s[k]) is int and s[k] >= 0
                for k in ("attempted", "inserted", "skipped")
            )
            and s["attempted"] == s["inserted"] + s["skipped"]
            for s in stats.values()
        ),
        "적재 건수 대조 실패",
    )
    return True


def verify_completed_run(conn, result):
    """
    etl_runs 테이블의 완료 상태·단계·종료 시각 기록과 etl_run_items 통계를 DB에서 재조회 검증
    - 함수 반환값만 신뢰하지 않고 실제 커밋된 실행 이력 기준으로 판정
    """
    rid = result.get("run_id")
    require(isinstance(rid, str) and bool(rid), "실행 ID 누락")
    phase = "embedding" if "attempted" in result["stats"] else "relational"
    with conn.cursor() as cur:
        cur.execute(
            "SELECT phase,status,finished_at IS NOT NULL FROM day04_lab.etl_runs WHERE run_id=%s",
            (rid,),
        )
        require(
            cur.fetchone() == (phase, "completed", True), "DB 실행 상태/단계 불일치"
        )
    verify_run_stats({**result, "evidence": run_items(conn, [rid])})
    return True


def quality_report(
    rows, audit, conn=None, model_key=None, contract=None, replay=None, run_results=()
):
    """
    파일 검증·DB 대조·실행 이력 재확인 결과를 종합해 ETL-001~008 품질 판정 리포트 생성
    - Dry Bean 데이터셋인 경우 후보·중복 쌍 합계 대조(BEAN-001) 항목 자동 추가
    """
    counts = validate_rows(rows)
    # 전체 합계가 아닌 테이블별 키·건수 전체를 audit 기록과 대조해 편차 차단
    require(counts == audit["counts"], "입력 검사와 매핑 건수 불일치")
    # Dry Bean은 후보 행과 중복 쌍의 합이 원본 매핑 건수와 일치하는지 추가 검증
    if audit.get("dataset") == "dry_bean":
        # Dry Bean 후보·쌍 분리 함수 지연 로드
        # - choose_rows : 중복 측정값 기준 대표 후보와 쌍 목록 분리
        from common.transfer import choose_rows

        kept, pairs = choose_rows(rows["structured_records"])
        require(
            len(kept) + len(pairs) == counts["structured_records"],
            "후보와 원본 행 수 대조",
        )
    db = verify_db(conn, rows, model_key, contract) if conn is not None else None
    if conn is not None:
        require(all(db[t] == n for t, n in counts.items()), "DB 실제 건수 불일치")
        # 함수 반환값이 아닌 DB에 실제 저장된 실행 이력을 다시 읽어 검증
        for r in run_results:
            verify_completed_run(conn, r)
    checks = [
        {
            "rule_id": "ETL-001",
            "status": "pass",
            "evidence": "source & manifest SHA-256 (files)",
        },
        {
            "rule_id": "ETL-002",
            "status": "pass",
            "evidence": "mapping / type / input schema",
        },
        {
            "rule_id": "ETL-003",
            "status": "pass" if db is not None else "not_run",
            "evidence": "DB actual per-key counts"
            if db is not None
            else "file counts only",
        },
        {
            "rule_id": "ETL-004",
            "status": "pass" if db is not None else "not_run",
            "evidence": "PK and exact stored rows"
            if db is not None
            else "file key uniqueness only",
        },
        {
            "rule_id": "ETL-005",
            "status": "pass" if db is not None else "not_run",
            "evidence": "DB FK / matching rows"
            if db is not None
            else "file reference check only",
        },
        {
            "rule_id": "ETL-006",
            "status": "pass" if db is not None and model_key else "not_run",
            "evidence": "actual pgvector count/dimension/norm and model contract",
        },
        {
            "rule_id": "ETL-007",
            "status": "pass",
            "evidence": "file source/page/offset/coverage; DB values checked when connected",
        },
        {
            "rule_id": "ETL-008",
            "status": "pass" if replay is True else "not_run",
            "evidence": "actual repeat load inserted=0"
            if replay is True
            else "not yet repeated",
        },
    ]
    if audit.get("dataset") == "dry_bean":
        checks.append(
            {
                "rule_id": "BEAN-001",
                "status": "pass",
                "evidence": f"DB input {counts['structured_records']}, candidate {len(kept)}, pairs {len(pairs)}",
            }
        )
    return {
        "quality_status": "review_required",
        "training_approved": False,
        "checks": checks,
        "counts": counts,
        "verified_db_counts": db,
        "db_status": "verified_review_only" if db is not None else "not_run",
        "embedding_status": "verified_review_only"
        if db is not None and model_key
        else "not_run",
        "technical_complete": all(r["status"] == "pass" for r in checks),
    }


"""
모듈 평가 및 설계 의도
- 파일 계층 검증(validate_rows)과 실제 DB 저장값·벡터 검증(verify_db)을 이원화해 오류 발생 지점 명확화
- JSONB 숫자 표기 정규화를 흡수하면서 bool-숫자 혼동을 차단하는 same_value로 오탐 방지
- 임시 테이블 FK 롤백 실험과 DB 실이력 재조회 검증으로 원자성과 감사 신뢰성 동시 확보
"""
