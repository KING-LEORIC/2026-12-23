# Day04 8교시 통합 ETL 파이프라인 실행 보고서

> **한 줄 요약**: 1~7교시 모듈을 하나로 연결해 관계형·벡터 적재, 재실행 멱등성, 롤백 실험, 품질 규칙 8종(`ETL-001`~`008`), 최종 `export_review` 패키징 및 독립 재검증(`verify_outputs.py`)까지 모두 통과했습니다.

---

## 1. 실행 요약

| 항목 | 값 |
| :--- | :--- |
| 통합 실행 ID (`run_id`) | `etl_ce4y39c8` |
| 실행 일시 (UTC) | `2026-12-23T08:00:09` ~ `08:00:18` (약 8.8초) |
| 대상 DB / 스키마 | `day04_etl` / `day04_lab` (PostgreSQL `18.6`, pgvector `0.8.7`, 테이블 13개) |
| 품질 규칙 판정 | `ETL-001`~`008` **전 항목 `pass`** (`technical_complete: true`) |
| DB / Embedding 상태 | `verified_review_only` / `verified_review_only` |
| 최종 검토 상태 | `quality_status: review_required` · `training_approved: false` |
| 독립 재검증 (`verify_outputs.py`) | `실제 DB 및 전달 파일 검증 완료 · review_required` |
| Export Manifest 해시 | `68d4e4dee7c3688a7fb45465471deb0b90683476870d091a801f16bbc9ef47e4` |

---

## 2. 절차별 통합 실행 흐름

| 단계 | 무엇을 했는가 (쉽게) | 핵심 함수 / 파일 | 주요 산출물 | 결과 |
| :---: | :--- | :--- | :--- | :---: |
| **1** | 이전 실습(Day01~03) 원천·매니페스트 해시와 건수를 점검하고 신규·중복 예상치를 미리 계산 | `extractor.audit_inputs()`, `transformer.prepare()`, `incremental_loader.plan_incremental()` | `input_audit.json`, `incremental_plan.json` | 통과 |
| **2** | 실습 전용 DB에 접속해 13개 테이블·PK/FK·`vector(384)` 구조가 규격에 맞는지 확인 | `schema_manager.prepare_schema()` | `dbcheck.json`, `schema_inventory.csv` | 통과 |
| **3** | FK 부모 순서대로 8개 관계형 테이블에 적재하고, 커밋 직전 실제 저장값을 재대조 | `relational_loader.load_relational()`, `validator.verify_db()` | `relational_report.json`, `load_counts.png` | 통과 (`inserted: 0`*) |
| **4** | 로컬 고정 커밋의 E5 모델을 불러와 계약 키(`model_key`)를 확정하고 샘플 2건을 시험 인코딩 | `embedding.load_model()`, `embedding.preview()` | `model_contract.json`, `embedding_preview.json`, `embedding_values.png` | 통과 |
| **5** | 미적재 청크만 벡터화해 DB에 저장하고, 실제 질문으로 Cosine Top-5 유사 문서를 검색 | `vector_loader.load_embeddings()`, `vector_loader.search()` | `vector_loading_report.json`, `search_results.json`, `search_distance.png` | 통과 (`search_count: 5`) |
| **6** | 임시 테이블로 단계적 추가 유입을 실험하고, 동일 데이터 재실행 시 중복·벡터 변조가 없는지 검증 | `incremental_loader.isolated_incremental()`, `incremental_loader.assert_replay()` | `incremental_report.json`, `change_policy.json`, `incremental_comparison.png` | 통과 (`passed: true`) |
| **7** | DB 실행 이력과 품질 규칙 8종을 대조하고, 의도적 FK 위반으로 전체 롤백 동작을 확인 | `validator.quality_report()`, `validator.rollback_probe()` | `quality_report.json`, `transaction_test.json`, `validation_results.csv` | 통과 (잔여 행 `0/0`) |
| **8** | 실행 중 원본 변경이 없는지 재확인 후, 임시 폴더 검증을 거쳐 `export_review`로 원자적 확정 | `pipeline.export_review()`, `pipeline.verify_export()` | `export_review/dataset_manifest.json` 외 3개 | 통과 |
| **9** | 최신 실행 포인터·파일 해시·실제 DB 건수·벡터 지문·실행 이력을 독립적으로 다시 대조 | `verify_outputs.py` | 콘솔 검증 통과 메시지 | 통과 |

*\* 3·5교시에서 이미 동일 데이터가 적재돼 있어 8교시 통합 실행 시에는 멱등성대로 신규 삽입이 `0`건으로 처리되었습니다.*

---

## 3. 테이블별 데이터 적재 및 검증 결과

| 테이블명 | 계획 건수 | DB 검증 건수 | 재실행 `attempted` | 재실행 `inserted` | 재실행 `skipped` | 비고 |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| `source_files` | 5 | 5 | 5 | 0 | 5 | 수집 `success` 2 / `not_run` 2 |
| `iris_records` | 150 | 150 | 150 | 0 | 150 | 3품종(`setosa`/`versicolor`/`virginica`) 각 50 |
| `document_records` | 59 | 59 | 59 | 0 | 59 | PDF·HTML 원문 레코드 |
| `document_chunks` | 427 | 427 | 427 | 0 | 427 | `biber.pdf` 426 + `nginx_index.html` 1 |
| `pdf_table_rows` | 41 | 41 | 41 | 0 | 41 | Biber PDF p.5 표 추출 |
| `excel_records` | 150 | 150 | 150 | 0 | 150 | 비정형 Excel 레코드 |
| `image_assets` | 1 | 1 | 1 | 0 | 1 | `images/chelsea.png` (224×224×3) |
| `structured_records` | 0 | 0 | 0 | 0 | 0 | `structured_mode: iris`라 정상 |
| `chunk_embeddings` | 427 | 427 | 427 | 0 | 427 | E5 384D `float32` (`encoded: 0`) |

---

## 4. 품질 규칙 판정 (`ETL-001` ~ `ETL-008`)

| 규칙 ID | 검증 내용 | 근거 | 상태 |
| :---: | :--- | :--- | :---: |
| `ETL-001` | 원천 파일 및 Manifest SHA-256 해시 일치 | `source & manifest SHA-256 (files)` | `pass` |
| `ETL-002` | 입력 스키마·자료형·파생식·NUL 문자 규격 | `mapping / type / input schema` | `pass` |
| `ETL-003` | 파일 계획 건수와 실제 DB 건수 일치 | `DB actual per-key counts` | `pass` |
| `ETL-004` | PK 유일성 및 DB 저장값·`payload_sha256` 일치 | `PK and exact stored rows` | `pass` |
| `ETL-005` | DB FK 정합성 및 임시 테이블 롤백 동작 | `DB FK / matching rows` + `rollback_probe` | `pass` |
| `ETL-006` | pgvector 건수(427)·차원(384)·노름(≈1)·모델 계약 | `actual pgvector count/dimension/norm` | `pass` |
| `ETL-007` | 원문·페이지·문자 오프셋·비공백 커버리지 | `file source/page/offset/coverage` | `pass` |
| `ETL-008` | 동일 입력 재실행 멱등성(`inserted=0`, `encoded=0`) | `actual repeat load inserted=0` | `pass` |

---

## 5. 모델 계약 · 증분 실험 · 롤백 핵심 지표

| 구분 | 항목 | 값 |
| :--- | :--- | :--- |
| **임베딩 모델 계약** | `model_id` / `revision` | `intfloat/multilingual-e5-small` / `614241f622f53c4eeff9890bdc4f31cfecc418b3` |
| | `dimension` / `dtype` / `normalize` | `384` / `float32` / `true` (`max_seq_length: 512`) |
| | `model_key` | `405ba51a2338970105dc7942b4030fb0538dd8112b304542ae7b49d5e9f38a26` |
| | 미리보기 `norms` (`etl_ce4y39c8`) | `[0.9999999403953552, 1.0]` (`shape: [2, 384]`) |
| | 재실행 전후 `vector_fingerprint` | `a57cc21244474d6b8cbf62fd977f095c5f936916dab065de58e29eb57e6c3af1` |
| **임시 테이블 증분 실험** | `PDF first` | 시도 `426` / 신규 `426` / 생략 `0` / 누적 `426` |
| | `PDF + other documents` | 시도 `427` / 신규 `1` / 생략 `426` / 누적 `427` |
| | `Same input` | 시도 `427` / 신규 `0` / 생략 `427` / 누적 `427` |
| **트랜잭션 롤백 실험** | `fk_rejected` / 잔여 행 수 | `true` / 부모 `0`, 자식 `0` (`status: pass`) |
| **DB 실행 이력 ID** | 관계형 / 벡터 / 재실행 관계형 / 재실행 벡터 | `f9916d87...` / `ddd2ac62...` / `5db9e51a...` / `202ad890...` |

---

## 6. 최종 전달 파일 (`export_review`)

| 경로 (`export_review/` 기준) | 규격 / 건수 | SHA-256 | 비고 |
| :--- | :--- | :--- | :--- |
| `iris_candidate.csv` | 150행, 6 피처 + `target` | `eb89656d184b7fc8d9a14a466d279bd56237f9672c9634d9984ecbdb5b9f9a3c` | 학습 후보 사본 |
| `split_groups.csv` | 150행 (`duplicate_candidate_group`) | `d9ae8874df0263f0edcb9f37c551815cba70b3926dd69a4ca79f5250ccf17e3c` | 데이터 누출 방지 분할 그룹 |
| `images/chelsea.png` | 1건 (`224×224×3`, label: `cat`) | `dcc92b5392e3e1e1ebe8f77c4842f83a8127e66bc0258ec802ae29c00c4701ef` | DB에는 경로·해시만 저장 |
| `dataset_manifest.json` | 전달 메타·정책·해시 명세 | `68d4e4dee7c3688a7fb45465471deb0b90683476870d091a801f16bbc9ef47e4` | 절대경로·비밀번호 미포함 |

---

## 7. 유의사항 및 후속 조치

- **승인 상태**: 기술 검증은 끝났지만(`technical_complete: true`), 최종 품질 검토 전이므로 `quality_status: review_required`, `training_approved: false` 상태를 유지합니다.
- **분할 정책(`split_policy`)**: 동일 측정값 그룹은 함께 분할하고 `Train`에만 `fit` 해야 합니다. (12/28 학습 사용 전 검토 필요)
- **수집 미실행 건**: Day01 수집 Manifest 내 `not_run` 2건은 임의로 성공 처리하지 않고 그대로 기록했습니다.
- **환경 조치 완료**: Windows Git 줄바꿈 변환(`LF↔CRLF`)으로 인한 해시 불일치를 방지하기 위해 `git config --global core.autocrlf false`를 적용하고 기존 파일을 해시 기준으로 원복했습니다.
