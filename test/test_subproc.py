import logging
import subprocess as sp
import sys

import pytest

from bioconda_utils.support.subproc import run


@pytest.mark.parametrize("live", [False, True])
def test_run_redacts_tokens_split_by_ansi_in_failure_output(caplog, tmp_path, live):
    token = "fake-upload-token"
    colored_token = "fake-\x1b[1;32mupload\x1b[0m-token"
    retry_hint = "Run again as anaconda --verbose -t "
    script = tmp_path / "fail.py"
    script.write_text(
        "import sys\n"
        f"print({(retry_hint + colored_token + ' upload example.conda')!r})\n"
        f"print({('HTTP 503; token=' + token)!r}, file=sys.stderr)\n"
        "sys.exit(1)\n"
    )

    with caplog.at_level(logging.INFO), pytest.raises(sp.CalledProcessError) as failed:
        run([sys.executable, str(script)], secrets=[token], live=live)

    for output in (caplog.text, failed.value.output):
        assert retry_hint + "<hidden> upload example.conda" in output
        assert "HTTP 503; token=<hidden>" in output
        assert token not in output
        assert colored_token not in output
