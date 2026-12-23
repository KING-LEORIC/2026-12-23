# 파이썬 모듈 탐색 경로 동적 추가를 위한 표준 라이브러리 로드
# - sys : 실행 시점 sys.path에 상위 패키지 경로 등록
import sys

# OS 독립적인 절대 경로 계산을 위한 표준 라이브러리 로드
# - Path : 현재 스크립트 기준 상위 디렉터리 경로 안전 계산
from pathlib import Path

# 난이도 폴더 하위 어디서 실행해도 common 패키지 import 가능하도록 상위 루트 등록
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# 공통 CLI 실행 진입점 로드
# - main : 모드 인자("incremental")에 맞는 증분 적재·재실행 비교 파이프라인 실행 및 종료 코드 반환
from common.cli import main

"""
6교시 증분 적재 비교 CLI 실행 진입점
- 상위 공통 패키지 경로를 보정한 뒤 incremental 모드로 계획·DML 대조 및 재실행 검증 실행
"""

# 직접 실행 시에만 incremental 파이프라인 구동하고 종료 코드를 셸에 그대로 전달
if __name__ == "__main__":
    raise SystemExit(main("incremental"))


"""
모듈 평가 및 설계 의도
- 실행 위치에 따른 ModuleNotFoundError 방지를 위해 경로 보정 후 common.cli import 수행
- 비즈니스 로직을 배제한 얇은 진입점으로 유지해 CLI 일관성과 재사용성 확보
"""
