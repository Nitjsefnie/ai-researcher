import os
import tempfile

import pytest

from scripts.browser_temp import owned_temp


@pytest.fixture(scope="session", autouse=True)
def _isolated_session(tmp_path_factory):
    tmp_path_factory.getbasetemp()  # pytest's base temp is fixed here, before TMPDIR moves.
    with owned_temp("ai-res-") as own, pytest.MonkeyPatch.context() as patch:
        patch.setattr(tempfile, "tempdir", own)
        patch.setenv("TMPDIR", own)
        for name in [name for name in os.environ if name.startswith("GIT_")]:
            patch.delenv(name)  # hooks export GIT_DIR
        yield
