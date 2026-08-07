"""Run pytest and capture output to file."""
import subprocess
import sys
from pathlib import Path

# 基于脚本自身位置定位项目根目录，避免硬编码绝对路径
PROJECT_ROOT = Path(__file__).parent
OUTPUT_FILE = PROJECT_ROOT / "test_output.txt"

result = subprocess.run(
    [sys.executable, "-m", "pytest", "tests/", "-v", "--tb=short", "--no-header"],
    capture_output=True, text=True,
    cwd=str(PROJECT_ROOT),
)

with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
    f.write(result.stdout)
    if result.stderr:
        f.write("\n--- STDERR ---\n")
        f.write(result.stderr)
    f.write(f"\n\nExit code: {result.returncode}")
