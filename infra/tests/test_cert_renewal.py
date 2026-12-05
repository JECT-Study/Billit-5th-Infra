"""갱신 검사와 Nginx 재적용 실패가 성공으로 기록되지 않는지 격리 검사한다."""
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = (Path(__file__).resolve().parents[1]/"scripts/ject-cert").read_text()


class CertificateRenewal(unittest.TestCase):
    def test_marker_survives_every_failure_and_clears_only_on_success(self):
        for fail in ("renew", "render", "check", "reload", "none", "not-due"):
            with self.subTest(fail=fail), tempfile.TemporaryDirectory() as tmp:
                d = Path(tmp)
                marker = d/"renewed"
                if fail != "not-due":
                    marker.touch()
                script = SCRIPT.replace(". /srv/ject/app/edge.env", ":").replace(
                    "/srv/ject/certs/.renewed", str(marker)).replace(
                    "/opt/ject/bin/render-nginx.sh edge", "step render")
                stub = '''
step() { echo "$1" >> steps; [[ "$1" != "$fail" ]]; }
docker() {
  case "$*" in
    *"certbot renew"*) step renew ;;
    *"nginx -t") step check ;;
    *"nginx -s reload") step reload ;;
    *) return 2 ;;
  esac
}
'''
                r = subprocess.run(["bash","-c",stub+script,"cert","renew"], cwd=d,
                                   env={"PATH":"/usr/bin:/bin","fail":fail},capture_output=True,text=True)
                stages = ["renew","render","check","reload"]
                ok = fail in ("none","not-due")
                self.assertEqual(r.returncode == 0, ok)
                self.assertEqual(marker.exists(), not ok)
                self.assertEqual((d/"steps").read_text().splitlines(),
                                 ["renew"] if fail=="not-due" else stages if ok else stages[:stages.index(fail)+1])
                self.assertEqual("renewed and reloaded" in r.stdout, fail=="none")
