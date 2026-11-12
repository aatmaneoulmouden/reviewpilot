"""GitHub REST client. Credentials are ephemeral and never logged or persisted."""

import base64
import hashlib
import json
import re
import time
from urllib.parse import quote, urlencode

import httpx
import jwt
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from pydantic import BaseModel, Field, ValidationError

from app.config import GitHubSettings
from app.github.schemas import RepositoryResponse


class GitHubError(Exception):
    def __init__(self, status_code: int, detail: str, health: str = "unavailable", *, retry_after=None):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.health = health
        self.retry_after = retry_after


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


class UserCredentials(BaseModel):
    access_token: str = Field(min_length=1, repr=False)
    refresh_token: str | None = Field(default=None, min_length=1, repr=False)
    expires_in: int | None = Field(default=None, gt=0, le=86400, strict=True)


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
                 *, oauth: bool = False, max_response_bytes: int | None = None,
                 deadline: float | None = None, expect_list: bool = False, **kwargs) -> dict | list:
        if (budget := getattr(self, "request_budget", None)) is not None:
            if budget <= 0:
                raise GitHubError(503, "GitHub request budget reached", "scan_budget")
            self.request_budget = budget - 1
            deadline = min(deadline or self.request_deadline, self.request_deadline)
            max_response_bytes = min(max_response_bytes or 512_000, 512_000)
        headers = {"Accept": "application/json" if oauth else "application/vnd.github+json",
                   "X-GitHub-Api-Version": "2026-03-10"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        url = "https://github.com/login/oauth/access_token" if oauth else self.API_URL + path
        timeout = self.settings.timeout_seconds
        if deadline is not None:
            timeout = min(timeout, deadline - time.monotonic())
            if timeout <= 0:
                raise GitHubError(503, "GitHub context deadline reached", "context_timeout")
        try:
            with httpx.Client(timeout=timeout, follow_redirects=False,
                              transport=self.transport) as client:
                with client.stream(method, url, headers=headers, **kwargs) as response:
                    body = bytearray()
                    for chunk in response.iter_bytes():
                        if deadline is not None and time.monotonic() >= deadline:
                            raise GitHubError(503, "GitHub context deadline reached", "context_timeout")
                        body.extend(chunk)
                        if max_response_bytes is not None and len(body) > max_response_bytes:
                            raise GitHubError(502, "GitHub review context exceeds limits", "context_limit")
        except httpx.RequestError:
            raise GitHubError(503, "GitHub API is unavailable") from None
        if deadline is not None and time.monotonic() >= deadline:
            raise GitHubError(503, "GitHub context deadline reached", "context_timeout")
        if response.status_code == 404:
            raise GitHubError(404, "GitHub installation or resource no longer exists", "disconnected")
        if response.status_code == 401:
            raise GitHubError(502, "GitHub rejected the credentials", "invalid_credentials")
        if (response.status_code == 429 or (response.status_code == 403 and (
                response.headers.get("x-ratelimit-remaining") == "0" or "retry-after" in response.headers))):
            from datetime import datetime, timezone
            candidates = []
            for header, origin in (("retry-after", time.time()), ("x-ratelimit-reset", 0)):
                value = response.headers.get(header, "")
                if re.fullmatch(r"[0-9]{1,10}", value):
                    candidates.append(datetime.fromtimestamp(origin + int(value), timezone.utc))
            raise GitHubError(503, "GitHub API rate limit reached", "rate_limit",
                              retry_after=max(candidates, default=None))
        if response.status_code == 403:
            raise GitHubError(403, "Insufficient GitHub permissions", "forbidden")
        if response.status_code in {400, 422}:
            raise GitHubError(400, "Invalid GitHub installation or authorization information")
        if not 200 <= response.status_code < 300:
            raise GitHubError(503, "GitHub API is unavailable")
        try:
            data = json.loads(body)
            if not isinstance(data, list if expect_list else dict):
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

    def credential_cipher(self) -> Fernet:
        try:
            return Fernet(self.settings.user_token_key.encode())
        except ValueError:
            raise GitHubError(503, "GitHub user authorization is not configured") from None

    def encrypt_credentials(self, credentials: UserCredentials) -> str:
        return self.credential_cipher().encrypt(credentials.model_dump_json().encode()).decode()

    def decrypt_credentials(self, encrypted: str) -> UserCredentials:
        try:
            return UserCredentials.model_validate_json(self.credential_cipher().decrypt(encrypted.encode()))
        except (InvalidToken, ValidationError):
            raise GitHubError(503, "GitHub user authorization is unavailable") from None

    def parse_credentials(self, data: dict) -> UserCredentials:
        try:
            credentials = UserCredentials.model_validate(data)
            if credentials.refresh_token and credentials.expires_in is None:
                raise ValueError()
            return credentials
        except (ValidationError, ValueError):
            raise GitHubError(502, "Invalid response from GitHub") from None

    def refresh_credentials(self, refresh_token: str) -> UserCredentials:
        data = self._request("POST", "", oauth=True, json={
            "client_id": self.settings.client_id, "client_secret": self.settings.client_secret,
            "grant_type": "refresh_token", "refresh_token": refresh_token,
        })
        if data.get("error") in ("bad_refresh_token", "expired_token", "invalid_grant"):
            raise GitHubError(403, "Reconnect GitHub to verify repository access", "disconnected")
        if data.get("error"):
            raise GitHubError(503, "GitHub user authorization is unavailable")
        return self.parse_credentials(data)

    def verify_callback(self, code: str, installation_id: int) -> tuple[GitHubUser, Installation, UserCredentials]:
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
        credentials = self.parse_credentials(data)
        token = credentials.access_token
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
        return user, installation, credentials

    def repositories(self, installation_id: int, page: int, per_page: int,
                     user_token: str) -> tuple[list[RepositoryResponse], int]:
        try:
            data = self._request("GET", f"/user/installations/{installation_id}/repositories", user_token,
                                 params={"page": page, "per_page": per_page})
        except GitHubError as exc:
            if exc.health == "invalid_credentials":
                raise GitHubError(403, "Reconnect GitHub to verify repository access", "disconnected") from None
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

    @staticmethod
    def _review_repository_path(full_name: str) -> str:
        parts = full_name.split("/")
        if len(parts) != 2 or any(part in {"", ".", ".."} for part in parts):
            raise GitHubError(502, "Invalid GitHub repository identity")
        return "/repos/" + "/".join(quote(part, safe="") for part in parts)

    def open_pull_requests(self, token: str, full_name: str, page: int) -> list:
        path = self._review_repository_path(full_name)
        rows = self._request("GET", f"{path}/pulls", token, expect_list=True,
                             max_response_bytes=256_000,
                             params={"state": "open", "sort": "created", "direction": "asc",
                                     "per_page": 10, "page": page})
        if len(rows) > 10:
            raise GitHubError(502, "Invalid pull request page", "invalid_response")
        return rows

    def snapshot_installation_token(self, installation_id: int, repository_id: int) -> str:
        """Mint only the repository-scoped pull-request read grant for webhook ties."""
        data = self._request("POST", f"/app/installations/{installation_id}/access_tokens", self.app_jwt(),
                             json={"repository_ids": [repository_id], "permissions": {"pull_requests": "read"}},
                             max_response_bytes=32_000)
        token = data.get("token")
        if not isinstance(token, str) or not token:
            raise GitHubError(502, "GitHub snapshot authorization is unavailable", "invalid_response")
        return token

    def retry_snapshot(self, token: str, full_name: str, repository_id: int,
                       number: int) -> tuple[str, str]:
        """Verify live PR eligibility and return (head, base) from one response."""
        head, base, _ = self._open_snapshot(token, full_name, repository_id, number)
        return head, base

    def _open_snapshot(self, token, full_name, repository_id, number):
        path = self._review_repository_path(full_name)
        pr = self._request("GET", f"{path}/pulls/{number}", token, max_response_bytes=128_000)
        try:
            if type(pr["number"]) is not int or pr["number"] != number or (
                    type(pr["base"]["repo"]["id"]) is not int or pr["base"]["repo"]["id"] != repository_id):
                raise ValueError()
            if type(pr["merged"]) is not bool or pr["state"] not in ("open", "closed"):
                raise ValueError()
            if pr["merged"] or pr["state"] != "open":
                raise GitHubError(409, "The pull request is closed or merged.", "pr_not_open")
            head, base = pr["head"]["sha"], pr["base"]["sha"]
            if not all(isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{40}", sha)
                       for sha in (head, base)):
                raise ValueError()
        except (KeyError, TypeError, ValueError):
            raise GitHubError(502, "GitHub pull request state is unavailable") from None
        return head, base, pr

    def monitoring_snapshot(self, token, full_name, repository_id, number):
        head, base, pr = self._open_snapshot(token, full_name, repository_id, number)
        ref, count = pr["base"].get("ref"), pr.get("changed_files")
        if not isinstance(ref, str) or not 1 <= len(ref) <= 255:
            raise GitHubError(502, "GitHub target branch is unavailable", "invalid_response")
        return head, base, ref, count if type(count) is int and count >= 0 else None

    def monitoring_files(self, token, full_name, repository_id, number, snapshot):
        count = snapshot[3]
        if count is None:
            raise GitHubError(502, "Changed-file metadata is unavailable", "invalid_response")
        if count > 40:
            raise GitHubError(502, "Changed files exceed review limits", "context_limit")
        path = self._review_repository_path(full_name)
        rows = self._request("GET", f"{path}/pulls/{number}/files", token, expect_list=True,
                             max_response_bytes=512_000, params={"per_page": 40, "page": 1}) if count else []
        if self.monitoring_snapshot(token, full_name, repository_id, number) != snapshot:
            raise GitHubError(409, "GitHub pull request changed", "snapshot_changed")
        if len(rows) != count:
            raise GitHubError(502, "Changed-file metadata is incomplete", "invalid_response")
        return rows

    def review_context(self, token: str, full_name: str, repository_id: int,
                       number: int, commit_sha: str, *, pinned_base: str | None = None,
                       observe_base=None, require_open: bool | None = None) -> tuple[dict, dict]:
        """Retrieve PR metadata and a comparison pinned to full SHAs.

        An obsolete snapshot fails explicitly: base history was not captured by
        older webhook rows, so reviewing a moved PR would guess at its scope.
        """
        from app.reviews.results import ReviewProcessingError

        if (not re.fullmatch(r"[0-9a-f]{40}", commit_sha)
                or len(full_name.split("/")) != 2):
            raise ReviewProcessingError("snapshot")
        if require_open is None:
            require_open = pinned_base is not None
        path = self._review_repository_path(full_name)
        pr_path = f"{path}/pulls/{number}"
        pr = self._request("GET", pr_path, token, max_response_bytes=128_000)
        try:
            base_sha = pr["base"]["sha"]
            if (pr["number"] != number or pr["base"]["repo"]["id"] != repository_id
                    or pr["head"]["sha"] != commit_sha):
                raise ReviewProcessingError("snapshot")
            if not isinstance(base_sha, str) or not re.fullmatch(r"[0-9a-f]{40}", base_sha):
                raise ValueError()
            if ((pinned_base is not None and base_sha != pinned_base) or
                    (require_open and (pr.get("state") != "open" or pr.get("merged") is not False))):
                raise ReviewProcessingError("snapshot")
            count = pr["changed_files"]
            if type(count) is not int or not 1 <= count <= 40:
                raise ReviewProcessingError("context")
            if observe_base is not None:
                observe_base(base_sha)
            comparison = self._request("GET", f"{path}/compare/{base_sha}...{commit_sha}",
                                       token, max_response_bytes=512_000)
            if comparison["base_commit"]["sha"] != base_sha:
                raise ReviewProcessingError("snapshot")
            # Without pagination GitHub returns the most recent commit last,
            # including when the commit list is capped at 250.
            if not comparison["commits"] or comparison["commits"][-1]["sha"] != commit_sha:
                raise ReviewProcessingError("snapshot")
            if len(comparison["files"]) != count:
                raise ReviewProcessingError("context")
            after = self._request("GET", pr_path, token, max_response_bytes=128_000)
            if (after["head"]["sha"] != commit_sha or after["base"]["sha"] != base_sha
                    or after["changed_files"] != count
                    or (require_open and (after.get("state") != "open"
                                                     or after.get("merged") is not False
                                                     or after["number"] != number
                                                     or after["base"]["repo"]["id"] != repository_id))):
                raise ReviewProcessingError("snapshot")
            return pr, comparison
        except (KeyError, TypeError, ValueError, IndexError):
            raise ReviewProcessingError("github") from None

    def snapshot_tree_sha(self, token: str, full_name: str, commit_sha: str, deadline: float) -> str:
        path = self._git_object_path(full_name, "commits", commit_sha)
        data = self._request("GET", path, token, max_response_bytes=128_000, deadline=deadline)
        tree = data.get("tree")
        sha = tree.get("sha") if isinstance(tree, dict) else None
        if data.get("sha") != commit_sha or not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise GitHubError(502, "Invalid GitHub snapshot")
        return sha

    def snapshot_tree(self, token: str, full_name: str, tree_sha: str, deadline: float) -> list[dict]:
        path = self._git_object_path(full_name, "trees", tree_sha)
        data = self._request("GET", path, token, params={"recursive": "1"},
                             max_response_bytes=2_000_000, deadline=deadline)
        entries = data.get("tree")
        if data.get("sha") != tree_sha or type(data.get("truncated")) is not bool or not isinstance(entries, list):
            raise GitHubError(502, "Invalid GitHub snapshot tree")
        if data["truncated"]:
            raise GitHubError(502, "GitHub snapshot tree exceeds limits", "context_limit")
        return entries

    def snapshot_blob(self, token: str, full_name: str, sha: str, size: int, deadline: float) -> bytes:
        path = self._git_object_path(full_name, "blobs", sha)
        data = self._request("GET", path, token, max_response_bytes=2 * size + 2048, deadline=deadline)
        try:
            if data.get("encoding") != "base64" or data.get("sha") != sha or data.get("size") != size:
                raise ValueError()
            body = base64.b64decode(data["content"].replace("\n", ""), validate=True)
            git_hash = hashlib.sha1(f"blob {len(body)}\0".encode() + body, usedforsecurity=False).hexdigest()
            if len(body) != size or git_hash != sha:
                raise ValueError()
            return body
        except (KeyError, ValueError, TypeError, AttributeError):
            raise GitHubError(502, "Invalid GitHub snapshot blob") from None

    @staticmethod
    def _git_object_path(full_name: str, kind: str, sha: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", full_name) or not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise GitHubError(502, "Invalid GitHub snapshot reference")
        if any(part in {".", ".."} for part in full_name.split("/")):
            raise GitHubError(502, "Invalid GitHub repository")
        return f"/repos/{full_name}/git/{kind}/{sha}"
