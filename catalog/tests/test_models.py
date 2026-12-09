import pytest
from django.db import IntegrityError
from django.utils import timezone

from catalog.models import Category, CategoryTreeLock, Product


def soft_delete(instance):
    instance.deleted_at = timezone.now()
    instance.save()


def test_new_category_starts_at_version_one(make_category):
    assert make_category().version == 1


def test_every_save_increments_the_version(make_category):
    category = make_category()

    category.name = "Dairy products"
    category.save()
    category.save()

    category.refresh_from_db()
    assert category.version == 3


def test_save_with_update_fields_still_stores_the_new_version(make_category):
    category = make_category()

    category.name = "Dairy products"
    category.save(update_fields=["name"])

    category.refresh_from_db()
    assert category.version == 2


def test_database_rejects_negative_price(make_category, make_product):
    with pytest.raises(IntegrityError):
        make_product(make_category(), price=-1)


def test_database_rejects_duplicate_sku(make_category, make_product):
    category = make_category()
    make_product(category, sku="MILK-1")

    with pytest.raises(IntegrityError):
        make_product(category, sku="MILK-1")


def test_database_rejects_duplicate_name_under_the_same_parent(make_category):
    parent = make_category("Dairy")
    Category.objects.create(name="Yogurt", parent=parent)

    with pytest.raises(IntegrityError):
        Category.objects.create(name="YOGURT", parent=parent)


def test_default_manager_hides_deleted_rows(make_category):
    kept = make_category("Dairy")
    deleted = make_category("Bakery")
    soft_delete(deleted)

    assert list(Category.objects.all()) == [kept]
    assert set(Category.all_objects.all()) == {kept, deleted}


def test_deleted_product_releases_its_sku(make_category, make_product):
    category = make_category()
    old = make_product(category, sku="MILK-1")
    soft_delete(old)

    new = make_product(category, sku="MILK-1")

    assert Product.all_objects.filter(sku="MILK-1").count() == 2
    assert list(Product.objects.filter(sku="MILK-1")) == [new]


def test_deleted_category_releases_its_name(make_category):
    parent = make_category("Dairy")
    old = make_category("Yogurt", parent=parent)
    soft_delete(old)

    make_category("Yogurt", parent=parent)

    assert Category.all_objects.filter(name="Yogurt").count() == 2


@pytest.fixture
def tree(make_category):
    """Dairy > Yogurt > Goat yogurt, and an unrelated Bakery."""
    dairy = make_category("Dairy")
    yogurt = make_category("Yogurt", parent=dairy)
    goat = make_category("Goat yogurt", parent=yogurt)
    bakery = make_category("Bakery")
    return dairy, yogurt, goat, bakery


def test_moving_to_the_root_never_creates_a_cycle(tree):
    _, yogurt, _, _ = tree
    assert not yogurt.would_create_cycle(None)


def test_moving_under_an_unrelated_category_does_not_create_a_cycle(tree):
    dairy, _, _, bakery = tree
    assert not dairy.would_create_cycle(bakery)


def test_moving_under_an_own_ancestor_does_not_create_a_cycle(tree):
    dairy, _, goat, _ = tree
    assert not goat.would_create_cycle(dairy)


def test_moving_under_itself_creates_a_cycle(tree):
    dairy, _, _, _ = tree
    assert dairy.would_create_cycle(dairy)


@pytest.mark.parametrize("descendant", [1, 2], ids=["child", "grandchild"])
def test_moving_under_an_own_descendant_creates_a_cycle(tree, descendant):
    dairy = tree[0]
    assert dairy.would_create_cycle(tree[descendant])


def test_cycle_check_sees_moves_saved_after_the_categories_were_loaded(tree):
    dairy, _, _, bakery = tree
    assert bakery.parent is None  # loaded and cached on this instance
    Category.objects.filter(pk=bakery.pk).update(parent=dairy)

    # Bakery is now below Dairy, even though the loaded instance does not know.
    assert dairy.would_create_cycle(bakery)


def test_cycle_check_walks_through_deleted_categories(tree):
    dairy, yogurt, goat, _ = tree
    Category.objects.filter(pk=yogurt.pk).update(deleted_at=timezone.now())

    assert dairy.would_create_cycle(goat)


def test_cycle_check_terminates_on_a_cycle_already_in_the_data(make_category):
    first = make_category("First")
    second = make_category("Second", parent=first)
    Category.objects.filter(pk=first.pk).update(parent=second)  # broken data
    other = make_category("Other")

    assert other.would_create_cycle(first)


def test_tree_lock_row_is_created_once(db):
    CategoryTreeLock.acquire()
    CategoryTreeLock.acquire()

    assert CategoryTreeLock.objects.count() == 1
