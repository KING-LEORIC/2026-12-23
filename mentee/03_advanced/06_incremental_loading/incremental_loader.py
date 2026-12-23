# 타 교시 모듈 동적 로드를 위한 공통 설정 유틸리티 로드
# - module : 확장 시 타 교시 모듈 참조용 예비 로드 유지
from common.config import module

# 해시 계산 및 조건 검증 등 공통 데이터베이스·저장 유틸리티 일괄 로드
# - * : digest, require 활용
from common.database import *

"""
6교시 증분 적재 계획·실제 SQL DML 검증 및 변경 관리 정책 모듈
- 파일 기반 신규 Key 계획과 PostgreSQL 임시 테이블 ON CONFLICT DML 결과를 단계별로 대조
- 동일 입력 재실행 멱등성(inserted=0)과 원천·규칙·스키마·청크·모델 계약 변경 감지 정책 제공
"""


def input_sets(rows):
    """
    PDF 선적재 → 전체 문서 확장 → 동일 입력 재실행의 3단계 증분 시나리오 구성
    - 실제 Chunk ID를 그대로 사용해 추가 유입과 중복 재유입 상황 분리 검증
    """
    docs = {d["record_id"]: d["source_sha256"] for d in rows["document_records"]}
    pdf = {r["source_sha256"] for r in rows["source_files"] if r["kind"] == "pdf"}
    all_rows = rows["document_chunks"]
    first = [r for r in all_rows if docs[r["record_id"]] in pdf]
    return [
        ("PDF first", first),
        ("PDF + other documents", all_rows),
        ("Same input", all_rows),
    ]


def plan_incremental(rows):
    """
    DB 연결 없이 키 차집합만으로 단계별 신규·생략 후보 및 누적 건수 계산
    - 실제 SQL DML 결과와 교차 대조할 기준 기대치 생성
    """
    seen = set()
    result = []
    for name, records in input_sets(rows):
        ids = [r["chunk_id"] for r in records]
        # 현재 배치 내 중복을 제거한 뒤 이미 처리한 seen을 차집합으로 제외해 신규 후보만 추출
        new = set(ids) - seen
        result.append(
            {
                "run": name,
                "attempted": len(ids),
                "insert_candidate": len(new),
                "skip_candidate": len(ids) - len(new),
                "total_after": len(seen | new),
                "evidence": "input_key_plan",
            }
        )
        # 이번 단계 신규 키만 누적해 다음 시나리오의 기처리 집합으로 반영
        seen.update(new)
    return result


def isolated_incremental(conn, rows):
    """
    본 테이블을 건드리지 않고 임시 Key 테이블에서 실제 ON CONFLICT DML 실행 및 계획 대조
    - 트랜잭션 종료 시 자동 삭제(ON COMMIT DROP)로 운영·실습 본 데이터 오염 방지
    """
    report = []
    with conn.transaction(), conn.cursor() as cur:
        # 벡터 없이 키 중복 처리만 격리 실험하기 위한 임시 테이블 생성
        cur.execute(
            "CREATE TEMP TABLE day04_incremental_keys(chunk_id TEXT PRIMARY KEY,payload_sha256 TEXT NOT NULL) ON COMMIT DROP"
        )
        for name, records in input_sets(rows):
            inserted = 0
            # ON CONFLICT RETURNING으로 실제 신규 삽입된 행만 정확 집계
            for r in records:
                cur.execute(
                    "INSERT INTO pg_temp.day04_incremental_keys VALUES(%s,%s) ON CONFLICT(chunk_id) DO NOTHING RETURNING chunk_id",
                    (r["chunk_id"], r["payload_sha256"]),
                )
                inserted += int(cur.fetchone() is not None)
            cur.execute("SELECT count(*) FROM pg_temp.day04_incremental_keys")
            total = cur.fetchone()[0]
            report.append(
                {
                    "run": name,
                    "attempted": len(records),
                    "inserted": inserted,
                    "skipped": len(records) - inserted,
                    "total_after": total,
                    "evidence": "postgresql_temp_key_table",
                }
            )
        plan = plan_incremental(rows)
        # 실제 SQL 실행 수치와 파일 기반 계획의 신규·생략·누적 건수 완전 일치 검증
        require(
            all(
                a["inserted"] == b["insert_candidate"]
                and a["skipped"] == b["skip_candidate"]
                and a["total_after"] == b["total_after"]
                for a, b in zip(report, plan)
            ),
            "증분 DML/계획 불일치",
        )
    return report


def assert_replay(rel, vec=None):
    """
    동일 입력 재실행 시 관계형 및 벡터 테이블 모두 신규 삽입·재인코딩이 0건인지 검증
    - 한 테이블이라도 신규 행이 생기면 키 생성 규칙이나 충돌 처리 불일치로 간주해 차단
    """
    require(
        all(
            v["inserted"] == 0 and v["attempted"] == v["skipped"]
            for v in rel["stats"].values()
        ),
        "동일 입력 관계형 재실행 신규 삽입 발생",
    )
    # 벡터 적재 결과가 전달된 경우 동일 계약 재실행 시 재인코딩(encoded)도 0건이어야 통과
    if vec is not None:
        s = vec["stats"]
        require(
            s["inserted"] == 0
            and s["attempted"] == s["skipped"]
            and vec["encoded"] == 0,
            "동일 계약 벡터 재실행 오류",
        )
    return True


def change_policy(old, new):
    """
    이전·현재 계약 메타데이터를 비교해 변경 항목과 대응 정책 반환
    - 구버전 자동 삭제 없이 검토 전환(new_version_review)으로 안전하게 유도
    """
    # 영향 범위 판별 대상 5개 핵심 계약 키 중 값이 달라진 항목만 수집
    changes = {
        k
        for k in (
            "source_sha256",
            "rules_version",
            "schema_sha256",
            "chunk_contract",
            "model_key",
        )
        if old.get(k) != new.get(k)
    }
    return {
        "changed": sorted(changes),
        "action": "new_version_review" if changes else "reuse",
        "delete_old": False,
    }


def change_evidence(rows, model_key=None):
    """
    현재 적재 데이터의 계약 지문을 집계하고 동일 입력·가상 모델 교체 정책 예시 생성
    - 실제 모델 교체나 DB 변경 없이 변경 관리 영향 범위만 설명용으로 산출
    """
    current = {
        "source_sha256": digest(
            sorted(r["source_sha256"] for r in rows["source_files"])
        ),
        "rules_version": digest(
            sorted(
                {
                    r["rules_version"]
                    for t in ("iris_records", "structured_records")
                    for r in rows[t]
                }
            )
        ),
        "schema_sha256": digest(
            sorted(
                {
                    r["schema_sha256"]
                    for t in ("iris_records", "structured_records")
                    for r in rows[t]
                }
            )
        ),
        "chunk_contract": digest(
            sorted(r["chunk_id"] for r in rows["document_chunks"])
        ),
        "model_key": model_key,
    }
    return {
        "current": current,
        "same_input_policy": change_policy(current, current),
        "hypothetical_model_change_policy": change_policy(
            current, {**current, "model_key": "example_changed_contract"}
        ),
        "hypothetical_note": "변경 영향 설명용 정책 예시. 실제 모델 교체/DB 변경 아님.",
    }


"""
모듈 평가 및 설계 의도
- 파일 기반 계획(plan_incremental)과 격리 임시 테이블 DML(isolated_incremental)을 교차 검증해 멱등성 신뢰도 확보
- assert_replay로 관계형·벡터 재실행 시 신규 삽입 및 불필요한 재인코딩 발생을 즉시 차단
- 자동 삭제를 배제한 변경 감지 정책(delete_old=False)으로 운영 중 데이터 유실 위험 방지
"""
