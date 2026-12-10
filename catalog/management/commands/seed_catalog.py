"""
Fills an empty database with a small demo catalog, so every search filter can
be tried right away: a category tree three levels deep, products at different
levels and prices, Cyrillic and Latin titles.

    python manage.py seed_catalog

Running it again creates only what is missing, so it never duplicates data.
With --if-empty it does nothing once the catalog has ever had data, which is
how the Docker container seeds a brand new database on its first start.
"""

import io
from decimal import Decimal

from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from django.db import transaction
from PIL import Image as PillowImage
from PIL import ImageDraw, ImageFont

from catalog.models import Category, Image, Product

IMAGE_SIZE = 400
IMAGE_COLORS = ["#2e7d32", "#1565c0", "#ad1457", "#ef6c00", "#6a1b9a", "#00838f"]

# A category maps either to its subcategories (a dict) or to its products
# (a list of SKU, title, price in EUR, description).
CATALOG = {
    "Мляко и яйца": {
        "Мляко": {
            "Прясно мляко": [
                (
                    "MLK-001",
                    "Прясно мляко 3% 1 л",
                    "1.89",
                    "Пастьоризирано краве мляко с 3% масленост. Да се съхранява при 2–6 °C.",
                ),
                (
                    "MLK-002",
                    "Прясно мляко 1.5% 1 л",
                    "1.69",
                    "Пастьоризирано краве мляко с намалена масленост 1.5%.",
                ),
                (
                    "MLK-003",
                    "Безлактозно прясно мляко 1.5% 1 л",
                    "2.49",
                    "Прясно мляко без лактоза, подходящо при лактозна непоносимост.",
                ),
            ],
            "Кисело мляко": [
                (
                    "YOG-001",
                    "Кисело мляко 2% 400 г",
                    "0.99",
                    "Българско кисело мляко с 2% масленост, приготвено с жива закваска.",
                ),
                (
                    "YOG-002",
                    "Кисело мляко 3.6% 400 г",
                    "1.15",
                    "Пълномаслено кисело мляко с плътна консистенция.",
                ),
                (
                    "YOG-003",
                    "Козе кисело мляко 400 г",
                    "2.79",
                    "Кисело мляко от козе мляко с мек, леко пикантен вкус.",
                ),
                (
                    "YOG-004",
                    "Гръцко кисело мляко 10% 150 г",
                    "1.39",
                    "Цедено кисело мляко с кремообразна текстура, подходящо за десерти.",
                ),
            ],
        },
        "Сирена": {
            "Бяло саламурено сирене": [
                (
                    "CHS-001",
                    "Краве сирене 400 г",
                    "5.49",
                    "Бяло саламурено сирене от краве мляко, зряло минимум 45 дни.",
                ),
                (
                    "CHS-002",
                    "Овче сирене 400 г",
                    "7.99",
                    "Бяло саламурено сирене от овче мляко с богат, наситен вкус.",
                ),
            ],
            "Кашкавал": [
                (
                    "CHS-101",
                    "Кашкавал от краве мляко 400 г",
                    "6.99",
                    "Твърдо сирене от краве мляко, подходящо за сандвичи и печене.",
                ),
                (
                    "CHS-102",
                    "Кашкавал Витоша 300 г",
                    "5.29",
                    "Класически кашкавал, зрял минимум 60 дни.",
                ),
            ],
        },
        "Яйца": [
            (
                "EGG-001",
                "Яйца размер M 10 бр",
                "2.99",
                "Пресни кокоши яйца, размер M, от кокошки отглеждани в подово стопанство.",
            ),
            (
                "EGG-002",
                "Био яйца размер L 6 бр",
                "3.49",
                "Био яйца, размер L, от свободно отглеждани кокошки.",
            ),
        ],
    },
    "Хляб и тестени": {
        "Хляб": [
            (
                "BRD-001",
                "Бял хляб нарязан 500 г",
                "0.89",
                "Пшеничен бял хляб, нарязан на филийки.",
            ),
            (
                "BRD-002",
                "Пълнозърнест хляб 400 г",
                "1.79",
                "Хляб от пълнозърнесто брашно с високо съдържание на фибри.",
            ),
            (
                "BRD-003",
                "Ръжен хляб 500 г",
                "1.49",
                "Тъмен хляб с ръжено брашно и плътна среда.",
            ),
        ],
        "Закуски": [
            (
                "BRD-101",
                "Баничка със сирене 120 г",
                "0.95",
                "Баничка от точени кори с плънка от бяло сирене.",
            ),
            (
                "BRD-102",
                "Кроасан с шоколад 80 г",
                "0.79",
                "Маслен кроасан с шоколадов пълнеж.",
            ),
        ],
    },
    "Плодове и зеленчуци": {
        "Плодове": [
            (
                "FRU-001",
                "Ябълки Златна превъзходна 1 кг",
                "1.99",
                "Сладки жълти ябълки, подходящи за директна консумация и печене.",
            ),
            (
                "FRU-002",
                "Банани 1 кг",
                "1.69",
                "Зрели банани, внос от Еквадор.",
            ),
            (
                "FRU-003",
                "Портокали 1 кг",
                "1.89",
                "Сочни портокали, подходящи за фреш.",
            ),
        ],
        "Зеленчуци": [
            (
                "VEG-001",
                "Домати 1 кг",
                "2.49",
                "Червени домати, отгледани в България.",
            ),
            (
                "VEG-002",
                "Краставици 1 кг",
                "1.99",
                "Свежи краставици, подходящи за салата.",
            ),
            (
                "VEG-003",
                "Картофи 2 кг",
                "1.59",
                "Жълти картофи, подходящи за печене и пържене.",
            ),
        ],
    },
    "Напитки": {
        "Води": [
            (
                "DRK-001",
                "Минерална вода 1.5 л",
                "0.69",
                "Натурална минерална вода с ниска минерализация.",
            ),
            (
                "DRK-002",
                "Газирана минерална вода 500 мл",
                "0.55",
                "Натурална минерална вода с добавен въглероден диоксид.",
            ),
        ],
        "Безалкохолни напитки": [
            (
                "DRK-101",
                "Coca-Cola Zero 1.5 л",
                "2.19",
                "Газирана безалкохолна напитка без захар.",
            ),
            (
                "DRK-102",
                "Портокалов сок 100% 1 л",
                "2.89",
                "Натурален сок от портокали без добавена захар.",
            ),
            (
                "DRK-103",
                "Студен чай с праскова 1.5 л",
                "1.79",
                "Негазирана напитка от черен чай с вкус на праскова.",
            ),
        ],
    },
    "Сладко и солено": {
        "Вафли": [
            (
                "SWT-001",
                "Вафла с какаов крем 40 г",
                "0.45",
                "Хрупкава вафла с пълнеж от какаов крем.",
            ),
            (
                "SWT-002",
                "Вафли с лешников крем 28 бр",
                "4.19",
                "Опаковка от 28 вафли с лешников крем, подходящи за споделяне.",
            ),
        ],
        "Шоколади": [
            (
                "SWT-101",
                "Млечен шоколад 100 г",
                "1.99",
                "Млечен шоколад с минимум 30% какаови съставки.",
            ),
            (
                "SWT-102",
                "Черен шоколад 70% какао 100 г",
                "2.49",
                "Натурален шоколад с 70% какаови съставки и наситен вкус.",
            ),
        ],
    },
}


class Command(BaseCommand):
    help = "Fills the database with a small demo catalog; existing data is kept."

    def add_arguments(self, parser):
        parser.add_argument(
            "--if-empty",
            action="store_true",
            help="Only seed a catalog that has never had any data, deleted rows included.",
        )

    def handle(self, *args, **options):
        # Deleted rows count as data: demo products someone deleted are not
        # brought back, and demo data never mixes into a real catalog.
        if options["if_empty"] and (Category.all_objects.exists() or Product.all_objects.exists()):
            self.stdout.write("The catalog already has data; nothing seeded.")
            return
        self.categories_created = 0
        self.products_created = 0
        # All or nothing: a failure halfway never leaves half a catalog.
        with transaction.atomic():
            self._seed(CATALOG, parent=None)
        self.stdout.write(
            self.style.SUCCESS(
                f"Created {self.categories_created} categories "
                f"and {self.products_created} products."
            )
        )

    def _seed(self, tree, parent):
        for name, content in tree.items():
            category, created = Category.objects.get_or_create(name=name, parent=parent)
            self.categories_created += created
            if isinstance(content, dict):
                self._seed(content, parent=category)
            else:
                for sku, title, price, description in content:
                    # Checked first, so an image is only made for a new product.
                    if Product.objects.filter(sku=sku).exists():
                        continue
                    Product.objects.create(
                        sku=sku,
                        title=title,
                        description=description,
                        image=placeholder_image(sku),
                        price=Decimal(price),
                        category=category,
                    )
                    self.products_created += 1


def placeholder_image(sku: str) -> Image:
    """A colored square with the SKU on it, stored like an uploaded image."""
    color = IMAGE_COLORS[sum(map(ord, sku)) % len(IMAGE_COLORS)]
    canvas = PillowImage.new("RGB", (IMAGE_SIZE, IMAGE_SIZE), color)
    ImageDraw.Draw(canvas).text(
        (IMAGE_SIZE / 2, IMAGE_SIZE / 2),
        sku,
        fill="white",
        font=ImageFont.load_default(size=48),
        anchor="mm",  # centered on that point
    )
    buffer = io.BytesIO()
    canvas.save(buffer, "PNG")
    content = buffer.getvalue()
    return Image.objects.create(
        file=ContentFile(content, name=f"{sku}.png"),
        format="PNG",
        width=IMAGE_SIZE,
        height=IMAGE_SIZE,
        size=len(content),
    )
