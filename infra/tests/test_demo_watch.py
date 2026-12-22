"""ject-demo-watch: 판별 규칙, 기기 표시, 상시·테스트 알림 구분(네트워크 호출 없음)."""
from pathlib import Path
import subprocess
import sys
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/ject-demo-watch'


class DemoWatchTests(unittest.TestCase):
    def test_selftest(self):
        out = subprocess.run([sys.executable, '-B', str(SCRIPT), '--selftest'], capture_output=True, text=True, timeout=20)
        self.assertEqual(out.returncode, 0, out.stderr)


if __name__ == '__main__':
    unittest.main()
