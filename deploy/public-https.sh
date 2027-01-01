#!/bin/bash
# Run as root only after accepting the Let's Encrypt subscriber agreement.
set -euo pipefail
umask 077
metadata=http://169.254.169.254/latest
token=$(curl --noproxy '*' -fsS --max-time 5 -X PUT -H 'X-aws-ec2-metadata-token-ttl-seconds: 60' "$metadata/api/token")
ip=$(curl --noproxy '*' -fsS --max-time 5 -H "X-aws-ec2-metadata-token: $token" "$metadata/meta-data/public-ipv4")
[[ $ip =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]]
rm -f /run/memora-address
systemctl is-active --quiet memora-stop.timer
systemctl show memora@api -p Environment | grep -q 'MEMORA_DISABLE_REGISTRATION=1'
store=/var/lib/memora-tls
host=$ip
profile=(--profile shortlived)
if [[ -s /etc/memora-duckdns ]]; then
    host=$(cat /run/memora-duckdns)
    [[ $host =~ ^[a-z0-9-]+\.duckdns\.org$ ]]
    profile=()
fi
cert="$store/certificates/$host"
if ! openssl x509 -in "$cert.crt" -noout -checkend 10800 >/dev/null 2>&1; then
    /usr/local/bin/lego run --path "$store" --accept-tos --account-id memora --domains "$host" "${profile[@]}" --tls
fi
cat > /etc/nginx/memora.conf <<CONF
user nginx;
worker_processes auto;
events { worker_connections 1024; }
http {
    include /etc/nginx/https-proxy.conf;
    server {
        listen 443 ssl default_server;
        server_name $host;
        if (\$host != "$host") { return 421; }
        ssl_certificate $cert.crt;
        ssl_certificate_key $cert.key;
        include /etc/nginx/https-server.inc;
    }
}
CONF
/usr/sbin/nginx -t -c /etc/nginx/memora.conf
echo "$host" > /run/memora-address
exec /usr/sbin/nginx -c /etc/nginx/memora.conf -g 'daemon off;'
