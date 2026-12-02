"""A validator first used in a request thread must survive normal process exit."""
import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("explicit_cleanup", [False, True])
def test_validator_thread_shutdown(tmp_path, explicit_cleanup):
    pytest.importorskip("saxonche")
    stylesheet = tmp_path / "probe.xsl"
    stylesheet.write_text('''<xsl:stylesheet version="2.0"
        xmlns:xsl="http://www.w3.org/1999/XSL/Transform">
        <xsl:template match="/">
          <svrl:schematron-output xmlns:svrl="http://purl.oclc.org/dsdl/svrl"/>
        </xsl:template>
    </xsl:stylesheet>''', encoding="utf-8")
    result = subprocess.run([sys.executable, "-c", '''
import sys
from concurrent.futures import ThreadPoolExecutor
from zugferd import _run_schematron, _close_schematron
for _ in range(2):
    with ThreadPoolExecutor(max_workers=1) as pool:
        assert pool.submit(_run_schematron, sys.argv[1], b"<test/>").result() == ([], [])
    if sys.argv[2] == "True":
        _close_schematron()
        _close_schematron()  # Cleanup is idempotent; a later request can reinitialize.
print("validated", flush=True)
''', str(stylesheet), str(explicit_cleanup)],
        cwd=Path(__file__).resolve().parents[1], env={**os.environ, "ERECHNUNG_TEST_MODE": "1"},
        capture_output=True, text=True, timeout=30)
    assert "validated" in result.stdout, result.stderr
    assert result.returncode == 0, result.stderr[-4000:]
