"""GitHub REST client. Credentials are ephemeral and never logged or persisted."""

import time
from urllib.parse import quote, urlencode

import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from pydantic import BaseModel, Field, ValidationError

from app.config import GitHubSettings
from app.github.schemas import RepositoryResponse


class GitHubError(Exception):
    def __init__(self, status_code: int, detail: str, health: str = "unavailable"):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.health = health


class GitHubUser(BaseModel):
    id: int = Field(gt=0, le=9223372036854775807, strict=True)
    login: str = Field(min_length=1, max_length=255)


class InstallationAccount(GitHubUser):
    type: str = Field(min_length=1, max_length=50)


class Installation(BaseModel):
    id: int = Field(gt=0, le=9223372036854775807, strict=True)
    app_id: int = Field(gt=0, strict=True)
    account: InstallationAccount
    suspended_at: str | None = None


class GitHubService:
    API_URL = "https://api.github.com"

    def __init__(self, settings: GitHubSettings, transport: httpx.BaseTransport | None = None):
        self.settings = settings
        self.transport = transport
        try:
            self._key = serialization.load_pem_private_key(settings.private_key.encode(), password=None)
            if not isinstance(self._key, rsa.RSAPrivateKey):
                raise ValueError()
        except (ValueError, TypeError):
            raise GitHubError(503, "GitHub App credentials are not configured", "invalid_credentials") from None

    def app_jwt(self) -> str:
        now = int(time.time())
        return jwt.encode({"iat": now - 60, "exp": now + 540, "iss": str(self.settings.app_id)},
                          self._key, algorithm="RS256")

    def _request(self, method: str, path: str, token: str | None = None,
                 *, oauth: bool = False, **kwargs) -> dict:
        headers = {"Accept": "application/json" if oauth else "application/vnd.github+json",
                   "X-GitHub-Api-Version": "2026-03-10"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        url = "https://github.com/login/oauth/access_token" if oauth else self.API_URL + path
        try:
            with httpx.Client(timeout=self.settings.timeout_seconds, follow_redirects=False,
                              transport=self.transport) as client:
                response = client.request(method, url, headers=headers, **kwargs)
        except httpx.RequestError:
            raise GitHubError(503, "GitHub API is unavailable") from None
        if response.status_code == 404:
            raise GitHubError(404, "GitHub installation or resource no longer exists", "disconnected")
        if response.status_code == 401:
            raise GitHubError(502, "GitHub rejected the credentials", "invalid_credentials")
        if response.status_code == 403:
            if (response.headers.get("x-ratelimit-remaining") == "0"
                    or "retry-after" in response.headers):
                raise GitHubError(503, "GitHub API rate limit reached")
            raise GitHubError(403, "Insufficient GitHub permissions", "forbidden")
        if response.status_code in {400, 422}:
            raise GitHubError(400, "Invalid GitHub installation or authorization information")
        if not 200 <= response.status_code < 300:
            raise GitHubError(503, "GitHub API is unavailable")
        try:
            data = response.json()
            if not isinstance(data, dict):
                raise ValueError()
            return data
        except ValueError:
            raise GitHubError(502, "Invalid response from GitHub") from None

    def authorization_urls(self, state: str) -> tuple[str, str]:
        if not self.settings.client_id or not self.settings.client_secret:
            raise GitHubError(503, "GitHub user authorization is not configured")
        app = self._request("GET", "/app", self.app_jwt())
        slug = app.get("slug")
        if not isinstance(slug, str) or not slug:
            raise GitHubError(502, "Invalid response from GitHub")
        params = {"client_id": self.settings.client_id, "state": state}
        if self.settings.callback_url:
            params["redirect_uri"] = self.settings.callback_url
        return ("https://github.com/login/oauth/authorize?" + urlencode(params),
                "https://github.com/apps/" + quote(slug, safe="") + "/installations/new?" + urlencode({"state": state}))

    def get_installation(self, installation_id: int) -> Installation:
        data = self._request("GET", f"/app/installations/{installation_id}", self.app_jwt())
        try:
            installation = Installation.model_validate(data)
        except ValidationError:
            raise GitHubError(502, "Invalid response from GitHub") from None
        if installation.id != installation_id or installation.app_id != self.settings.app_id:
            raise GitHubError(400, "Invalid GitHub installation")
        return installation

    def verify_callback(self, code: str, installation_id: int) -> tuple[GitHubUser, Installation]:
        if not self.settings.client_id or not self.settings.client_secret:
            raise GitHubError(503, "GitHub user authorization is not configured")
        body = {"client_id": self.settings.client_id, "client_secret": self.settings.client_secret, "code": code}
        if self.settings.callback_url:
            body["redirect_uri"] = self.settings.callback_url
        data = self._request("POST", "", oauth=True, json=body)
        if data.get("error"):
            if data["error"] in {"incorrect_client_credentials", "redirect_uri_mismatch"}:
                raise GitHubError(503, "GitHub user authorization is not configured")
            raise GitHubError(400, "Invalid or expired GitHub authorization code")
        token = data.get("access_token")
        if not isinstance(token, str) or not token:
            raise GitHubError(502, "Invalid response from GitHub")
        try:
            user = GitHubUser.model_validate(self._request("GET", "/user", token))
        except ValidationError:
            raise GitHubError(502, "Invalid response from GitHub") from None
        # A public installation ID alone is never proof of authorization.
        page = 1
        while True:
            data = self._request("GET", "/user/installations", token, params={"per_page": 100, "page": page})
            installations = data.get("installations")
            if not isinstance(installations, list):
                raise GitHubError(502, "Invalid response from GitHub")
            if any(isinstance(item, dict) and item.get("id") == installation_id for item in installations):
                break
            if len(installations) < 100:
                raise GitHubError(403, "GitHub installation is not accessible to this user", "forbidden")
            page += 1
            if page > 1000:
                raise GitHubError(502, "GitHub installation list is too large")
        installation = self.get_installation(installation_id)
        account = installation.account
        # Repository collaborators must not gain the installation's organization-wide access.
        if account.type == "User":
            if account.id != user.id:
                raise GitHubError(403, "Only the GitHub account owner can connect this installation", "forbidden")
        elif account.type == "Organization":
            membership = self._request("GET", f"/user/memberships/orgs/{quote(account.login, safe='')}", token)
            if membership.get("role") != "admin" or membership.get("state") != "active":
                raise GitHubError(403, "Only an organization admin can connect this installation", "forbidden")
        else:
            raise GitHubError(400, "Unsupported GitHub installation account type")
        if installation.suspended_at is not None:
            raise GitHubError(409, "GitHub installation is suspended", "suspended")
        return user, installation

    def installation_token(self, installation_id: int) -> str:
        data = self._request("POST", f"/app/installations/{installation_id}/access_tokens", self.app_jwt(), json={})
        token = data.get("token")
        if not isinstance(token, str) or not token:
            raise GitHubError(502, "Invalid response from GitHub")
        return token

    def repositories(self, installation_id: int, page: int, per_page: int) -> tuple[list[RepositoryResponse], int]:
        for attempt in range(2):
            token = self.installation_token(installation_id)
            try:
                data = self._request("GET", "/installation/repositories", token,
                                     params={"page": page, "per_page": per_page})
                break
            except GitHubError as exc:
                if exc.health != "invalid_credentials" or attempt:
                    raise
        try:
            total = data["total_count"]
            if type(total) is not int or total < 0 or not isinstance(data["repositories"], list):
                raise ValueError()
            repositories = [RepositoryResponse(
                id=item["id"], name=item["name"], full_name=item["full_name"],
                owner_login=item["owner"]["login"], private=item["private"], html_url=item["html_url"],
                default_branch=item.get("default_branch"), description=item.get("description"),
                language=item.get("language"), archived=item["archived"], disabled=item["disabled"],
            ) for item in data["repositories"]]
        except (KeyError, TypeError, ValueError):
            raise GitHubError(502, "Invalid response from GitHub") from None
        return repositories, total
