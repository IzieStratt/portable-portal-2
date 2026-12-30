# Private website

Puts the [browser version](../browser/README.md) online for people who have a link with a key. A Cloudflare Worker checks the key. A private R2 bucket, which can belong to another Cloudflare account, holds everything else.

**Uploading puts the game and a program compiled from Valve's code on a server.**

## How it works

- The link is `https://ADDRESS/enter#KEY`. A browser never sends the part after `#`, so the key stays out of logs, link previews and referrers. The page sends it once, gets a cookie that scripts cannot read, and removes the key from the address bar. The browser's own list of visited pages still has the link.
- Without the cookie, every address gives the same plain page, whether or not something is there.
- The Worker reads everything from the bucket with a key that cannot write, and passes it on. Browsers never talk to the bucket. Every piece of a game file is one request to the Worker, about 1,000 for the first load of a level and few after that, because the browser keeps them. When `listing.py` also made `ahead.pieces`, the first load takes about 50 instead. `DIRECT_LINKS=yes` in `website/settings.env` sends browsers to the bucket for game files instead, with links that work for an hour.
- The bucket holds the `.pieces` files from `browser/listing.py`, each under its version, and a folder for each release with the page, the program and the list of files. Nothing in it is ever overwritten. A release costs only the files that changed.
- The Worker's `RELEASE` setting picks the release. A page that is already open keeps the program it started with.
- Two people play online co-op through a room. The host picks co-op in the game's menu and gets a link, which does not contain the key. A friend can use it after opening the site once with the normal link. Each room is a Durable Object, `room.js`, that passes the game's packets between one host and one guest and stores nothing. Opening one needs the key, like everything else. Both players need the same release. When a connection drops, such as after `live`, the pages connect again and the game goes on.
- Cloudflare's free plan allows 100,000 Durable Object requests a day and counts 20 incoming packets as one. At full speed the host sends 20 a second and the guest 30, so all rooms together get about 11 hours of play a day.

## Setting up

Needs Node 22.19 or newer. Run `npm ci` in this folder first.

1. Make an empty R2 bucket and leave public access off.
2. Make two R2 API tokens for only that bucket: one with Object Read only, and one with Object Read & Write.
3. Run `node website/site.mjs setup ADDRESS` and fill in `website/settings.env`. The token that can write stays on this computer. What is empty there comes from the environment: `PORTAL2_SITE_S3_ENDPOINT`, `PORTAL2_SITE_BUCKET`, `PORTAL2_SITE_WRITE_KEY_ID`, `PORTAL2_SITE_WRITE_SECRET`, `PORTAL2_SITE_READ_KEY_ID` and `PORTAL2_SITE_READ_SECRET`. Without a read token, the website gets the one that can write.
4. Run `node website/site.mjs test-bucket`. It sends one small text file, checks that the tokens can do what the website needs and no more, and deletes the file.
5. Sign in to the account that has the domain with `npx wrangler login` in this folder. A computer where Wrangler is already signed in needs no other sign-in. The usual permissions are enough, and Cloudflare adds the DNS record and the certificate itself.

For `DIRECT_LINKS=yes`, the bucket also needs this CORS rule. Run `live` again after changing the setting.

```json
[ { "AllowedOrigins": [ "https://ADDRESS" ], "AllowedMethods": [ "GET" ], "AllowedHeaders": [ "range" ], "MaxAgeSeconds": 86400 } ]
```

Only `upload` and `test-bucket` need the token that can write. A computer that only runs `live` can leave it out.

## Using it

```
python3 browser/build.py --polished            # and browser/content.py retail, as in the browser version's README
node website/site.mjs check build_browser/retail
node website/site.mjs upload build_browser/retail
node website/site.mjs live RELEASE             # the website changes only now
node website/site.mjs link
```

`live` with an older release goes back to it. `new-key` replaces the key, and every older link and signed-in browser stops working. Two people who are playing co-op at that moment can go on until one of their connections drops. Someone who already downloaded files keeps them. Old releases stay in the bucket until someone deletes them there.

`test-assets/` holds the native builds' private game and shader archives. Uploads leave it alone. There is no automatic clean-up. Website clean-up may delete old releases under `releases/` and their unreferenced game data under `files/`, never `test-assets/`.

Uploading stops at a bucket that holds anything else.

## Test

`node tools/tests/website/site.mjs CONTENT` runs all of this on one computer with Cloudflare's local bucket. `--serve` keeps it running and prints a link to open. `node tools/tests/browser/coop.mjs LINK` then plays co-op there with two separate browsers.
