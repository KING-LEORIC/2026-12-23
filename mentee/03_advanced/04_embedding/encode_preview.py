# 파이썬 모듈 탐색 경로 동적 추가를 위한 표준 라이브러리 로드
# - sys : 실행 시점 sys.path에 상위 패키지 경로 등록
import sys

# OS 독립적인 절대 경로 계산을 위한 표준 라이브러리 로드
# - Path : 현재 스크립트 기준 상위 디렉터리 경로 안전 계산
from pathlib import Path

# 난이도 폴더 하위 어디서 실행해도 common 패키지 import 가능하도록 상위 루트 등록
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# 공통 CLI 실행 진입점 로드
# - main : 모드 인자("encode-preview")에 맞는 E5 모델 점검·미리보기 파이프라인 실행 및 종료 코드 반환
from common.cli import main

"""
4교시 E5 인코딩 미리보기 CLI 실행 진입점
- 상위 공통 패키지 경로를 보정한 뒤 encode-preview 모드로 샘플 임베딩 검증 실행
"""

# 직접 실행 시에만 encode-preview 파이프라인 구동하고 종료 코드를 셸에 그대로 전달
if __name__ == "__main__":
    raise SystemExit(main("encode-preview"))


"""
모듈 평가 및 설계 의도
- 실행 위치에 따른 ModuleNotFoundError 방지를 위해 경로 보정 후 common.cli import 수행
- check_model.py와 동일 인터페이스를 유지해 스크립트 호출 명칭 차이 흡수
"""
