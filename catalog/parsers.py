from rest_framework.exceptions import ParseError
from rest_framework.parsers import JSONParser


class SafeJSONParser(JSONParser):
    """DRF's JSON parser, answering 400 for documents nested too deeply.

    Python's json module raises RecursionError, not ValueError, for something
    like [[[[...]]]] nested a hundred thousand levels. DRF only turns
    ValueError into a 400, so without this such a request ends with a 500.
    """

    def parse(self, stream, media_type=None, parser_context=None):
        try:
            return super().parse(stream, media_type, parser_context)
        except RecursionError:
            raise ParseError("JSON parse error - the document is nested too deeply.") from None
