# The Mac app

A menu-bar app that puts the drive in Finder as a normal volume and can back up folders on your Mac to it (`/Volumes/<drive name>`, listed under **Locations**) and keeps it mounted, at home and away. It signs in with your NAS account through the drive's own web page, so it needs no SMB, no extra port and no NAS password stored on the Mac.

## Install

In the drive, open **Connect in Finder** in the sidebar and paste the install line into Terminal:

```sh
curl -fsSL https://drive.example.com/mac/install.sh | sh
```

The installer (`app/static/mac/install.sh`, served at `/mac/install.sh` with the drive's public address filled in) downloads `Ugreen-Drive-mac.zip` from the latest GitHub release, checks it against `SHA256SUMS`, installs `Ugreen Drive.app` to `/Applications` (or `~/Applications` without admin rights), pre-fills the drive's address and opens the app. Run it again to update. You can also download the zip from the releases page and type the address in the app. Needs macOS 13 or later.

The app is named after the drive: a drive called "Neel Drive" installs as `Neel Drive.app`. An app installed under another name renames itself on its next launch, and keeps the `ugd` link and **Start at login** pointing at it. Only the app folder's name changes; the signed app inside is the same.

## Use it

1. Click **Sign in**. Your browser opens the drive's approval page: sign in with your NAS account if asked, check that the code matches the one in the app, and click **Allow**.
2. The drive mounts. It remounts by itself on launch, after wake and when the network comes back. **Eject** in Finder (or **Disconnect**) stops it until you click **Connect**.
3. **Start at login** keeps it mounted after a restart (a LaunchAgent starts the app with `--background`).
4. **Updates are automatic.** Every hour the app checks the latest `vX.Y.Z` release. A new version downloads `Ugreen-Drive-mac.zip`, checks its SHA-256, a Developer ID signature from the same team as the running app and notarization, swaps the app and relaunches. It never restarts while Finder is copying or a backup is running.
5. **Keep Drive connected after Quit** (on by default): Quit closes the window and the drive stays in Finder. **Quit Completely** unmounts and exits.

The menu shows uploads with progress, the Mac backup's status, a status grid (account, drive latency, Finder volume, helper, network, start at login) and your shared folders. **Help** has troubleshooting and **Copy diagnostics** (no tokens or passwords).

An encrypted personal folder shows a lock under **Shares**; click it to unlock with the UGOS encryption password or key file, as on the website. Unlocking with a NAS sign-in needs the drive's HTTPS address.

## Mac backup

Once you're signed in, the window has a **Mac backup** section. Add one or more folders under **From** with **Add folders…** (⌘-click to pick several; your home folder backs up everything) and choose **To** (a folder in one of your writable shares, picked in the app from the Drive itself, with **New Folder**; it doesn't need the Finder volume), and it runs:

- **Several folders, one Drive folder:** each Mac folder gets its own subfolder in **To**, named after it (`Documents`, `Photos`). Two folders with the same name get their parent's name added (`Photos (Pictures)`). A folder can't be added twice or inside one already in the list. The folders back up one after another; one that fails doesn't stop the rest, and each shows its own last result. Removing a folder stops its backup; what it already put on the Drive stays.
- **Set up before there could be several folders:** that folder keeps backing up straight into **To** with the state it already has, so nothing moves or uploads again. Folders added next to it get subfolders that don't clash with what it puts there.

- **On a schedule** while the app runs: every hour unless you pick every 15 minutes, every 6 hours, once a day or only when you click (**Back up automatically**). It's checked each minute, so it catches up after sleep, and **Back up now** runs it any time. It runs `ugd backup`, which remembers what it sent in a state file per folder in `~/Library/Application Support/Ugreen Drive/`: an hour where little changed only walks the local folder, with no drive listing and no re-reading of unchanged files. Uploads use the CLI's parallel, chunked, resumable path, and go straight to the NAS on the home network. A drive read that fails for a moment (a dropped connection, a timeout) is retried.
- **Every three days** it checks the whole drive folder too, re-uploading anything that went missing there.
- **First backup of a big folder:** the folders are created on the Drive 16 at a time first (the window shows "Creating folders… 12,000 of 85,000"), then files upload.
- **Left out:** folders that a build tool or package manager recreates, anywhere in a backed-up folder: `node_modules`, `.venv`, `__pycache__`, `.next`, `.build`, `DerivedData`, `.gradle`, `.cache`, `Caches` and similar. `build`, `dist`, `target`, `out` and `venv` are left out only next to a project file (`package.json`, `Cargo.toml`, `pyproject.toml` and so on), so a `Photos/build` folder still backs up. Source code and `.git` folders are backed up. Copies already on the Drive from before stay there.
- **Deletions:** a file deleted on the Mac is moved to the share's Recycle bin once it has stayed deleted for a week (bring it back within the week and nothing happens). Only files the backup uploaded are removed, never ones someone changed on the drive since, and only on a share with a Recycle bin (on one without, they stay and the status says so). Folders it can't read (macOS privacy) or that are left out never count as deleted, and an empty source folder never deletes anything (a missing disk looks like that).
- Backing up the home folder leaves out `Library`, `.Trash` and a few caches. macOS may ask once to let the app read Desktop, Documents and Downloads. Folders it isn't allowed to read show as **Partly backed up** with their names (allow Ugreen Drive under Privacy & Security → Full Disk Access); conflicts and failed files show the same way, and the next run retries them. **Show failures** opens the last run's list of failed files with the reason for each (`~/Library/Logs/Ugreen Drive/backup-failures.log`). Files deleted on the Mac while a backup runs are counted separately, not as failures.
- The Mac doesn't idle sleep while a backup runs. Closing the lid can still put it to sleep; the backup goes on when it wakes.
- Changing **To** starts over: the old results are cleared and a run starts right away. Adding a folder runs a backup right away too (the others only check for changes). The folders can change while a backup runs: an added folder joins the end of the run, removing a waiting folder drops it, removing the one backing up stops it and the run goes on, and changing **To** stops the run and starts over.
- Updates wait for a running backup; **Quit Completely** stops it (the next run picks up where it stopped).

From a terminal: `ugd backup LOCAL_DIR REMOTE_DIR --state FILE [--delete-after 168h] [--exclude REL]... [--verify] [--progress]`. One run at a time per state file (it's locked); `--delete-after 0` never deletes; `--progress` writes JSON lines on stderr (`{"event":"phase"}`, `{"event":"progress"}`).

## How it works

```
Finder ──WebDAV──► 127.0.0.1:PORT  ugd webdav ──HTTPS + bearer──► the drive's /api
```

- The app bundles `ugd` (`cli/`, Go). **Sign in** runs `ugd login`: a PKCE flow through `/cli/authorize` in the browser, with the one-time code handed to a listener on 127.0.0.1 only through a 303 redirect. The token is kept in the login Keychain (service `ugreen-drive`).
- **Connect** starts `ugd webdav` on loopback with a fresh random password (passed on stdin, never in argv) and mounts it with Apple's WebDAV client (`NetFSMountURLAsync`). No FUSE, no File Provider.
- On the home network the helper proves the LAN address is this drive (`/api/lan/proof`, an HMAC with the session secret) and switches to it with an 8-hour LAN-only token, skipping the tunnel.
- The helper reports uploads, open writes and latency as JSON lines on stdout, which the app shows.

Server side (`app/cli_tokens.py`, routes in `app/main.py`): tokens are stored only as SHA-256 hashes in `/config/cli_tokens.sqlite3`, expire after 30 idle days or 90 days, and are checked against `/etc/passwd` on every request, so a removed NAS user loses access. A token approved from a Google or email-code session stops working as soon as that email is unlinked in Settings → People. Admin settings, approving an app and the browser LAN hand-off stay cookie-only.

The drive's address may be `https://…`, or `http://…` only on the home network (localhost, `.local`, private and link-local IPs), so it works before a tunnel is set up.

## Limits

- A file you save is written to a temp file on the Mac and uploaded when Finder closes it, so a very large copy needs that much free disk space.
- Moving items between shared folders isn't supported; copy, then delete.
- Changes made elsewhere show up within a few seconds of Finder next looking.
- Opening a video downloads it at a measured pace rather than all at once, so a Quick Look preview you close after a second fetches only a small part of the file.

## Build

Needs Xcode (Swift 5.9+) and Go.

```sh
VERSION=0.1.0 mac/build.sh   # mac/build/Ugreen Drive.app + Ugreen-Drive-mac.zip (universal, ad-hoc signed)
(cd mac && swift test)
```

`DRIVE_URL=https://drive.example.com` bakes in a default address. `CONFIGURATION=debug mac/build.sh` builds an app whose `Contents/MacOS/UgreenDrive --render-previews DIR` draws every screen, light and dark, to PNGs.

### Releases

`mac/sign-release.sh vX.Y.Z` builds, Developer ID-signs (`ugd` first, then the app, hardened runtime), notarizes, staples, checks `spctl`, and uploads `Ugreen-Drive-mac.zip` plus its `SHA256SUMS` line to GitHub release `vX.Y.Z`, then marks it Latest. Signing material is read from a password manager by a loader script (`UGD_APPLE_CREDS_LOADER`), never stored in the repo. Forks must sign with their own Apple Developer ID and change the updater's repository in `mac/Sources/UgreenDrive/Updater.swift`.
