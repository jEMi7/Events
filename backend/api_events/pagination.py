from rest_framework.pagination import PageNumberPagination


class Pagination(PageNumberPagination):
    """100 per page by default; the frontend asks for larger pages with ?page_size=."""
    page_size = 100
    page_size_query_param = 'page_size'
    max_page_size = 2000
