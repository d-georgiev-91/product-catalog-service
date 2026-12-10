"""
Docker's health check for the API container: exits 0 when the service is ready.

The image has no curl, so this uses Python's standard library. Django rejects
requests for host names outside DJANGO_ALLOWED_HOSTS, so the check asks for
the first allowed name instead of "localhost", which production may not allow.
"""

import os
import sys
import urllib.request

URL = "http://127.0.0.1:8000/api/health/"


def host_header(allowed_hosts: str) -> str:
    first = allowed_hosts.split(",")[0].strip()
    # ".example.com" allows example.com and its subdomains; "*" allows any name.
    return first.lstrip(".").replace("*", "localhost") or "localhost"


def main() -> int:
    host = host_header(os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost"))
    request = urllib.request.Request(URL, headers={"Host": host})
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return 0 if response.status == 200 else 1
    except OSError:  # refused, timed out, or an HTTP error such as 503
        return 1


if __name__ == "__main__":
    sys.exit(main())
