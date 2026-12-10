from django.urls import path

from catalog import views

urlpatterns = [
    path("categories/", views.CategoryListCreateView.as_view(), name="category-list"),
    path("categories/<int:pk>/", views.CategoryDetailView.as_view(), name="category-detail"),
    path("products/", views.ProductListCreateView.as_view(), name="product-list"),
    path("products/search/", views.ProductSearchView.as_view(), name="product-search"),
    path("products/<int:pk>/", views.ProductDetailView.as_view(), name="product-detail"),
    path("images/", views.ImageUploadView.as_view(), name="image-upload"),
    path("images/<int:pk>/", views.ImageDetailView.as_view(), name="image-detail"),
    path("images/<int:pk>/file/", views.image_file, name="image-file"),
]
