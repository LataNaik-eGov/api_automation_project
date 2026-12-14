"""User service (egov-user): sign-in and profile lookup.

Endpoints:
    SERVICE_OAUTH_TOKEN  (default /user/oauth/token)  sign in, form-encoded
    SERVICE_USER_SEARCH  (default /user/_search)      fetch a user profile

These are the user-service calls behind the workbench sign-in page. The rest
of that page's sequence lives with the service that owns each call:
localization bundles and privacy policy in tests/test_localization_service.py,
the tenant master in tests/test_mdms_service.py, and role-based actions in
tests/test_access_control_service.py.

Test-case IDs (LOGIN-xx) map to docs/LOGIN_FLOW_TEST_CASES.md.
"""

import pytest

from utils.api_client import APIClient
from utils.auth import get_auth_token, get_user_info, oauth_token
from utils.config import (
    SERVICE_USER_SEARCH,
    expectedLoginRoles,
    invalidTenantId,
    tenantId,
    userType,
)
from utils.data_loader import load_payload
from utils.request_info import get_request_info

SERVICE = "user"

UNKNOWN_USERNAME = "no-such-user-automation"
WRONG_PASSWORD = "definitely-not-the-password"
FORGED_TOKEN = "00000000-0000-0000-0000-000000000000"


# --- Helpers ---

def search_user(token, client=None, uuids=None, omit_criteria=False):
    """POST /user/_search for the given uuids.

    omit_criteria=True drops the uuid criterion entirely, for the negative test
    that checks an unbounded search is refused.
    """
    client = client or APIClient(token=token)
    payload = load_payload(SERVICE, "search_user.json")
    payload["RequestInfo"] = get_request_info(token)
    payload["tenantId"] = tenantId
    if omit_criteria:
        payload.pop("uuid", None)
    else:
        payload["uuid"] = uuids or []
    return client.post(SERVICE_USER_SEARCH, payload)


def role_codes_from(user_info):
    """Distinct, sorted role codes from a UserRequest/user object."""
    return sorted({r.get("code") for r in (user_info or {}).get("roles", []) if r.get("code")})


def error_description(response):
    try:
        return response.json().get("error_description")
    except ValueError:
        return response.text


# --- Fixtures ---

@pytest.fixture(scope="module")
def login_response():
    """One sign-in shared by the happy-path assertions, so the shared
    environment is not logged into more often than needed."""
    return oauth_token()


@pytest.fixture(scope="module")
def session():
    """Token, user and roles of the configured account."""
    token = get_auth_token(SERVICE)
    user_info = get_user_info(SERVICE)
    return {
        "token": token,
        "client": APIClient(token=token),
        "user_info": user_info,
        "roles": role_codes_from(user_info),
    }


@pytest.fixture(scope="module")
def profile_response(session):
    """The signed-in user's profile, shared by the two profile tests."""
    return search_user(session["token"], session["client"], uuids=[session["user_info"].get("uuid")])


# --- Positive tests: sign-in ---

@pytest.mark.positive
def test_login_returns_access_token(login_response):
    """LOGIN-10: valid credentials mint a bearer token with a refresh token."""
    response = login_response

    assert response.status_code == 200, f"Login failed: {response.text}"
    body = response.json()

    assert body.get("access_token"), "No access_token in login response"
    assert body.get("refresh_token"), "No refresh_token in login response"
    assert body.get("token_type") == "bearer", f"Unexpected token_type: {body.get('token_type')}"
    assert int(body.get("expires_in", 0)) > 0, "Token expires_in is not positive"
    print(f"Login succeeded; token expires in {body['expires_in']}s")


@pytest.mark.positive
def test_login_response_carries_user_context(login_response):
    """LOGIN-11: the response embeds the UserRequest the shell caches."""
    assert login_response.status_code == 200, f"Login failed: {login_response.text}"

    user = login_response.json().get("UserRequest") or {}
    assert user.get("uuid"), "Login response has no user uuid"
    assert user.get("tenantId") == tenantId, (
        f"Logged in against tenant '{user.get('tenantId')}', expected '{tenantId}'"
    )
    assert user.get("type") == userType, (
        f"User type '{user.get('type')}' does not match configured '{userType}'"
    )
    assert user.get("roles"), "Login response carries no roles"
    print(f"Login context: {user.get('userName')} / {user.get('type')} / {user.get('tenantId')}")


@pytest.mark.positive
def test_login_grants_expected_roles(session):
    """LOGIN-12: the account holds the roles listed in EXPECTED_LOGIN_ROLES."""
    if not expectedLoginRoles.strip():
        pytest.skip("EXPECTED_LOGIN_ROLES not configured")

    expected = {r.strip() for r in expectedLoginRoles.split(",") if r.strip()}
    missing = expected - set(session["roles"])

    assert not missing, f"Account is missing required roles: {sorted(missing)}"
    print(f"All {len(expected)} expected roles present")


# --- Positive tests: user search ---

@pytest.mark.positive
def test_user_search_returns_logged_in_profile(session, profile_response):
    """LOGIN-30: /user/_search resolves the signed-in user by uuid."""
    uuid = session["user_info"].get("uuid")
    assert uuid, "No uuid on the authenticated session"

    assert profile_response.status_code == 200, f"User search failed: {profile_response.text}"
    users = profile_response.json().get("user", [])
    assert len(users) == 1, f"Expected exactly 1 user for uuid {uuid}, got {len(users)}"
    assert users[0].get("uuid") == uuid, "User search returned a different user"
    assert users[0].get("tenantId") == tenantId
    print(f"Profile resolved: {users[0].get('userName')} ({users[0].get('name')})")


@pytest.mark.positive
def test_user_search_roles_match_login_response(session, profile_response):
    """LOGIN-31: profile roles agree with the roles minted at login."""
    assert profile_response.status_code == 200, f"User search failed: {profile_response.text}"

    from_search = role_codes_from(profile_response.json()["user"][0])
    from_login = session["roles"]

    assert from_search == from_login, f"Role drift — login: {from_login}, /user/_search: {from_search}"
    print(f"Roles consistent across login and profile: {len(from_login)} roles")


# --- Negative tests: sign-in ---

@pytest.mark.negative
@pytest.mark.parametrize(
    "case,kwargs",
    [
        ("wrong password", {"password": WRONG_PASSWORD}),
        ("unknown username", {"username": UNKNOWN_USERNAME}),
        ("blank password", {"password": ""}),
        ("wrong tenant", {"tenant": invalidTenantId}),
        ("wrong user type", {"user_type": "CITIZEN"}),
    ],
)
def test_login_rejects_invalid_credentials(case, kwargs):
    """LOGIN-20..24: bad credentials are rejected without issuing a token."""
    response = oauth_token(**kwargs)

    assert response.status_code in (400, 401), (
        f"[{case}] expected rejection, got {response.status_code}: {response.text}"
    )
    assert "access_token" not in response.text, f"[{case}] a token was issued despite bad input"
    print(f"[{case}] correctly rejected with {response.status_code}")


@pytest.mark.negative
def test_login_does_not_enumerate_users():
    """LOGIN-25: unknown user and wrong password are indistinguishable."""
    unknown = oauth_token(username=UNKNOWN_USERNAME)
    wrong_pwd = oauth_token(password=WRONG_PASSWORD)

    assert unknown.status_code == wrong_pwd.status_code, (
        f"Status differs: unknown user {unknown.status_code} vs "
        f"wrong password {wrong_pwd.status_code} — user enumeration is possible"
    )
    assert error_description(unknown) == error_description(wrong_pwd), (
        f"Error text differs: '{error_description(unknown)}' vs '{error_description(wrong_pwd)}'"
    )
    print(f"Both rejected identically: {unknown.status_code} / {error_description(unknown)}")


@pytest.mark.negative
def test_login_requires_oauth_client_header():
    """LOGIN-26: the OAuth client Basic header is mandatory."""
    response = oauth_token(auth_header="")

    assert response.status_code == 401, (
        f"Expected 401 without client header, got {response.status_code}: {response.text}"
    )
    print("Login correctly requires the OAuth client header")


@pytest.mark.negative
def test_login_rejects_unsupported_grant_type():
    """LOGIN-27: only the password grant is permitted for this client."""
    response = oauth_token(grant_type="client_credentials")

    assert response.status_code in (400, 401), (
        f"Expected rejection, got {response.status_code}: {response.text}"
    )
    assert "access_token" not in response.text, "A token was issued for an unsupported grant"
    print(f"Unsupported grant type rejected with {response.status_code}")


# --- Negative tests: user search ---

@pytest.mark.negative
def test_user_search_rejects_invalid_token(session):
    """LOGIN-32: a forged auth token cannot read profiles."""
    response = search_user(FORGED_TOKEN, uuids=[session["user_info"].get("uuid")])

    assert response.status_code in (400, 401, 403), (
        f"Expected auth rejection, got {response.status_code}: {response.text}"
    )
    print(f"Forged token correctly rejected with {response.status_code}")


@pytest.mark.negative
def test_user_search_requires_criteria(session):
    """LOGIN-33: an unbounded /user/_search is refused."""
    response = search_user(session["token"], session["client"], omit_criteria=True)

    assert response.status_code == 400, (
        f"Expected 400 for criteria-less search, got {response.status_code}: {response.text}"
    )
    print("Unbounded user search correctly refused")
