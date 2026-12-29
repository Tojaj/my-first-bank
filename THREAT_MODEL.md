# Threat model

Short, table-driven security model for a household aid, not a banking platform. Scope follows the
spec guardrail: protect against real data loss, wrong amounts and double posting, and against
casual misuse inside the home. Rule IDs point to `web-spec/`. This repository is public, so no
private infrastructure details appear here.

## Assets

| Asset | Why it matters |
|---|---|
| Ledger and bank configuration | The family's data; wrong or lost amounts break trust |
| Parent credentials (Argon2id hashes), sessions | Gate write access and export |
| Backups (ZIP) | Contain the full bank unencrypted (SPR-007) |
| Snapshots before an import or an update of the app | Copies of the whole database file, with accounts and `tokenKey` (SPR-001 pt. 5, SPR-031 pt. 7) |
| Copies of the database made by the operator (`backup.sh`) | The whole database, with accounts, sessions and `tokenKey`, unencrypted, outside the app (SPR-011 pt. 6) |
| `SECRET_KEY`, `tokenKey` | Session signing, request-token signing (TIM-018) |

## Trust assumptions

- Reachable only from the home LAN or a VPN overlay; plain HTTP in the MVP (NFR1.2, SPR-011 pt. 6).
  Public exposure and HTTPS are outside the MVP and need a new decision.
- The operator owns the Pi: OS updates, NTP, volume backup, disk encryption (SPR-011 pt. 6, TIM-010).
- One worker process, so serialization in memory is sound (TIM-021).
- The application does not defend against someone who can read the host or the env file.

## Adversaries

| Adversary | In scope | Notes |
|---|---|---|
| Child (curious, fast fingers) | Yes | Child view is read-only; no writes without write mode |
| Other household member on the LAN | Yes | Needs the parent password |
| Attacker on the LAN/VPN | Partly | Guessing and CSRF yes; sniffing HTTP is a known limit |
| Malicious or damaged backup file | Yes | Hostile ZIP/JSON, import validation |
| Supply chain (dependencies, actions, images) | Yes | Pinning and review |
| Internet attacker, host compromise, physical theft | No | Outside the model |

## Boundaries and controls

| Boundary | Controls | Rules |
|---|---|---|
| Browser to server | Server sessions (HttpOnly, SameSite=Lax; end after 30 days unused or 90 days in all; new key at each sign-in; a password change ends all other sessions of the account), CSRF on all writes, sign-in required by default, pages not cached (`no-store`), anonymous users see only sign-in (and setup while no parent account exists) | NFR2.3, section 6 |
| Content of a page | Content security policy: scripts, styles, fonts, images and requests only from this server, nothing inline, no framing; static files need no session and contain no data; HTMX runs without `eval` and keeps no page in the browser's storage, only the address of the page shown, in the session storage of the tab; `make browser-test` checks the policy and the storage | NFR1.1, section 6 |
| Server log | Errors with the lines of code, IDs and paths, but the text of an error only if it cannot quote names, notes or amounts | DAT-014 |
| Child view to write mode | Write mode 15 min after the last saved change or password, at most 60 min after the password; every write is refused by default outside it; wrong passwords at unlocking count and lock like at sign-in; export, import, bank deletion need verification within 5 min; another parent account needs the own password with the form | section 6 pt. 1, 4 |
| Typed values of a refused form | Kept in the session on the server only for the forms of `web/changes.py`, at most one form and 10 kB, without tokens and passwords; shown only on the page of that form after the password was entered, then dropped; also dropped by any saved change and at sign-out | section 6 pt. 4 |
| Sign-in | Argon2id only (a database constraint refuses other values), 10+ characters, persistent throttling (5 failures: 15 min, then 60 min) | section 6 pt. 2, 6 |
| Repeated or forged submits | Signed one-time tokens, stored results, 30-day expiry; an import makes all earlier tokens invalid; the database refuses an empty signing key | TIM-018 |
| Concurrent writes | One gateway, one transaction per atomic range | DAT-016, DAT-017 |
| Upload | At most 80 MiB for all files of one request, at every address and also without a session, because the CSRF check reads the form first; stored under names made by the server, 0600 in a 0700 directory; deleted at the end of the request unless the import page takes it | SPR-025, SPR-026 |
| Import | Only with a password at most 5 minutes old, also for the page; limited ZIP profile read in memory by the app's own strict parser (two files with fixed names, nothing is extracted to a path), size and depth limits on the bytes actually unpacked, SHA-256, full validation, confirmation, snapshot, atomic replace | SPR-001, SPR-025, SPR-026 |
| Export | Only with a password at most 5 minutes old, also for the page and the download; a warning that the file is not encrypted; one file at a time, 0600 in a 0700 directory, deleted once the parent confirms it, at the next export and at the start of the server; no accounts, sessions or keys inside | SPR-003, SPR-011, FR8.2 |
| Deletion of the bank | Only with a password at most 5 minutes old, also for the page; needs a saved backup equal to the current bank or the explicit refusal; copies on the server go first, then the bank in one transaction, then its remains in the database file; all earlier tokens become invalid | SPR-032 |
| Copy of the database by the operator | Only for who can run commands in the container; `VACUUM INTO` and `integrity_check`; written to standard output only, the working file is in `/tmp` of the container, not on the volume, and is deleted, also after an error; the database is not changed. Schedule, transfer, encryption and deletion of the copies are the operator's | SPR-011, SPR-032 |
| Secrets | Environment only, not in repo, image or backup | SPR-011, section 6 pt. 2 |
| Registry to Pi | The Pi runs an image pinned by its digest, so a moved or replaced tag changes nothing; only `image.yaml` on `main` publishes, with the token of the run, after the smoke test of both platforms; SBOM and signed provenance are stored beside the image | NFR2.1 |
| Break-in through the app to the rest of the container and the Pi | `compose.yaml`: read-only root file system, no Linux capabilities, `no-new-privileges`, user 10001; writable are only the volume and `/tmp`, which is in memory, at most 256 MB and without execution of files; `make container-smoke` checks this in the running container | NFR2.1 |
| Release | Only a commit on `main` that changes the version; one job with the token of the run, which may write tags, releases and packages; it waits for `CI` of that commit, verifies the provenance of the image (this repository, `image.yaml`, this commit) and tags that digest without building; it never moves an existing version to another image | NFR2.1 |
| Installer (`install.sh`) | Attached by the release job with the digest of the image; it takes `compose.yaml` from the git tag, makes random secrets, and stops before it overwrites settings or a bank; an update keeps the settings and leaves a copy of the database, readable only by its user, outside the volume | NFR2.1 |
| Build and dependencies | Lockfile, SHA-pinned actions, least-privilege workflows, gitleaks, zizmor, Dependabot with cooldown, non-root image, Grype scan of every new image and nightly of the newest release; the website serves its own copy of Mermaid, downloaded at build time and checked against a pinned SHA-512 | `docs/repository-blueprint.md` |

## Threats and residual risks

| Threat | Mitigation | Residual risk |
|---|---|---|
| Password guessing | Throttling, Argon2id | Weak chosen passwords. Anyone who reaches the sign-in page and knows the sign-in name, or a child on the unlock page, can lock a parent out for 15 and then 60 minutes; `changepassword` on the server unlocks the account |
| Stolen active session | Child view 15 min after the last saved change or password, at most 60 min after the password; fresh check for export and import; another parent account needs the own password, the settings list all accounts and the operator can remove one | Theft within a session on HTTP LAN (section 6 pt. 7) |
| Other apps under the same host name | None: browsers send cookies to every port of a host | Such an app receives the session key and could use the bank as the parent; run only trusted apps there, or give the bank a host name of its own |
| Values that someone else typed in child view | They wait only for the form where they were typed, which says that they are kept; nothing is saved without the parent, and money has a summary to confirm | A parent who does not read the form saves what a child typed |
| Server kept busy from the network | A request whose content does not arrive is dropped after a few seconds | Four connections that never finish their request block all pages while they stay open; no data is touched and interest is still added |
| Someone else creates the first account | Setup page closed for good after the first account; optional setup code (`MFB_SETUP_CODE`), not throttled, so it must be random and have at least 8 letters and digits: the installer picks one of 31^8, and all of them take over 100 years at 200 attempts a second; the bank is still empty at that time (section 6 pt. 10) | Without a code, anyone who reaches the server before the parent can create it |
| Traffic sniffing on LAN | VPN overlay recommended | Plain HTTP exposes cookies and passwords on an untrusted LAN |
| Copied database | Only hashes of passwords and session keys, no `SECRET_KEY` inside | Offline guessing of weak passwords |
| Snapshot copied, or an old password restored with it | Directory 0700, files 0600, at most 3 from before imports and 3 from before updates; only the operator can restore one | An old snapshot brings back old passwords and sign-ins |
| Copy of the database read by others, or kept after the bank was deleted | The runbook says what is inside and to use `umask 077`; no `SECRET_KEY` inside | Whoever gets the file reads the whole bank and can guess weak passwords offline; neither a password change nor the deletion of the bank reaches it; a killed run can leave the working file in the memory of the container (`/tmp`) until it stops |
| Unencrypted backup copied | The export page warns the parent; the server deletes its copy | Full bank readable by whoever holds the ZIP (SPR-007 pt. 6), and by a sniffer during a download over plain HTTP; an unconfirmed file stays on the server until the next export or start |
| Deleted bank read from the server later | Snapshots, working files and the database put aside by "Undo an import" are deleted; `VACUUM` and a truncated WAL file | If the server dies right after the deletion, or a page keeps reading (logged), names stay readable in the database file; free space of the disk and volume backups of the operator are not covered |
| Hostile import file | Strict limits, validation, snapshot, atomic switch; the check only reads | Consistent but forged content passes (checksum is not authenticity). A file made for it can need about 1.8 GB of memory during the check; if the system then ends the server, the bank stays as it was and the file is forgotten. A forged bank that starts decades ago gets all its weeks of interest at once: with thousands of envelopes this takes minutes to hours and gigabytes of disk, after a parent confirmed the summary; "Undo an import" in the runbook repairs it |
| Older image started on a newer database | The start is refused before anything is changed; a copy from before the update is kept (SPR-031 pt. 6, 7) | Versions older than this check start all the same |
| Disk filled by uploads | Limit per request, deletion at its end, 4 requests at a time | Up to 320 MiB for as long as such requests last |
| Clock set back or forward | Settlement guard never repeats cycles | Early cycle on a fast clock is not detected (TIM-010) |
| Double posting by repeat or crash | Tokens, one transaction per range | Operational failure leaves state unverified, not wrong (DAT-014) |
| Forgotten password | Operator resets via Django CLI | No self-service recovery by design (section 6 pt. 8) |
| Compromised dependency or action | Pinning, review, Dependabot cooldown; a locked-down container | Zero-day in a pinned version. Code that runs in the app can read and change the whole bank, keep files in the volume, run Python and use the network; a container started without `compose.yaml` (the trial command in `README.md`) has no such locks |
| Vulnerability found in a package of a released image | Nightly scan of the newest release, which tells the owner | Only High and Critical ones with a fix are reported; a server stays vulnerable until its operator updates |
| Compromised registry, publishing workflow or build tool | The Pi pins the digest; provenance says which commit and run made it (`gh attestation verify`) | The provenance is checked when a release is made, not on the Pi, so a bad image pinned at an update would run; the installer piped into a shell runs unread, trusted only through HTTPS and GitHub (the runbook shows how to read it first); BuildKit and the SBOM scanner come from Docker by moving tags. Whoever may push a branch, also a coding agent, can publish: `main` needs a green `CI` but no approval, and a workflow on another branch can ask for the right to write packages; released versions are immutable |

## Keeping this current

Update this file in the PR that changes a boundary, a control or an assumption: authentication,
sessions, import or export, deployment, a new dependency or workflow. The PR template has a
checkbox. Report vulnerabilities as described in `SECURITY.md`.
