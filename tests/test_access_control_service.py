"""Access control service: role-based actions.

Endpoint: SERVICE_ACCESS_ACTIONS (default /access/v1/actions/mdms/_get)

Returns the actions a set of roles may use. The workbench calls it right after
sign-in to build the landing page's home cards and side navigation.

Test-case IDs (LOGIN-xx) map to docs/LOGIN_FLOW_TEST_CASES.md.
"""

import pytest

from test_user_service import role_codes_from
from utils.api_client import APIClient
from utils.auth import get_auth_token, get_user_info
from utils.config import SERVICE_ACCESS_ACTIONS, accessActionMaster, tenantId
from utils.data_loader import load_payload
from utils.request_info import get_request_info

SERVICE = "access-control"

# Fields an action can be rendered or routed by. The master mixes API actions
# (url/name) and nav entries (displayName/navigationURL/path); several nav
# entries legitimately have a blank name.
ACTION_HANDLES = ("name", "url", "displayName", "navigationURL", "path")


# --- Test functions ---

@pytest.mark.positive
def test_authorized_actions_returned_for_roles():
    """LOGIN-40: the access service returns the actions behind the home cards."""
    token = get_auth_token("user")
    client = APIClient(token=token)
    roles = role_codes_from(get_user_info("user"))

    response = get_authorized_actions(token, client, roles)
    assert response.status_code == 200, f"Action lookup failed: {response.text}"

    actions = response.json().get("actions", [])
    assert actions, f"No actions for roles {roles} — landing page would be empty"
    print(f"{len(actions)} actions authorised for {len(roles)} roles")


@pytest.mark.positive
def test_authorized_actions_are_well_formed():
    """LOGIN-41: every action carries the fields the shell renders or routes on."""
    token = get_auth_token("user")
    client = APIClient(token=token)
    roles = role_codes_from(get_user_info("user"))

    response = get_authorized_actions(token, client, roles)
    assert response.status_code == 200, f"Action lookup failed: {response.text}"

    malformed = [
        a for a in response.json().get("actions", [])
        if a.get("id") is None
        or not a.get("tenantId")
        or not any(a.get(h) for h in ACTION_HANDLES)
    ]
    assert not malformed, (
        f"{len(malformed)} actions are unusable (need id, tenantId and one of "
        f"{ACTION_HANDLES}), e.g. {malformed[0]}"
    )
    print("All authorised actions are well-formed")


@pytest.mark.negative
def test_authorized_actions_requires_at_least_one_role():
    """LOGIN-42: an empty roleCodes list is rejected rather than defaulted."""
    token = get_auth_token("user")
    client = APIClient(token=token)

    response = get_authorized_actions(token, client, [])

    assert response.status_code == 400, (
        f"Expected 400 for empty roleCodes, got {response.status_code}: {response.text}"
    )
    print("Empty roleCodes correctly rejected")


@pytest.mark.negative
def test_unknown_role_grants_no_actions():
    """LOGIN-43: an unrecognised role grants nothing (fails closed)."""
    token = get_auth_token("user")
    client = APIClient(token=token)

    response = get_authorized_actions(token, client, ["NO_SUCH_ROLE_AUTOMATION"])

    assert response.status_code == 200, f"Unexpected status: {response.status_code}"
    actions = response.json().get("actions") or []
    assert actions == [], f"Unknown role was granted {len(actions)} actions"
    print("Unknown role correctly granted zero actions")


@pytest.mark.negative
def test_unknown_action_master_grants_no_actions():
    """LOGIN-44: an unknown actionMaster does not widen access."""
    token = get_auth_token("user")
    client = APIClient(token=token)
    roles = role_codes_from(get_user_info("user"))

    response = get_authorized_actions(token, client, roles, action_master="no-such-master-automation")

    assert response.status_code in (200, 400), f"Unexpected status: {response.status_code}"
    if response.status_code == 200:
        actions = response.json().get("actions") or []
        assert actions == [], f"Unknown action master returned {len(actions)} actions"
    print(f"Unknown action master handled safely ({response.status_code}); "
          f"{accessActionMaster} is the valid one")


# --- Helper functions ---

def get_authorized_actions(token, client, role_codes, action_master=None):
    """POST the actions lookup for role_codes.

    The server requires RequestInfo.ts to be a number; get_request_info()
    sends 0, which satisfies it.
    """
    payload = load_payload(SERVICE, "get_actions.json")
    payload["RequestInfo"] = get_request_info(token)
    payload["actionMaster"] = action_master or accessActionMaster
    payload["roleCodes"] = role_codes
    payload["tenantId"] = tenantId
    return client.post(SERVICE_ACCESS_ACTIONS, payload)
