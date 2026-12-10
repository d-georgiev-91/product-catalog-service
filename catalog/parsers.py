import io
import re

from rest_framework.exceptions import ParseError
from rest_framework.parsers import JSONParser, get_encoding

# Our documents are one or two levels deep; this leaves plenty of room.
MAX_JSON_DEPTH = 32

# A JSON string, escapes included. Brackets inside strings are text, not nesting.
JSON_STRING = re.compile(r'"(?:[^"\\]|\\.)*"', re.DOTALL)
BRACKET = re.compile(r"[\[\]{}]")


def is_nested_too_deeply(text: str, limit: int = MAX_JSON_DEPTH) -> bool:
    depth = 0
    for bracket in BRACKET.finditer(JSON_STRING.sub("", text)):
        if bracket.group() in "[{":
            depth += 1
            if depth > limit:
                return True
        else:
            depth -= 1
    return False


class SafeJSONParser(JSONParser):
    """DRF's JSON parser, refusing documents nested deeper than MAX_JSON_DEPTH.

    Python's json module parses nested documents recursively. How deep it
    gets before failing depends on the machine's stack size: with the usual
    8 MB, [[[[...]]]] nested a hundred thousand levels raises RecursionError
    (a 500, as DRF only turns ValueError into a 400); with a larger stack it
    is parsed. A limit of our own, checked before parsing, gives the same
    answer everywhere and never lets the parser recurse that deep.
    """

    def parse(self, stream, media_type=None, parser_context=None):
        content = stream.read()
        # DRF's own choice of charset, which also refuses compression codecs.
        encoding = get_encoding(parser_context or {})
        try:
            text = content.decode(encoding)
        except UnicodeDecodeError as error:
            raise ParseError(f"JSON parse error - {error}") from None
        if is_nested_too_deeply(text):
            raise ParseError(
                f"JSON parse error - the document is nested more than {MAX_JSON_DEPTH} levels deep."
            )
        return super().parse(io.BytesIO(content), media_type, parser_context)
