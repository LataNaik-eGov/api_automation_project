"""Beneficiary ID generation service (beneficiary-idgen): the ID pool.

Endpoints, under SERVICE_BENEFICIARY_IDGEN (default /beneficiary-idgen/id/id_pool):
    _generate  fill the pool with new beneficiary IDs (admin action)
    _dispatch  hand a batch of IDs from the pool to one device
    _update    change the status of dispatched IDs (e.g. to ASSIGNED)

Each device may hold at most TotalLimit IDs. Every dispatch response reports
TotalCount (IDs the device holds now) and FetchLimit (how many more it may
fetch), so TotalCount + FetchLimit == TotalLimit.

Access to _generate and _update depends on the user's roles in access control.
When the configured user is not authorised (401), those tests are skipped
rather than failed, so the suite reports an environment gap, not a bug.
"""

import copy
import json
import uuid

import pytest

from utils.api_client import APIClient
from utils.auth import get_auth_token
from utils.config import SERVICE_BENEFICIARY_IDGEN, invalidTenantId, tenantId
from utils.data_loader import load_payload
from utils.request_info import get_request_info
from utils.search_helpers import poll_until_found

SERVICE = "beneficiary-idgen"
GENERATE = f"{SERVICE_BENEFICIARY_IDGEN}/_generate"
DISPATCH = f"{SERVICE_BENEFICIARY_IDGEN}/_dispatch"
UPDATE = f"{SERVICE_BENEFICIARY_IDGEN}/_update"

# Kept small: every dispatched ID leaves the shared pool for good.
DISPATCH_COUNT = 2
GENERATE_COUNT = 10


# --- Helpers ---

def new_device_uuid():
    """A device id no earlier run has used, so its limits start from zero."""
    return f"AUTOTEST-{uuid.uuid4().hex[:12]}"


def skip_if_not_authorised(response, action):
    if response.status_code == 401:
        pytest.skip(
            f"{action} not authorised for the configured user's roles in this "
            f"environment (401): {response.text[:200]}"
        )


def dispatch_ids(token, client, count=DISPATCH_COUNT, device_uuid=None, tenant_id=None,
                 with_request_info=True):
    payload = load_payload(SERVICE, "dispatch_id_pool.json")
    request = payload["IdDispatchRequest"]
    request["tenantId"] = tenant_id or tenantId
    request["count"] = count
    request["deviceUuid"] = device_uuid or new_device_uuid()
    request["deviceInfo"] = json.dumps({"device": "api-automation", "source": "pytest"})
    if with_request_info:
        payload["RequestInfo"] = get_request_info(token)
    return client.post(DISPATCH, payload)


def generate_ids(token, client, total_count=GENERATE_COUNT, tenant_id=None):
    payload = load_payload(SERVICE, "generate_id_pool.json")
    payload["BatchRequestList"][0]["tenantId"] = tenant_id or tenantId
    payload["BatchRequestList"][0]["totalCount"] = total_count
    payload["RequestInfo"] = get_request_info(token)
    return client.post(GENERATE, payload)


def update_id_status(token, client, id_record, new_status):
    """Send one dispatched record back with a new status."""
    payload = load_payload(SERVICE, "update_id_pool.json")
    record = copy.deepcopy(id_record)
    record["status"] = new_status
    payload["IdRecords"] = [record]
    payload["RequestInfo"] = get_request_info(token)
    return client.post(UPDATE, payload)


def fetch_allocated_ids(token, client, device_uuid):
    """IDs the device already holds, with their current status.

    _dispatch with fetchAllocatedIds returns the device's existing allocation
    instead of handing out new IDs. It is the only read-back the service offers.
    """
    payload = load_payload(SERVICE, "dispatch_id_pool.json")
    request = payload["IdDispatchRequest"]
    request["tenantId"] = tenantId
    request["count"] = 1
    request["deviceUuid"] = device_uuid
    request["deviceInfo"] = json.dumps({"device": "api-automation", "source": "pytest"})
    request["fetchAllocatedIds"] = True
    payload["RequestInfo"] = get_request_info(token)
    response = client.post(DISPATCH, payload)
    assert response.status_code == 200, f"Fetch allocated IDs failed: {response.status_code} {response.text}"
    return response.json().get("UniqueBeneficiaryIds", [])


def dispatched_records(response):
    assert response.status_code == 200, f"Dispatch failed: {response.status_code} {response.text}"
    body = response.json()
    assert not body.get("Errors"), f"Dispatch returned errors: {body.get('Errors')}"
    return body.get("UniqueBeneficiaryIds", [])


# --- Positive tests ---

@pytest.mark.positive
def test_dispatch_ids():
    token = get_auth_token("user")
    client = APIClient(token=token)

    response = dispatch_ids(token, client)
    records = dispatched_records(response)

    assert len(records) == DISPATCH_COUNT, f"Expected {DISPATCH_COUNT} IDs, got {len(records)}"
    ids = [r["id"] for r in records]
    assert all(ids), f"Dispatched record without an id: {records}"
    assert len(set(ids)) == len(ids), f"Duplicate IDs in one dispatch: {ids}"
    for record in records:
        assert record["status"] == "DISPATCHED", f"Unexpected status: {record}"
        assert record["tenantId"] == tenantId, f"Unexpected tenant: {record}"
    print(f"Dispatched {len(ids)} beneficiary IDs: {ids}")

    with open("output/ids.txt", "a") as f:
        f.write("\n--- Beneficiary IDGen details ---\n")
        f.write(f"Beneficiary IDs: {', '.join(ids)}\n")


@pytest.mark.positive
def test_dispatch_reports_device_limits():
    token = get_auth_token("user")
    client = APIClient(token=token)

    body = dispatch_ids(token, client).json()
    dispatched_records_count = len(body.get("UniqueBeneficiaryIds", []))

    assert body.get("TotalCount") == dispatched_records_count, (
        f"A new device should hold only this dispatch: {body.get('TotalCount')}"
    )
    assert body["TotalCount"] + body["FetchLimit"] == body["TotalLimit"], (
        f"TotalCount + FetchLimit != TotalLimit: {body.get('TotalCount')}, "
        f"{body.get('FetchLimit')}, {body.get('TotalLimit')}"
    )
    print(f"Device limits: TotalCount={body['TotalCount']}, FetchLimit={body['FetchLimit']}, "
          f"TotalLimit={body['TotalLimit']}")


@pytest.mark.positive
def test_dispatch_to_different_devices_gives_different_ids():
    token = get_auth_token("user")
    client = APIClient(token=token)

    first = {r["id"] for r in dispatched_records(dispatch_ids(token, client))}
    second = {r["id"] for r in dispatched_records(dispatch_ids(token, client))}

    assert not first & second, f"Same IDs dispatched to two devices: {first & second}"
    print(f"Two devices received distinct IDs: {sorted(first)} / {sorted(second)}")


@pytest.mark.positive
def test_generate_id_pool():
    token = get_auth_token("user")
    client = APIClient(token=token)

    response = generate_ids(token, client)
    skip_if_not_authorised(response, "ID pool generate")

    assert response.status_code in [200, 202], f"Generate failed: {response.status_code} {response.text}"
    assert not response.json().get("Errors"), f"Generate returned errors: {response.text}"
    print(f"Requested {GENERATE_COUNT} new IDs for tenant {tenantId}: {response.text[:300]}")


@pytest.mark.positive
def test_update_id_status_to_assigned():
    """_update is asynchronous: it answers 202 with only a ResponseInfo, so the
    new status is read back through the device's allocated IDs."""
    token = get_auth_token("user")
    client = APIClient(token=token)

    device_uuid = new_device_uuid()
    record = dispatched_records(dispatch_ids(token, client, count=1, device_uuid=device_uuid))[0]
    response = update_id_status(token, client, record, "ASSIGNED")
    skip_if_not_authorised(response, "ID pool update")

    assert response.status_code in [200, 202], f"Update failed: {response.status_code} {response.text}"
    assert not response.json().get("Errors"), f"Update returned errors: {response.text}"

    assigned = poll_until_found(
        lambda: [
            r for r in fetch_allocated_ids(token, client, device_uuid)
            if r.get("id") == record["id"] and r.get("status") == "ASSIGNED"
        ]
    )
    assert assigned, (
        f"ID {record['id']} not ASSIGNED after update; device holds "
        f"{[(r.get('id'), r.get('status')) for r in fetch_allocated_ids(token, client, device_uuid)]}"
    )
    print(f"ID {record['id']} moved from DISPATCHED to ASSIGNED")


# --- Negative tests ---

@pytest.mark.negative
def test_dispatch_with_negative_count():
    token = get_auth_token("user")
    client = APIClient(token=token)

    response = dispatch_ids(token, client, count=-1)

    assert response.status_code == 400, f"Expected 400, got {response.status_code}: {response.text}"
    assert "count" in response.text, f"Error does not name the count field: {response.text}"
    print("Dispatch with count -1 rejected with 400")


@pytest.mark.negative
def test_dispatch_with_zero_count():
    """The service answers HTTP 200 with status FAILED and an Errors list."""
    token = get_auth_token("user")
    client = APIClient(token=token)

    response = dispatch_ids(token, client, count=0)
    body = response.json()

    assert response.status_code in [200, 400], f"Unexpected status {response.status_code}: {response.text}"
    assert body.get("Errors"), f"Expected an error for count 0: {response.text}"
    assert not body.get("UniqueBeneficiaryIds"), f"IDs dispatched for count 0: {response.text}"
    print(f"Dispatch with count 0 rejected: {body['Errors'][0].get('message')}")


@pytest.mark.negative
def test_dispatch_with_invalid_tenant_id():
    token = get_auth_token("user")
    client = APIClient(token=token)

    response = dispatch_ids(token, client, tenant_id=invalidTenantId)

    assert response.status_code == 401, f"Expected 401, got {response.status_code}: {response.text}"
    print(f"Dispatch for tenant '{invalidTenantId}' rejected with 401")


@pytest.mark.negative
def test_dispatch_without_request_info():
    token = get_auth_token("user")
    client = APIClient(token=token)

    response = dispatch_ids(token, client, with_request_info=False)

    assert response.status_code == 401, f"Expected 401, got {response.status_code}: {response.text}"
    print("Dispatch without RequestInfo rejected with 401")
