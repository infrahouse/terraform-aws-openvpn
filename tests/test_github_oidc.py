"""
Tests of the Google credential configuration the tests write in GitHub Actions (``tests/github_oidc.py``).

They need no AWS and no Google: fake OIDC variables, and a temporary directory for the file.
"""

import json
import os
import stat

import pytest

from tests.github_oidc import (
    SERVICE_ACCOUNT,
    WORKLOAD_IDENTITY_PROVIDER,
    GoogleOidcCredentials,
)

REQUEST_URL = "https://pipelines.example.com/oidc/token?api-version=2.0&audience=github"
REQUEST_TOKEN = "fake-request-token"
ACTIONS_ENVIRONMENT = {
    "ACTIONS_ID_TOKEN_REQUEST_URL": REQUEST_URL,
    "ACTIONS_ID_TOKEN_REQUEST_TOKEN": REQUEST_TOKEN,
}

posix_only = pytest.mark.skipif(
    not hasattr(os, "O_NOFOLLOW"), reason="needs POSIX O_NOFOLLOW and file modes"
)


@pytest.mark.parametrize(
    "environ",
    [
        {},
        {"ACTIONS_ID_TOKEN_REQUEST_URL": REQUEST_URL},
        {"ACTIONS_ID_TOKEN_REQUEST_TOKEN": REQUEST_TOKEN},
        {**ACTIONS_ENVIRONMENT, "GOOGLE_APPLICATION_CREDENTIALS": "/home/me/adc.json"},
    ],
    ids=[
        "workstation",
        "no-request-token",
        "no-request-url",
        "credentials-already-set",
    ],
)
def test_from_environment_leaves_adc(environ):
    """Without both OIDC variables, or with GOOGLE_APPLICATION_CREDENTIALS set, the tests build nothing."""
    assert GoogleOidcCredentials.from_environment(environ) is None


def test_configuration_matches_the_shared_step():
    """The configuration has infrahouse/workflows' step's fields and values (v1.3.0), this repository's ids."""
    credentials = GoogleOidcCredentials.from_environment(
        {**ACTIONS_ENVIRONMENT, "RUNNER_TEMP": "/runner/_temp"}
    )

    assert credentials.configuration == {
        "type": "external_account",
        "audience": "//iam.googleapis.com/projects/145076599640/locations/global/workloadIdentityPools/github"
        "/providers/github-oidc",
        "subject_token_type": "urn:ietf:params:oauth:token-type:jwt",
        "token_url": "https://sts.googleapis.com/v1/token",
        "credential_source": {
            # The request URL's own audience is replaced by the provider's default audience.
            "url": "https://pipelines.example.com/oidc/token?api-version=2.0&audience=https%3A%2F%2F"
            "iam.googleapis.com%2Fprojects%2F145076599640%2Flocations%2Fglobal%2FworkloadIdentityPools%2Fgithub"
            "%2Fproviders%2Fgithub-oidc",
            "headers": {"Authorization": "Bearer fake-request-token"},
            "format": {"type": "json", "subject_token_field_name": "value"},
        },
        "service_account_impersonation_url": "https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/"
        "openvpn-tester@openvpn-427715.iam.gserviceaccount.com:generateAccessToken",
    }


@posix_only
def test_write_and_remove(tmp_path):
    """The file is new, 0600, in a new 0700 directory under the parent, and goes away with its directory."""
    credentials = GoogleOidcCredentials(
        WORKLOAD_IDENTITY_PROVIDER,
        SERVICE_ACCOUNT,
        REQUEST_URL,
        REQUEST_TOKEN,
        parent=str(tmp_path),
    )

    path = credentials.write()
    directory = os.path.dirname(path)

    assert os.path.dirname(directory) == str(tmp_path)
    assert stat.S_IMODE(os.lstat(directory).st_mode) == 0o700
    assert stat.S_IMODE(os.lstat(path).st_mode) == 0o600
    with open(path, encoding="utf-8") as file:
        assert json.load(file) == credentials.configuration

    credentials.remove()

    assert not os.path.lexists(path)
    assert not os.path.lexists(directory)
    assert list(tmp_path.iterdir()) == []


@posix_only
def test_write_twice_fails(tmp_path):
    """A second write would leave the first file behind: it fails instead."""
    credentials = GoogleOidcCredentials(
        WORKLOAD_IDENTITY_PROVIDER,
        SERVICE_ACCOUNT,
        REQUEST_URL,
        REQUEST_TOKEN,
        parent=str(tmp_path),
    )
    credentials.write()
    try:
        with pytest.raises(RuntimeError, match="written already"):
            credentials.write()
    finally:
        credentials.remove()


@posix_only
@pytest.mark.parametrize("existing", ["file", "link"])
def test_create_refuses_an_existing_path(tmp_path, existing):
    """The file is never one that is already there, or a link: the token is never written through either."""
    target = tmp_path / "target"
    target.write_text("untouched\n", encoding="utf-8")
    path = tmp_path / "credentials.json"
    if existing == "file":
        path.write_text("untouched\n", encoding="utf-8")
    else:
        path.symlink_to(target)

    with pytest.raises(FileExistsError):
        # pylint: disable=protected-access
        GoogleOidcCredentials._create(str(path), "secret\n")

    assert path.read_text(encoding="utf-8") == "untouched\n"
    assert target.read_text(encoding="utf-8") == "untouched\n"


def test_path_before_write_fails():
    """There is no path to hand out before the file is written."""
    credentials = GoogleOidcCredentials(
        WORKLOAD_IDENTITY_PROVIDER, SERVICE_ACCOUNT, REQUEST_URL, REQUEST_TOKEN
    )

    with pytest.raises(RuntimeError, match="isn't written"):
        _ = credentials.path
