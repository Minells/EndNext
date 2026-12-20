"""Turn auth profiles into request headers without keeping secrets in evidence."""

import os
import re
from dataclasses import dataclass, field

import httpx

from .planner import AuthProfile, origin_of

TOKEN_TIMEOUT = 5.0
MAX_TOKEN_RESPONSE = 64 * 1024
_BEARER = re.compile(r"[A-Za-z0-9._~+/-]+=*")
# Visible ASCII without separators that would break a header or cookie.
_VALUE = re.compile(r"[\x21\x23-\x2b\x2d-\x3a\x3c-\x5b\x5d-\x7e]+")


@dataclass(frozen=True)
class Credential:
    headers: dict[str, str]
    # Every value sent, so callers can redact it from anything they keep.
    secrets: tuple[str, ...]


@dataclass(frozen=True)
class CredentialProblem:
    reason: str


def required_grant(
    name: str, profile: AuthProfile, target_origin: str
) -> tuple[str, str, str]:
    """The (profile, variable, origin) a user must allow before a secret leaves."""
    if profile.kind == "oauth2_client_credentials":
        assert profile.token_url is not None
        return name, profile.env, origin_of(profile.token_url)
    return name, profile.env, target_origin


@dataclass
class Credentials:
    profiles: dict[str, AuthProfile]
    _tokens: dict[str, Credential | CredentialProblem] = field(default_factory=dict)

    def resolve(self, name: str) -> Credential | CredentialProblem:
        profile = self.profiles[name]
        if profile.kind == "oauth2_client_credentials":
            if name not in self._tokens:
                # One token request per profile and run; a failure is not retried.
                self._tokens[name] = _client_credentials(profile)
            return self._tokens[name]
        value = os.environ.get(profile.env)
        if not value:
            return CredentialProblem("auth_credential_missing")
        if profile.kind == "bearer":
            if len(value) > 4096 or not _BEARER.fullmatch(value):
                return CredentialProblem("auth_credential_invalid")
            return Credential({"Authorization": f"Bearer {value}"}, (value,))
        if len(value) > 4096 or not _VALUE.fullmatch(value):
            return CredentialProblem("auth_credential_invalid")
        assert profile.name is not None
        if profile.kind == "header":
            return Credential({profile.name: value}, (value,))
        return Credential({"Cookie": f"{profile.name}={value}"}, (value,))


def _client_credentials(profile: AuthProfile) -> Credential | CredentialProblem:
    assert profile.token_url is not None and profile.client_id_env is not None
    client_id = os.environ.get(profile.client_id_env)
    secret = os.environ.get(profile.env)
    if not client_id or not secret:
        return CredentialProblem("auth_credential_missing")
    if len(client_id) > 4096 or len(secret) > 4096:
        return CredentialProblem("auth_credential_invalid")
    form = {"grant_type": "client_credentials"}
    if profile.scope is not None:
        form["scope"] = profile.scope
    try:
        with (
            httpx.Client(
                transport=httpx.HTTPTransport(retries=0, verify=True, trust_env=False),
                trust_env=False,
                follow_redirects=False,
                timeout=TOKEN_TIMEOUT,
            ) as client,
            client.stream(
                "POST",
                profile.token_url,
                data=form,
                auth=(client_id, secret),
                headers={"Accept": "application/json"},
            ) as response,
        ):
            body = bytearray()
            for chunk in response.iter_bytes():
                body.extend(chunk)
                if len(body) > MAX_TOKEN_RESPONSE:
                    return CredentialProblem("auth_token_request_failed")
            status = response.status_code
    except httpx.HTTPError:
        return CredentialProblem("auth_token_request_failed")
    if status != 200:
        return CredentialProblem("auth_token_request_failed")
    try:
        payload = httpx.Response(200, content=bytes(body)).json()
    except ValueError:
        return CredentialProblem("auth_token_request_failed")
    token = payload.get("access_token") if isinstance(payload, dict) else None
    token_type = (
        payload.get("token_type", "Bearer") if isinstance(payload, dict) else None
    )
    if (
        not isinstance(token, str)
        or not isinstance(token_type, str)
        or token_type.lower() != "bearer"
        or len(token) > 8192
        or not _BEARER.fullmatch(token)
    ):
        return CredentialProblem("auth_token_request_failed")
    return Credential({"Authorization": f"Bearer {token}"}, (token, secret))
