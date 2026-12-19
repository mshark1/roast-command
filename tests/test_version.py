import re

import roastcmd


def test_version_is_three_numbers():
    # the release workflow compares this with the tag, so it has to be plain MAJOR.MINOR.PATCH
    assert re.fullmatch(r"\d+\.\d+\.\d+", roastcmd.__version__)
