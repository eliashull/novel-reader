# Publishing: Server Setup for novel.utah.edu/library

This guide is for whoever runs the web server for novel.utah.edu. It describes everything the NOVEL library needs on the server: where its files go, the one service it uses (MeiliSearch, for search), and the Apache settings that connect the two. The last section applies the same steps to the test server.

## What's being published

The library is a **static website**: HTML, CSS, JavaScript, images and JSON files, with no application code running on the server. The pipeline builds it as one folder, `site/`, which becomes the `/library` section of novel.utah.edu:

| On the server | Address | What it is |
|---|---|---|
| `…/library/index.html` | https://novel.utah.edu/library/ | The library: every book, with search across all of them |
| `…/library/reader/` | https://novel.utah.edu/library/reader/?book=walsh-and-hoyt-neuro-ophthalmology | The reader, for one book at a time |
| `…/library/books/<book-id>/` | (loaded by the reader) | Each book's chapters, images and search records |
| — | https://novel.utah.edu/library/api/search | Search: Apache forwards it to MeiliSearch (below) |

Everything works without MeiliSearch: the pages fall back to searching each book's own `search-index.json` in the browser. MeiliSearch makes search fast and ranks results properly, especially across several large books, so it's recommended for the live site.

## What the server needs

- **Apache 2.4** with `mod_proxy`, `mod_proxy_http` and `mod_headers`, and HTTPS (already the case for novel.utah.edu).
- **MeiliSearch 1.2 or later**, running as a service and listening only on the server itself (`127.0.0.1:7700`), with a master key. It holds a copy of the books' search records (a few hundred MB of disk). Searching needs little memory, but **adding records needs a few hundred MB more for a while**: on a server shared with other services, allow **at least 2 GB of memory**, or use the settings under *Small servers* below.
- **Disk space** for the site (about 1 GB for three books, mostly images), MeiliSearch's data, and a second copy of the site during uploads. Keep a few GB free.
- **Python 3.8 or later** (standard library only) to load the search records into MeiliSearch with `index_search.py`, the pipeline's indexing script.

How it fits together:

```
browser ──HTTPS──▶ Apache ── static files from …/library/
                     │
                     └─ POST /library/api/search ──▶ MeiliSearch (127.0.0.1:7700, index "novel")
                        (Apache adds the search-only key; only searches are let through)
```

The key MeiliSearch requires is added by Apache, never sent to browsers, and it's a **search-only** key restricted to the library's index. The route accepts searches only, so nothing else in MeiliSearch can be reached from outside.

## 1. MeiliSearch

If MeiliSearch isn't installed yet, install a current 1.x release by following its documentation (https://www.meilisearch.com/docs/learn/self_hosted/install_meilisearch_locally), and run it as a systemd service along these lines:

```ini
# /etc/systemd/system/meilisearch.service
[Unit]
Description=MeiliSearch
After=network.target

[Service]
User=meilisearch
EnvironmentFile=/etc/meilisearch.env
ExecStart=/usr/local/bin/meilisearch --env production --http-addr 127.0.0.1:7700 --db-path /var/lib/meilisearch/data
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

```
# /etc/meilisearch.env  (owned by root, readable only by root: chmod 600)
MEILI_MASTER_KEY=<a long random value, e.g. from: openssl rand -base64 32>
```

Keep the master key out of the web folder, the pipeline files and any repository. Two more settings are recommended in the same file:

```
MEILI_NO_ANALYTICS=true                 # don't send anonymous usage data to Meilisearch
MEILI_HTTP_ADDR=127.0.0.1:7700          # equivalent to --http-addr above
```

### Small servers

With little memory (1 GB, say), indexing a large book can make the system run out and stop other services: on the test server it repeatedly stopped MySQL. Three things prevent it:

```
# 1. cap MeiliSearch's indexing (in /etc/meilisearch.env, then: sudo systemctl restart meilisearch)
MEILI_MAX_INDEXING_MEMORY=200Mb
MEILI_MAX_INDEXING_THREADS=1
```

```
# 2. a swap file, so a spike slows things down instead of stopping them (needs 2 GB free disk)
sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
echo 'vm.swappiness=10' | sudo tee /etc/sysctl.d/99-swappiness.conf && sudo sysctl -p /etc/sysctl.d/99-swappiness.conf
```

3. index in smaller batches: `index_search.py … --batch 50`.

Check that MeiliSearch listens only locally:

```
sudo ss -ltnp | grep 7700          # should show 127.0.0.1:7700, not 0.0.0.0 or *
```

## 2. The files

Copy the contents of the pipeline's `site/` folder into the folder Apache serves as `/library` (for example `/var/www/html/library/` if the document root is `/var/www/html`; follow the server's layout). The files must be readable by Apache.

One file on the server isn't part of the build: `reader/config.js` (step 5). Builds never create or overwrite it, but replacing the whole `reader` folder would remove it, so copy new files over the old ones rather than deleting the folder first.

## 3. Load the books into search

Sessions on the server that use the master key start by loading it into the session, without it appearing on screen or in the shell history. When it's kept in `/etc/meilisearch.env` (step 1), read it from there:

```
export MEILI_MASTER_KEY="$(sudo grep -oP '^MEILI_MASTER_KEY=\K.*' /etc/meilisearch.env | tr -d '"'"'"' ')"
# or type/paste it:  read -rs MEILI_MASTER_KEY && export MEILI_MASTER_KEY
curl -s -H "Authorization: Bearer $MEILI_MASTER_KEY" http://127.0.0.1:7700/version
```

(the second line should print the version). Then, with `index_search.py` copied anywhere on the server:

```
python3 index_search.py /var/www/html/library/books/*/search-index.json
```

It creates the index `novel` on first use and prints one line per book. Each run replaces only that book's records, so it's safe to repeat. If MeiliSearch restarts or stops answering for a moment, the script waits for it (up to a minute) before giving up.

To check the result, compare the number of records per book in MeiliSearch with each book's `search-index.json`:

```
curl -s -X POST -H "Authorization: Bearer $MEILI_MASTER_KEY" -H "Content-Type: application/json" \
  http://127.0.0.1:7700/indexes/novel/search --data '{"q": "", "limit": 0, "facets": ["book"]}'
for f in /var/www/html/library/books/*/search-index.json; do python3 -c "import json,sys; print(sys.argv[1].split('/')[-2], len(json.load(open(sys.argv[1]))))" "$f"; done
```

## 4. A search-only key for Apache

```
curl -s -X POST http://127.0.0.1:7700/keys \
  -H "Authorization: Bearer $MEILI_MASTER_KEY" -H "Content-Type: application/json" \
  --data '{"name": "novel-library-search", "description": "Search only, for /library (added by Apache)", "actions": ["search"], "indexes": ["novel"], "expiresAt": null}' \
  | python3 -c "import sys, json; print(json.load(sys.stdin)['key'])"
```

It prints the key to use in step 5. It can search the `novel` index and nothing else. To list or delete keys later: `curl -s -H "Authorization: Bearer $MEILI_MASTER_KEY" http://127.0.0.1:7700/keys`.

## 5. Apache and the page settings

Turn on the modules (most may be on already):

```
sudo a2enmod proxy proxy_http headers
```

In the HTTPS virtual host for novel.utah.edu, add this, with the key from step 4 in place of `SEARCH_KEY`:

```apache
    # NOVEL library search: searches only, with the search-only key added here (never sent to browsers)
    <Location "/library/api/search">
        Require method POST
        ProxyPass "http://127.0.0.1:7700/indexes/novel/search"
        ProxyPassReverse "http://127.0.0.1:7700/indexes/novel/search"
        RequestHeader set Authorization "Bearer SEARCH_KEY"
        # optional: only this site's pages may read the results (MeiliSearch allows any site by default)
        Header always unset Access-Control-Allow-Origin
    </Location>
```

```
sudo apache2ctl configtest && sudo systemctl reload apache2
```

Nothing changes unless `configtest` reports `Syntax OK`.

Then tell the pages to use it, with `reader/config.js` (the library page reads the same file):

```
echo "window.NOVEL_CONFIG = { search: { endpoint: '/library/api/search' } };" \
  | sudo tee /var/www/html/library/reader/config.js
```

## 6. Test

```
# a search: should print results ("hits")
curl -s -X POST https://novel.utah.edu/library/api/search \
  -H "Content-Type: application/json" --data '{"q": "papilledema", "limit": 1}' | head -c 400; echo

# anything but a search: should be refused (403)
curl -s -o /dev/null -w "%{http_code}\n" https://novel.utah.edu/library/api/search
```

In a browser, open https://novel.utah.edu/library/ and search. In the developer tools (F12, Network), searches go to `api/search` with status 200, and the request carries no `Authorization` header (Apache adds it on the server).

## Updating a book

When the pipeline builds a new or updated book:

1. Copy the new `site/` to the server, keeping `reader/config.js`. Users without write access to the web folder upload to a folder of their own, then copy it into place:

   ```
   rm -rf ~/library-upload && mkdir ~/library-upload          # on the server
   pscp -i key.ppk -r "…\site\*" user@server:library-upload/  # from Windows (or scp/rsync)
   sudo rsync -a --delete --exclude reader/config.js ~/library-upload/ /var/www/html/library/
   rm -rf ~/library-upload                                     # free the space again
   ```

   `--delete` removes files that are no longer part of the build; `--exclude` keeps the server's `config.js`.
2. Re-index that book (after the `read` line in step 3): `python3 index_search.py …/library/books/<book-id>/search-index.json`.

To take a book down, delete its folder, rebuild the library page without it, and remove its records: `curl -s -X POST http://127.0.0.1:7700/indexes/novel/documents/delete -H "Authorization: Bearer $MEILI_MASTER_KEY" -H "Content-Type: application/json" --data '{"filter": "book = \"<book-id>\""}'`.

## The test server

The test server (an AWS t3.micro: Ubuntu 24.04, Apache, MeiliSearch 1.45, and a WordPress site at its root) mirrors production, so the steps above apply as written, with these differences:

- It's served over plain `http://` at its IP address, and its Apache settings are in `/etc/apache2/sites-available/000-default.conf`.
- Its web root is `/var/www/html/wordpress`, so the site lives at `/var/www/html/wordpress/library/` and opens at `http://<test server>/library/`. WordPress's own address handling leaves `/library/` alone, because it's a real folder, and the search route is handled by Apache before WordPress sees it.
- With 1 GB of memory, it needs the *Small servers* settings above, and its disk was enlarged from 8 GB to 20 GB (EC2 → Volumes → Modify volume; then `sudo growpart /dev/nvme0n1 1 && sudo resize2fs /dev/nvme0n1p1`).

**Retiring the old preview and `/wh/`.** Before (or after) setting up `/library`:

```
sudo rm -rf /var/www/html/novel-preview /var/www/html/wh
sudo nano /etc/apache2/sites-available/000-default.conf
#   delete the two old lines:  ProxyPass /api/search …/indexes/wh/search
#                              ProxyPassReverse /api/search …/indexes/wh/search
sudo apache2ctl configtest && sudo systemctl reload apache2
```

and, once you have the master key, delete the old search index:

```
curl -s -X DELETE -H "Authorization: Bearer $MEILI_MASTER_KEY" http://127.0.0.1:7700/indexes/wh
```

**Finding the master key.** It was set when MeiliSearch was installed, usually in one of these:

```
sudo systemctl cat meilisearch | grep -i master
sudo grep -i master /etc/meilisearch.env /etc/meilisearch.toml /etc/default/meilisearch 2>/dev/null
```

**If it can't be found,** set a new one. MeiliSearch keeps its data; the old keys stop working, and the only thing that used them was the old `/wh/` search, which is being removed:

```
openssl rand -base64 32                          # copy the new key somewhere safe
sudo systemctl edit meilisearch
#   in the editor, add:
#   [Service]
#   Environment="MEILI_MASTER_KEY=<the new key>"
sudo systemctl restart meilisearch
```

If the service's start line already has `--master-key …` in it, change it there instead (`sudo systemctl edit --full meilisearch`), since that takes precedence over the environment.
