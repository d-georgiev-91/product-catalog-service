from rest_framework.pagination import PageNumberPagination


class DefaultPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = "page_size"
    # Upper bound, so a single request cannot ask for the whole table.
    max_page_size = 100
