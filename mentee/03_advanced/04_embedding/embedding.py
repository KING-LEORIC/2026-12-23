# 모델 ID·차원 상수, 해시, 정규식, 파일 입출력, 환경변수 등 공통 저장 계층 유틸리티 일괄 로드
# - * : MODEL_ID, DIM, Path, os, re, digest, write_json, require 활용
from common.storage import *

"""
4교시 E5 모델 계약 검증 및 실제 인코딩 모듈
- 로컬 캐시에 고정된 실제 Hugging Face snapshot revision과 라이브러리 버전으로 모델 계약 Key 생성
- 접두어 적용, truncation 없는 토큰 길이 검사, L2 정규화·float32 규격 검증 수행 (임의 벡터 대체 금지)
"""


def load_model(batch_size=16):
    """
    로컬 캐시 전용으로 E5 모델을 로드하고 고정 revision·의미 표현 계약·계약 해시 반환
    - 네트워크 의존과 가변 브랜치명 사용을 차단해 환경 간 임베딩 재현성 확보
    """
    # 무거운 모델 라이브러리는 실제 로드 호출 시점에만 지연 로드해 미설치 환경 안내 개선
    try:
        # - snapshot_download : 로컬 Hugging Face 캐시에서 지정 revision 경로 확인
        from huggingface_hub import snapshot_download

        # - SentenceTransformer : E5 인코더 모델 로드 및 임베딩 추론 수행
        from sentence_transformers import SentenceTransformer
    except ImportError as exc:
        raise ValueError(
            "E5 라이브러리 미설치: requirements_model.txt 및 기존 PyTorch 확인"
        ) from exc
    # 패키지 버전 조회 유틸리티 지연 로드
    # - version : 모델 계약 Key에 포함할 실행 라이브러리 버전 확보
    from importlib.metadata import version

    revision = os.environ.get("E5_REVISION") or "main"
    # 오프라인 캐시 전용으로 조회해 사전 준비 누락을 즉시 오류로 노출
    try:
        snap = Path(
            snapshot_download(MODEL_ID, revision=revision, local_files_only=True)
        )
    except Exception as exc:
        raise ValueError(
            "E5 캐시를 찾을 수 없음: 강사 사전 모델 준비 및 E5_REVISION 확인"
        ) from exc
    rev = snap.name
    # main 등 가변 브랜치명이나 부분 일치 문자열을 배제하고 40자리 SHA-1 커밋만 허용
    require(
        re.fullmatch(r"[0-9a-f]{40}", rev) is not None,
        "실제 모델 snapshot revision 확인 불가",
    )
    # 원격 코드 실행 차단과 CPU 로컬 로드 고정으로 보안·재현성 확보
    model = SentenceTransformer(
        str(snap), device="cpu", local_files_only=True, trust_remote_code=False
    )
    # 구버전·신버전 SentenceTransformer 메서드명 차이를 흡수해 384차원 계약 확인
    require(
        (
            model.get_embedding_dimension()
            if hasattr(model, "get_embedding_dimension")
            else model.get_sentence_embedding_dimension()
        )
        == DIM,
        "E5 차원 불일치",
    )
    # 모델 최대 허용 길이와 512 토큰 상한 중 작은 값으로 고정
    model.max_seq_length = min(512, model.max_seq_length)
    # 성능 설정(batch_size)은 제외하고 의미 표현 규격만 계약 객체에 포함
    contract = {
        "model_id": MODEL_ID,
        "revision": rev,
        "dimension": DIM,
        "max_seq_length": model.max_seq_length,
        "normalize": True,
        "passage_prefix": "passage: ",
        "query_prefix": "query: ",
        "pooling": "model_config_mean",
        "sentence_transformers": version("sentence-transformers"),
        "transformers": version("transformers"),
        "torch": version("torch"),
        "dtype": "float32",
    }
    # 계약 필드 중 하나라도 바뀌면 새 식별 키가 나오도록 전체 해시 계산
    key = digest(contract)
    return model, contract, key


def validate_vectors(x, n):
    """
    인코딩 결과 배열의 shape, 유한성(NaN/Inf), 행별 L2 노름 정규화 상태 검증
    - 비정상 벡터의 DB 적재 및 코사인 유사도 왜곡 방지
    """
    # 수치 검증용 NumPy 지연 로드
    # - np : 배열 shape, 유한성, 행별 L2 노름 계산
    import numpy as np

    require(x.shape == (n, DIM), "Embedding shape 불일치")
    require(np.isfinite(x).all(), "Embedding NaN/Inf 발견")
    # 전체 배열이 아니라 각 행(384차원 벡터)별 L2 길이를 계산해 정규화 확인
    norms = np.linalg.norm(x, axis=1)
    require(np.allclose(norms, 1, atol=1e-4), "정규화 실패")
    return norms


def encode(model, texts, prefix, batch_size=16):
    """
    입력 텍스트에 E5 접두어를 붙여 토큰 길이를 사전 검증한 뒤 정규화 float32 벡터 반환
    - truncation으로 인한 내용 손실 은폐를 막고 저장 규격(float32·L2=1) 보장
    """
    # 인코딩 결과 형변환용 NumPy 지연 로드
    # - np : encoder 반환값을 float32 ndarray로 통일
    import numpy as np

    # 빈 목록이나 공백 문자열의 무의미한 임베딩 생성 차단
    require(
        bool(texts) and all(isinstance(t, str) and t.strip() for t in texts),
        "빈 Embedding 입력",
    )
    # E5 passage/query 역할 구분을 위해 전달된 접두어(끝 공백 포함)를 원문 순서대로 결합
    inputs = [prefix + t for t in texts]
    # truncation 없이 실제 토큰 수를 먼저 재어 허용 길이 초과 문서를 명시적으로 차단
    for t in inputs:
        count = len(
            model.tokenizer(t, add_special_tokens=True, truncation=False)["input_ids"]
        )
        require(count <= model.max_seq_length, "Token 길이 초과: Day03 Chunk 규칙 검토")
    # L2 정규화 활성화·진행 막대 비활성화로 인코딩하고 저장 규격(float32)에 맞춤
    x = np.asarray(
        model.encode(
            inputs,
            batch_size=batch_size,
            normalize_embeddings=True,
            show_progress_bar=False,
        ),
        dtype=np.float32,
    )
    validate_vectors(x, len(inputs))
    return x


def preview(rows, config, out, loaded=None):
    """
    샘플 Chunk 2건으로 E5 인코딩을 미리보기 실행해 배열·모델 계약·검증 JSON·시각화 저장
    - 전체 배치 적재 전 모델 계약과 벡터 품질을 소규모로 사전 확인
    """
    # 미리보기 배열 저장용 NumPy 지연 로드
    # - np : .npy 파일 저장 (pickle 비허용)
    import numpy as np

    # 임베딩 분포 시각화 유틸리티 지연 로드
    # - plot_vectors : 미리보기 벡터 값 시각화 이미지 저장
    from common.plotting import plot_vectors

    model, contract, key = loaded or load_model(config["batch_size"])
    sample = rows["document_chunks"][:2]
    require(sample, "Embedding 대상 Chunk 없음")
    x = encode(
        model,
        [r["text"] for r in sample],
        contract["passage_prefix"],
        config["batch_size"],
    )
    # 역직렬화 취약점 방지를 위해 allow_pickle=False로 저장
    np.save(out / "embedding_preview.npy", x, allow_pickle=False)
    write_json(
        out / "model_contract.json",
        {"model_key": key, "contract": contract, "batch_size": config["batch_size"]},
    )
    report = {
        "embedding_status": "preview_only",
        "chunk_ids": [r["chunk_id"] for r in sample],
        "shape": list(x.shape),
        "dtype": str(x.dtype),
        "norms": validate_vectors(x, len(sample)).tolist(),
        "model_key": key,
    }
    write_json(out / "embedding_preview.json", report)
    plot_vectors(out / "figures/embedding_values.png", x)
    return report


"""
모듈 평가 및 설계 의도
- 로컬 캐시·고정 40자리 commit revision·버전 계약을 결합해 동일 모델 키의 완벽한 재현성 확보
- truncation 없는 토큰 길이 선검사와 shape·NaN/Inf·L2 노름 검증으로 품질 저하 원인 조기 차단
- batch_size를 계약 해시에서 분리해 의미 표현이 같은 모델 벡터를 성능 설정 변경 시에도 재사용 가능
"""
