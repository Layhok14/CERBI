"""Populate required settings so `cerbi.config` imports without a local `.env`."""

import os

from test_config import REQUIRED_ENV_VARS

for _key, _value in REQUIRED_ENV_VARS.items():
    os.environ.setdefault(_key, _value)
