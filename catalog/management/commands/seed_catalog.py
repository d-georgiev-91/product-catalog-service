"""
Fills an empty database with a small demo catalog, so every search filter can
be tried right away: a category tree three levels deep, products at different
levels and prices, Cyrillic and Latin titles.

    python manage.py seed_catalog

Running it again creates only what is missing, so it never duplicates data.
With --if-empty it does nothing once the catalog has ever had data, which is
how the Docker container seeds a brand new database on its first start.
"""

from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from catalog.models import Category, Product

# A category maps either to its subcategories (a dict) or to its products
# (a list of SKU, title, price in EUR).
CATALOG = {
    "Мляко и яйца": {
        "Мляко": {
            "Прясно мляко": [
                ("MLK-001", "Прясно мляко 3% 1 л", "1.89"),
                ("MLK-002", "Прясно мляко 1.5% 1 л", "1.69"),
                ("MLK-003", "Безлактозно прясно мляко 1.5% 1 л", "2.49"),
            ],
            "Кисело мляко": [
                ("YOG-001", "Кисело мляко 2% 400 г", "0.99"),
                ("YOG-002", "Кисело мляко 3.6% 400 г", "1.15"),
                ("YOG-003", "Козе кисело мляко 400 г", "2.79"),
                ("YOG-004", "Гръцко кисело мляко 10% 150 г", "1.39"),
            ],
        },
        "Сирена": {
            "Бяло саламурено сирене": [
                ("CHS-001", "Краве сирене 400 г", "5.49"),
                ("CHS-002", "Овче сирене 400 г", "7.99"),
            ],
            "Кашкавал": [
                ("CHS-101", "Кашкавал от краве мляко 400 г", "6.99"),
                ("CHS-102", "Кашкавал Витоша 300 г", "5.29"),
            ],
        },
        "Яйца": [
            ("EGG-001", "Яйца размер M 10 бр", "2.99"),
            ("EGG-002", "Био яйца размер L 6 бр", "3.49"),
        ],
    },
    "Хляб и тестени": {
        "Хляб": [
            ("BRD-001", "Бял хляб нарязан 500 г", "0.89"),
            ("BRD-002", "Пълнозърнест хляб 400 г", "1.79"),
            ("BRD-003", "Ръжен хляб 500 г", "1.49"),
        ],
        "Закуски": [
            ("BRD-101", "Баничка със сирене 120 г", "0.95"),
            ("BRD-102", "Кроасан с шоколад 80 г", "0.79"),
        ],
    },
    "Плодове и зеленчуци": {
        "Плодове": [
            ("FRU-001", "Ябълки Златна превъзходна 1 кг", "1.99"),
            ("FRU-002", "Банани 1 кг", "1.69"),
            ("FRU-003", "Портокали 1 кг", "1.89"),
        ],
        "Зеленчуци": [
            ("VEG-001", "Домати 1 кг", "2.49"),
            ("VEG-002", "Краставици 1 кг", "1.99"),
            ("VEG-003", "Картофи 2 кг", "1.59"),
        ],
    },
    "Напитки": {
        "Води": [
            ("DRK-001", "Минерална вода 1.5 л", "0.69"),
            ("DRK-002", "Газирана минерална вода 500 мл", "0.55"),
        ],
        "Безалкохолни напитки": [
            ("DRK-101", "Coca-Cola Zero 1.5 л", "2.19"),
            ("DRK-102", "Портокалов сок 100% 1 л", "2.89"),
            ("DRK-103", "Студен чай с праскова 1.5 л", "1.79"),
        ],
    },
    "Сладко и солено": {
        "Вафли": [
            ("SWT-001", "Вафла с какаов крем 40 г", "0.45"),
            ("SWT-002", "Вафли с лешников крем 28 бр", "4.19"),
        ],
        "Шоколади": [
            ("SWT-101", "Млечен шоколад 100 г", "1.99"),
            ("SWT-102", "Черен шоколад 70% какао 100 г", "2.49"),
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
                for sku, title, price in content:
                    _, created = Product.objects.get_or_create(
                        sku=sku,
                        defaults={
                            "title": title,
                            "price": Decimal(price),
                            "category": category,
                        },
                    )
                    self.products_created += created
