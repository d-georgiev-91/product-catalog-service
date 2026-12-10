import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0010_image"),
    ]

    # Image URLs cannot become uploaded images, so they are dropped rather
    # than converted; products then have no image until one is uploaded.
    # Only demo data existed, and the demo seed now uploads its own images.
    operations = [
        migrations.RemoveField(
            model_name="product",
            name="image",
        ),
        migrations.AddField(
            model_name="product",
            name="image",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="products",
                to="catalog.image",
            ),
        ),
    ]
