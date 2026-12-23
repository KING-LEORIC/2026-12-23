"""1교시 실행 진입점. 난이도 폴더에서 실행하세요."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from common.cli import main
if __name__=='__main__': raise SystemExit(main('audit'))
