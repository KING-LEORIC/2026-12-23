# 타 교시 모듈 동적 로드를 위한 공통 설정 유틸리티 로드
# - module : 1교시 extractor.check_bundle 함수를 가져와 선행 산출물 무결성 검증 재사용
from common.config import module

# 해시 계산, 파일 입출력, 경로 보안 검사, 테이블 목록, Iris 상수 등 저장 계층 유틸리티 일괄 로드
# - * : TABLES, FEATURES, SPECIES, Path, Counter, math, re, read_csv, read_json, read_jsonl, digest, row_with_hash, get_source_path, inside, unique_keys, contains_nul, sha, require 활용
from common.storage import *

# 1교시 입력 번들 검증 함수 참조 확보 (선행 해시·상태 검증 로직 중복 구현 방지)
check_bundle = module(1, "extractor").check_bundle

"""
3교시 원천 데이터 매핑 및 적재 페이로드 변환 모듈
- 원천 의미를 보존한 채 정형(Iris·자율 매핑) 및 비정형(문서·Chunk·표·Excel·이미지) 레코드를 DB 컬럼·결정적 PK·내용 해시 구조로 변환
- DB 적재 전 스키마·타입·오프셋·커버리지·NUL 문자·집계 건수까지 일괄 검증해 불량 데이터의 적재 차단
"""


def map_structured(raw, sm, c):
    """
    자율 정형 데이터(Dry Bean 등)를 명시적 Mapping 계약에 따라 structured_records 규격으로 변환
    - Iris 스키마로 무조건 적재하는 오류를 방지하고 헤더·타입·유한성 엄격 검증
    """
    # 자율 정형 데이터는 명시적 매핑 정의 파일 없이 임의 변환 불가
    require(c.get("structured_mapping"), "자율 정형 데이터는 structured_mapping 필요")
    # Dry Bean 인계 데이터는 고정 열 순서 계약 추가 검증
    if c.get("bean"):
        # 인계 CSV 열 순서 상수 지연 로드 (Dry Bean 경로 실행 시에만 참조)
        # - ORDER : 인계받은 CSV 헤더의 정확한 열 순서 기준
        from common.transfer import ORDER

        require(raw and list(raw[0]) == ORDER, "인계 CSV 열 순서 또는 헤더 확인")
    mapping = read_json(c["structured_mapping"])
    fields = mapping["fields"]
    id_field = mapping["id_field"]
    # 빈 필드 정의나 식별자 열 누락 차단
    require(
        isinstance(fields, dict) and bool(fields) and id_field in fields,
        "Mapping 필드/ID 확인",
    )
    # 허용 자료형(int·float·str·bool) 외 임의 타입 정의 차단
    require(
        all(v in ("int", "float", "str", "bool") for v in fields.values()),
        "지원 자료형: int/float/str/bool",
    )
    mh = digest(mapping)
    result = []
    for row in raw:
        # 필수 열 누락뿐 아니라 매핑에 미정의된 추가 열 유입까지 차단
        require(set(row) == set(fields), "자율 데이터 Header와 Mapping 불일치")
        values = {}
        for k, t in fields.items():
            v = row[k]
            # 공백뿐인 값이나 누락값의 암묵적 통과 방지
            require(bool(v.strip()), "자율 Mapping 필수값 누락: " + k)
            # bool("false") == True 오변환 방지를 위해 문자열 명시 비교
            if t == "bool":
                require(v.lower() in ("true", "false"), "bool은 true/false만 허용")
                values[k] = v.lower() == "true"
            else:
                values[k] = {"int": int, "float": float, "str": str}[t](v)
            # NaN·무한대 실수의 DB 유입 차단
            if t == "float":
                require(math.isfinite(values[k]), "비유한 수치: " + k)
        # 원천 해시·규칙·스키마·매핑 해시·식별자를 조합해 결정적 PK 생성
        key = digest(
            [
                "mapped",
                sm["source_sha256"],
                sm["rules_version"],
                sm["schema_sha256"],
                mh,
                values[id_field],
            ]
        )
        result.append(
            row_with_hash(
                {
                    "record_id": key,
                    "source_sha256": sm["source_sha256"],
                    "rules_version": sm["rules_version"],
                    "schema_sha256": sm["schema_sha256"],
                    "mapping_sha256": mh,
                    "values_json": values,
                }
            )
        )
    return result


def prepare(c):
    """
    선행 산출물 번들을 검증하고 전체 관계형 테이블 적재용 레코드(rows)와 감사 요약(audit) 생성
    - 실행 환경별 절대 경로 대신 해시 기반 ID를 사용해 PC 간 재현성 및 멱등성 보장
    """
    s, u, sm, um, catalog, collection = check_bundle(c)
    rows = {k: [] for k in TABLES}
    # 실습 PC마다 다른 절대 경로를 DB ID에서 배제하기 위해 파일명과 해시 중심으로 source_files 구성
    source_info = [
        {
            "sha256": sm["source_sha256"],
            "source_url": sm["source_url"],
            "kind": Path(get_source_path(c, sm["source_sha256"], catalog))
            .suffix.lower()
            .lstrip(".")
            or "structured",
        }
    ] + [r for r in um["sources"] if r.get("required")]
    for r in source_info:
        h = r["sha256"]
        p = get_source_path(c, h, catalog)
        cat = catalog.get(h, {})
        values = {
            "source_sha256": h,
            "source_file": Path(cat.get("local_path", p.name)).name,
            "source_url": r.get("source_url") or cat.get("source_url", ""),
            "license": cat.get("license") or r.get("license", "review_required"),
            "kind": r["kind"],
        }
        # 동일 원천 해시 중복 등록 방지
        if h not in [x["source_sha256"] for x in rows["source_files"]]:
            rows["source_files"].append(row_with_hash(values))
    source_hashes = {r["source_sha256"] for r in rows["source_files"]}
    raw = read_csv(s / "processed.csv")
    # 빈 CSV 또는 Manifest 대비 행 수 누락을 적재 전에 차단
    require(len(raw) == sm["processed_rows"] and len(raw) > 0, "정형 건수 불일치")
    # 자율 매핑 모드와 기본 Iris 전용 스키마 모드 분기
    if c.get("structured_mode", "iris") == "mapped":
        rows["structured_records"] = map_structured(raw, sm, c)
    else:
        for r in raw:
            # Iris 전용 열 집합 외 스키마 유입 시 별도 Mapping 필요 안내 후 차단
            require(
                set(r) == {"sample_id", "target", "species", *FEATURES},
                "Iris Schema 불일치: 별도 Mapping 필요",
            )
            i, y = int(r["sample_id"]), int(r["target"])
            # 문자열 CSV 수치를 실수로 변환해 양수 조건 및 파생식 검산 가능 상태로 준비
            x = {k: float(r[k]) for k in FEATURES}
            # PostgreSQL int4 범위 및 target-species 라벨 매핑 정합성 확인
            require(
                0 < i <= 2147483647 and y in SPECIES and r["species"] == SPECIES[y],
                "Iris 식별자/라벨 오류",
            )
            # 무한대(> 0)나 NaN·0·음수 유입을 막기 위해 isfinite와 양수 조건 동시 적용
            require(
                all(math.isfinite(v) and v > 0 for v in x.values()),
                "유효하지 않은 수치",
            )
            # 원천 측정값 대비 파생 피처(petal_area_proxy·petal_ratio) 계산식 재검산
            require(
                math.isclose(
                    x["petal_area_proxy"],
                    x["petal_length_cm"] * x["petal_width_cm"],
                    rel_tol=1e-9,
                )
                and math.isclose(
                    x["petal_ratio"],
                    x["petal_length_cm"] / x["petal_width_cm"],
                    rel_tol=1e-9,
                ),
                "Feature 계산식 불일치",
            )
            version = [sm["source_sha256"], sm["rules_version"], sm["schema_sha256"]]
            vals = {
                "record_id": digest(["iris", *version, i]),
                "source_sha256": sm["source_sha256"],
                "rules_version": sm["rules_version"],
                "schema_sha256": sm["schema_sha256"],
                "sample_id": i,
                **x,
                "target": y,
                "species": r["species"],
            }
            # 동일 PK 내 내용 변경을 탐지할 수 있도록 payload_sha256 포함해 적재 목록에 추가
            rows["iris_records"].append(row_with_hash(vals))
    doc_lookup = {}
    for d in read_jsonl(u / "documents.jsonl"):
        h = d["source_sha256"]
        # source_files에 미등록된 고아 문서 차단
        require(h in source_hashes, "등록되지 않은 문서 원천")
        page = d["page_number"]
        kind = d["content_type"]
        text = d["text"]
        require(isinstance(text, str) and text.strip(), "빈 문서")
        # page_text는 양의 정수 페이지, html_body는 None만 허용해 유형-페이지 정합성 강제
        require(
            (kind == "page_text" and type(page) is int and 0 < page <= 2147483647)
            or (kind == "html_body" and page is None),
            "페이지/콘텐츠 유형 오류",
        )
        require(d["document_id"] == h, "Day03 원천 document_id 불일치")
        key = (d["document_id"], page, kind)
        # 동일 문서·페이지·콘텐츠 유형 중복 차단
        require(key not in doc_lookup, "페이지/콘텐츠 키 중복")
        rid = digest(
            ["doc", h, *key, d.get("parser"), d.get("parser_version"), digest(text)]
        )
        vals = {
            "record_id": rid,
            "source_sha256": h,
            "page_number": page,
            "content_type": kind,
            "text": text,
            "metadata": {k: v for k, v in d.items() if k != "text"},
        }
        doc_lookup[key] = vals
        rows["document_records"].append(row_with_hash(vals))
    # 모든 비공백 원문 문자가 최소 하나의 Chunk에 포함되는지 추적할 커버리지 배열 초기화
    coverage = {k: bytearray(len(v["text"])) for k, v in doc_lookup.items()}
    source_chunk_ids = set()
    for ch in read_jsonl(u / "chunks.jsonl"):
        key = (ch["document_id"], ch["page_number"], ch["content_type"])
        # 부모 문서 없는 고아 Chunk 차단
        require(key in doc_lookup, "Chunk의 문서 없음")
        d = doc_lookup[key]
        a, b = ch["start_char"], ch["end_char"]
        text = ch["text"]
        n, o = ch["chunk_size"], ch["overlap"]
        # bool이 int의 하위 클래스이므로 type()으로 순수 정수 여부 확인
        require(all(type(v) is int for v in (a, b, n, o)), "Chunk offset/길이는 정수")
        # 출처 혼합, 원문 길이 초과 오프셋, 슬라이스 불일치, 공백 청크 일괄 차단
        require(
            ch["source_sha256"] == d["source_sha256"]
            and 0 <= a < b <= len(d["text"])
            and d["text"][a:b] == text
            and text.strip(),
            "Chunk offset/내용 오류",
        )
        require(
            0 <= o < n <= 2147483647 and b <= 2147483647 and b - a <= n,
            "Chunk 길이 규칙 오류",
        )
        require(ch.get("parser") == d["metadata"].get("parser"), "Chunk parser 불일치")
        sid = ch.get("chunk_id")
        # Day03 원천 Chunk ID의 SHA-256 64자리 형식 및 중복 여부 검증
        require(
            isinstance(sid, str)
            and re.fullmatch(r"[0-9a-f]{64}", sid)
            and sid not in source_chunk_ids,
            "Day03 원천 Chunk ID 형식/중복 오류",
        )
        source_chunk_ids.add(sid)
        coverage[key][a:b] = b"\x01" * (b - a)
        cid = digest(["chunk", d["record_id"], a, b, n, o, digest(text)])
        vals = {
            "chunk_id": cid,
            "record_id": d["record_id"],
            "source_chunk_id": ch["chunk_id"],
            "start_char": a,
            "end_char": b,
            "chunk_size": n,
            "overlap": o,
            "text": text,
        }
        rows["document_chunks"].append(row_with_hash(vals))
    # 청킹 과정에서 원문의 비공백 문자가 누락되지 않았는지 전수 확인
    require(
        all(
            all(
                cov[i] or char.isspace() for i, char in enumerate(doc_lookup[k]["text"])
            )
            for k, cov in coverage.items()
        ),
        "문서 비공백 문자 커버리지 누락",
    )
    # Day03 표 CSV에는 원천 ID가 없으므로 Biber p5 전용 출처 해시·열 규격으로 바인딩
    table_rows = read_csv(u / "extracted_tables.csv")
    if table_rows:
        biber = [
            r
            for r in rows["source_files"]
            if r["source_file"] == "biber.pdf"
            and r["source_sha256"]
            == "c2c7761b8337424babbbdee777be8dd190ba110b2ccbe2b70f4cc5ac3d1d4b34"
        ]
        require(
            len(biber) == 1
            and all(
                set(r) == {"Biber version", "Biblatex version"}
                and all(v.strip() for v in r.values())
                for r in table_rows
            ),
            "표 출처/형식 전용 규칙 불일치",
        )
        h = biber[0]["source_sha256"]
        for i, r in enumerate(table_rows, 1):
            rows["pdf_table_rows"].append(
                row_with_hash(
                    {
                        "table_row_id": digest(["biber-p5-v1", h, i]),
                        "source_sha256": h,
                        "page_number": 5,
                        "row_number": i,
                        "biber_version": r["Biber version"],
                        "biblatex_version": r["Biblatex version"],
                    }
                )
            )
    for r in read_jsonl(u / "excel_records.jsonl"):
        h = r["source_sha256"]
        require(
            h in source_hashes
            and isinstance(r["values"], dict)
            and type(r["excel_row"]) is int
            and 0 < r["excel_row"] <= 2147483647
            and bool(r["sheet"]),
            "Excel 원천/구조 오류",
        )
        rows["excel_records"].append(
            row_with_hash(
                {
                    "excel_id": digest(
                        ["excel", h, r["sheet"], r["excel_row"], digest(r["values"])]
                    ),
                    "source_sha256": h,
                    "sheet": r["sheet"],
                    "excel_row": r["excel_row"],
                    "values_json": r["values"],
                }
            )
        )
    labels = {}
    # 라벨 CSV 내 동일 이미지 경로 중복 등록 차단
    for r in read_csv(u / "labels.csv"):
        require(r["path"] not in labels, "라벨 경로 중복")
        labels[r["path"]] = r
    for r in read_json(u / "image_manifest.json"):
        h = r["source_sha256"]
        # 상위 디렉터리 탈출 방지를 위해 비정형 출력 폴더 내부 경로인지 검증
        p = inside(u, r["path"])
        require(
            h in source_hashes and sha(p) == r["output_sha256"], "이미지 무결성 오류"
        )
        label = labels.get(r["path"])
        require(label and label["source_sha256"] == h, "라벨/원천 불일치")
        # 허용된 검수 상태와 학습 미승인 상태(false) 유지 여부 확인
        require(
            label["review_status"]
            in (
                "review_required",
                "approved",
                "excluded",
                "rejected",
                "accepted",
                "not_reviewed",
                "reviewed",
            )
            and label["training_approved"].lower() == "false",
            "라벨 검수/학습 승인 상태 확인",
        )
        # 이미지 실제 디코딩 검증 시점에만 Pillow 지연 로드
        # - Image : 손상 파일 검출 및 RGB 채널·shape 규격 대조
        from PIL import Image

        with Image.open(p) as im:
            im.load()
            require(
                im.mode == "RGB" and [im.height, im.width, 3] == r["shape"],
                "이미지 실제 규격 불일치",
            )
        rows["image_assets"].append(
            row_with_hash(
                {
                    "asset_id": digest(
                        [
                            "image",
                            h,
                            r["mode"],
                            r["size"],
                            r["output_sha256"],
                            label["label"],
                            label["review_status"],
                        ]
                    ),
                    "source_sha256": h,
                    "relative_path": r["path"],
                    "output_sha256": r["output_sha256"],
                    "shape": r["shape"],
                    "label": label["label"],
                    "review_status": label["review_status"],
                }
            )
        )
    # 이미지 Manifest와 라벨 목록의 1:1 일치 확인
    require(
        set(labels) == {r["relative_path"] for r in rows["image_assets"]},
        "이미지/라벨 목록 불일치",
    )
    for t, rr in rows.items():
        unique_keys(rr, t)
        # PostgreSQL text/jsonb는 NUL(\x00) 저장 불가하므로 임의 삭제 대신 즉시 거부
        require(all(not contains_nul(r) for r in rr), t + " NUL 문자: 전처리 규칙 검토")
    counts = {k: len(v) for k, v in rows.items()}
    uq = um["quality"]
    # 변환 후 각 테이블 레코드 수가 Day03 품질 보고서 집계치와 정확히 일치하는지 확인
    require(
        counts["document_records"] == uq["document_records"]
        and counts["document_chunks"] == uq["chunks"]
        and counts["pdf_table_rows"] == uq["table_rows"]
        and counts["excel_records"] == uq["excel_rows"]
        and counts["image_assets"] == uq["images"],
        "Day03 집계 불일치",
    )
    audit = {
        "input_status": "verified_files",
        "quality_status": "review_required",
        "training_approved": False,
        "counts": counts,
        "class_counts": dict(Counter(r["species"] for r in rows["iris_records"])),
        "collection_status": dict(Counter(r["status"] for r in collection)),
        "chunks_by_source": dict(
            Counter(
                d["source_sha256"]
                for d in rows["document_records"]
                for ch in rows["document_chunks"]
                if ch["record_id"] == d["record_id"]
            )
        ),
        "collection_manifest_sha256": sha(c["collection"]),
        "structured_manifest_sha256": sha(s / "preprocessing_manifest.json"),
        "unstructured_manifest_sha256": sha(u / "preprocessing_manifest.json"),
        "embedding_status": "not_run",
        "db_status": "not_run",
        "structured_mode": c.get("structured_mode", "iris"),
    }
    # 매핑 설정 변경과 레코드 순서 변동을 식별해 기존 실행 및 인수인계 검증과 구분
    audit["mapped_payload_sha256"] = digest(rows)
    audit["mapping_sha256"] = (
        sha(c["structured_mapping"])
        if c.get("structured_mode", "iris") == "mapped"
        else None
    )
    # Dry Bean 인계 검증 및 클래스별 분포·인계 해시 감사 메타데이터 보강
    if c.get("bean"):
        # Dry Bean 전용 매핑 감사 함수 지연 로드
        # - audit_mapping : 인계 규격 대비 변환된 structured_records 최종 검증
        from common.transfer import audit_mapping

        audit_mapping(rows["structured_records"], c)
        audit.update(
            dataset="dry_bean",
            class_counts=dict(
                Counter(r["values_json"]["Class"] for r in rows["structured_records"])
            ),
            day21_handoff_sha256=c["receipt"]["handoff_sha256"],
            input_origin=c["receipt"]["origin"],
        )
    return rows, audit


"""
모듈 평가 및 설계 의도
- 절대 경로를 배제한 결정적 해시 PK와 payload_sha256으로 환경 독립적 멱등성과 내용 변조 탐지 동시 확보
- 정형(Iris/자율 매핑), 문서 커버리지, 표 출처, 이미지 실제 디코딩, NUL 문자까지 DB 진입 전에 전수 검증
- Mapped 페이로드 해시와 매핑 파일 해시를 audit에 기록해 설정 변경 이력 및 인수인계 재현성 확보
"""
