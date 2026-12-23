# 파일 입출력, 경로 보안 검사, 해시 검증 등 공통 저장 계층 유틸리티 일괄 로드
# - * : Path, Counter, read_csv, read_json, read_jsonl, write_json, sha, check_hashes, get_source_path, inside, require 활용
from common.storage import *

"""
1교시 입력 무결성 검증 및 감사 리포트 생성 모듈
- 선행 수집(Day01)과 정형·비정형 전처리(Day02·Day03) 산출물의 해시, 상태, 건수 일치 여부 확인
- DB 적재나 임베딩 수행 전 신뢰할 수 없는 입력의 유입을 파일 단계에서 선제 차단
"""


def inspect_count(path):
    """
    CSV 파일의 머리글 제외 데이터 레코드 수 반환
    - read_csv가 헤더를 이미 분리하므로 전체 길이 그대로 집계
    """
    # 중복 차감(-1)으로 인한 Iris 149행·Dry Bean 13,610행 오계산 방지
    return len(read_csv(path))


def check_bundle(c):
    """
    Day01~Day03 선행 산출물 번들의 상태, 필수 파일, 해시, 출처 추적 가능성 일괄 검증
    - 한 건이라도 변조·누락·실패 상태가 존재하면 후속 단계 진행 차단
    """
    s, u = Path(c["structured"]), Path(c["unstructured"])
    sm, um = (
        read_json(s / "preprocessing_manifest.json"),
        read_json(u / "preprocessing_manifest.json"),
    )
    # 미완료 또는 실패 상태의 전처리 결과가 적재 파이프라인으로 넘어가는 상황 방지
    require(
        sm.get("status") in ("review_required", "approved", "pass")
        and um.get("status") in ("review_required", "approved", "pass"),
        "선행 전처리 실패/미완료",
    )
    # Day02(files)·Day03(outputs)의 서로 다른 Manifest 스키마에서 필수 파일 누락 여부 확인
    for fn in ["processed.csv", "quality_report.json"]:
        require(fn in sm["files"], "Day02 manifest에 필수 파일 누락: " + fn)
    for fn in [
        "documents.jsonl",
        "chunks.jsonl",
        "excel_records.jsonl",
        "extracted_tables.csv",
        "image_manifest.json",
        "labels.csv",
        "quality_report.json",
    ]:
        require(fn in um["outputs"], "Day03 manifest에 필수 파일 누락: " + fn)
    # 정형 산출물의 바이트 단위 변조·누락 검출
    check_hashes(s, sm["files"])
    # 비정형 산출물은 해시 목록 키가 outputs이므로 별도 대조
    check_hashes(u, um["outputs"])
    sq, uq = read_json(s / "quality_report.json"), read_json(u / "quality_report.json")
    # Manifest 상태값과 실제 품질보고서 상태값 간 불일치(위변조·동기화 누락) 차단
    require(
        sq["status"] == sm["status"] and uq["status"] == um["status"],
        "품질 상태 불일치",
    )
    # 정형 단계 미종료, 원본 훼손, 비정형 에러 잔존 시 통과 차단
    require(
        sm.get("stage") == "completed"
        and sq.get("source_unchanged") is True
        and not um.get("errors"),
        "선행 품질 검사 실패",
    )
    # 허용 상태 집합 외 실패 항목이 포함된 경우 정형 필수 검사 탈락 처리
    require(
        all(
            r.get("status")
            in ("pass", "review_required", "approved", "not_applicable", "not_checked")
            for r in sq.get("checks", [])
        ),
        "Day02 필수 검사 실패",
    )
    # Day03 Manifest 내 품질 요약과 원본 품질보고서 간 불일치 차단
    require(um["quality"] == uq, "Day03 Manifest/품질보고서 불일치")
    # 출처 추적 오류, 빈 청크, 원본 변경 중 하나라도 존재 시 후속 검증 근거 상실로 간주해 차단
    # 키 누락 시 KeyError 대신 도메인 오류 메시지로 처리하기 위해 get 사용
    require(
        uq.get("trace_errors") == 0
        and uq.get("empty_chunks") == 0
        and uq.get("raw_unchanged") is True,
        "Day03 기술검사 실패",
    )
    catalog = {
        r["sha256"]: r
        for r in read_csv(Path(c["datasets_root"]) / "metadata/dataset_catalog.csv")
    }
    # 카탈로그 등록 해시와 실제 원천 파일 경로 연결 가능 여부 확인
    get_source_path(c, sm["source_sha256"], catalog)
    for r in um["sources"]:
        # 필수 출처로 지정된 원본 파일만 추적 검증 수행
        if r.get("required"):
            get_source_path(c, r["sha256"], catalog)
    collection = read_json(c["collection"])
    # 빈 리스트나 비리스트 등 비정상 수집 Manifest 형식 차단
    require(
        isinstance(collection, list) and bool(collection), "Day01 Manifest 형식 오류"
    )
    for item in collection:
        # 미실행(not_run) 기록을 임의로 성공 취급하지 않고 success 항목만 실파일·해시 검증
        if item.get("status") == "success":
            # 상위 디렉터리 탈출(Path Traversal) 방지를 위해 기준 경로 내부 여부 검증
            p = inside(Path(c["collection"]).parent, item["raw_path"])
            # 누락 파일 및 내용 변조 검출, sha256 키 누락 시 안전하게 실패 처리
            require(
                p.is_file() and sha(p) == item.get("sha256"),
                "Day01 수집 파일 누락/해시 불일치",
            )
    return s, u, sm, um, catalog, collection


def input_files(config):
    """
    DB 연결 없이 파일 계층만으로 핵심 건수와 수집 Manifest 해시 반환
    - 상세 타입 매핑과 원천 오프셋 검증은 후속 transformer 단계로 분리
    """
    s, u, sm, um, catalog, collection = check_bundle(config)
    # 줄바꿈 형태 영향 없이 빈 줄을 제외해 실제 Chunk 객체 수 집계
    count = len(read_jsonl(u / "chunks.jsonl"))
    return {
        "structured_rows": inspect_count(s / "processed.csv"),
        "documents": len(read_jsonl(u / "documents.jsonl")),
        "chunks": count,
        "collection_manifest_sha256": sha(config["collection"]),
        "status": "verified_files",
    }


def audit_inputs(config, out):
    """
    입력 무결성 검증 결과를 집계해 감사 JSON과 건수 시각화 차트 저장
    - 현재 단계 범위를 파일 검증으로 한정하고 DB·임베딩 미실행 상태 명시
    """
    # 그래프 생성 의존성을 감사 실행 시점에만 지연 로드하여 기본 import 부담 감소
    # - plot_counts : 데이터셋별 건수 요약 막대 그래프 이미지 저장
    from common.plotting import plot_counts

    s, u, sm, um, catalog, collection = check_bundle(config)
    measured = input_files(config)
    # Manifest 기록 행 수와 실제 CSV 측정  행 수 불일치 차단
    require(measured["structured_rows"] == sm["processed_rows"], "정형 건수 불일치")
    counts = {
        "source_files": len(
            {sm["source_sha256"]}
            | {r["sha256"] for r in um["sources"] if r.get("required")}
        ),
        "structured_rows": measured["structured_rows"],
        "document_records": measured["documents"],
        "document_chunks": measured["chunks"],
        "pdf_table_rows": len(read_csv(u / "extracted_tables.csv")),
        "excel_records": len(read_jsonl(u / "excel_records.jsonl")),
        "image_assets": len(read_json(u / "image_manifest.json")),
    }
    report = {
        "input_status": "verified_files",
        "scope": "manifest hashes and row counts; typed mapping and offsets in period 3",
        "counts": counts,
        "collection_status": dict(Counter(r["status"] for r in collection)),
        "quality_status": "review_required",
        "training_approved": False,
        "db_status": "not_run",
        "embedding_status": "not_run",
        "collection_manifest_sha256": measured["collection_manifest_sha256"],
        "structured_manifest_sha256": sha(s / "preprocessing_manifest.json"),
        "unstructured_manifest_sha256": sha(u / "preprocessing_manifest.json"),
    }
    write_json(out / "input_audit.json", report)
    plot_counts(out / "figures/input_counts.png", counts)
    return report


"""
모듈 평가 및 설계 의도
- 파일 계층 검증(check_bundle)과 수치 집계(input_files), 산출물 저장(audit_inputs)의 명확한 역할 분리
- 해시·경로·상태·품질 지표를 단계적으로 교차 검증하여 후속 적재 단계의 오류 원인 축소
- plotting 모듈 지연 로드로 경량 검증 호출 시 불필요한 시각화 의존성 로드 방지
"""
