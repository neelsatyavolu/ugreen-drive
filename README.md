# ugreen-drive

A fast web file browser for Ugreen NAS (UGOS Pro). Sign in with your NAS account and browse, upload, preview and share your shared folders from any browser, with the same permissions you have in UGOS.

It's a fork of [InFocus Drive](https://github.com/neelsatyavolu/infocus-drive), which runs in production for a student media program, with the school-specific parts taken out and setup reduced to pasting one file into the UGOS Docker app.

**Stack:** FastAPI (Python 3.12) · vanilla ES modules (no framework, no build step) · nginx · one Docker image · a SwiftUI Mac app with a Go helper

## Features

- **NAS sign-in.** Use your UGOS username and password, including UGOS two-factor codes. Every file operation runs as that NAS user, so UGOS permissions stay in charge.
- **More ways to sign in (optional).** Admins can turn on Google sign-in or emailed codes in Settings, and link each email to a NAS account.
- **File manager.** List and grid views, a folder tree, drag-and-drop moves, rename, new folder, delete to the shared folder's Recycle Bin, search, and folders downloaded as ZIP.
- **Personal folders.** UGOS personal folders appear next to the shared folders. Encrypted ones can be unlocked with the UGOS encryption password or key file.
- **Big uploads.** Chunked, parallel and resumable, with several upload worker processes so one CPU core isn't the limit. Folder uploads can replace or merge, and merge skips files that haven't changed.
- **Previews.** Images, video and audio (with seeking), PDF, text and Markdown. Video thumbnails come from ffmpeg.
- **Share links.** Expiring public links for a file or a whole folder.
- **LAN fast path.** When your browser, the Mac app or `ugd` can reach the NAS directly, it switches to the LAN address and skips the tunnel. `ugd whoami` shows which route the CLI uses; `--route internet` turns it off.
- **Mac app.** A menu-bar app keeps the drive mounted in Finder at home and away, signed in with your NAS account, with live upload progress, an optional hourly backup of Mac folders to the drive, and automatic updates. See [docs/MAC-APP.md](docs/MAC-APP.md).
- **Claude connector.** Use your files from Claude on the web, desktop or phone, read only or with changes, as your own NAS account. Off until an admin turns it on.
- **Settings in the browser.** Name, public address, sign-in methods and linked people are set from the web UI, not config files.

## Set it up

You need a Ugreen NAS on UGOS Pro and an admin account on it. Either let an AI coding agent (Claude Code, Codex and the like) do the install over SSH, or click through it yourself in about ten minutes.

### With an AI agent

1. In UGOS, install **Docker** from the **App Center**, and turn on **SSH** in **Control Panel → Terminal**.
2. Give your agent this, filled in:

   > Install ugreen-drive on my Ugreen NAS at 192.168.1.50 (admin account `admin`, password in my password manager at `op://Private/NAS/password`). Get the CLI with `curl -fsSL https://raw.githubusercontent.com/neelsatyavolu/ugreen-drive/main/cli/install.sh | sh` (on Windows, in PowerShell: `irm https://raw.githubusercontent.com/neelsatyavolu/ugreen-drive/main/cli/install.ps1 | iex`), read `ugd help agents`, then run `ugd install`. Call the drive "Family Drive". *(For access away from home, add: the Cloudflare Tunnel token is at `op://Private/Tunnel/credential` and its public hostname is drive.example.com.)*

The agent runs `ugd install`, which signs in to the NAS over SSH, writes the project to `/volume1/docker/ugreen-drive`, starts it, and checks that the drive answers on the home network and at the public address. It reads the password and token from your password manager (or asks you), never from its command line. Then it signs `ugd` in (you approve in the browser) and, on a Mac, installs the menu-bar app. Running `ugd install` again later updates the drive and keeps its settings.

`ugd install` also works by hand: `ugd install admin@192.168.1.50 --check` tests the NAS without changing anything, and `ugd help install` lists the options.

### By hand

Everything after step 3 happens in the browser.

1. **Install Docker.** In UGOS, open **App Center**, find **Docker** and install it.
2. **Add the project.** Open **Docker → Project → Create**. Name it `ugreen-drive`, pick a folder such as `/volume1/docker/ugreen-drive`, and paste [`docker-compose.yml`](docker-compose.yml) from this repo. If the NAS has more than one storage volume, add a line for each (`- /volume2:/data/volume2`).
3. **Deploy.** Click **Deploy** and wait for the image to download (a minute or two).
4. **Open it.** Go to `http://<NAS-IP>:8790` (the NAS's address is in UGOS → Control Panel → Network, or in the Ugreen app) and sign in with your UGOS username and password.
5. **Follow the setup page.** The first time an admin signs in, the drive asks three things:
   - **Name:** what people see on the sign-in page.
   - **Away from home:** keep it home-only, or paste a [Cloudflare Tunnel](https://one.dash.cloudflare.com/) install command. The drive runs the tunnel itself and checks that your public address reaches it. You don't edit the compose file or open ports on your router.
   - **People:** everyone signs in with their own UGOS account and sees only what UGOS lets them see.

The first start also creates its own secrets in the project's `config` folder, so there is nothing else to fill in. You can open the setup page again from **Settings**.

**On a Mac:** in the drive, open **Connect in Finder** and paste the install line into Terminal. The menu-bar app opens, you click **Sign in**, approve it in the browser, and the drive appears in Finder. The app can also back up a Mac folder to the drive every hour. To use the NAS's own SMB server instead, see [docs/FINDER-NETWORK-DRIVE.md](docs/FINDER-NETWORK-DRIVE.md).

### Remote access, in more detail

Setup walks through this, but here are the same steps for reference:

1. Put a domain on Cloudflare (the free plan is fine).
2. In [Cloudflare Zero Trust](https://one.dash.cloudflare.com/), open **Networks → Tunnels → Create a tunnel**, choose **Cloudflared**, and name it.
3. Copy any of the install commands Cloudflare shows. Paste it into the drive's setup page (or **Settings → Remote access**); the drive keeps only the token.
4. Under **Public hostname**, add for example `drive.example.com` with service type **HTTP** and URL `localhost:8790`.
5. Enter `https://drive.example.com` as the public address in setup. **Save and check** waits for the tunnel to connect, then fetches the address from the NAS to make sure it reaches this drive.

To reach the UGOS web interface from anywhere too, add a second public hostname to the same tunnel, for example `ugos.example.com` with URL `localhost:9999`, and pass `--ugos-url https://ugos.example.com` to `ugd install` so the sidebar's UGOS link opens it.

Browsers on your home network still switch to the LAN address on their own, so big transfers at home skip the tunnel. If you already run `cloudflared` elsewhere, leave the token empty and point that tunnel at `http://<NAS-IP>:8790` instead.

### Google sign-in or email codes (optional)

Open **Settings** (shown to NAS administrators).

- **Google:** create an OAuth web client in Google Cloud (APIs & Services → Credentials). Use the redirect URI shown in Settings, which is `<public address>/auth/callback`. Paste the client ID and secret.
- **Email codes:** add a [Resend](https://resend.com) API key and a sender on a verified domain.
- **People:** link each email to a NAS account. Only linked emails can sign in this way. To add a person who has no NAS account, create one in UGOS → Control Panel → User first.

### Use it from Claude (optional)

Needs an `https` public address.

1. In **Settings → Claude connector**, turn on **Allow connections from Claude**.
2. In Claude, open the connector settings, add a custom connector and enter `https://<your drive>/mcp`.
3. Sign in to the drive and choose **Read only** or **Read and change**.

Claude works as your NAS account, in shared folders only. It can find and read text, PDFs with text, and images. It can also download any file. With **Read and change** it can upload and replace files (up to 100 MB each), create folders, rename and move. It can't delete, make public share links, or open personal folders or the recycle bin. Files it opens are sent to Anthropic, and a file can contain text written to mislead an AI, so prefer read only for folders other people can write to.

Revoke a connection under **Mac app & CLI → Signed-in apps**. A connection also ends after 30 days unused, and after 90 days in any case.

Files move through links that work for 10 minutes, or once for an upload. Claude's sandbox can use them only if your Claude settings let it reach your drive: under **Settings → Capabilities**, look for network access and allow the drive's domain. Without that, Claude gives you the download link, or the folder's page to add the file yourself.

If Claude can't reach the drive, look at **Security → Events** in Cloudflare for blocked requests to `/mcp`, `/token`, `/register` or `/.well-known/`, and allow [Anthropic's addresses](https://platform.claude.com/docs/en/api/ip-addresses) there.

### Updating

In UGOS, open **Docker → Project → ugreen-drive** and pull the latest image (or redeploy). Settings and sign-in state stay in the `config` folder.

### Optional environment variables

Everything can be set in the web UI, but env values work as defaults: `PUBLIC_BASE_URL`, `DRIVE_NAME`, `LAN_ORIGIN`, `WEB_PORT` (default 8790), `TUNNEL_TOKEN`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `RESEND_API_KEY`, `RESEND_FROM_EMAIL`, `SESSION_SECRET`, `RECYCLE_PURGE_ENABLED`. See [`.env.example`](.env.example).

## How it works

```
browser ──► (Cloudflare Tunnel, run by the drive) ──► nginx :8790 ──► FastAPI (unix socket) ──► /volumeN (as the signed-in NAS user)
                                         │                  │
                                         └► upload workers  └► UGOS API 127.0.0.1:9999 (password + 2FA check)
```

The container runs as root with only `SETUID`/`SETGID` so it can switch to the signed-in NAS user for each file operation. It reads the NAS's accounts and shared-folder list read-only from `/etc`. More detail is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Development

```bash
python3 -m venv .venv && .venv/bin/pip install -r app/requirements.txt pytest
(cd cli && go test ./...)               # ugd, the Mac app's helper
(cd mac && swift test)                 # the Mac app
.venv/bin/python -m pytest -q          # backend tests
node --test tests/*.cjs                # frontend tests (markdown test needs jsdom)
.venv/bin/python scripts/dev_server.py # local UI on http://127.0.0.1:8787, admin / dev
```

The dev server uses sample files in a temp folder and a fake sign-in. Never run it on a NAS.

Contributor and coding-agent notes are in [AGENTS.md](AGENTS.md). The look follows [DESIGN.md](DESIGN.md).

## Security

Report vulnerabilities privately through GitHub Security Advisories, not public issues.

## License

MIT. See [LICENSE](LICENSE).
