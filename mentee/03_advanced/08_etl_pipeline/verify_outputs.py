# CLI 인자 파싱을 위한 표준 라이브러리 로드
# - argparse : 설정 파일·명시 실행 폴더·파일 전용 모드·이용조건 확인 플래그 처리
import argparse

# 모듈 탐색 경로 등록 및 표준 에러 출력용 표준 라이브러리 로드
# - sys : sys.path 보정, stderr 오류 출력
import sys

# OS 독립적 경로 계산용 표준 라이브러리 로드
# - Path : 상위 루트 및 실행 폴더 절대 경로 계산
from pathlib import Path

# 난이도 폴더 하위 어디서 실행해도 common 패키지 import 가능하도록 상위 루트 등록
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# 타 교시 모듈·출력 루트·이용조건 확인 헬퍼 로드
# - module : 3·5·7·8교시 검증·변환 모듈 동적 호출
# - output_root : 8교시 출력 기준 디렉터리 경로 조회
# - use_rights_confirmed : 환경변수 기반 이용조건 기본값 조회
from common.config import module, output_root, use_rights_confirmed

# DB 연결·검증·해시·경로 보안 검사 유틸리티 일괄 로드
# - * : ROOT, connect, check_db, check_schema, require_rights, read_config, read_json, sha, inside, require 활용
from common.database import *

"""
8교시 최종 인수인계 재검증 CLI 모듈
- 완료된 통합 실행 결과의 파일 해시·Manifest·실제 DB 저장값·벡터 지문·실행 이력을 독립 재검사
- 인수인계 직전 변조·설정 변경·미완료 상태를 최종 차단
"""


def main():
    """
    지정 또는 최신 완료 실행 폴더를 대상으로 파일 및 실제 DB 일괄 재검증 수행
    - --files-only 옵션 시 실제 DB 검증을 생략하고 미실행 상태를 명시 출력
    """
    p = argparse.ArgumentParser()
    p.add_argument("--config", default=str(ROOT / "project.json"))
    p.add_argument("--run-folder", help="검증할 명시 실행 폴더")
    p.add_argument("--files-only", action="store_true")
    p.add_argument(
        "--confirm-use-rights", action="store_true", default=use_rights_confirmed()
    )
    a = p.parse_args()
    parent = output_root(8)
    # 명시 실행 폴더 미지정 시 latest_attempt.json 포인터와 해시 일치 여부까지 확인
    if a.run_folder:
        folder = Path(a.run_folder).resolve()
    else:
        pointer = read_json(parent / "latest_attempt.json")
        folder = inside(parent, pointer["folder"])
        require(
            sha(folder / "etl_report.json") == pointer["report_sha256"],
            "최신 실행 기록 변조",
        )
    report = read_json(folder / "etl_report.json")
    # 완료 상태, 단계명, 폴더-run_id 일치 여부 선검증
    require(
        report["status"] == "completed"
        and report.get("step") == "run"
        and report.get("run_id") == folder.name,
        "지정한 통합 실행이 완료되지 않음/실행 ID 불일치",
    )
    require(
        report["quality"]["technical_complete"]
        and report["quality_status"] == "review_required"
        and report["training_approved"] is False,
        "검증/승인 상태 오류",
    )
    config = read_config(a.config)
    rows, audit = module(3, "transformer").prepare(config)
    # 통합 실행 당시와 현재 입력·설정 감사 해시 일치 여부 확인
    require(audit == report["input_audit"], "선행 입력/설정 변경")
    require(
        sha(folder / "export_review/dataset_manifest.json")
        == report["export_manifest_sha256"],
        "인수인계 Manifest 변경",
    )
    module(8, "pipeline").verify_export(folder / "export_review")
    # 파일 전용 검증 시 실제 DB 재검증이 미실행됨을 명시하고 종료
    if a.files_only:
        print("파일만 확인. 실제 DB 재검증 not_run")
        return
    require_rights(a.confirm_use_rights)
    # 실제 DB에 재접속해 스키마·건수·저장값·벡터 지문·실행 이력을 전면 대조
    with connect() as conn:
        check_db(conn)
        check_schema(conn)
        counts = module(7, "validator").verify_db(
            conn, rows, report["model_key"], report["model_contract"]
        )
        require(counts == report["verified_counts"], "실제 DB 결과 불일치")
        require(
            module(5, "vector_loader").vector_fingerprint(
                conn, rows, report["model_key"]
            )
            == report["replay"]["vector_fingerprint"],
            "실제 벡터 내용 변경",
        )
        for result in [
            report["relational"],
            report["embedding"],
            report["replay"]["relational"],
            report["replay"]["embedding"],
        ]:
            module(7, "validator").verify_completed_run(conn, result)
    print("실제 DB 및 전달 파일 검증 완료 · review_required")


# 예상된 ValueError만 상세 메시지를 노출하고 기타 예외는 타입명만 출력해 민감정보 유출 차단
if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(
            "검증 실패:",
            str(e) if type(e) is ValueError else type(e).__name__,
            file=sys.stderr,
        )
        raise SystemExit(1)


"""
모듈 평가 및 설계 의도
- 최신 실행 포인터 해시부터 실제 DB 저장값·벡터 지문·실행 이력까지 독립 재검증하는 인수인계 게이트
- --files-only 모드와 이용조건 플래그 확인으로 환경별 검증 범위를 투명하게 구분
- ValueError 외 내부 예외 상세를 마스킹해 장애 출력 시 비밀번호·경로 등 민감정보 노출 방지
"""
