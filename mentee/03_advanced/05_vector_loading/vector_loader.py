# 타 교시 모듈 동적 로드를 위한 공통 설정 유틸리티 로드
# - module : 4교시 embedding 인코더와 7교시 validator 검증 함수 재사용
from common.config import module

# DB 상수·해시·직렬화·실행 이력 기록 유틸리티 일괄 로드
# - * : DIM, math, json, digest, require, new_run, record_stats, finish_run, record_failure, run_items 활용
from common.database import *

# 4교시 인코딩 모듈 참조 확보 (접두어·토큰 검증·정규화 계약 일관성 유지)
enc = module(4, "embedding")

"""
5교시 pgvector 벡터 적재 및 동일 계약 유사도 검색 모듈
- 이미 적재된 (chunk_id, model_key)를 제외하고 신규 Chunk만 추론해 장시간 쓰기 트랜잭션 회피
- 모델 계약 해시와 저장 벡터를 재검증한 뒤 Exact Cosine Distance Top-K 검색 수행
"""


def load_embeddings(conn, rows, model, contract, key, batch_size=16):
    """
    신규 Chunk만 E5로 인코딩해 embedding_models·chunk_embeddings에 멱등 적재
    - 모델 추론을 트랜잭션 외부에서 선행해 DB 락 점유 시간 최소화
    """
    # JSONB 직렬화 래퍼를 적재 시점에만 지연 로드
    # - Jsonb : 모델 계약 dict를 PostgreSQL jsonb 컬럼으로 안전하게 저장
    from psycopg.types.json import Jsonb

    ids = [r["chunk_id"] for r in rows["document_chunks"]]
    # 빈 적재 대상 차단
    require(ids, "적재할 Chunk가 없습니다. 모델/벡터 단계 미완료.")
    # 전달된 모델 키·차원 계약의 위변조 및 불일치 차단
    require(
        key == digest(contract) and contract["dimension"] == DIM, "모델 계약 Key 불일치"
    )
    # 임베딩 전 관계형 DB 원문 상태가 기대 페이로드와 일치하는지 선검증
    module(7, "validator").verify_db(conn, rows)
    rid = new_run(conn, "embedding")
    try:
        # 동일 모델 키로 이미 저장된 Chunk 집합을 조회해 중복 추론 방지
        with conn.cursor() as cur:
            cur.execute(
                "SELECT chunk_id FROM day04_lab.chunk_embeddings WHERE model_key=%s AND chunk_id=ANY(%s)",
                (key, ids),
            )
            seen = {x[0] for x in cur.fetchall()}
        # 원문 순서를 유지하면서 미적재 Chunk만 인코딩 대상으로 선별
        pending = [r for r in rows["document_chunks"] if r["chunk_id"] not in seen]
        # 모델 추론 동안 DB 쓰기 트랜잭션을 점유하지 않도록 커밋 경계 밖에서 인코딩 수행
        vectors = (
            enc.encode(
                model,
                [r["text"] for r in pending],
                contract["passage_prefix"],
                batch_size,
            )
            if pending
            else []
        )
        # zip()이 짧은 쪽에서 조용히 잘려 일부 Chunk가 누락되는 사고 방지
        require(len(vectors) == len(pending), "신규 Chunk와 벡터 수 불일치")
        inserted = 0
        with conn.transaction(), conn.cursor() as cur:
            # 모델 계약 최초 등록 및 기존 계약과의 동일성 재확인
            cur.execute(
                "INSERT INTO day04_lab.embedding_models(model_key,contract) VALUES(%s,%s) ON CONFLICT(model_key) DO NOTHING",
                (key, Jsonb(contract)),
            )
            cur.execute(
                "SELECT contract FROM day04_lab.embedding_models WHERE model_key=%s",
                (key,),
            )
            require(cur.fetchone()[0] == contract, "DB에 저장된 모델 계약 불일치")
            # ON CONFLICT RETURNING으로 실제 신규 삽입된 벡터만 정확히 집계
            for r, v in zip(pending, vectors):
                cur.execute(
                    "INSERT INTO day04_lab.chunk_embeddings(chunk_id,model_key,embedding) VALUES(%s,%s,%s::public.vector) ON CONFLICT(chunk_id,model_key) DO NOTHING RETURNING chunk_id",
                    (r["chunk_id"], key, json.dumps(v.tolist(), allow_nan=False)),
                )
                inserted += int(cur.fetchone() is not None)
            # 커밋 직전 관계형·모델 계약·임베딩 정합성 통합 재검증
            module(7, "validator").verify_db(conn, rows, key, contract)
            stats = {
                "attempted": len(ids),
                "inserted": inserted,
                "skipped": len(ids) - inserted,
            }
            record_stats(cur, rid, "chunk_embeddings", stats)
            finish_run(cur, rid, "completed")
        return {
            "run_id": rid,
            "stats": stats,
            "encoded": len(pending),
            "model_key": key,
            "evidence": run_items(conn, [rid]),
        }
    # 적재 롤백 후 별도 트랜잭션에 실패 코드와 실행 상태를 남기고 예외 재전파
    except Exception as exc:
        record_failure(conn, rid, "embedding", exc)
        raise


def vector_fingerprint(conn, rows, key):
    """
    지정 모델 키에 저장된 전체 벡터의 결정적 해시 지문 반환
    - 재실행 시 저장 벡터의 바이트·순서 불변 여부 검증에 활용
    """
    ids = [r["chunk_id"] for r in rows["document_chunks"]]
    with conn.cursor() as cur:
        cur.execute(
            "SELECT chunk_id,embedding::text FROM day04_lab.chunk_embeddings WHERE model_key=%s AND chunk_id=ANY(%s) ORDER BY chunk_id",
            (key, ids),
        )
        records = cur.fetchall()
    require(len(records) == len(ids), "재실행 벡터 목록 불일치")
    return digest(records)


def search(conn, rows, model, contract, key, query, k=5, source_file=None):
    """
    동일 모델 계약의 query: 접두어로 질의를 인코딩해 Exact Cosine Distance Top-K 검색 수행
    - 근사 인덱스 변동 없이 교육용 DB에서 재현 가능한 거리·순위 결과 보장
    """
    # bool이 int의 하위 클래스이므로 type()으로 Top-K 순수 정수 및 범위(1~20) 검증
    require(
        isinstance(query, str) and query.strip() and type(k) is int and 1 <= k <= 20,
        "질의와 Top-K(1~20) 확인",
    )
    ids = [r["chunk_id"] for r in rows["document_chunks"]]
    require(ids, "검색 대상 없음")
    # 검색 전 DB 적재 상태와 모델 계약 일치 여부 확인
    module(7, "validator").verify_db(conn, rows, key, contract)
    # 단건 질의도 배치 2차원 배열로 반환되므로 첫 행(384차원 벡터)만 추출
    q = enc.encode(model, [query], contract["query_prefix"])[0]
    # 현재 트랜잭션 내에서 인덱스·비트맵 스캔을 꺼 Exact Search 결과 재현성 확보
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("SET LOCAL enable_indexscan=off")
        cur.execute("SET LOCAL enable_bitmapscan=off")
        stmt = """SELECT c.chunk_id,s.source_file,d.page_number,c.start_char,c.end_char,c.text,
                      e.embedding <=> %s::public.vector AS distance
               FROM day04_lab.chunk_embeddings e JOIN day04_lab.document_chunks c USING(chunk_id)
               JOIN day04_lab.document_records d USING(record_id) JOIN day04_lab.source_files s USING(source_sha256)
               WHERE e.model_key=%s AND e.chunk_id=ANY(%s)"""
        params = [json.dumps(q.tolist(), allow_nan=False), key, ids]
        # 출처 파일 필터 지정 시 바인딩 파라미터로 안전하게 조건 추가
        if source_file is not None:
            stmt += " AND s.source_file=%s"
            params.append(source_file)
        # 동률 거리 시 chunk_id 오름차순으로 정렬 순서 고정
        stmt += " ORDER BY distance,c.chunk_id LIMIT %s"
        params.append(k)
        cur.execute(stmt, params)
        cols = [
            "chunk_id",
            "source_file",
            "page_number",
            "start_char",
            "end_char",
            "text",
            "distance",
        ]
        # SQL SELECT 열 순서를 그대로 유지해 메타데이터와 거리값이 뒤섞이지 않게 매핑
        hits = [dict(zip(cols, row)) for row in cur.fetchall()]
    # Cosine Distance 유효 범위(0~2, 부동소수점 오차 허용) 검증 및 순위·모델 키 부여
    for i, h in enumerate(hits, 1):
        require(
            math.isfinite(h["distance"]) and -1e-5 <= h["distance"] <= 2.00001,
            "Cosine Distance 값 오류",
        )
        h["rank"] = i
        h["model_key"] = key
    # 전체 검색 시 반환 건수가 min(k, 전체 대상 수)와 일치하는지 확인
    if source_file is None:
        require(len(hits) == min(k, len(ids)), "검색 결과 개수 불일치")
    return hits


"""
모듈 평가 및 설계 의도
- 미적재 Chunk 선별과 트랜잭션 외부 추론 분리로 재실행 멱등성과 DB 락 최소화 동시 달성
- 적재 전후 verify_db 검증, vector_fingerprint 해시 지문, allow_nan=False 직렬화로 데이터 무결성 강화
- Exact Search와 동률 tie-breaker(chunk_id) 적용으로 검색 순위 재현성 확보
"""
