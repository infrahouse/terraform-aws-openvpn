"""
Google credentials for the tests in GitHub Actions, from the job's OIDC token.

CI is infrahouse/workflows' module CI, called with no inputs, so no workflow step authenticates to Google.
``GoogleOidcCredentials`` writes what such a step would: Google's external-account credential configuration
(https://google.aip.dev/auth/4117), with the fields and values of infrahouse/workflows' "Configure Google Cloud
credentials" step (v1.3.0), which are google-github-actions/auth v2's. Its credential source is the job's OIDC token
request URL, with the workload identity provider's default audience, so google-auth and Terraform's google provider
fetch a fresh GitHub token whenever they exchange one with Google's STS, then impersonate the service account.

The file holds the job's OIDC request token. It is a new file, mode 0600, in a new 0700 directory under
``RUNNER_TEMP``, and is removed with its directory when the test session ends. Its content is never logged.

The provider accepts only this repository's tokens (``assertion.repository``, see
``scripts/setup-ci-gcp-auth.sh``); a reusable workflow's token keeps the caller's ``repository``.
"""

import json
import logging
import os
import stat
import tempfile
from typing import Dict, Mapping, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# Not tests.conftest's LOG: conftest imports this module. tests/conftest.py configures the root logger.
LOG = logging.getLogger(__name__)

# The values today's CI passed to google-github-actions/auth, and its GOOGLE_PROJECT.
WORKLOAD_IDENTITY_PROVIDER = "projects/145076599640/locations/global/workloadIdentityPools/github/providers/github-oidc"
SERVICE_ACCOUNT = "openvpn-tester@openvpn-427715.iam.gserviceaccount.com"
GOOGLE_PROJECT = "openvpn-427715"

FILE_MODE = 0o600
DIRECTORY_MODE = 0o700


class GoogleOidcCredentials:
    """
    Google's external-account credential configuration for a GitHub Actions job, as a file.

    :param str workload_identity_provider: Full resource name of the workload identity provider,
        ``projects/<number>/locations/global/workloadIdentityPools/<pool>/providers/<provider>``
    :param str service_account: Email of the service account to impersonate
    :param str request_url: The job's ``ACTIONS_ID_TOKEN_REQUEST_URL``
    :param str request_token: The job's ``ACTIONS_ID_TOKEN_REQUEST_TOKEN``
    :param str parent: Directory to create the file's directory in; the system's temporary directory when None
    """

    def __init__(
        self,
        workload_identity_provider: str,
        service_account: str,
        request_url: str,
        request_token: str,
        parent: Optional[str] = None,
    ):
        self._workload_identity_provider = workload_identity_provider
        self._service_account = service_account
        self._request_url = request_url
        self._request_token = request_token
        self._parent = parent
        self._directory: Optional[str] = None

    # --- Public properties ---

    @property
    def configuration(self) -> Dict:
        """
        The credential configuration, field for field as infrahouse/workflows' step writes it.

        :return: The configuration, which includes the request token
        :rtype: dict
        """
        provider = self._workload_identity_provider
        request_url = urlsplit(self._request_url)
        query = parse_qsl(request_url.query, keep_blank_values=True)
        query = [(key, value) for key, value in query if key != "audience"]
        query.append(("audience", f"https://iam.googleapis.com/{provider}"))
        return {
            "type": "external_account",
            "audience": f"//iam.googleapis.com/{provider}",
            "subject_token_type": "urn:ietf:params:oauth:token-type:jwt",
            "token_url": "https://sts.googleapis.com/v1/token",
            "credential_source": {
                "url": urlunsplit(request_url._replace(query=urlencode(query))),
                "headers": {"Authorization": f"Bearer {self._request_token}"},
                "format": {"type": "json", "subject_token_field_name": "value"},
            },
            "service_account_impersonation_url": (
                "https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/"
                f"{self._service_account}:generateAccessToken"
            ),
        }

    @property
    def path(self) -> str:
        """
        Where the file is.

        :return: The file's path
        :rtype: str
        :raise RuntimeError: If the file isn't written
        """
        if self._directory is None:
            raise RuntimeError("The credential configuration isn't written")
        return os.path.join(self._directory, "credentials.json")

    # --- Public methods ---

    @classmethod
    def from_environment(
        cls, environ: Mapping[str, str]
    ) -> Optional["GoogleOidcCredentials"]:
        """
        The credentials for this job, if the tests must build them.

        :param environ: The process's environment
        :return: Credentials for this repository's provider and service account in a GitHub Actions job with an OIDC
            token; None on a workstation (no OIDC variables), where Application Default Credentials apply, or when
            ``GOOGLE_APPLICATION_CREDENTIALS`` is already set
        :rtype: GoogleOidcCredentials
        """
        request_url = environ.get("ACTIONS_ID_TOKEN_REQUEST_URL")
        request_token = environ.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN")
        if (
            not request_url
            or not request_token
            or environ.get("GOOGLE_APPLICATION_CREDENTIALS")
        ):
            return None
        return cls(
            WORKLOAD_IDENTITY_PROVIDER,
            SERVICE_ACCOUNT,
            request_url,
            request_token,
            parent=environ.get("RUNNER_TEMP") or None,
        )

    def remove(self) -> None:
        """
        Remove the file and its directory.

        :raise RuntimeError: If either is still there afterwards
        """
        path = self.path
        directory = self._directory
        if os.path.lexists(path):
            os.remove(path)
        os.rmdir(directory)
        if os.path.lexists(path) or os.path.lexists(directory):
            raise RuntimeError(f"{directory} is still there")
        self._directory = None
        LOG.info(
            "Removed Google's credential configuration, %s, and its directory", path
        )

    def write(self) -> str:
        """
        Write the configuration to a new file, mode 0600, in a new directory, mode 0700.

        :return: The file's path
        :rtype: str
        :raise RuntimeError: If the file is written already, or the modes aren't as expected
        """
        if self._directory is not None:
            raise RuntimeError(
                f"The credential configuration is written already: {self.path}"
            )
        # mkdtemp creates a new directory, never one that is already there, readable only by this user.
        self._directory = tempfile.mkdtemp(
            prefix="openvpn-google-credentials-", dir=self._parent
        )
        self._create(self.path, json.dumps(self.configuration, indent=2) + "\n")
        directory_mode = stat.S_IMODE(os.lstat(self._directory).st_mode)
        file_mode = stat.S_IMODE(os.lstat(self.path).st_mode)
        if directory_mode != DIRECTORY_MODE or file_mode != FILE_MODE:
            self.remove()
            raise RuntimeError(
                f"Expected a {DIRECTORY_MODE:o} directory and a {FILE_MODE:o} file, "
                f"got {directory_mode:o} and {file_mode:o}"
            )
        LOG.info(
            "Wrote Google's credential configuration for %s, through %s, to %s (file %o, directory %o)",
            self._service_account,
            self._workload_identity_provider,
            self.path,
            file_mode,
            directory_mode,
        )
        return self.path

    # --- Private methods ---

    @staticmethod
    def _create(path: str, content: str) -> None:
        """
        Write content to a new file, mode 0600: never one that is already there, or a link.

        :param str path: The file's path
        :param str content: What to write
        :raise FileExistsError: If anything, a link included, is at the path
        """
        descriptor = os.open(
            path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, FILE_MODE
        )
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            os.fchmod(file.fileno(), FILE_MODE)
            file.write(content)
