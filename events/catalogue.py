import re
import unicodedata

from django.core.exceptions import ValidationError
from django.utils.text import slugify


SUPPORTED_LAYOUT_ICON_IDENTIFIERS = frozenset({
    "theatre",
    "classroom",
    "banquet",
    "cabaret",
    "boardroom",
    "u_shape",
    "hollow_square",
    "standing_reception",
    "exhibition",
})


def normalize_catalogue_name(value):
    """Return the immutable comparison key used by catalogue names.

    Unicode is compatibility-normalized, case-folded, and reduced to Unicode
    letters/numbers. This makes surrounding/repeated whitespace and common
    punctuation variants such as ``Wi-Fi`` and ``wifi`` equivalent.
    """
    normalized = unicodedata.normalize("NFKC", str(value or "")).casefold()
    normalized = "".join(character for character in normalized if character.isalnum())
    if not normalized:
        raise ValidationError({"name": "Name must contain at least one letter or number."})
    return normalized


def backend_slug(value):
    slug = slugify(str(value or ""), allow_unicode=True)
    slug = re.sub(r"-+", "-", slug).strip("-")
    if not slug:
        raise ValidationError({"name": "Name cannot produce a valid identifier."})
    return slug[:140]
