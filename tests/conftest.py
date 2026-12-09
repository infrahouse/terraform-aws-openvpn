import logging
import os
from typing import Iterator, Optional

import pytest
from infrahouse_core.logging import setup_logging

from tests.github_oidc import GOOGLE_PROJECT, GoogleOidcCredentials

LOG = logging.getLogger(__name__)
TERRAFORM_ROOT_DIR = "test_data"


# Configure root logger so all loggers (including pytest_infrahouse, infrahouse_core, etc.) inherit the config
setup_logging(logging.getLogger(), debug=False, debug_botocore=False)


@pytest.fixture(scope="session", autouse=True)
def google_oidc_credentials() -> Iterator[Optional[str]]:
    """
    Google credentials for the session in GitHub Actions, built from the job's OIDC token.

    In a GitHub Actions job (``ACTIONS_ID_TOKEN_REQUEST_URL`` and ``ACTIONS_ID_TOKEN_REQUEST_TOKEN`` set) without
    ``GOOGLE_APPLICATION_CREDENTIALS``, it writes Google's external-account credential configuration
    (``tests/github_oidc.py``) and sets ``GOOGLE_APPLICATION_CREDENTIALS`` and ``GOOGLE_PROJECT`` for the session,
    so the tests' google-auth and Terraform's google provider both use it. At the end of the session it restores
    both variables and removes the file. On a workstation it changes nothing: Application Default Credentials.

    :return: The credential configuration's path, or None when the tests use Application Default Credentials
    :rtype: str
    """
    credentials = GoogleOidcCredentials.from_environment(os.environ)
    if credentials is None:
        yield None
        return

    path = credentials.write()
    names = ("GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_PROJECT")
    previous = {name: os.environ.get(name) for name in names}
    os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = path
    os.environ["GOOGLE_PROJECT"] = GOOGLE_PROJECT
    try:
        yield path
    finally:
        for name, value in previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        credentials.remove()
