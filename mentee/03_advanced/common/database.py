# 컨텍스트 매니저 유틸리티를 위한 표준 라이브러리 로드
# - contextmanager : 컨텍스트 기반 자원 관리 지원 (현재 모듈 내 예비 참조 유지)
from contextlib import contextmanager

# 프로젝트 루트 경로 참조를 위한 공통 설정 로드
# - ROOT : sql/schema.sql 등 기준 경로 조합 시 절대 경로 확보
from common.config import ROOT

# 파일 검증, 정규식, UUID, 환경변수, 공통 테이블 목록 등 저장 계층 유틸리티 일괄 로드
# - * : TABLES, os, re, uuid, require 등 공통 도구 및 상수 활용
from common.storage import *

# 전체 검증 대상 테이블 목록 (공통 테이블 + 임베딩·ETL 실행 이력 테이블)
ALL_TABLES = TABLES + (
    "embedding_models",
    "chunk_embeddings",
    "etl_runs",
    "etl_run_items",
    "etl_errors",
)
# vector_norm 함수 지원을 보장하기 위한 최소 pgvector 버전 기준
MIN_VECTOR = (0, 7, 0)

# 실제 DB 컬럼·타입·NULL 허용 여부와 대조할 테이블별 규격 계약 (구형 테이블 자동 삭제 방지)
COLUMN_CONTRACT = {
    "source_files": "source_sha256:text source_file:text source_url:text license:text kind:text payload_sha256:text",
    "iris_records": "record_id:text source_sha256:text rules_version:text schema_sha256:text sample_id:int4 sepal_length_cm:float8 sepal_width_cm:float8 petal_length_cm:float8 petal_width_cm:float8 petal_area_proxy:float8 petal_ratio:float8 target:int2 species:text payload_sha256:text",
    "structured_records": "record_id:text source_sha256:text rules_version:text schema_sha256:text mapping_sha256:text values_json:jsonb payload_sha256:text",
    "document_records": "record_id:text source_sha256:text page_number:int4? content_type:text text:text metadata:jsonb payload_sha256:text",
    "document_chunks": "chunk_id:text record_id:text source_chunk_id:text start_char:int4 end_char:int4 chunk_size:int4 overlap:int4 text:text payload_sha256:text",
    "pdf_table_rows": "table_row_id:text source_sha256:text page_number:int4 row_number:int4 biber_version:text biblatex_version:text payload_sha256:text",
    "excel_records": "excel_id:text source_sha256:text sheet:text excel_row:int4 values_json:jsonb payload_sha256:text",
    "image_assets": "asset_id:text source_sha256:text relative_path:text output_sha256:text shape:jsonb label:text review_status:text payload_sha256:text",
    "embedding_models": "model_key:text contract:jsonb",
    "chunk_embeddings": "chunk_id:text model_key:text embedding:vector",
    "etl_runs": "run_id:text phase:text status:text started_at:timestamptz finished_at:timestamptz? quality_status:text",
    "etl_run_items": "run_id:text table_name:text attempted:int4 inserted:int4 skipped:int4",
    "etl_errors": "error_id:int8 run_id:text phase:text error_code:text created_at:timestamptz?",
}
# 테이블별 필수 기본키(단일·복합) 컬럼 규격
PK_CONTRACT = {
    "source_files": ("source_sha256",),
    "iris_records": ("record_id",),
    "structured_records": ("record_id",),
    "document_records": ("record_id",),
    "document_chunks": ("chunk_id",),
    "pdf_table_rows": ("table_row_id",),
    "excel_records": ("excel_id",),
    "image_assets": ("asset_id",),
    "embedding_models": ("model_key",),
    "chunk_embeddings": ("chunk_id", "model_key"),
    "etl_runs": ("run_id",),
    "etl_run_items": ("run_id", "table_name"),
    "etl_errors": ("error_id",),
}
# 테이블 간 필수 외래키 참조 관계 계약
FK_CONTRACT = [
    ("iris_records", ("source_sha256",), "source_files", ("source_sha256",)),
    ("structured_records", ("source_sha256",), "source_files", ("source_sha256",)),
    ("document_records", ("source_sha256",), "source_files", ("source_sha256",)),
    ("pdf_table_rows", ("source_sha256",), "source_files", ("source_sha256",)),
    ("excel_records", ("source_sha256",), "source_files", ("source_sha256",)),
    ("image_assets", ("source_sha256",), "source_files", ("source_sha256",)),
    ("document_chunks", ("record_id",), "document_records", ("record_id",)),
    ("chunk_embeddings", ("chunk_id",), "document_chunks", ("chunk_id",)),
    ("chunk_embeddings", ("model_key",), "embedding_models", ("model_key",)),
    ("etl_run_items", ("run_id",), "etl_runs", ("run_id",)),
    ("etl_errors", ("run_id",), "etl_runs", ("run_id",)),
]

"""
공통 PostgreSQL 경계 모듈
- 실제 PostgreSQL 전용 연결을 강제하며 비밀번호 저장·출력 없이 실습 DB(day04_etl)만 허용
- information_schema 및 pg_constraint 기반 컬럼·PK·FK 계약 검증과 DDL 적용·실행 이력 기록 수행
"""


def verify_schema_contract(inventory, constraints):
    """
    실제 DB의 컬럼·PK·FK 메타데이터와 정의된 스키마 계약 대조
    - 타입·NULL 허용 여부·복합키·참조 무결성 불일치 시 즉시 중단하여 오적재 방지
    """
    # 테이블별 기대 컬럼 규격('?') 파싱 및 실제 information_schema 결과와 1:1 비교
    for table, description in COLUMN_CONTRACT.items():
        expected = {
            item.split(":")[0]: (
                item.split(":")[1].rstrip("?"),
                "YES" if item.endswith("?") else "NO",
            )
            for item in description.split()
        }
        actual = {
            r["column"]: (r["udt"], r["nullable"])
            for r in inventory
            if r["table"] == table
        }
        require(
            actual == expected,
            table + " 컬럼 규격 불일치: 제공 schema.sql과 기존 교육용 DB를 비교하세요.",
        )
    pks = {}
    fks = set()
    # 검증 완료(validated)된 day04_lab 스키마 내부 PK·FK만 추출
    for (
        table,
        kind,
        validated,
        keys,
        parent_schema,
        parent_table,
        parent_keys,
    ) in constraints:
        if kind == "p":
            pks[table] = tuple(keys)
        if kind == "f" and validated and parent_schema == "day04_lab":
            fks.add((table, tuple(keys), parent_table, tuple(parent_keys)))
    # 단일·복합 PK 완전 일치 및 필수 FK 부분집합 포함 여부 검증
    require(
        all(pks.get(t) == key for t, key in PK_CONTRACT.items()),
        "실제 PK 컬럼 규격 불일치",
    )
    require(set(FK_CONTRACT) <= fks, "실제 FK 컬럼/참조 테이블 규격 불일치")
    return True


def require_rights(confirmed):
    """
    원천 데이터의 교육용 적재·임베딩 이용조건 확인 플래그 강제
    - 미확인 상태의 무단 적재 실행 차단
    """
    require(
        confirmed,
        "강사가 원천의 교육용 적재/Embedding 이용조건을 확인한 뒤 --confirm-use-rights를 사용하세요.",
    )


def connect():
    """
    환경변수와 libpq 자격 증명을 이용한 day04_etl 전용 PostgreSQL 연결 생성
    - 기존 서비스 DB 오연결 및 비밀번호 노출 방지
    """
    # DB 드라이버 미설치 시 안내 메시지로 변환하여 원인 파악 시간 단축
    try:
        import psycopg
    except ImportError as exc:
        raise ValueError(
            "psycopg 미설치: 상위 requirements_db.txt 설치 후 재실행"
        ) from exc
    # 명시적으로 실습 전용 DB 환경변수가 설정된 경우에만 연결 시도
    require(
        os.environ.get("PGDATABASE") == "day04_etl",
        "PGDATABASE=day04_etl 설정 필요 (기존 서비스 DB 금지)",
    )
    # DSN 문자열 노출 없이 PGHOST·PGPORT·PGUSER·pgpass를 libpq가 직접 해석
    conn = psycopg.connect(
        dbname="day04_etl",
        connect_timeout=5,
        autocommit=True,
        options="-c search_path=day04_lab,public -c statement_timeout=120000 -c lock_timeout=10000",
    )
    # 실제 접속 완료된 DB 이름 재검증으로 우회 접속 시 즉시 연결 종료
    if conn.info.dbname != "day04_etl":
        conn.close()
        raise ValueError("실습 전용 DB가 아님")
    return conn


def check_db(conn):
    """
    현재 연결된 DB 이름, 사용자, 서버 버전 및 pgvector 확장 규격 점검
    - 다른 서비스 DB에 DDL이 적용되는 사고를 사전에 차단하고 벡터 연산 호환성 확인
    """
    with conn.cursor() as cur:
        cur.execute(
            "SELECT current_database(), current_user, current_setting('server_version')"
        )
        db, user, version = cur.fetchone()
        # 서버 측 current_database() 재확인으로 타 DB 오적용 이중 차단
        require(db == "day04_etl", "실습용 DB 이름 확인")
        cur.execute(
            "SELECT e.extversion,n.nspname FROM pg_extension e JOIN pg_namespace n ON n.oid=e.extnamespace WHERE e.extname='vector'"
        )
        ext = cur.fetchone()
        # public 스키마에 활성화된 pgvector 확장 존재 여부 확인
        require(
            ext and ext[1] == "public", "대상 DB에 pgvector(public) 설치/활성화 필요"
        )
        # 버전 문자열에서 숫자 튜플만 추출해 최소 요구 버전(0.7.0) 이상인지 검증
        nums = tuple(int(v) for v in re.findall(r"\d+", ext[0])[:3])
        require(nums >= MIN_VECTOR, "pgvector 0.7 이상 필요: 기존 설치 버전 확인")
        return {"database": db, "user": user, "version": version, "pgvector": ext[0]}


def schema_inventory(conn):
    """
    day04_lab 스키마의 전체 컬럼 메타데이터를 테이블·순서 기준으로 조회
    - 스키마 계약 검증 및 인벤토리 CSV 생성의 단일 근거 데이터 확보
    """
    with conn.cursor() as cur:
        cur.execute(
            "SELECT table_name,column_name,data_type,udt_name,is_nullable FROM information_schema.columns WHERE table_schema='day04_lab' ORDER BY table_name,ordinal_position"
        )
        return [
            dict(zip(("table", "column", "type", "udt", "nullable"), r))
            for r in cur.fetchall()
        ]


def check_schema(conn):
    """
    필수 테이블 존재 여부, 벡터 차원(384), PK·FK 제약 조건을 실제 DB 기준으로 검증
    - 기존 호환 불가 테이블을 덮어쓰지 않고 안전하게 중단
    """
    inventory = schema_inventory(conn)
    # 컬럼 단위 행에서 테이블명 중복을 제거해 필수 테이블 누락 여부 판별
    names = {r["table"] for r in inventory}
    require(set(ALL_TABLES) <= names, "Schema 누락: sql/schema.sql 실행 여부 확인")
    with conn.cursor() as cur:
        # E5 임베딩 규격인 vector(384) 차원 일치 여부 확인
        cur.execute(
            "SELECT format_type(a.atttypid,a.atttypmod) FROM pg_attribute a WHERE a.attrelid='day04_lab.chunk_embeddings'::regclass AND a.attname='embedding'"
        )
        require(
            cur.fetchone() in (("vector(384)",), ("public.vector(384)",)),
            "벡터 컬럼 규격 불일치",
        )
        # pg_constraint의 컬럼 번호를 실제 컬럼명으로 치환해 복합 PK·FK까지 계약 대조
        cur.execute("""SELECT c.relname::text, con.contype::text, con.convalidated,
            ARRAY(SELECT a.attname::text FROM unnest(con.conkey) WITH ORDINALITY AS k(attnum,ord)
                  JOIN pg_attribute a ON a.attrelid=con.conrelid AND a.attnum=k.attnum ORDER BY k.ord),
            pn.nspname::text, pc.relname::text,
            ARRAY(SELECT a.attname::text FROM unnest(con.confkey) WITH ORDINALITY AS k(attnum,ord)
                  JOIN pg_attribute a ON a.attrelid=con.confrelid AND a.attnum=k.attnum ORDER BY k.ord)
            FROM pg_constraint con JOIN pg_class c ON c.oid=con.conrelid
            JOIN pg_namespace n ON n.oid=c.relnamespace
            LEFT JOIN pg_class pc ON pc.oid=con.confrelid
            LEFT JOIN pg_namespace pn ON pn.oid=pc.relnamespace
            WHERE n.nspname='day04_lab' AND con.contype IN ('p','f')""")
        verify_schema_contract(inventory, cur.fetchall())
    return inventory


def ensure_schema(conn):
    """
    단일 트랜잭션으로 schema.sql을 적용하고 즉시 스키마 계약 검증 수행
    - 검증 실패 시 DDL 변경 전체를 롤백하여 반쪽 스키마 잔존 방지
    """
    check_db(conn)
    # 강의 SQL 내부의 BEGIN/COMMIT을 제거해 외부 transaction 블록 하나로 원자적 제어
    ddl = (ROOT / "sql/schema.sql").read_text(encoding="utf-8")
    ddl = ddl.replace("\nBEGIN;", "\n", 1).rsplit("COMMIT;", 1)[0]
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(ddl, prepare=False)
        return check_schema(conn)


def new_run(conn, phase):
    """
    새 ETL 실행 이력을 running 상태로 등록하고 고유 run_id 반환
    - 단계별 적재 건수와 오류 이력을 추적하기 위한 기준 키 생성
    """
    rid = uuid.uuid4().hex
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            "INSERT INTO day04_lab.etl_runs(run_id,phase,status) VALUES(%s,%s,%s)",
            (rid, phase, "running"),
        )
    return rid


def finish_run(cur, rid, status):
    """
    지정된 실행 이력의 최종 상태와 완료 시각 갱신
    - 호출자의 트랜잭션 경계 안에서 적재 결과와 원자적으로 커밋
    """
    cur.execute(
        "UPDATE day04_lab.etl_runs SET status=%s,finished_at=now() WHERE run_id=%s",
        (status, rid),
    )


def record_stats(cur, rid, table, stat):
    """
    테이블별 시도·삽입·건너뜀 건수를 etl_run_items에 기록
    - 멱등 재실행 및 배치 감사 시 건수 변화 추적 근거 확보
    """
    cur.execute(
        "INSERT INTO day04_lab.etl_run_items(run_id,table_name,attempted,inserted,skipped) VALUES(%s,%s,%s,%s,%s)",
        (rid, table, stat["attempted"], stat["inserted"], stat["skipped"]),
    )


def record_failure(conn, rid, phase, exc):
    """
    본문 트랜잭션 롤백 이후 별도 트랜잭션으로 실패 코드와 실행 상태 기록
    - 연결 자체가 끊긴 경우 False를 반환해 호출자가 JSON 실패 기록에 의존하도록 처리
    """
    # 오류 기록 중 DB 장애가 겹쳐도 원본 예외가 덮어써지지 않도록 내부 예외 흡수
    try:
        with conn.transaction(), conn.cursor() as cur:
            cur.execute(
                "INSERT INTO day04_lab.etl_errors(run_id,phase,error_code) VALUES(%s,%s,%s)",
                (rid, phase, type(exc).__name__),
            )
            finish_run(cur, rid, "failed")
        return True
    except Exception:
        return False


def run_items(conn, rids):
    """
    복수 run_id에 해당하는 테이블별 적재 통계를 정렬 조회해 딕셔너리 목록 반환
    - 실행 간 건수 비교 및 검증 리포트 생성에 활용
    """
    with conn.cursor() as cur:
        cur.execute(
            "SELECT run_id,table_name,attempted,inserted,skipped FROM day04_lab.etl_run_items WHERE run_id=ANY(%s) ORDER BY run_id,table_name",
            (list(rids),),
        )
        return [
            dict(zip(("run_id", "table_name", "attempted", "inserted", "skipped"), r))
            for r in cur.fetchall()
        ]


"""
모듈 평가 및 설계 의도
- DB 이름 이중 검증, 비밀번호 비노출, 타임아웃 제한으로 실습 DB 안전 경계 확보
- 컬럼·타입·NULL·PK·FK·벡터 차원까지 메타데이터 기반 계약 검증을 수행해 스키마 드리프트 조기 차단
- 실행 이력(etl_runs)과 실패 기록(etl_errors)을 별도 트랜잭션으로 분리해 롤백 후에도 장애 추적성 유지
"""
