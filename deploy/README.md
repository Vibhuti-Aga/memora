# Memora on-demand host

Copy `deploy/host.example.json` to `deploy/host.json` on your workstation.
Set the instance ID, numeric project ID and independently verified SSH host
public key. Set INSTANCE_ID in the shell for the lifecycle commands below.
Use Python with boto3[crt] installed. On EC2, set ORIGINALS_BUCKET in the
application .env to the existing originals bucket before starting services.

## Public HTTPS

Start the Mumbai instance and wait for startup. From this workstation run
`python deploy/url.py` from the project root.
The helper reads the current EC2 address and verifies TLS and anonymous access
checks before printing the link. Never use a saved IP after a stop/start.
Only sign in on the current address. Sign out before stopping the host.

The security group permits public TCP 443 only. memora-https.service runs
public-https.sh as /usr/local/sbin/memora-https and memora-url as its startup
check. Both executables are root-owned. Nginx loads https-proxy.conf and
https-server.inc from /etc/nginx. Lego v5 uses TLS-ALPN-01 to obtain a
short-lived IP certificate on boot when needed. Keep /var/lib/memora-tls
private. If issuance fails, check journalctl -u memora-https through SSH.
Build the public frontend with NEXT_PUBLIC_DISABLE_REGISTRATION=1 and set
MEMORA_DISABLE_REGISTRATION=1 in the memora@api service drop-in.
Keep the local databases stopped.

## Private administration

Target a single x86-64 Linux host in ap-south-1 with Docker Compose,
Python 3.13, Node 20.20 or compatible, and systemd. Keep application and database ports private.
Use a private administration tunnel to localhost port 3000. Configure timed
shutdown before starting a session. Stopping compute leaves disk charges.

Install the application at /opt/memora for the unprivileged memora user.
Create .venv, install requirements.txt (CPU PyTorch), run npm ci --prefix web
and npm --prefix web run build. Keep .env outside version control with mode
0600. Preserve the database credentials, schema settings and calendar key.
Use an instance role instead of copying local AWS login files. Grant only
SQS GetQueueUrl, SendMessage, ReceiveMessage and DeleteMessage on memora-graph
and S3 GetObject, PutObject and DeleteObject on the originals/ prefix.
The template uses role credentials and the Mumbai bucket. The local
launcher uses the memora profile.

## Transfer

1. Match Docker image versions and architecture on both machines. Pull the
   Compose images on the destination without starting them. Use a fresh host.
2. Stop API, frontend and all workers on the source. Finish outstanding jobs.
   Run docker compose stop and then bash deploy/volumes.sh export /absolute/new-directory.
   Treat these archives as sensitive. They include user data and sessions.
3. Transfer through an authenticated encrypted channel to a private directory.
   Import only trusted archives with bash deploy/volumes.sh import /absolute/directory.
   The helper rejects existing destination volumes and checks for corruption.
4. Start docker compose up -d --wait. Verify Neo4j connectivity and run
   PYTHONPATH=src .venv/bin/alembic upgrade head. Compare document, account and
   graph counts with the source before enabling workers.
5. Install deploy/memora@.service in /etc/systemd/system, reload systemd and
   start memora@api and memora@web. Check /health on localhost:8000 and the
   web app on localhost:3000. Start memora@publish, memora@consume,
   memora@originals and memora@reminders. Use journalctl -u 'memora@*'
   for service logs. Keep only one deployment active against the queue.
6. Before accepting writes, roll back by stopping the destination services
   and bringing up the preserved source. After accepting writes, reconcile
   new data and object changes before switching back. Do not delete the
   source volumes during verification.

## Verification

The live check uses a synthetic workspace, a short-lived queue, the configured
LLM and the actual S3 bucket. Run from the local project with active memora
credentials, local databases and the embedding model available.

```bash
ORIGINALS_BUCKET=your-originals-bucket PYTHONPATH=src python scripts/aws_pipeline_smoke.py
```

CloudWatch alarms memora-backlog and memora-dead-letters monitor the oldest
queued message (900 seconds) and visible dead letters (one or more).
They have no notification destinations. Also inspect PostgreSQL for failed
graph_sync_jobs and staged originals because failures before publication
are invisible to SQS.

## Mumbai on-demand host

Instance `$INSTANCE_ID` uses the MemoraOnDemand instance profile.
Its only public port is HTTPS (443). The cloud-init boothook in boot.sh
installs a persistent systemd timer for two hours from each OS boot.
A reboot resets the timer. EC2 shutdown behavior is stop. The encrypted
30 GB root volume remains billable when stopped and is deleted on termination.

The boothook writes the timer state to the EC2 console on every boot.
Check the latest boot's output for `MEMORA_TIMER` lines showing
`ActiveState=active`, `Unit=poweroff.target` and `NextElapseUSecMonotonic=2h`.
Allow time for console output to refresh and check the boot timestamp.
Stop manually if the current boot cannot be verified.

Run Command returned AccessDenied before shell execution. Private SSH works
through Session Manager with an ephemeral EC2 Instance Connect key. SSH needs no inbound
rule, stored EC2 key pair or Instance Connect endpoint.
Keep the local databases and workers stopped after migration. Docker restarts
both destination databases with the unless-stopped policy. Systemd starts the
API, frontend and four workers at boot.

In the Mumbai EC2 console, select the instance and choose Instance state →
Start instance. Wait for Systems Manager to show Online. From this workstation
with an active memora profile, run the following from the repository root.

```bash
python deploy/connect.py
```

Keep the process running and open http://127.0.0.1:3000/ in the local browser.
Check http://127.0.0.1:8000/health after startup. Ctrl+C closes the tunnel.
Stop EC2 separately to save credits. The helper requires boto3 with login
support, OpenSSH and session-manager-plugin on PATH or in .venv/bin.
The host public key is pinned. Independently verify any replacement before
updating it. The current role already permitted the connection. For a dedicated
operator, scope SendSSHPublicKey to this instance and ec2-user, StartSession
to this instance and AWS-StartSSHSession, and TerminateSession to their own
sessions. SSH grants OS access, so restrict it to trusted operators.

Manual lifecycle commands for the memora profile follow.

```bash
aws ec2 start-instances --profile memora --region ap-south-1 --instance-ids $INSTANCE_ID
aws ec2 get-console-output --profile memora --region ap-south-1 --instance-id $INSTANCE_ID --latest --query Output --output text | grep -E 'MEMORA_TIMER|Cloud-init.*finished'
aws ec2 stop-instances --profile memora --region ap-south-1 --instance-ids $INSTANCE_ID
```

## Optional DuckDNS activation

Register a free name at https://www.duckdns.org/ first. While EC2 is running,
run `python deploy/setup_duckdns.py` once.
Enter the registered name and token in the terminal. The helper sends the
token over pinned SSH to /usr/local/sbin/activate-duckdns. Only the hostname
is saved locally. The host stores the token in /etc/memora-duckdns (0600).
Treat this as a credential for every name on the DuckDNS account.

The memora-duckdns unit updates DNS before HTTPS starts, and requests record
clearing on normal shutdown. Abrupt stops or network failures can leave stale
records. Check deploy/url.py before using the link after a restart. The URL
only works while the instance runs. Inspect memora-duckdns and memora-https
with journalctl if DNS propagation or certificate validation fails.
