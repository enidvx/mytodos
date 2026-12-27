# Nginx reverse proxy

These examples assume MyTodos is listening on `127.0.0.1:8000`, Nginx terminates HTTPS, and the server has a trusted TLS certificate. In both cases, retain `MYTODOS_COOKIE_SECURE=1` in the MyTodos service environment.

The live household updates use Server-Sent Events. The proxy settings below disable response buffering and allow the event stream to remain open.

## Serve MyTodos at `/`

Leave `MYTODOS_BASE_PATH` unset (or empty). Use this `server` block for a hostname dedicated to MyTodos:

```nginx
server {
    listen 443 ssl;
    server_name todos.example.com;

    ssl_certificate /etc/letsencrypt/live/todos.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/todos.example.com/privkey.pem;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Connection "";
        proxy_buffering off;
        proxy_read_timeout 1h;
    }
}
```

The app is available at `https://todos.example.com/`.

## Serve MyTodos at `/mytodos`

Set the application base path in the systemd service:

```sh
sudo systemctl edit mytodos
```

Add this override, save, and close the editor:

```ini
[Service]
Environment=MYTODOS_BASE_PATH=/mytodos
```

Reload and restart MyTodos, then verify the upstream response before testing Nginx:

```sh
sudo systemctl daemon-reload
sudo systemctl restart mytodos
sudo systemctl show mytodos --property=Environment
curl -i http://127.0.0.1:8000/mytodos/
```

The environment output must include `MYTODOS_BASE_PATH=/mytodos`; the `curl` request should return `200` with `Content-Type: text/html`. If it returns `{"error":"Not found"}`, the running server does not have the prefix configured or is still running an older `server.py`. Check the service environment and confirm the deployed copy of `server.py` is current.

Use this `server` block. **Do not add a trailing slash to `proxy_pass`**: Nginx must forward the `/mytodos/` prefix to the application.

```nginx
server {
    listen 443 ssl;
    server_name todos.example.com;

    ssl_certificate /etc/letsencrypt/live/todos.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/todos.example.com/privkey.pem;

    location = /mytodos {
        return 308 /mytodos/;
    }

    location ^~ /mytodos/ {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Connection "";
        proxy_buffering off;
        proxy_read_timeout 1h;
    }
}
```

The app is available at `https://todos.example.com/mytodos/`. Other Nginx locations on the same hostname are not proxied to MyTodos.

Validate and reload Nginx after installing either configuration:

```sh
sudo nginx -t
sudo systemctl reload nginx
```
