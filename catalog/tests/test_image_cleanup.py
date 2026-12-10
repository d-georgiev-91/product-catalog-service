"""Deleting uploaded images that no product uses (daily Celery task)."""

import logging
from datetime import timedelta

import pytest
from django.core.management import CommandError, call_command
from django.db import IntegrityError
from django.urls import reverse
from django.utils import timezone

from catalog import image_cleanup
from catalog.image_cleanup import delete_unused_images
from catalog.models import Image, Product
from catalog.serializers import ProductSerializer
from catalog.tasks import delete_unused_images_task
from catalog.tests.conftest import if_match
from config.celery import app as celery_app

MONTH = timedelta(days=30)


@pytest.fixture
def uploaded(make_image):
    """An image uploaded the given number of days ago."""

    def make(days_ago):
        image = make_image()
        # created_at is set on insert (auto_now_add), so it is moved afterwards.
        Image.objects.filter(pk=image.pk).update(
            created_at=timezone.now() - timedelta(days=days_ago)
        )
        return image

    return make


@pytest.fixture
def product_with(make_category):
    category = make_category("Dairy")

    def make(image, sku="MILK-1"):
        return Product.objects.create(
            category=category, sku=sku, title="Fresh milk", price="1.99", image=image
        )

    return make


def file_exists(image):
    return image.file.storage.exists(image.file.name)


def cleanup(django_capture_on_commit_callbacks, **kwargs):
    # Tests run inside a transaction that is rolled back, so on_commit
    # callbacks (deleting the files) are run here explicitly.
    with django_capture_on_commit_callbacks(execute=True):
        return delete_unused_images(older_than=MONTH, **kwargs)


def test_old_image_no_product_uses_is_deleted_with_its_file(
    uploaded, django_capture_on_commit_callbacks
):
    image = uploaded(days_ago=31)

    assert cleanup(django_capture_on_commit_callbacks) == 1

    assert not Image.objects.filter(pk=image.pk).exists()
    assert not file_exists(image)


def test_file_is_deleted_only_after_the_row_is_committed(uploaded):
    image = uploaded(days_ago=31)

    delete_unused_images(older_than=MONTH)  # the test transaction never commits

    assert file_exists(image)


def test_recent_image_is_kept_so_a_client_can_still_attach_it(
    uploaded, django_capture_on_commit_callbacks
):
    image = uploaded(days_ago=29)

    assert cleanup(django_capture_on_commit_callbacks) == 0

    assert Image.objects.filter(pk=image.pk).exists()
    assert file_exists(image)


def test_image_exactly_at_the_cutoff_is_kept(uploaded, django_capture_on_commit_callbacks):
    image = uploaded(days_ago=31)
    created_at = Image.objects.get(pk=image.pk).created_at

    deleted = cleanup(django_capture_on_commit_callbacks, now=created_at + MONTH)

    assert deleted == 0


def test_image_a_product_uses_is_kept(uploaded, product_with, django_capture_on_commit_callbacks):
    image = uploaded(days_ago=365)
    product_with(image)

    assert cleanup(django_capture_on_commit_callbacks) == 0

    assert file_exists(image)


def test_images_in_use_are_not_even_tried(uploaded, product_with, monkeypatch):
    # The foreign key would refuse to delete them anyway; the query leaves
    # them out so a large catalog is not tried image by image.
    used, unused = uploaded(days_ago=365), uploaded(days_ago=365)
    product_with(used)
    tried = []
    monkeypatch.setattr(image_cleanup, "delete_if_unused", tried.append)

    delete_unused_images(older_than=MONTH)

    assert tried == [unused.pk]


def test_image_of_a_deleted_product_is_kept(
    uploaded, product_with, django_capture_on_commit_callbacks
):
    # Soft deletion keeps the product row, which still points to the image.
    image = uploaded(days_ago=365)
    product = product_with(image)
    Product.objects.filter(pk=product.pk).update(deleted_at=timezone.now())

    assert cleanup(django_capture_on_commit_callbacks) == 0

    assert Image.objects.filter(pk=image.pk).exists()


def test_running_twice_deletes_nothing_more(uploaded, django_capture_on_commit_callbacks):
    # A task can be delivered twice (acks_late); the second run must be harmless.
    uploaded(days_ago=31)

    assert cleanup(django_capture_on_commit_callbacks) == 1
    assert cleanup(django_capture_on_commit_callbacks) == 0


def test_image_deleted_meanwhile_by_another_run_is_skipped(uploaded, monkeypatch):
    # Two runs at once (a beat restart, a manual run): both find the image.
    image = uploaded(days_ago=31)
    original = image_cleanup.delete_if_unused

    def other_run_first(pk):
        Image.objects.filter(pk=pk).delete()
        return original(pk)

    monkeypatch.setattr(image_cleanup, "delete_if_unused", other_run_first)

    assert delete_unused_images(older_than=MONTH) == 0
    assert not Image.objects.filter(pk=image.pk).exists()


def test_image_attached_after_it_was_found_unused_is_kept(
    uploaded, product_with, monkeypatch, django_capture_on_commit_callbacks
):
    image = uploaded(days_ago=31)
    original = image_cleanup.delete_if_unused

    def attach_first(pk):
        product_with(image)  # a client attaches it between the search and the delete
        return original(pk)

    monkeypatch.setattr(image_cleanup, "delete_if_unused", attach_first)

    assert cleanup(django_capture_on_commit_callbacks) == 0

    assert Image.objects.filter(pk=image.pk).exists()
    assert file_exists(image)


def test_attaching_an_image_the_cleanup_deleted_meanwhile_is_a_conflict(
    api_client, uploaded, product_with, monkeypatch
):
    # The other order: the request checked that the image exists, then the
    # cleanup deleted it before the product was saved. The foreign key refuses
    # the save, so no product ever points to a missing image.
    product = product_with(image=None)
    image = uploaded(days_ago=31)
    original_validate = ProductSerializer.validate

    def validate_then_cleanup_runs(self, attrs):
        attrs = original_validate(self, attrs)
        delete_unused_images(older_than=MONTH)
        return attrs

    monkeypatch.setattr(ProductSerializer, "validate", validate_then_cleanup_runs)

    response = api_client.patch(
        reverse("product-detail", args=[product.pk]),
        {"image": image.pk},
        format="json",
        **if_match(product),
    )

    assert response.status_code == 409
    assert not Image.objects.filter(pk=image.pk).exists()
    assert Product.objects.get(pk=product.pk).image is None


def test_attaching_an_image_already_cleaned_up_is_a_validation_error(
    api_client, uploaded, product_with
):
    product = product_with(image=None)
    image = uploaded(days_ago=31)
    delete_unused_images(older_than=MONTH)

    response = api_client.patch(
        reverse("product-detail", args=[product.pk]),
        {"image": image.pk},
        format="json",
        **if_match(product),
    )

    assert response.status_code == 400
    assert "image" in response.json()


def test_delete_refused_by_the_database_is_skipped(
    uploaded, monkeypatch, django_capture_on_commit_callbacks
):
    # A product attached in the instant after Django's own check: the foreign
    # key refuses the delete.
    kept = uploaded(days_ago=40)
    other = uploaded(days_ago=31)
    original_delete = Image.delete

    def refuse_first(self, *args, **kwargs):
        if self.pk == kept.pk:
            raise IntegrityError(1451, "Cannot delete or update a parent row")
        return original_delete(self, *args, **kwargs)

    monkeypatch.setattr(Image, "delete", refuse_first)

    assert cleanup(django_capture_on_commit_callbacks) == 1

    assert Image.objects.filter(pk=kept.pk).exists()
    assert not Image.objects.filter(pk=other.pk).exists()


def test_failing_file_deletion_does_not_stop_the_cleanup(
    uploaded, monkeypatch, django_capture_on_commit_callbacks, caplog
):
    first, second = uploaded(days_ago=40), uploaded(days_ago=31)
    storage = first.file.storage
    original_delete = storage.delete

    def fail_for_first(name):
        if name == first.file.name:
            raise PermissionError("read-only file system")
        return original_delete(name)

    monkeypatch.setattr(storage, "delete", fail_for_first)

    assert cleanup(django_capture_on_commit_callbacks) == 2

    assert not file_exists(second)
    assert any("read-only file system" in str(r.exc_info) for r in caplog.records if r.exc_info)


def test_deletion_is_logged_with_the_ids(uploaded, django_capture_on_commit_callbacks, caplog):
    caplog.set_level(logging.INFO, logger="catalog")
    image = uploaded(days_ago=31)

    cleanup(django_capture_on_commit_callbacks)

    [record] = [r for r in caplog.records if getattr(r, "event", None) == "unused_images_deleted"]
    assert (record.count, record.ids) == (1, [image.pk])


def test_nothing_deleted_is_not_logged(db, django_capture_on_commit_callbacks, caplog):
    caplog.set_level(logging.INFO, logger="catalog")

    cleanup(django_capture_on_commit_callbacks)

    assert not [r for r in caplog.records if getattr(r, "event", None) == "unused_images_deleted"]


# The Celery task and its schedule


@pytest.mark.parametrize(("retention_days", "deleted"), [(7, 1), (30, 0)])
def test_task_uses_the_retention_setting(
    uploaded, settings, django_capture_on_commit_callbacks, retention_days, deleted
):
    settings.UNUSED_IMAGE_RETENTION_DAYS = retention_days
    uploaded(days_ago=10)

    with django_capture_on_commit_callbacks(execute=True):
        assert delete_unused_images_task() == deleted


def test_task_is_scheduled_daily():
    celery_app.loader.import_default_modules()  # what a worker does on start
    entry = celery_app.conf.beat_schedule["delete-unused-images"]

    # The name the schedule sends is one a worker knows, and it is our task.
    assert entry["task"] == delete_unused_images_task.name
    assert entry["task"] in celery_app.tasks
    schedule = entry["schedule"]
    assert (schedule.hour, schedule.minute) == ({3}, {30})
    assert schedule.day_of_week == set(range(7))


# The management command


def test_command_deletes_with_the_given_age(uploaded, django_capture_on_commit_callbacks, capsys):
    image = uploaded(days_ago=10)

    with django_capture_on_commit_callbacks(execute=True):
        call_command("delete_unused_images", "--days", "7")

    assert not Image.objects.filter(pk=image.pk).exists()
    assert "Deleted 1 unused image(s) older than 7 day(s)." in capsys.readouterr().out


def test_command_refuses_to_delete_images_just_uploaded(db):
    with pytest.raises(CommandError, match="at least 1"):
        call_command("delete_unused_images", "--days", "0")
