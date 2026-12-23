# 이미지 원본 보존 복사를 위한 표준 라이브러리 로드
# - shutil : 메타데이터를 유지하며 실제 PNG 파일을 export_review 묶음으로 복사
import shutil

# 타 교시 모듈 동적 로드를 위한 공통 설정 유틸리티 로드
# - module : 1~7교시 검증·적재·임베딩·검색·증분 모듈을 중복 구현 없이 연결
from common.config import module

# DB 연결·해시·JSON/CSV 입출력·경로 보안 검사 등 공통 데이터베이스 유틸리티 일괄 로드
# - * : FEATURES, MEAS, json, connect, digest, sha, inside, read_json, read_csv, read_jsonl, write_json, write_csv, require 활용
from common.database import *

# 단계별 시각화 차트 생성 유틸리티 일괄 로드
# - * : plot_incremental, plot_loading, plot_search 활용
from common.plotting import *

"""
8교시 통합 ETL 파이프라인 오케스트레이션 및 인수인계 Export 모듈
- 1~7교시의 실제 모듈을 순차 호출해 입력 검증·스키마 점검·적재·임베딩·재실행·품질 검증 일괄 수행
- 모든 기술 검사와 실행 중 입력 불변성이 확인된 경우에만 원자적 rename으로 export_review 배포
"""


def export_review(out, rows, config, audit, quality, model_key):
    """
    모든 품질검사가 통과된 검토용 산출물을 임시 폴더에 구성·검증한 뒤 export_review로 원자적 전환
    - 미검증 상태나 불완전 파일이 최종 인수인계 디렉터리로 노출되는 사고 방지
    """
    # 기술 검사 100% 통과 전에는 최종 Export 진입 자체를 차단
    require(quality["technical_complete"], "필수 품질검사가 미완료: 최종 Export 차단")
    folder = out / "export_pending"
    folder.mkdir(exist_ok=False)
    files = []
    iris = rows["iris_records"]
    # Iris 데이터셋 존재 시 학습 후보 CSV와 동일 측정값 그룹 분할 CSV 동시 생성
    if iris:
        write_csv(
            folder / "iris_candidate.csv",
            [{k: r[k] for k in FEATURES + ["target"]} for r in iris],
            FEATURES + ["target"],
        )
        # 라벨이 달라도 동일 측정값을 같은 그룹으로 묶어 Train/Test 데이터 누출 방지
        write_csv(
            folder / "split_groups.csv",
            [
                {
                    "row_number": i,
                    "duplicate_candidate_group": digest([r[k] for k in MEAS]),
                }
                for i, r in enumerate(iris, 1)
            ],
            ["row_number", "duplicate_candidate_group"],
        )
        files += ["iris_candidate.csv", "split_groups.csv"]
    # 자율 정형 데이터는 Feature/Label 자동 선정 없이 명시 Mapping된 검토 레코드만 JSONL로 전달
    if rows["structured_records"]:
        p = folder / "mapped_records.jsonl"
        p.write_text(
            "".join(
                json.dumps(r, ensure_ascii=False, allow_nan=False) + "\n"
                for r in rows["structured_records"]
            ),
            encoding="utf-8",
        )
        files.append(p.name)
    # Dry Bean 인계 환경일 때 후속 실습(day28) 검토 사본 묶음 추가 생성
    if config.get("bean"):
        # Dry Bean 후속 인계 내보내기 함수 지연 로드
        # - day28 : dry_bean.csv·duplicate_pairs.csv 등 day28 전용 산출물 생성
        from common.transfer import day28

        files.extend(
            day28(folder, rows["structured_records"], config, audit, "live_review")
        )
    # DB에는 이미지 경로만 저장하므로 실제 PNG와 해시를 인수인계 묶음에 직접 복사·보존
    for r in rows["image_assets"]:
        src = inside(config["unstructured"], r["relative_path"])
        dst = inside(folder, r["relative_path"])
        dst.parent.mkdir(parents=True, exist_ok=True)
        require(sha(src) == r["output_sha256"], "이미지 원본 결과 변경")
        shutil.copy2(src, dst)
        files.append(r["relative_path"])
    # 절대 경로·비밀번호를 제외하고 DB 키·모델 키·분할 정책·파일 해시만 Manifest에 기록
    manifest = {
        "quality_status": "review_required",
        "training_approved": False,
        "features": FEATURES if iris else None,
        "label": "target" if iris else None,
        "db": "day04_etl",
        "schema": "day04_lab",
        "model_key": model_key,
        "input_audit": audit,
        "split_policy": "동일 측정값 그룹은 함께 분할, Train에만 fit; 12/28 사용 전 검토 필요",
        "image_base": "export_review",
        "image_assets": rows["image_assets"],
        "files": {name: sha(inside(folder, name)) for name in files},
    }
    if config.get("bean"):
        # Dry Bean 피처 목록 지연 로드
        # - FIELDS : 16개 측정값 열 명세 기록
        from common.transfer import FIELDS

        manifest.update(
            features=FIELDS,
            label="target",
            split_policy="13,611 mapped; keep first of equal pairs only in 12/28 review copy; fit on train only",
        )
    write_json(folder / "dataset_manifest.json", manifest)
    # 최종 폴더명 전환 전 임시 폴더 상태에서 해시·목록·행 수 전수 검증
    verify_export(folder)
    final = out / "export_review"
    folder.rename(final)
    return final


def verify_export(folder):
    """
    인수인계 폴더의 승인 상태, 필수 파일 목록, 실제 해시, 행 수, 이미지 무결성 재검증
    - 전달 과정의 파일 누락·추가·변조 및 승인 상태 임의 변경 차단
    """
    m = read_json(folder / "dataset_manifest.json")
    # 검토 필요·학습 미승인 상태 임의 변경 차단
    require(
        m["quality_status"] == "review_required" and m["training_approved"] is False,
        "승인 상태 변경 금지",
    )
    files = m.get("files")
    counts = m.get("input_audit", {}).get("counts", {})
    require(
        isinstance(files, dict) and bool(files), "인수인계 Manifest의 파일 목록 누락"
    )
    expected = set()
    if counts.get("iris_records", 0):
        expected.update(("iris_candidate.csv", "split_groups.csv"))
    if counts.get("structured_records", 0):
        expected.add("mapped_records.jsonl")
    # Dry Bean 데이터셋 전용 열 명세 및 day28 산출물 검증
    if m["input_audit"].get("dataset") == "dry_bean":
        # Dry Bean 검증 상수·함수 지연 로드
        # - FIELDS : 16개 측정값 열 명세 대조
        # - check_day28 : day28 검토 묶음 내부 무결성 검증
        from common.transfer import FIELDS, check_day28

        require(m["features"] == FIELDS and m["label"] == "target", "학습 열 명세 확인")
        check_day28(folder / "day28", "live_review", m["input_audit"])
        expected.update(
            "day28/" + x
            for x in [
                "dry_bean.csv",
                "duplicate_pairs.csv",
                "day28_manifest.json",
                "README.md",
            ]
        )
    assets = m.get("image_assets", [])
    require(len(assets) == counts.get("image_assets", 0), "인수인계 이미지 목록 불일치")
    expected.update(r["relative_path"] for r in assets)
    require(set(files) == expected, "필수 전달 파일 누락/목록 불일치")
    # 예상 외 잔여 파일이나 숨은 변조 파일 유입 차단
    actual = {
        p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()
    }
    require(
        actual == expected | {"dataset_manifest.json"}, "실제 전달 파일 목록 불일치"
    )
    # 저장 완료된 실제 파일의 SHA-256을 Manifest와 다시 대조해 전달 중 변조 탐지
    if files:
        check_hashes(folder, m["files"])
    if counts.get("iris_records", 0):
        require(
            len(read_csv(folder / "iris_candidate.csv")) == counts["iris_records"]
            and len(read_csv(folder / "split_groups.csv")) == counts["iris_records"],
            "Iris 전달 행 수 불일치",
        )
    if counts.get("structured_records", 0):
        require(
            len(read_jsonl(folder / "mapped_records.jsonl"))
            == counts["structured_records"],
            "Mapped 전달 행 수 불일치",
        )
    if m["input_audit"].get("dataset") == "dry_bean":
        mapped = read_jsonl(folder / "mapped_records.jsonl")
        require(
            len({r["record_id"] for r in mapped}) == 13611
            and [r["values_json"]["sample_id"] for r in mapped]
            == list(range(1, 13612)),
            "전달 레코드 순번 대조",
        )
        require(
            all(
                r["payload_sha256"]
                == digest({k: v for k, v in r.items() if k != "payload_sha256"})
                for r in mapped
            ),
            "전달 레코드 변경",
        )
    for asset in assets:
        require(
            files[asset["relative_path"]] == asset["output_sha256"],
            "이미지 전달 해시 불일치",
        )
    return True


def run_pipeline(config, out, report, offline=False):
    """
    1~7교시 실제 모듈을 순서대로 연결해 전체 ETL·임베딩·재실행·품질검증·Export 실행
    - offline=True일 때는 DB·모델 미실행을 성공으로 꾸미지 않고 Export를 생략
    """
    ex = module(1, "extractor")
    sm = module(2, "schema_manager")
    tr = module(3, "transformer")
    loader = module(3, "relational_loader")
    enc = module(4, "embedding")
    vec = module(5, "vector_loader")
    inc = module(6, "incremental_loader")
    val = module(7, "validator")
    print("[01] Input inspection")
    ex.audit_inputs(config, out)
    rows, audit = tr.prepare(config)
    report["input_audit"] = audit
    write_json(out / "input_audit.json", audit)
    plan = inc.plan_incremental(rows)
    write_json(out / "incremental_plan.json", plan)
    plot_incremental(out / "figures/incremental_plan.png", plan)
    # 오프라인 모드에서는 DB·모델 미실행 상태를 명시하고 Export 없이 종료
    if offline:
        q = val.quality_report(rows, audit)
        write_json(out / "quality_report.json", q)
        report.update(status="offline_only", quality=q)
        return report
    print("[02] Database schema")
    with connect() as conn:
        report["db"] = sm.prepare_schema(conn, out)
        report["db_status"] = "connected"
        print("[03] Relational loading")
        # 3교시 관계형 적재 함수를 재사용해 동일한 실행 이력·건수 증빙 규격 유지
        rel = loader.load_relational(conn, rows, config["level"])
        report["relational"] = rel
        report["db_status"] = "loaded_review_only"
        write_json(out / "relational_report.json", rel)
        plot_loading(out / "figures/load_counts.png", rel["stats"])
        # 관계형 커밋 완료 상태를 즉시 기록해 이후 모델 실패 시 성공 단계 누락 방지
        print("[04] E5 model and preview")
        model, contract, key = enc.load_model(config["batch_size"])
        report["model_key"] = key
        report["model_contract"] = contract
        report["preview"] = enc.preview(rows, config, out, (model, contract, key))
        report["embedding_status"] = "preview_only"
        print("[05] Vector loading and actual search")
        # 5교시 벡터 적재 함수를 동일 모델 계약과 연결해 문서 청크 임베딩 적재
        embedding = vec.load_embeddings(
            conn, rows, model, contract, key, config["batch_size"]
        )
        report["embedding"] = embedding
        report["embedding_status"] = "loaded_review_only"
        write_json(out / "vector_loading_report.json", embedding)
        hits = vec.search(
            conn,
            rows,
            model,
            contract,
            key,
            config.get("query", "How do I configure nginx?"),
        )
        report["search_count"] = len(hits)
        write_json(out / "search_results.json", hits)
        plot_search(out / "figures/search_distance.png", hits)
        print("[06] Incremental processing and replay")
        if config["level"] == "advanced":
            write_json(out / "change_policy.json", inc.change_evidence(rows, key))
        isolated = inc.isolated_incremental(conn, rows)
        plot_incremental(out / "figures/incremental_comparison.png", isolated, True)
        # 재실행 전후 벡터 해시 지문 비교로 임베딩 불변성 검증
        before_vectors = vec.vector_fingerprint(conn, rows, key)
        repeat_rel = loader.load_relational(conn, rows, config["level"])
        repeat_vec = vec.load_embeddings(
            conn, rows, model, contract, key, config["batch_size"]
        )
        replay = inc.assert_replay(repeat_rel, repeat_vec)
        require(
            before_vectors == vec.vector_fingerprint(conn, rows, key),
            "재실행 후 실제 벡터 변경",
        )
        report["replay"] = {
            "relational": repeat_rel,
            "embedding": repeat_vec,
            "isolated": isolated,
            "passed": replay,
            "vector_fingerprint": before_vectors,
        }
        write_json(out / "incremental_report.json", report["replay"])
        print("[07] Quality checks and rollback fixture")
        q = val.quality_report(
            rows,
            audit,
            conn,
            key,
            contract,
            replay,
            (rel, embedding, repeat_rel, repeat_vec),
        )
        write_json(out / "quality_report.json", q)
        report["quality"] = q
        report["transaction_test"] = val.rollback_probe(conn)
        write_json(out / "transaction_test.json", report["transaction_test"])
        write_csv(
            out / "validation_results.csv",
            q["checks"],
            ["rule_id", "status", "evidence"],
        )
        report["verified_counts"] = q["verified_db_counts"]
    # 파이프라인 수행 중 원천 파일 변경이 없는 동일 스냅샷일 때만 최종 Export 허용
    final_rows, final_audit = tr.prepare(config)
    require(
        final_rows == rows and final_audit == audit, "실행 중 입력 변경: Export 차단"
    )
    print("[08] Export review candidates")
    folder = export_review(out, rows, config, audit, q, key)
    verify_export(folder)
    report.update(
        status="completed",
        db_status="verified_review_only",
        embedding_status="verified_review_only",
        quality_status="review_required",
        training_approved=False,
        export_dir=folder.name,
        export_manifest_sha256=sha(folder / "dataset_manifest.json"),
    )
    return report


"""
모듈 평가 및 설계 의도
- 1~7교시 검증·적재·임베딩·증분 모듈을 재구현 없이 조립해 단일 책임과 유지보수성 확보
- export_pending 검증 후 rename하는 원자적 게시 패턴으로 불완전 인수인계 산출물 노출 차단
- 재실행 벡터 지문 비교와 종료 직전 원천 스냅샷 재확인으로 종단 간 무결성 보증
"""
