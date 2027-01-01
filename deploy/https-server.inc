server_tokens off;
access_log off;
ssl_protocols TLSv1.2 TLSv1.3;
client_max_body_size 12m;
add_header X-Content-Type-Options nosniff always;
add_header X-Frame-Options DENY always;
add_header Referrer-Policy no-referrer always;
add_header Content-Security-Policy "frame-ancestors 'none'; base-uri 'self'; object-src 'none'" always;
limit_req_status 429;
proxy_set_header Host $host;
proxy_set_header X-Forwarded-Host $host;
proxy_set_header X-Forwarded-Proto https;
proxy_set_header X-Forwarded-For $remote_addr;
proxy_set_header X-Real-IP $remote_addr;
proxy_set_header Forwarded "";
proxy_set_header Connection "";
proxy_http_version 1.1;
proxy_cookie_flags memora secure httponly samesite=strict;
proxy_read_timeout 300s;
proxy_buffering off;
location = /api/auth/login {
    limit_req zone=memora_login burst=4 nodelay;
    proxy_pass http://127.0.0.1:3000;
}
location / {
    limit_req zone=memora_http burst=60 nodelay;
    proxy_pass http://127.0.0.1:3000;
}
