"""Document categories: the catalogue, the empty-bucket case that left the dropdown empty, and uploading to a category.

Cause of the bug these tests pin: the upload options used to list only the S3 folders that held at least one PDF. After every
document was deleted the bucket held only empty folder markers, so the list was empty and nothing could be uploaded.
"""

from __future__ import annotations

import pytest

from app import dependencies
from app.aws.s3_service import S3Service
from app.schemas.upload import ProcessingStatus
from app.services import categories
from app.services.document_service import DocumentService
from app.services.upload_service import UploadService
from app.utils.exceptions import AccessDenied, ValidationFailed
from tests.helpers import BUCKET, PREFIX, app_with, make_clients, make_settings, stub
from tests.test_upload import (
    EXISTING, checksum_b64, entry, listing, make_pdf, put_params,
)
from tests.test_upload import head_response as upload_head_response

CATALOGUE = [
    ("invoices", "Invoice"),
    ("contracts", "Supplier Contract"),
    ("payment_reports", "Payment Report"),
    ("payment_policies", "Payment Policy"),
]
# What the bucket holds now: the folder markers and no document.
MARKERS_ONLY = listing(*[entry(f"{PREFIX}{folder}/") for folder in ("contracts", "invoices", "payment_policies", "payment_reports")], entry(PREFIX))


@pytest.fixture()
def parts():
    settings = make_settings()
    clients = make_clients(settings)
    s3_stub = stub(clients.s3)
    s3 = S3Service(clients, settings)
    return settings, s3_stub, UploadService(s3, DocumentService(s3, settings), settings)


# --------------------------------------------------------------------------- #
# The catalogue
# --------------------------------------------------------------------------- #
def test_the_catalogue_has_the_four_finance_categories_in_order():
    assert [(c.id, c.label) for c in categories.DEFAULT_CATEGORIES] == CATALOGUE


def test_the_catalogue_reuses_the_existing_folders_so_nothing_is_duplicated():
    """The four folders that already exist keep their names, so existing documents keep their category."""
    existing = {"invoices", "contracts", "payment_reports", "payment_policies"}
    assert existing == categories.DEFAULT_IDS  # every category is a folder that already exists, and there is no other
    assert len(categories.DEFAULT_IDS) == len(categories.DEFAULT_CATEGORIES) == 4  # no id twice


@pytest.mark.parametrize("removed", ["other", "purchase_orders", "Other", "Purchase Order"])
def test_other_and_purchase_order_are_not_categories(removed):
    assert removed not in categories.DEFAULT_IDS and removed not in [c.label for c in categories.DEFAULT_CATEGORIES]


def test_the_two_renamed_categories_keep_their_folders():
    names = {c.id: c.label for c in categories.DEFAULT_CATEGORIES}
    assert names["payment_reports"] == "Payment Report" and names["payment_policies"] == "Payment Policy"
    assert "Payment Record" not in names.values() and "Financial Policy" not in names.values()


@pytest.mark.parametrize(
    ("folder", "label"),
    [("contracts", "Supplier Contract"), ("payment_policies", "Payment Policy"), ("payment_reports", "Payment Report"), ("legacy_reports", "Legacy Reports"), ("a-b", "A B"), (None, "Uncategorized"), ("", "Uncategorized")],
)
def test_labels(folder, label):
    assert categories.label_for(folder) == label


# --------------------------------------------------------------------------- #
# The category list the upload form loads
# --------------------------------------------------------------------------- #
def test_an_empty_bucket_still_offers_every_category(parts):
    """The reported bug: only folder markers in S3, so the dropdown had nothing to choose from."""
    _, s3_stub, service = parts
    s3_stub.add_response("list_objects_v2", MARKERS_ONLY)
    options = service.options()
    assert [(o.id, o.label) for o in options.category_options] == CATALOGUE
    assert options.categories == [c[0] for c in CATALOGUE]
    assert not any(o.has_documents for o in options.category_options) and all(o.predefined for o in options.category_options)
    s3_stub.assert_no_pending_responses()


def test_a_completely_empty_listing_offers_every_category_too(parts):
    _, s3_stub, service = parts
    s3_stub.add_response("list_objects_v2", {"Name": BUCKET, "Prefix": PREFIX, "KeyCount": 0, "MaxKeys": 1000, "IsTruncated": False})
    assert [o.id for o in service.options().category_options] == [c[0] for c in CATALOGUE]


def test_folders_that_hold_documents_are_marked_and_not_duplicated(parts):
    _, s3_stub, service = parts
    s3_stub.add_response("list_objects_v2", EXISTING)  # one PDF in invoices, one in contracts
    options = service.options().category_options
    assert [o.id for o in options] == [c[0] for c in CATALOGUE]  # still exactly four, each once
    assert len({o.id for o in options}) == len(options)
    assert {o.id for o in options if o.has_documents} == {"invoices", "contracts"}


def test_another_folder_that_holds_documents_is_offered_after_the_catalogue(parts):
    _, s3_stub, service = parts
    s3_stub.add_response("list_objects_v2", listing(entry(f"{PREFIX}legacy_reports/a.pdf"), entry(f"{PREFIX}invoices/b.pdf")))
    options = service.options().category_options
    assert [o.id for o in options][-1] == "legacy_reports"
    assert (options[-1].label, options[-1].predefined, options[-1].has_documents) == ("Legacy Reports", False, True)
    assert len(options) == 5


def test_the_list_is_the_same_every_time_so_a_restart_or_a_repeat_adds_nothing(parts):
    settings, s3_stub, _ = parts
    results = []
    for _ in range(3):
        clients = make_clients(settings)
        fresh_stub = stub(clients.s3)
        fresh_stub.add_response("list_objects_v2", MARKERS_ONLY)
        s3 = S3Service(clients, settings)
        results.append(UploadService(s3, DocumentService(s3, settings), settings).options().model_dump())
    assert results[0] == results[1] == results[2]
    assert len(results[0]["category_options"]) == 4


def test_a_failure_to_read_the_bucket_is_reported_not_hidden_as_an_empty_list(parts):
    _, s3_stub, service = parts
    s3_stub.add_client_error("list_objects_v2", "AccessDenied", "Access Denied", 403)
    with pytest.raises(AccessDenied):
        service.options()


def test_the_options_route_returns_the_categories_and_the_standard_error(tmp_path):
    settings = make_settings()
    clients = make_clients(settings)
    s3_stub = stub(clients.s3)
    s3 = S3Service(clients, settings)
    service = UploadService(s3, DocumentService(s3, settings), settings)
    client = app_with({dependencies.provide_upload_service: service})
    s3_stub.add_response("list_objects_v2", MARKERS_ONLY)
    body = client.get("/api/documents/upload/options").json()
    assert [(c["id"], c["label"]) for c in body["category_options"]] == CATALOGUE
    assert body["categories"] == [c[0] for c in CATALOGUE]
    s3_stub.add_client_error("list_objects_v2", "AccessDenied", "Access Denied", 403)
    failed = client.get("/api/documents/upload/options")
    assert failed.status_code == 403 and failed.json()["error"]["code"] == "aws_access_denied" and failed.json()["error"]["message"]


# --------------------------------------------------------------------------- #
# Uploading to a category
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(("category", "folder_label"), [("payment_reports", "Payment Report"), ("payment_policies", "Payment Policy"), ("contracts", "Supplier Contract"), ("invoices", "Invoice")])
def test_a_document_can_be_uploaded_to_a_category_that_holds_no_document_yet(parts, category, folder_label):
    """The bucket holds no document, only folder markers: every category still accepts an upload."""
    _, s3_stub, service = parts
    data = make_pdf()
    key = f"{PREFIX}{category}/PO-001.pdf"
    s3_stub.add_response("list_objects_v2", MARKERS_ONLY)
    s3_stub.add_response("put_object", {"ETag": '"c0ffee"', "ChecksumSHA256": checksum_b64(data)}, put_params(key, data))
    s3_stub.add_response("head_object", upload_head_response(data), {"Bucket": BUCKET, "Key": key, "ChecksumMode": "ENABLED"})
    result = service.upload(category=category, filename="PO-001.pdf", data=data)
    assert result.status is ProcessingStatus.UPLOADED and result.document.s3_key == key
    assert result.document.category == category and result.document.category_label == folder_label
    s3_stub.assert_no_pending_responses()


@pytest.mark.parametrize("category", ["receipts", "Invoice", "invoices/", "../x", "", "purchase orders", "other", "purchase_orders"])
def test_a_name_that_is_not_a_category_id_is_refused_and_nothing_is_written(parts, category):
    _, s3_stub, service = parts
    s3_stub.add_response("list_objects_v2", MARKERS_ONLY)
    with pytest.raises(ValidationFailed) as info:
        service.upload(category=category, filename="x.pdf", data=make_pdf())
    assert info.value.details["allowed_categories"] == sorted(c[0] for c in CATALOGUE)
    s3_stub.assert_no_pending_responses()  # no put_object was queued, so none was made


def test_a_labelled_name_is_not_an_id(parts):
    """The form sends the id ('invoices'), never the label ('Invoice'): the label is refused."""
    _, s3_stub, service = parts
    s3_stub.add_response("list_objects_v2", MARKERS_ONLY)
    with pytest.raises(ValidationFailed):
        service.upload(category="Supplier Contract", filename="x.pdf", data=make_pdf())


def test_an_existing_document_is_still_never_overwritten_in_a_category(parts):
    from app.utils.exceptions import Conflict

    _, s3_stub, service = parts
    s3_stub.add_response("list_objects_v2", EXISTING)
    with pytest.raises(Conflict) as info:
        service.upload(category="invoices", filename="INV-001.pdf", data=make_pdf())
    assert info.value.details["reason"] == "name_exists"
    s3_stub.assert_no_pending_responses()


def test_documents_and_the_dashboard_carry_the_category_label(parts):
    settings, _, _ = parts
    from app.schemas.document import DocumentMetadata  # noqa: F401  (the field exists on the response model)
    from app.services.document_service import DocumentService

    clients = make_clients(settings)
    s3 = S3Service(clients, settings)
    service = DocumentService(s3, settings)
    item = type("Item", (), {"key": f"{PREFIX}contracts/CNT-001.pdf", "size": 10, "last_modified": None, "etag": None, "sha256_b64": None})()
    metadata = service.to_metadata(item)
    assert metadata.category == "contracts" and metadata.category_label == "Supplier Contract"
