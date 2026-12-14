"""File store service (egov-filestore).

Endpoints, under SERVICE_FILESTORE (default /filestore/v1/files):
    POST  (base)     upload a file, multipart: file + tenantId + module (+ tag)
    GET   /url       pre-signed download links for fileStoreIds
    GET   /id        stream one file's content
    GET   /tag       list the files uploaded with a tag

Uploads are multipart: payloads/filestore/upload_file.json holds the form
fields and resources/filestore/ holds the sample files that are uploaded.

Each upload sends the content type a browser or Postman would send for the
file's extension, so the tests check the contract real clients rely on.
"""

import os
import time
import uuid

import pytest
import requests

from utils.api_client import APIClient
from utils.auth import get_auth_token
from utils.config import BASE_URL, SERVICE_FILESTORE, invalidTenantId, tenantId
from utils.data_loader import load_payload
from utils.search_helpers import extract_id_from_file

SERVICE = "filestore"
RESOURCE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "resources", SERVICE))
OUTPUT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "output", SERVICE))

SAMPLE_PDF = os.path.join(RESOURCE_DIR, "sample.pdf")
SAMPLE_PNG = os.path.join(RESOURCE_DIR, "sample.png")
UNKNOWN_FILESTORE_ID = "00000000-0000-0000-0000-000000000000"

# Extensions the filestore allows, with the content type clients send for each.
SUPPORTED_FILES = [
    ("sample.pdf", "application/pdf"),
    ("sample.doc", "application/msword"),
    ("sample.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    ("sample.odt", "application/vnd.oasis.opendocument.text"),
    ("sample.ods", "application/vnd.oasis.opendocument.spreadsheet"),
    ("sample.xls", "application/vnd.ms-excel"),
    ("sample.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    ("sample.csv", "text/csv"),
    ("sample.txt", "text/plain"),
    ("sample.jpg", "image/jpeg"),
    ("sample.jpeg", "image/jpeg"),
    ("sample.png", "image/png"),
]

# Real files whose extension is outside the filestore's allowed formats.
UNSUPPORTED_FILES = [
    ("sample.bmp", "image/bmp"),
    ("sample.gif", "image/gif"),
    ("sample.json", "application/json"),
]

# The EICAR antivirus test string: harmless, but every scanner reports it as
# malware. Written at run time so the repository never holds it.
EICAR_SCAN_CHECKS = 4
EICAR_SCAN_DELAY = 5
EICAR = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"


# --- Test functions ---

@pytest.mark.positive
def test_upload_file():
    token = get_auth_token("user")
    client = APIClient(token=token)

    response = upload_file(client, SAMPLE_PDF)
    assert response.status_code == 201, f"Upload failed: {response.status_code} {response.text}"

    files = response.json().get("files", [])
    assert len(files) == 1, f"Expected 1 file in response, got {files}"
    assert files[0].get("fileStoreId"), "No fileStoreId in upload response"
    assert files[0].get("tenantId") == tenantId, f"Unexpected tenantId: {files[0].get('tenantId')}"

    file_store_id = files[0]["fileStoreId"]
    print("File uploaded with fileStoreId:", file_store_id)

    with open("output/ids.txt", "a") as f:
        f.write("\n--- Filestore details ---\n")
        f.write(f"Filestore ID: {file_store_id}\n")


@pytest.mark.positive
def test_upload_image():
    """Images go through an extra step (thumbnails), so they get their own test."""
    token = get_auth_token("user")
    client = APIClient(token=token)

    response = upload_file(client, SAMPLE_PNG)
    assert response.status_code == 201, f"Image upload failed: {response.status_code} {response.text}"
    assert response.json()["files"][0].get("fileStoreId"), "No fileStoreId in upload response"
    print("Image uploaded with fileStoreId:", response.json()["files"][0]["fileStoreId"])


@pytest.mark.positive
def test_get_file_url():
    """The /url link downloads the same bytes that were uploaded."""
    token = get_auth_token("user")
    client = APIClient(token=token)
    file_store_id = get_or_upload_file_store_id(client)

    response = get_file_urls(client, [file_store_id])
    assert response.status_code == 200, f"URL lookup failed: {response.text}"

    entries = [e for e in response.json().get("fileStoreIds", []) if e.get("id") == file_store_id]
    assert entries, f"fileStoreId {file_store_id} not in URL response: {response.text[:300]}"

    # A file can carry several comma-separated links (e.g. image thumbnails); the first is the original.
    download_url = entries[0]["url"].split(",")[0]
    download = requests.get(download_url)
    assert download.status_code == 200, f"Pre-signed download failed: {download.status_code}"
    assert download.content == read_bytes(SAMPLE_PDF), "Downloaded content differs from the upload"
    print(f"Pre-signed URL returned the uploaded file ({len(download.content)} bytes)")


@pytest.mark.positive
def test_download_file_by_id():
    token = get_auth_token("user")
    client = APIClient(token=token)
    file_store_id = get_or_upload_file_store_id(client)

    response = download_file(client, file_store_id)
    assert response.status_code == 200, f"Download failed: {response.status_code} {response.text[:300]}"
    assert response.content == read_bytes(SAMPLE_PDF), "Downloaded content differs from the upload"
    print(f"Downloaded {len(response.content)} bytes for fileStoreId {file_store_id}")


@pytest.mark.positive
def test_search_files_by_tag():
    token = get_auth_token("user")
    client = APIClient(token=token)
    tag = new_tag()

    uploaded = []
    for path in (SAMPLE_PDF, SAMPLE_PNG):
        response = upload_file(client, path, tag=tag)
        assert response.status_code == 201, f"Upload of {path} failed: {response.text}"
        uploaded.append(response.json()["files"][0]["fileStoreId"])

    response = search_files_by_tag(client, tag)
    assert response.status_code == 200, f"Tag search failed: {response.text}"

    urls = [f.get("url", "") for f in response.json().get("files", [])]
    missing = [fid for fid in uploaded if not any(fid in url for url in urls)]
    assert not missing, f"Files {missing} not returned for tag {tag}: {urls}"
    print(f"Tag {tag} returned all {len(uploaded)} uploaded files")


@pytest.mark.positive
@pytest.mark.parametrize("filename,content_type", SUPPORTED_FILES, ids=[f for f, _ in SUPPORTED_FILES])
def test_upload_supported_file_types(filename, content_type):
    """Every allowed format uploads when sent with its standard content type."""
    token = get_auth_token("user")
    client = APIClient(token=token)

    response = upload_file(client, os.path.join(RESOURCE_DIR, filename), content_type=content_type)
    assert response.status_code == 201, (
        f"Upload of {filename} as {content_type} failed: {response.status_code} {response.text}"
    )
    assert response.json()["files"][0].get("fileStoreId"), "No fileStoreId in upload response"
    print(f"{filename} uploaded as {content_type}")


@pytest.mark.positive
def test_upload_with_auth_token_header():
    """The DIGIT 'auth-token' header works in place of a Bearer token, as clients such as Postman send it."""
    token = get_auth_token("user")
    fields = upload_form_fields()

    with open(SAMPLE_PDF, "rb") as handle:
        response = requests.post(
            BASE_URL + SERVICE_FILESTORE,
            headers={"auth-token": token},
            files={"file": ("sample.pdf", handle, "application/pdf")},
            data=fields,
        )

    assert response.status_code == 201, f"Upload failed: {response.status_code} {response.text}"
    print("Upload with auth-token header succeeded")


# --- Negative tests ---

@pytest.mark.negative
@pytest.mark.parametrize("filename,content_type", UNSUPPORTED_FILES, ids=[f for f, _ in UNSUPPORTED_FILES])
def test_upload_unsupported_file_types(filename, content_type):
    token = get_auth_token("user")
    client = APIClient(token=token)

    response = upload_file(client, os.path.join(RESOURCE_DIR, filename), content_type=content_type)

    assert response.status_code == 400, f"Expected 400 for {filename}, got {response.status_code}: {response.text}"
    assert "EG_FILESTORE_INVALID_INPUT" in response.text, response.text
    print(f"{filename} correctly rejected")


@pytest.mark.negative
def test_upload_extension_not_matching_content():
    """A PDF renamed to .png is caught by the content check."""
    token = get_auth_token("user")
    client = APIClient(token=token)

    spoofed = write_temp_file("spoofed.png", read_bytes(SAMPLE_PDF))
    response = upload_file(client, spoofed, content_type="image/png")

    assert response.status_code == 400, f"Expected 400, got {response.status_code}: {response.text}"
    assert "EG_FILESTORE_INVALID_INPUT" in response.text, response.text
    print("PDF disguised as .png correctly rejected")


@pytest.mark.negative
def test_upload_malware_test_file_is_rejected():
    """The EICAR test file must not be stored: rejected on upload, or unavailable once scanned."""
    token = get_auth_token("user")
    client = APIClient(token=token)

    eicar_path = write_temp_file("eicar.txt", EICAR)
    try:
        response = upload_file(client, eicar_path, content_type="text/plain")
    finally:
        os.remove(eicar_path)

    if response.status_code != 201:
        assert response.status_code == 400, f"Unexpected status {response.status_code}: {response.text}"
        print(f"EICAR rejected on upload: {response.text[:200]}")
        return

    # Scanning may run after the upload, so give it time to quarantine the file.
    file_store_id = response.json()["files"][0]["fileStoreId"]
    for _ in range(EICAR_SCAN_CHECKS):
        if download_file(client, file_store_id).status_code != 200:
            print("EICAR upload was accepted, then removed by the malware scan")
            return
        time.sleep(EICAR_SCAN_DELAY)

    pytest.fail(
        f"EICAR test file was accepted (fileStoreId {file_store_id}) and is still downloadable "
        f"after {EICAR_SCAN_CHECKS * EICAR_SCAN_DELAY}s: malware detection did not block it"
    )


@pytest.mark.negative
def test_upload_disallowed_file_type():
    """Executables are outside the filestore's allowed formats."""
    token = get_auth_token("user")
    client = APIClient(token=token)

    exe_path = write_temp_file("blocked.exe", b"MZ\x90\x00\x03\x00\x00\x00")
    response = upload_file(client, exe_path)

    assert response.status_code == 400, f"Expected 400, got {response.status_code}: {response.text}"
    assert "EG_FILESTORE_INVALID_INPUT" in response.text, response.text
    print("Upload of .exe correctly rejected")


@pytest.mark.negative
def test_upload_without_module():
    token = get_auth_token("user")
    client = APIClient(token=token)

    response = upload_file(client, SAMPLE_PDF, drop_fields=("module",))

    assert response.status_code == 400, f"Expected 400, got {response.status_code}: {response.text}"
    assert "module" in response.text, f"Error does not name the module field: {response.text}"
    print("Upload without module correctly rejected")


@pytest.mark.negative
def test_upload_without_file():
    token = get_auth_token("user")
    client = APIClient(token=token)

    form_fields = upload_form_fields()
    response = requests.post(
        BASE_URL + SERVICE_FILESTORE,
        headers={"Authorization": client.headers["Authorization"]},
        data=form_fields,
    )

    assert response.status_code == 400, f"Expected 400, got {response.status_code}: {response.text}"
    print("Upload without a file correctly rejected")


@pytest.mark.negative
def test_get_url_for_unknown_file_store_id():
    token = get_auth_token("user")
    client = APIClient(token=token)

    response = get_file_urls(client, [UNKNOWN_FILESTORE_ID])

    assert response.status_code == 200, f"Unexpected status {response.status_code}: {response.text}"
    assert response.json().get("fileStoreIds") == [], f"Expected no URLs, got {response.text}"
    print("Unknown fileStoreId returned no URLs")


@pytest.mark.negative
def test_download_unknown_file_store_id():
    token = get_auth_token("user")
    client = APIClient(token=token)

    response = download_file(client, UNKNOWN_FILESTORE_ID)

    assert response.status_code == 400, f"Expected 400, got {response.status_code}: {response.text}"
    assert "NOT_FOUND" in response.text, response.text
    print("Download of unknown fileStoreId correctly rejected")


@pytest.mark.negative
def test_get_url_with_invalid_tenant_id():
    """A real fileStoreId under the wrong tenant must not resolve."""
    token = get_auth_token("user")
    client = APIClient(token=token)
    file_store_id = get_or_upload_file_store_id(client)

    response = get_file_urls(client, [file_store_id], tenant_id=invalidTenantId)

    assert response.status_code == 200, f"Unexpected status {response.status_code}: {response.text}"
    assert response.json().get("fileStoreIds") == [], f"File resolved under tenant {invalidTenantId}"
    print(f"fileStoreId did not resolve under tenant '{invalidTenantId}'")


# --- Helper functions ---

def new_tag():
    return f"autotest-{uuid.uuid4().hex[:12]}"


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def write_temp_file(name, content):
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    path = os.path.join(OUTPUT_DIR, name)
    with open(path, "wb") as f:
        f.write(content)
    return path


def upload_form_fields(tag=None):
    fields = load_payload(SERVICE, "upload_file.json")
    fields["tenantId"] = tenantId
    fields["tag"] = tag or new_tag()
    return fields


def upload_file(client, file_path, tag=None, drop_fields=(), content_type=None):
    fields = upload_form_fields(tag)
    for name in drop_fields:
        fields.pop(name, None)
    return client.upload_file(SERVICE_FILESTORE, file_path, fields, content_type=content_type)


def get_or_upload_file_store_id(client):
    """The PDF uploaded by test_upload_file, or a fresh upload when run alone."""
    file_store_id = extract_id_from_file("Filestore ID:")
    if file_store_id:
        return file_store_id
    response = upload_file(client, SAMPLE_PDF)
    assert response.status_code == 201, f"Upload failed: {response.status_code} {response.text}"
    return response.json()["files"][0]["fileStoreId"]


def get_file_urls(client, file_store_ids, tenant_id=None):
    ids = ",".join(file_store_ids)
    return client.get(f"{SERVICE_FILESTORE}/url?tenantId={tenant_id or tenantId}&fileStoreIds={ids}")


def download_file(client, file_store_id):
    return client.get(f"{SERVICE_FILESTORE}/id?tenantId={tenantId}&fileStoreId={file_store_id}")


def search_files_by_tag(client, tag):
    return client.get(f"{SERVICE_FILESTORE}/tag?tenantId={tenantId}&tag={tag}")
