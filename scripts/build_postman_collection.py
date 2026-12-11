"""Build "HCM API Collection": a single Postman collection, one folder per service.

Layout:
    HCM API Collection/
        HCM_API_Collection.postman_collection.json
        HCM.postman_environment.json

Request bodies come from payloads/, so the collections stay in step with the
tests. Every body gets a standard RequestInfo carrying {{authToken}}, and every
tenantId field becomes {{tenantId}}. The collection signs in automatically
(collection-level pre-request script), so any request can be sent on its own.

In Postman: Import > Folder > choose "HCM API Collection" (or import the two files).

Usage:
    python scripts/build_postman_collection.py
"""

import json
import os
import re
import shutil
import uuid

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PAYLOADS = os.path.join(ROOT, "payloads")
OUT_DIR = os.path.join(ROOT, "HCM API Collection")

LOGIN_NAME = "Login (OAuth token)"

REQUEST_INFO = {
    "apiId": "hcm",
    "ver": "1.0",
    "ts": 0,
    "action": "",
    "msgId": "postman",
    "authToken": "{{authToken}}",
    "userInfo": {
        "uuid": "{{userUuid}}",
        "tenantId": "{{tenantId}}",
        "type": "{{userType}}",
    },
}

PAGING = "tenantId={{tenantId}}&limit={{limit}}&offset={{offset}}"

# Placeholders left in the payload files by earlier tooling, mapped onto values
# Postman can supply: a fresh GUID per occurrence, or the logged-in user.
PLACEHOLDER_MAP = {
    "uuid": "{{$guid}}", "uuid2": "{{$guid}}", "uuid3": "{{$guid}}", "uuid4": "{{$guid}}",
    "createdBy": "{{userUuid}}", "useruuid": "{{userUuid}}",
}

# Configuration lives in the environment; everything else is a collection variable.
ENVIRONMENT = {
    "baseUrl": "https://your-environment.digit.org",
    "tenantId": "mz",
    "username": "",
    "password": "",
    "userType": "EMPLOYEE",
    "clientAuthHeader": "Basic ZWdvdi11c2VyLWNsaWVudDo=",
    "locale": "en_MZ",
    "limit": "100",
    "offset": "0",
    "hierarchyType": "MICROPLAN",
}
SECRET_KEYS = {"password"}
RUNTIME_KEYS = ("authToken", "tokenExpiresAt", "userUuid")


def _templatise(node):
    """Point every tenantId at {{tenantId}} and map legacy placeholders."""
    if isinstance(node, dict):
        return {
            k: "{{tenantId}}" if k == "tenantId" and (v is None or isinstance(v, str)) else _templatise(v)
            for k, v in node.items()
        }
    if isinstance(node, list):
        return [_templatise(v) for v in node]
    if isinstance(node, str):
        # Never ship a real person's email from a payload file.
        node = re.sub(r"[\w.+-]+@egovernments\.org", "user@example.com", node)
        return re.sub(r"\{\{(\w+)\}\}", lambda m: PLACEHOLDER_MAP.get(m.group(1), m.group(0)), node)
    return node


def payload(rel_path, **overrides):
    with open(os.path.join(PAYLOADS, rel_path)) as f:
        body = json.load(f)
    body.pop("RequestInfo", None)
    body = _templatise(body)
    body.update(overrides)
    return {"RequestInfo": REQUEST_INFO, **body}


def inline(**body):
    return {"RequestInfo": REQUEST_INFO, **body}


def req(name, path, body=None, method="POST", query=None, description=None):
    raw = "{{baseUrl}}" + path + (f"?{query}" if query else "")
    url = {"raw": raw, "host": ["{{baseUrl}}"], "path": path.lstrip("/").split("/")}
    if query:
        url["query"] = [{"key": k, "value": v} for k, v in (p.split("=", 1) for p in query.split("&"))]
    item = {"name": name, "request": {"method": method, "header": [], "url": url}}
    if body is not None:
        item["request"]["header"].append({"key": "Content-Type", "value": "application/json"})
        item["request"]["body"] = {
            "mode": "raw",
            "raw": json.dumps(body, indent=2),
            "options": {"raw": {"language": "json"}},
        }
    if description:
        item["request"]["description"] = description
    return item


def folder(name, items, description=None):
    f = {"name": name, "item": items}
    if description:
        f["description"] = description
    return f


def crud(name, base, payload_dir, stem, bulk=True, delete=True):
    """Standard HCM entity: _create/_search/_update/_delete (+ bulk variants)."""
    p = lambda op, b="": payload(f"{payload_dir}/{op}_{b}{stem}.json")
    items = [
        req(f"Create {name}", f"{base}/_create", p("create")),
        req(f"Search {name}", f"{base}/_search", p("search"), query=PAGING),
        req(f"Update {name}", f"{base}/_update", p("update")),
    ]
    if delete:
        items.append(req(f"Delete {name}", f"{base}/_delete", p("delete")))
    if bulk:
        items += [
            req(f"Bulk Create {name}", f"{base}/bulk/_create", p("create", "bulk_")),
            req(f"Bulk Update {name}", f"{base}/bulk/_update", p("update", "bulk_")),
        ]
        if delete:
            items.append(req(f"Bulk Delete {name}", f"{base}/bulk/_delete", p("delete", "bulk_")))
    return items


# ---------------------------------------------------------------------------
# Auth: auto-login before every request, plus an explicit Login request
# ---------------------------------------------------------------------------

STORE_TOKEN_JS = """
function storeLogin(data) {
  pm.collectionVariables.set('authToken', data.access_token);
  pm.collectionVariables.set('tokenExpiresAt', String(Date.now() + ((data.expires_in || 3600) - 60) * 1000));
  pm.collectionVariables.set('userUuid', (data.UserRequest || {}).uuid || '');
}
""".strip()

AUTO_LOGIN = (STORE_TOKEN_JS + """

// Sign in when there is no token yet or it has expired.
const expiresAt = Number(pm.collectionVariables.get('tokenExpiresAt') || 0);
if (pm.info.requestName !== '""" + LOGIN_NAME + """' &&
    (!pm.collectionVariables.get('authToken') || Date.now() > expiresAt)) {
  pm.sendRequest({
    url: pm.variables.replaceIn('{{baseUrl}}/user/oauth/token'),
    method: 'POST',
    header: [
      { key: 'Authorization', value: pm.variables.get('clientAuthHeader') },
      { key: 'Content-Type', value: 'application/x-www-form-urlencoded' }
    ],
    body: {
      mode: 'urlencoded',
      urlencoded: [
        { key: 'username', value: pm.variables.get('username') },
        { key: 'password', value: pm.variables.get('password') },
        { key: 'grant_type', value: 'password' },
        { key: 'scope', value: 'read' },
        { key: 'tenantId', value: pm.variables.get('tenantId') },
        { key: 'userType', value: pm.variables.get('userType') }
      ]
    }
  }, (err, res) => {
    if (err || res.code !== 200) {
      console.error('Auto-login failed — check baseUrl/username/password', err || res.text());
      return;
    }
    storeLogin(res.json());
  });
}""").splitlines()

STORE_AFTER_LOGIN = (STORE_TOKEN_JS + """
if (pm.response.code === 200) storeLogin(pm.response.json());""").splitlines()


def login_request():
    item = req(LOGIN_NAME, "/user/oauth/token")
    item["request"]["auth"] = {"type": "noauth"}
    item["request"]["header"] = [
        {"key": "Authorization", "value": "{{clientAuthHeader}}"},
        {"key": "Content-Type", "value": "application/x-www-form-urlencoded"},
    ]
    item["request"]["body"] = {
        "mode": "urlencoded",
        "urlencoded": [
            {"key": "username", "value": "{{username}}"},
            {"key": "password", "value": "{{password}}"},
            {"key": "grant_type", "value": "password"},
            {"key": "scope", "value": "read"},
            {"key": "tenantId", "value": "{{tenantId}}"},
            {"key": "userType", "value": "{{userType}}"},
        ],
    }
    item["event"] = [{"listen": "test", "script": {"type": "text/javascript", "exec": STORE_AFTER_LOGIN}}]
    return item


# ---------------------------------------------------------------------------
# Services — one collection each
# ---------------------------------------------------------------------------

def upload_request():
    item = req("Upload File", "/filestore/v1/files")
    item["request"]["body"] = {
        "mode": "formdata",
        "formdata": [
            {"key": "file", "type": "file", "src": []},
            {"key": "tenantId", "value": "{{tenantId}}", "type": "text"},
            {"key": "module", "value": "HCM-ADMIN-CONSOLE", "type": "text"},
        ],
    }
    item["request"]["description"] = "Pick the file to upload in the Body tab."
    return item


SERVICES = [
    ("01 User & Access", "User and access-control endpoints used by the login flow.", [
        login_request(),
        req("Search User", "/user/_search", inline(tenantId="{{tenantId}}", uuid=["{{userUuid}}"])),
        req("Get Role-based Actions", "/access/v1/actions/mdms/_get",
            inline(actionMaster="actions-test", enabled=True, roleCodes=["{{roleCode}}"], tenantId="{{tenantId}}")),
    ]),
    ("02 Boundary", "boundary-service", [
        req("Search Boundary Hierarchy Definition", "/boundary-service/boundary-hierarchy-definition/_search",
            payload("console/campaign/search_boundary_hierarchy.json")),
        req("Search Boundary Relationships", "/boundary-service/boundary-relationships/_search",
            payload("boundary/search_boundary.json"),
            query="tenantId={{tenantId}}&includeChildren=true&hierarchyType={{hierarchyType}}",
            description="boundaryType is omitted deliberately: the root level name differs per hierarchy."),
    ]),
    ("03 Individual", "individual service", crud("Individual", "/individual/v1", "individual", "individual")),
    ("04 Household", "household service", [
        folder("Household", crud("Household", "/household/v1", "household", "household")),
        folder("Household Member", crud("Household Member", "/household/member/v1", "household", "householdMember")),
    ]),
    ("05 Facility", "facility service", crud("Facility", "/facility/v1", "facility", "facility")),
    ("06 Product", "product service", [
        folder("Product", [
            req("Create Product", "/product/v1/_create", payload("product/create_product.json")),
            req("Search Product", "/product/v1/_search", payload("product/search_product.json"), query=PAGING),
            req("Update Product", "/product/v1/_update", payload("product/update_product.json")),
        ]),
        folder("Product Variant", [
            req("Create Product Variant", "/product/variant/v1/_create", payload("product/create_productVariant.json")),
            req("Search Product Variant", "/product/variant/v1/_search",
                payload("product/search_productVariant.json"), query=PAGING),
            req("Update Product Variant", "/product/variant/v1/_update", payload("product/update_productVariant.json")),
        ]),
    ]),
    ("07 Project", "project service", [
        folder("Project", [
            req("Create Project", "/project/v1/_create", payload("project/create_individual_project.json")),
            req("Search Project", "/project/v1/_search", payload("project/search_project.json"), query=PAGING),
            req("Search Project by Campaign Number", "/project/v1/_search",
                payload("console/campaign/search_project.json"), query=PAGING),
            req("Update Project", "/project/v1/_update", payload("project/update_project.json")),
        ]),
        folder("Project Staff", crud("Project Staff", "/project/staff/v1", "project/project_staff", "project_staff")),
        folder("Project Resource", crud("Project Resource", "/project/resource/v1", "project/project_resource", "project_resource")),
        folder("Project Facility", crud("Project Facility", "/project/facility/v1", "project/project_facility", "project_facility")),
        folder("Project Beneficiary", crud("Project Beneficiary", "/project/beneficiary/v1", "project/project_beneficiary", "project_beneficiary")),
        folder("Project Task", crud("Project Task", "/project/task/v1", "project/project_task", "project_task")),
    ]),
    ("08 HRMS", "egov-hrms", [
        req("Create Employee", "/egov-hrms/employees/_create", payload("hrms/create_hrms.json"),
            query="tenantId={{tenantId}}"),
        req("Search Employee", "/egov-hrms/employees/_search", payload("hrms/search_hrms.json"),
            query="limit={{limit}}&offset={{offset}}&tenantId={{tenantId}}&codes={{employeeCode}}"),
        req("Search Employee by Role", "/egov-hrms/employees/_search", payload("hrms/search_hrms.json"),
            query="limit={{limit}}&offset={{offset}}&tenantId={{tenantId}}&roles=PGR-ADMIN"),
        req("Update Employee", "/egov-hrms/employees/_update", payload("hrms/update_hrms.json"),
            query="tenantId={{tenantId}}"),
    ]),
    ("09 MDMS", "mdms-v2", [
        req("Create Schema Definition", "/mdms-v2/schema/v1/_create", payload("mdms/create_schema_definition.json")),
        req("Search Schema Definitions", "/mdms-v2/schema/v1/_search", payload("mdms/search_schema_definitions.json")),
        req("Create MDMS Data", "/mdms-v2/v2/_create/{{schemaCode}}", payload("mdms/add_mdmdData.json")),
        req("Search MDMS Data", "/mdms-v2/v2/_search", payload("mdms/search_mdmsData.json")),
        req("Update MDMS Data", "/mdms-v2/v2/_update/{{schemaCode}}", payload("console/app_config/upsert_app_config.json"),
            description="Copy id, uniqueIdentifier and data from a Search MDMS Data result."),
        req("Search MDMS Data (v1 / tenants)", "/mdms-v2/v1/_search", payload("login/mdms_tenants.json"),
            query="tenantId={{tenantId}}"),
    ]),
    ("10 PGR", "pgr-services", [
        req("Create Complaint", "/pgr-services/v2/request/_create", payload("PGR/create_complaint.json"),
            description="On Unified QA, service.hierarchyType is required."),
        req("Search Complaint", "/pgr-services/v2/request/_search", payload("PGR/search_complaint.json"),
            query="serviceRequestId={{serviceRequestId}}&tenantId={{tenantId}}&limit={{limit}}&offset={{offset}}"),
        req("Update Complaint - Assign", "/pgr-services/v2/request/_update", payload("PGR/assign_complaint.json"),
            description="Replace the service field with the service object from Create/Search Complaint."),
        req("Update Complaint - Resolve", "/pgr-services/v2/request/_update", payload("PGR/update_complaint.json")),
    ]),
    ("11 Localization", "localization service", [
        req("Upsert Messages", "/localization/messages/v1/_upsert", payload("localization/upsert_localization.json")),
        req("Search Messages", "/localization/messages/v1/_search", payload("localization/search_localization.json"),
            query="tenantId={{tenantId}}&locale={{locale}}&module={{localizationModule}}"),
    ]),
    ("12 Referral Management", "referralmanagement service", [
        folder("Side Effect", crud("Side Effect", "/referralmanagement/side-effect/v1",
                                   "referralmanagement/side_effect", "side_effect")),
        folder("Referral", crud("Referral", "/referralmanagement/v1", "referralmanagement/referral", "referral")),
        folder("HF Referral", crud("HF Referral", "/referralmanagement/hf-referral/v1",
                                   "referralmanagement/hf_referral", "hf_referral")),
    ]),
    ("13 Stock", "stock service", [
        folder("Stock", crud("Stock", "/stock/v1", "stock", "stock", bulk=False)),
        folder("Stock Reconciliation", crud("Stock Reconciliation", "/stock/reconciliation/v1",
                                            "stock/stock_recon", "stock_recon", bulk=False)),
    ]),
    ("14 Project Factory", "project-factory (console campaign setup)", [
        req("Create Campaign", "/project-factory/v1/project-type/create", payload("console/campaign/create_setup.json")),
        req("Update Campaign", "/project-factory/v1/project-type/update", payload("console/campaign/update_campaign.json"),
            description="Draft update (action=draft). Send create_campaign-style body with action=create to publish."),
        req("Search Campaign", "/project-factory/v1/project-type/search", payload("console/campaign/search_campaign.json")),
    ]),
    ("15 Excel Ingestion", "excel-ingestion", [
        req("Generate Template", "/excel-ingestion/v1/data/generate/_init",
            payload("console/excel_ingestion/generate_init.json")),
        req("Search Generation", "/excel-ingestion/v1/data/generate/_search",
            payload("console/excel_ingestion/generation_search.json")),
        req("Validate File", "/excel-ingestion/v1/data/process/_validation",
            payload("console/excel_ingestion/process_validation.json")),
        req("Search Processing", "/excel-ingestion/v1/data/process/_search",
            payload("console/excel_ingestion/process_search.json")),
    ]),
    ("16 Filestore", "filestore", [
        upload_request(),
        req("Get File URL", "/filestore/v1/files/url", method="GET",
            query="tenantId={{tenantId}}&fileStoreIds={{fileStoreId}}"),
    ]),
]


def collect_placeholders(obj):
    return set(re.findall(r"\{\{(\w+)\}\}", json.dumps(obj)))


def build_collection(folders):
    used = collect_placeholders(folders) - set(ENVIRONMENT) - set(RUNTIME_KEYS) - {"baseUrl"}
    variables = [{"key": k, "value": ""} for k in RUNTIME_KEYS]
    variables += [{"key": k, "value": ""} for k in sorted(used)]
    return {
        "info": {
            "_postman_id": str(uuid.uuid5(uuid.NAMESPACE_URL, "hcm-api-collection")),
            "name": "HCM API Collection",
            "description": (
                "Every endpoint covered by the api_automation_project suite, one folder per service.\n\n"
                "Select the 'HCM' environment and fill baseUrl, tenantId, username and password. "
                "Requests sign in automatically. Values such as IDs from earlier responses go in "
                "the collection's Variables tab.\n\n"
                "Generated by scripts/build_postman_collection.py from payloads/."
            ),
            "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json",
        },
        "auth": {"type": "bearer", "bearer": [{"key": "token", "value": "{{authToken}}", "type": "string"}]},
        "event": [{"listen": "prerequest", "script": {"type": "text/javascript", "exec": AUTO_LOGIN}}],
        "item": folders,
        "variable": variables,
    }


def count(items):
    return sum(count(i["item"]) if "item" in i else 1 for i in items)


if __name__ == "__main__":
    if os.path.isdir(OUT_DIR):
        shutil.rmtree(OUT_DIR)
    os.makedirs(OUT_DIR)

    environment = {
        "id": str(uuid.uuid5(uuid.NAMESPACE_URL, "hcm-api-environment")),
        "name": "HCM",
        "values": [
            {"key": k, "value": v, "type": "secret" if k in SECRET_KEYS else "default", "enabled": True}
            for k, v in ENVIRONMENT.items()
        ],
        "_postman_variable_scope": "environment",
    }
    with open(os.path.join(OUT_DIR, "HCM.postman_environment.json"), "w") as f:
        json.dump(environment, f, indent=2)

    folders = [folder(name, items, description) for name, description, items in SERVICES]
    with open(os.path.join(OUT_DIR, "HCM_API_Collection.postman_collection.json"), "w") as f:
        json.dump(build_collection(folders), f, indent=2)

    for name, _, items in SERVICES:
        print(f"{name:28s} {count(items):3d} requests")
    print(f"Total: {count(folders)} requests in {OUT_DIR}")
