"""Standalone bootstrap placed alongside the release pyz; no source checkout needed."""
from pathlib import Path
import sys

archive = Path(__file__).resolve().parent / 'devicetest-server.pyz'
if not archive.is_file():
    raise SystemExit('缺少同目录的 devicetest-server.pyz')
sys.path.insert(0, str(archive))
from automation.cloud_model_transfer import main

if __name__ == '__main__':
    main()
