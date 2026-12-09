"""Read the pre-December FVCC projection from its immutable release."""

from io import BytesIO
from pathlib import Path
import subprocess

import pandas as pd
import pytest


ROOT = Path(__file__).resolve().parents[1]
PROCESSED = ROOT / "clubs/fvcc/data/processed"
NOVEMBER_RELEASE = "1ce7e09068edebb78fcaa8978a6669482ebe812e"


def november_csv(name, **kwargs):
    available = subprocess.run(
        ["git", "-C", str(ROOT), "cat-file", "-e", f"{NOVEMBER_RELEASE}^{{commit}}"],
        capture_output=True,
        check=False,
    )
    if available.returncode:
        shallow = subprocess.check_output(
            ["git", "-C", str(ROOT), "rev-parse", "--is-shallow-repository"], text=True
        ).strip()
        if shallow == "true":
            pytest.skip("November FVCC release object is unavailable in this shallow checkout")
        pytest.fail("The pinned November FVCC release object is missing")
    relative_path = (PROCESSED / name).relative_to(ROOT).as_posix()
    raw = subprocess.check_output(
        ["git", "-C", str(ROOT), "show", f"{NOVEMBER_RELEASE}:{relative_path}"]
    )
    return pd.read_csv(BytesIO(raw), **kwargs)
