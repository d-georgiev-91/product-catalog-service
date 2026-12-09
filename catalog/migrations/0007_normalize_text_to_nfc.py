import unicodedata

from django.db import migrations
from django.db.models import F

TEXT_FIELDS = {
    "Category": ["name"],
    "Product": ["title", "description"],
}


def normalize_text_to_nfc(apps, schema_editor):
    """Rewrites text saved before the API normalized it, so search finds it.

    Only rows that actually change are written, and their version is bumped
    like for any other change, so clients holding an old ETag re-fetch.
    """
    for model_name, fields in TEXT_FIELDS.items():
        model = apps.get_model("catalog", model_name)
        for row in model._base_manager.only("pk", *fields).iterator():
            changes = {
                field: unicodedata.normalize("NFC", getattr(row, field))
                for field in fields
                if not unicodedata.is_normalized("NFC", getattr(row, field))
            }
            if changes:
                model._base_manager.filter(pk=row.pk).update(
                    **changes, version=F("version") + 1
                )


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0006_remove_product_is_active"),
    ]

    operations = [
        # Nothing to undo: the composed form is the same text.
        migrations.RunPython(normalize_text_to_nfc, migrations.RunPython.noop),
    ]
