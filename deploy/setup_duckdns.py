"""Activate an already registered DuckDNS name over pinned SSH."""
from getpass import getpass
from pathlib import Path
import re
import sys

from connect import connect


def main():
    if not sys.stdin.isatty():
        sys.exit("Run interactively in a terminal.")
    label = input("Your registered DuckDNS name: ").strip().lower().removesuffix(".duckdns.org")
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label):
        sys.exit("Enter the name without https:// or a trailing slash.")
    token = getpass("DuckDNS token (hidden): ").strip()
    if not re.fullmatch(r"[A-Za-z0-9-]{20,100}", token):
        sys.exit("Invalid token format.")
    if connect(f"{label}\n{token}\n"):
        sys.exit("Activation failed. Check the host's HTTPS and DuckDNS service logs.")
    Path(__file__).with_name(".duckdns-host").write_text(label + ".duckdns.org")
    from url import main as check_url
    check_url()


if __name__ == "__main__":
    main()
