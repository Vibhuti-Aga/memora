"""Display the current public URL only after verifying HTTPS and login protection."""
import http.client
import ipaddress
from pathlib import Path
import socket
import sys

import boto3

from connect import HOST, INSTANCE, PROFILE, REGION


def main():
    session = boto3.Session(profile_name=PROFILE, region_name=REGION)
    ec2 = session.client("ec2")
    response = ec2.describe_instances(InstanceIds=[INSTANCE])
    reservation = response["Reservations"][0]
    host = reservation["Instances"][0]
    if reservation["OwnerId"] != HOST["owner"]:
        sys.exit("Unexpected AWS project.")
    if host["State"]["Name"] != "running" or not host.get("PublicIpAddress"):
        sys.exit("Memora is offline or starting. Check the instance in Mumbai.")
    ip = str(ipaddress.IPv4Address(host["PublicIpAddress"]))
    saved = Path(__file__).with_name(".duckdns-host")
    if saved.exists():
        name = saved.read_text().strip()
        if not name.endswith(".duckdns.org") or socket.gethostbyname(name) != ip:
            sys.exit("DNS has not updated to this instance yet. Retry shortly.")
        ip = name
    for path, expected in [("/", 200), ("/api/documents", 401)]:
        conn = http.client.HTTPSConnection(ip, timeout=8)
        try:
            conn.request("GET", path, headers={"X-Memora": "web"})
            if conn.getresponse().status != expected:
                sys.exit("Unexpected response. Check memora-https before signing in.")
        except (OSError, http.client.HTTPException):
            sys.exit("HTTPS is not ready. Retry in a minute.")
        finally:
            conn.close()
    print(f"https://{ip}/")


if __name__ == "__main__":
    main()
