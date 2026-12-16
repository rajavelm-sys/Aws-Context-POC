"""Document categories: the finance catalogue, and how it meets the S3 folders that already exist.

There is no category table. A document's category is the S3 folder directly under the configured prefix
(``<prefix>/<folder>/<file>.pdf``), so a category is stored by the documents themselves. Until now the upload form offered only
the folders that already held a PDF, which left the list empty as soon as every document had been deleted (the folders then exist
only as empty markers).

The catalogue below is the list of categories a finance team uploads to, whether or not a document is stored there yet. Each one is
the name of a folder that already exists in the bucket, so no category is duplicated and existing documents keep their category (the
invoice reader, for one, depends on ``invoices``).

The list is computed on every request from this catalogue and from the folders found in S3, so nothing can be inserted twice,
a restart changes nothing, and a folder that holds documents but is not in the catalogue is still offered.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.schemas.upload import CategoryOption


@dataclass(frozen=True)
class CategoryDef:
    id: str  # the S3 folder name, and the value the upload request carries
    label: str


# The order is the order of the dropdown.
DEFAULT_CATEGORIES: tuple[CategoryDef, ...] = (
    CategoryDef("invoices", "Invoice"),
    CategoryDef("contracts", "Supplier Contract"),
    CategoryDef("payment_reports", "Payment Report"),
    CategoryDef("payment_policies", "Payment Policy"),
)
_LABELS = {category.id: category.label for category in DEFAULT_CATEGORIES}
DEFAULT_IDS = frozenset(_LABELS)


def label_for(category: str | None) -> str:
    """The name shown for a category: the catalogue name, or a readable form of the folder name for any other folder."""
    if not category:
        return "Uncategorized"
    return _LABELS.get(category) or " ".join(word.capitalize() for word in category.replace("-", "_").split("_") if word) or category


def allowed_ids(existing_folders: set[str]) -> set[str]:
    """Every folder a document may be uploaded to: the catalogue, plus folders that already hold documents."""
    return set(DEFAULT_IDS) | set(existing_folders)


def options(existing_folders: set[str]) -> list[CategoryOption]:
    """The catalogue in its own order, then any other folder that holds documents (alphabetically). Each folder appears once."""
    found = set(existing_folders)
    listed = [
        CategoryOption(id=category.id, label=category.label, has_documents=category.id in found, predefined=True)
        for category in DEFAULT_CATEGORIES
    ]
    extra = sorted(found - DEFAULT_IDS, key=lambda folder: label_for(folder).lower())
    return listed + [CategoryOption(id=folder, label=label_for(folder), has_documents=True, predefined=False) for folder in extra]
