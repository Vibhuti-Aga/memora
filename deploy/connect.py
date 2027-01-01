"""Open Memora on localhost through a private SSH session on the running host."""
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile

import boto3

HOST = json.loads(Path(__file__).with_name("host.json").read_text())
INSTANCE = HOST["instance"]
REGION = "ap-south-1"
PROFILE = "memora"
HOST_KEY = HOST["host_key"]


def proxy(public_key):
    session = boto3.Session(profile_name=PROFILE, region_name=REGION)
    plugin = shutil.which("session-manager-plugin") or str(
        Path(__file__).resolve().parents[1] / ".venv/bin/session-manager-plugin"
    )
    if not os.access(plugin, os.X_OK):
        raise SystemExit("Install the AWS Session Manager plugin first")
    result = session.client("ec2-instance-connect").send_ssh_public_key(
        InstanceId=INSTANCE, InstanceOSUser="ec2-user",
        SSHPublicKey=public_key.read_text().strip(), AvailabilityZone=REGION + "a",
    )
    if not result["Success"]:
        raise SystemExit("EC2 Instance Connect rejected the temporary key")
    ssm = session.client("ssm")
    request = dict(Target=INSTANCE, DocumentName="AWS-StartSSHSession",
                   Parameters={"portNumber": ["22"]})
    response = ssm.start_session(**request)
    try:
        name = "AWS_SSM_START_SESSION_RESPONSE"
        return subprocess.call(
            [plugin, name, REGION, "StartSession", PROFILE, json.dumps(request), ssm.meta.endpoint_url],
            env={**os.environ, name: json.dumps(response)},
        )
    finally:
        ssm.terminate_session(SessionId=response["SessionId"])


def connect(duckdns=None):
    with tempfile.TemporaryDirectory() as directory:
        key = Path(directory) / "identity"
        hosts = Path(directory) / "known_hosts"
        hosts.write_text(f"{INSTANCE} {HOST_KEY}\n")
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key], check=True)
        cmd = shlex.join([sys.executable, str(Path(__file__).resolve()), "--proxy", str(key) + ".pub"])
        ssh = [
            "ssh", "-F", "/dev/null", "-o", "ProxyCommand=" + cmd,
            "-o", "UserKnownHostsFile=" + str(hosts), "-o", "StrictHostKeyChecking=yes",
            "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes", "-o", "ExitOnForwardFailure=yes",
            "-o", "ServerAliveInterval=30", "-i", key,
        ]
        if duckdns is not None:
            return subprocess.run(
                ssh + ["-T", "ec2-user@" + INSTANCE, "sudo -n /usr/local/sbin/activate-duckdns"],
                input=duckdns, text=True,
            ).returncode
        return subprocess.call(ssh + [
            "-N",
            "-L", "127.0.0.1:3000:127.0.0.1:3000", "-L", "127.0.0.1:8000:127.0.0.1:8000",
            "ec2-user@" + INSTANCE,
        ])


if __name__ == "__main__":
    try:
        if len(sys.argv) == 3 and sys.argv[1] == "--proxy":
            sys.exit(proxy(Path(sys.argv[2])))
        sys.exit(connect())
    except KeyboardInterrupt:
        sys.exit(130)
