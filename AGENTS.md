# AGENTS.md

This file is the operator runbook for turning a Google Workspace shared drive into a migration target using many Google Cloud service accounts and rclone.

The intended workflow is repeatable for a new person, new Google Workspace organization, or new shared drive. It is deliberately shared-drive-only on the target side, with source adapters producing migration plans and feeding rclone-compatible uploads.

## Scope

This project handles:

- creating or configuring a Google Cloud project for migration service accounts
- enabling the required Google APIs
- creating service accounts and JSON keys
- producing copy-paste batches of service-account emails for manual Google Group membership
- generating rclone remotes for a Google shared drive
- validating service-account access to the shared drive
- running guarded rclone copy jobs
- documenting source-adapter handoff through plans, packages, or `SOURCE_PATH`

This project does not require:

- My Drive uploads
- domain-wide delegation for upload
- Google Workspace Admin SDK automation
- billing-linked compute resources

## Preferred Architecture

Use one migration-only Google Cloud project per migration/org. Prefer creating it without billing linked unless some organization policy blocks API usage without billing.

Access model:

1. Create service accounts in the migration GCP project.
2. Add those service-account emails to one Google Group in the Workspace domain.
3. Add that Google Group to the destination shared drive.
4. Generate one rclone Drive remote per service-account key using `team_drive = SHARED_DRIVE_ID`.

This avoids adding 100 service accounts directly to the shared drive and keeps future cleanup simple.

Source model:

1. A source adapter discovers source units and produces a plan.
2. The adapter either exposes raw files or packages each unit.
3. The shared-drive target scripts upload with rclone remotes that point at `SHARED_DRIVE_ID`.

Modal volumes are one possible source adapter. The Google shared-drive target setup should remain independent from Modal-specific assumptions.

## Source Adapter Questions

Before writing or running an adapter, ask the operator how the source should be migrated:

- Which adapter is this run using: `local-path`, `modal-volume`, or something else?
- What source root/prefix is in scope?
- What is one migration unit: a file, top-level folder, fixed-depth folder, or manifest row?
- Should upload preserve raw files, or package each unit?
- If packaging, which format: `tar.zst`, `zip`, `tar`, or another format?
- Should each package have a small package index and a compressed file index next to it?
- Where should packages land inside the shared drive?
- What source-side concurrency limit should be respected?
- How many Google Drive remotes/service accounts should each worker rotate through?
- Should the first execution be dry-run, synthetic smoke, one-worker, limited real run, or full run?

For sources with millions of files, prefer package-per-unit output plus `<unit>.package.index.json` and `<unit>.files.index.jsonl.zst`; raw file upload can hit shared-drive item limits even when storage capacity is not the issue.

## Operating Style

Trust the human operator on source semantics: source layout, package boundaries, account limits they know from their provider, and what should land in the shared drive. Verify platform behavior before relying on it: Modal API metadata shape, Drive/rclone behavior, mounted paths, auth state, and cleanup scope.

Default escalation path:

1. Ask the adapter-shape questions above.
2. Use existing CLI auth when it works; do not ask for pasted tokens.
3. Discover with API metadata where available.
4. Smoke upload synthetic data.
5. Launch one worker with `--dry-run --limit 1`.
6. Launch one worker with `--no-dry-run --limit 1`.
7. Verify with rclone listing.
8. Only then widen concurrency.

## Confirmed Working Path

The following has been confirmed in a private Google Workspace. Do not commit real project IDs, group emails, shared-drive IDs, local paths, tokens, or credential paths into public docs.

- a dedicated unbilled project can be used for this flow
- the required APIs can be enabled without linking billing
- 100 service accounts can be created in one project
- service-account JSON keys can be generated locally
- service-account emails can be added directly to a Google Group with `gcloud identity groups memberships add`
- the Google Group can be granted shared-drive access from CLI with the Drive API
- rclone can authenticate to the shared drive using a service-account key and `team_drive`
- Modal Volume planning can use the local authenticated Modal SDK/CLI profile without pasted tokens
- Modal recursive Volume metadata listing returns direct file sizes, but directories report `0 B`; this was confirmed with both `modal volume ls --json` and a one-container `Volume.listdir()` metadata probe
- a Modal staged upload can package one source unit as `tar.zst`, upload package indexes, and verify through rclone

Note: `gcloud` has Cloud Identity group commands, but no first-class Google Drive shared-drive command group. Shared-drive creation and permission grants should be automated with the Drive API using `gcloud auth print-access-token`.

Public example values:

```text
Project: shared-drive-migration-example
Workspace group: migration-uploaders@example.com
Shared drive ID: 0Axxxxxxxxxxxxxxxx
Reference remote: gdrive_target:
```

Treat those values as examples for future organizations. New operators should replace them with their own project ID, Workspace group, and shared-drive ID.

## Shared Drive And Quota Limits

These are the limits that matter for this migration design. Verify them again before a new long-running migration, because Google can change product quotas.

Official Google Workspace shared-drive limits:

- A shared drive can contain up to 500,000 items total, including files, folders, shortcuts, and trashed items.
- A folder in a shared drive can be nested up to 100 levels deep.
- A file in a shared drive can be directly shared with up to 100 groups.
- Each user can upload and copy 750 GB to Drive within 24 hours.
- Individual uploads and syncs can be up to 5 TB.
- Files larger than 750 GB cannot be copied; download then upload instead.
- A shared drive can have up to 100 groups as direct members.
- A shared drive can have up to 600 total direct members, counting groups plus individual accounts.
- A shared drive can effectively include up to 50,000 individuals through direct users and group members.
- Each group can be a member of up to 30,000 shared drives.
- Drive UI lists up to 1,000 shared drives in the left navigation; other shared drives remain accessible by URL/search.
- Shared drives can be hidden by default for large groups: directly shared groups over 1,000 people and indirect membership over 2,500 people can trigger hidden-by-default behavior for later members.

Drive API shared-drive constraints:

- API calls that touch shared-drive files need shared-drive support, for example `supportsAllDrives=true`.
- For listing a specific shared drive with the Drive API, use parameters like `corpora=drive`, `driveId=...`, `includeItemsFromAllDrives=true`, and `supportsAllDrives=true`.
- rclone handles the shared-drive flags when the Drive remote is configured with `team_drive = SHARED_DRIVE_ID`.

Google Cloud IAM/service-account constraints:

- Service accounts per project are controlled by the project quota named `Service Account Count`; check the quota for each project instead of assuming it is always the same.
- The historical AutoRclone ecosystem assumed 100 service accounts per project and rotated under the 750 GB/day upload ceiling.
- In the confirmed private run, one unbilled project successfully created 100 service accounts.

Migration design implications:

- Use a Google Group for service accounts. One group counts as one direct shared-drive member and avoids adding 100 service accounts directly to the shared drive.
- Keep the shared drive far below 500,000 items when possible. Many small files are more likely to hit item/API/search pain than storage pain.
- Avoid extremely deep folder trees; keep nesting well below 100 levels.
- Do not assume 100 service accounts means a guaranteed 75 TB/day plan. The 750 GB/day limit is official per user, but service-account behavior and enforcement can change. Treat multi-service-account upload scaling as best-effort and validate with small batches.
- For very large migrations, shard top-level folders across remotes and preserve logs so failed shards can be retried.

Primary docs:

- Google Workspace shared drive limits: https://support.google.com/a/users/answer/7338880
- Google Workspace shared drive overview and group membership guidance: https://support.google.com/a/users/answer/7212025
- Drive API shared-drive support: https://developers.google.com/workspace/drive/api/guides/enable-shareddrives
- Drive API limits/errors: https://developers.google.com/workspace/drive/api/guides/limits and https://developers.google.com/workspace/drive/api/guides/handle-errors
- IAM service account quotas: https://docs.cloud.google.com/iam/docs/service-accounts-create

## Required Local CLI Tools

Install and verify:

```bash
gcloud version
rclone version
jq --version
python3 --version
```

On macOS, typical install paths are fine. This repo already expects `gcloud`, `rclone`, `jq`, and `python3` to be on `PATH`.

Shell compatibility note: macOS ships an older Bash. Scripts should avoid Bash 4-only features like `mapfile` unless `/usr/local/bin/bash` or another modern Bash is explicitly required.

## Google Permissions Needed

The human operator should have:

- permission to create or manage a Google Cloud project
- permission to enable APIs in that project
- permission to create service accounts and service-account keys
- permission to create/manage a Google Group, or access to someone who can do this manually
- permission to add the group to the target shared drive

For the simple/manual group workflow, Workspace admin API access is not needed.

## Auth

Follow the README's [login and project selection](README.md#1-login). The Cloud operator, Workspace operator, and uploader service accounts may belong to different Google identities. Use the confirmed identity for each operation and an explicit Cloud project; don't infer them from the active CLI account or from a Workspace email suffix. Do not print access tokens or change the default `gcloud` configuration.

## Agent-Friendly Naming And Bootstrap

- Confirm the exact source, destination Shared Drive, and key set; use [existing keys](README.md#reuse-existing-service-account-keys) rather than issuing replacements if usable JSON files are already available.
- Keep the `.env` file local and use placeholders in documentation. Never put tokens or JSON contents in `.env`.
- Use separate previews and apply steps. Do not silently enable billing, create or rotate keys, grant group access, or upload credentials to a Modal volume.

## Create A New Unbilled Migration Project

Use a dedicated project only if provisioning is needed. Follow [project selection](README.md#2-create-or-select-a-gcp-project) to check the owning account, organization, billing, and enabled APIs. Claims about an unbilled setup are conditional on project and organization policy.

## Configure This Repo

Copy the example env file:

```bash
cp .env.example .env
```

Edit `.env`:

```bash
GOOGLE_CLOUD_PROJECT="shared-drive-mig-abc12"
SA_PREFIX="drive-migrate"
SA_COUNT="100"
SA_START_INDEX="1"
SHARED_DRIVE_ID="0Axxxxxxxxxxxxxxxx"
GROUP_EMAIL="migration-uploaders@example.com"
KEY_DIR="secrets/service-accounts"
INVENTORY_FILE="generated/service_accounts.csv"
RCLONE_CONFIG_OUT="generated/rclone.conf"
RCLONE_REMOTE_PREFIX="gdrive-sa"
APPLY="0"
```

`SHARED_DRIVE_ID` is the ID from the shared drive URL, not the visible drive name.

## Preflight

Run:

```bash
CLOUDSDK_CORE_ACCOUNT="$cloud_operator" scripts/preflight.sh
```

This checks local tools, authenticated access to the explicit project, and whether a Shared Drive ID is configured. It does not prove Drive access.

## Create Service Accounts

Dry-run first:

```bash
APPLY=0 scripts/bootstrap_gcp_service_accounts.sh
```

Apply:

```bash
CLOUDSDK_CORE_ACCOUNT="$cloud_operator" APPLY=1 scripts/bootstrap_gcp_service_accounts.sh
```

Outputs:

- `secrets/service-accounts/drive-migrate-001.json`
- `secrets/service-accounts/drive-migrate-002.json`
- ...
- `generated/service_accounts.csv`

Preview makes no cloud calls or local changes. Apply publishes inventory only after all requested keys are available and verified against IAM. Lost private keys are not recoverable from IAM; do not treat an existing cloud key as downloadable material.

Keep `secrets/` private. These JSON files are credentials.

## Manual Google Group Workflow

Create the group manually in Google Workspace, for example:

```text
migration-uploaders@example.com
```

## CLI Google Group Creation Workflow

If the active `gcloud` user can create Cloud Identity groups, the Google Group can be created automatically:

```bash
scripts/create_google_group.sh
APPLY=1 scripts/create_google_group.sh
```

The script uses:

```bash
gcloud identity groups create "$GROUP_EMAIL" \
  --organization="$GROUP_ORGANIZATION" \
  --display-name="$GROUP_DISPLAY_NAME" \
  --description="$GROUP_DESCRIPTION" \
  --group-type="$GROUP_TYPE" \
  --with-initial-owner="$WITH_INITIAL_OWNER"
```

Defaults:

- `GROUP_ORGANIZATION` is derived from the domain part of `GROUP_EMAIL`.
- `GROUP_TYPE` defaults to `discussion`.
- `WITH_INITIAL_OWNER` defaults to `with-initial-owner`.
- Existing groups are described and treated as already complete.

Use `GROUP_CUSTOMER` instead of `GROUP_ORGANIZATION` if a customer ID is preferred.

Manual creation is still a valid fallback when Workspace policy or permissions block CLI creation.

Then generate member artifacts:

```bash
scripts/generate_workspace_group_artifacts.py
```

Important output:

```text
generated/group-email-batches/batch-001.csv
generated/group-email-batches/batch-002.csv
...
```

Each `batch-*.csv` contains up to 10 comma-separated service-account emails:

```text
drive-migrate-001@project.iam.gserviceaccount.com,drive-migrate-002@project.iam.gserviceaccount.com
```

Use these files to manually add members to the Google Group in batches.

Other outputs:

- `generated/workspace_group_emails_one_per_line.txt`
- `generated/workspace_group_members.csv`
- `generated/admin_directory_members.jsonl`
- `generated/workspace_group_next_steps.txt`

## CLI Google Group Membership Workflow

Preview with `APPLY=0 scripts/add_service_accounts_to_group.sh`. Use the confirmed Workspace operator and `LIMIT=1 APPLY=1` for the first mutation. Pass an explicit `INVENTORY_FILE` when importing a new key set; either a bootstrap CSV or a rclone manifest works. See [group membership](README.md#7-add-service-accounts-to-the-google-group) for manual fallback and Workspace restrictions.

Cloud Identity is for Google Groups for Business only. For a personal group, use the official [members-export workflow](README.md#verify-group-membership-from-a-csv-export) and run `scripts/compare_google_group_members.py` offline. Never infer live membership from the generated add-member CSV, an IAM credential, or a failed Google API lookup.

## Add Group To Shared Drive

Manual path:

1. Open the destination shared drive in Google Drive.
2. Manage members.
3. Add `GROUP_EMAIL`.
4. Use Content manager access for normal migration writes.

Create/find shared drive from CLI, if the active `gcloud` user can create shared drives:

```bash
scripts/create_shared_drive.py
APPLY=1 WRITE_ENV=1 scripts/create_shared_drive.py
```

The script:

- uses `gcloud auth print-access-token`
- searches for an existing shared drive with `SHARED_DRIVE_NAME`
- creates one with Drive API `drives.create` if no match exists
- writes `SHARED_DRIVE_ID` and `SHARED_DRIVE_NAME` to `.env` when `WRITE_ENV=1`

CLI permission grant, if the active `gcloud` user can manage the shared drive:

```bash
scripts/grant_shared_drive_access.py
APPLY=1 scripts/grant_shared_drive_access.py
```

Default role is `fileOrganizer`, which maps to Content manager.

The CLI grant verifies the target is a Shared Drive and checks existing permissions before creating anything. It reports but does not replace a different role. A new grant may return:

```json
{
  "kind": "drive#permission",
  "role": "fileOrganizer",
  "type": "group"
}
```

If this fails, the active `gcloud` user probably cannot manage that shared drive. Add the group manually in Drive instead.

## Create A Single Reference rclone Remote

For debugging or handoff, it is useful to create one simple rclone config named `gdrive_target:` before generating all 100 remotes.

Example file:

```text
generated/gdrive_target.reference.conf
```

Example contents:

```ini
[gdrive_target]
type = drive
scope = drive
service_account_file = /absolute/path/to/secrets/service-accounts/drive-migrate-001.json
team_drive = 0Axxxxxxxxxxxxxxxx
```

Validate the reference remote:

```bash
rclone --config generated/gdrive_target.reference.conf listremotes
rclone --config generated/gdrive_target.reference.conf lsf gdrive_target:
```

If `lsf` exits `0` with no output, that can simply mean the shared drive root is empty. The important part is the command succeeds.

Also verify the key file is not empty or malformed:

```bash
ls -l secrets/service-accounts/drive-migrate-001.json
jq -r '.client_email' secrets/service-accounts/drive-migrate-001.json
```

If the file is missing, malformed, revoked, or expired, follow the README's [key recovery guidance](README.md#11-validate-remotes). Do not delete or recreate a key without reconciling IAM metadata with any running jobs.

## Generate rclone Config

After the group membership is done and has had time to propagate:

```bash
scripts/generate_rclone_config.py
```

Outputs:

- `generated/rclone.conf`
- `generated/rclone.manifest.csv`

Each remote looks like:

```ini
[gdrive-sa001]
type = drive
scope = drive
service_account_file = /absolute/path/to/secrets/service-accounts/drive-migrate-001.json
team_drive = 0Axxxxxxxxxxxxxxxx
```

## Validate Shared Drive Access

Check all remotes:

```bash
scripts/validate_rclone_remotes.sh
```

Check only first few:

```bash
REMOTE_LIMIT=5 scripts/validate_rclone_remotes.sh
```

If validation fails:

- confirm service-account emails were added to the group
- confirm the group is a member of the shared drive
- wait for Google Group propagation
- confirm `SHARED_DRIVE_ID` is correct

## Upload

Set source and destination in `.env`:

```bash
SOURCE_PATH="/path/to/source-export"
DEST_PATH="optional-folder-inside-shared-drive"
```

Test one remote:

```bash
DRY_RUN=1 scripts/rclone_copy_shared_drive.sh gdrive-sa001
```

Run for real:

```bash
DRY_RUN=0 scripts/rclone_copy_shared_drive.sh gdrive-sa001
```

For large top-level sharding:

```bash
scripts/plan_round_robin_upload.py
```

Outputs:

- `generated/upload_plan.csv`
- `generated/upload_commands.sh`

The generated commands default to `--dry-run`. Review them before removing `--dry-run`.

## Rclone Large Archive Defaults

Use these defaults for Google shared-drive uploads when the source adapter produces large `tar.zst` package files. References: [rclone Google Drive docs](https://rclone.org/drive/) and [rclone install docs](https://rclone.org/install/).

```bash
RCLONE_DRIVE_CHUNK_SIZE="512M"
RCLONE_TRANSFERS="1"
RCLONE_CHECKERS="4"
RCLONE_TPSLIMIT="5"
RCLONE_TPSLIMIT_BURST="0"
RCLONE_RETRIES="10"
RCLONE_LOW_LEVEL_RETRIES="20"
RCLONE_RETRIES_SLEEP="30s"
RCLONE_RATE_LIMIT_RETRIES="6"
RCLONE_RATE_LIMIT_BACKOFF_SECONDS="15"
RCLONE_DRIVE_STOP_ON_UPLOAD_LIMIT="0"
MODAL_MAX_UPLOADS_PER_REMOTE="0"
```

Operator notes:

- rclone's Google Drive docs define `--drive-chunk-size` as the upload chunk size and warn that bigger chunks use more memory per transfer.
- `512M` is the starting value for package uploads. `1G` can be tested later only if worker memory and retry behavior are acceptable.
- Keep `RCLONE_TRANSFERS=1` for Modal package workers. Concurrency should come from separate workers/service accounts, not multiple huge uploads inside one container.
- `RCLONE_TPSLIMIT=5` with burst `0` is intentionally conservative. Lower it if Google returns rate-limit errors.
- Keep `RCLONE_DRIVE_STOP_ON_UPLOAD_LIMIT=0` for resumable package workers. Drive's `userRateLimitExceeded` is a retryable pacing response and rclone should back off instead of terminating an almost-complete archive. `MODAL_MAX_BYTES_PER_REMOTE` enforces the daily per-account budget locally.
- A staged archive stays in cache while `RCLONE_RATE_LIMIT_RETRIES` applies exponential backoff (`RCLONE_RATE_LIMIT_BACKOFF_SECONDS`, capped at five minutes) to `copyto` and index uploads. This prevents a temporary 403 from causing the worker to stage additional archives and exhaust local disk.
- `MODAL_MAX_UPLOADS_PER_REMOTE=0` means no per-remote success cap. Use a small cap for Drive-sensitive tests.
- Prefer direct rclone operations (`copy`, `copyto`, `rcat`) over rclone mount for migration uploads.
- The Modal image should install rclone from the official rclone installer, not the Debian package, because distro packages can be old.

## Modal Volume Adapter

Use the Modal adapter only when the source data is already in a Modal Volume or can be read efficiently from one. Keep the target side generic: the adapter emits packages and uses the generated shared-drive rclone remotes.

Default Modal adapter behavior:

- mount source volume read-only at `/src`
- mount private rclone/key bundle at `/creds`
- mount writable cache Volume v2 at `/cache`
- write run plans and status to a separate Modal state volume
- package units as `tar.zst`
- upload archives with `rclone rcat` in stream mode or `rclone copyto` in staged mode
- upload `<unit>.package.index.json` next to each archive
- upload `<unit>.files.index.jsonl.zst` next to each archive
- default to `10` Modal workers and `10` rclone remotes per worker

Do not rely on `modal volume ls --json`, `Volume.listdir(..., recursive=False)`, or `Volume.listdir(..., recursive=True)` for recursive directory sizes. A one-container `inspect-metadata` probe showed Modal `FileEntry` directory objects expose `path`, `type`, `mtime`, and `size=0`; only file entries expose real byte sizes. `modal shell --volume ... -c 'du -sh ...'` can compute a folder size by walking the mounted filesystem, but that is not stored recursive metadata and is not faster than inventory for full-volume planning. Normal adapter discovery therefore sums file-entry sizes from metadata. Real upload workers still recalculate package indexes and must skip units above `--max-package-bytes` instead of producing an archive that can exceed the Drive daily upload ceiling.

Repeat the metadata probe if Modal changes behavior:

```bash
MODAL_SOURCE_VOLUME_NAME="source-volume-name" \
  modal run adapters/modal_volume/modal_shared_drive_app.py \
  --command inspect-metadata \
  --source-prefix "/,aa,aa/example-unit" \
  --limit 8
```

Follow [Modal credential staging](README.md#stage-credentials-in-modal) to build a new private bundle from the validated manifest and upload it to the intended credentials volume. This is separate from the source volume.

Discover a limited plan:

```bash
MODAL_SOURCE_VOLUME_NAME="source-volume-name" \
  scripts/run_modal_volume_adapter.sh discover \
  --source-prefix aa \
  --unit-depth 1 \
  --dest-prefix source-volume-name \
  --plan-path plans/source-aa-smoke.jsonl \
  --limit 3
```

Normal `discover` uses the local authenticated Modal SDK/CLI profile and `Volume.listdir(..., recursive=True)` metadata. Do not ask the human to paste Modal tokens if `modal volume list` already works. Direct file entries include byte sizes; directory entries report `0 B`, so aggregate unit size must be calculated by summing recursive file entries. Use `discover-mounted` only as a fallback comparison path.

Launch only worker 0 from the 10-worker plan:

```bash
MODAL_SOURCE_VOLUME_NAME="source-volume-name" \
  scripts/run_modal_volume_adapter.sh upload \
  --plan-path plans/source-aa-smoke.jsonl \
  --worker-count 10 \
  --worker-index 0 \
  --remote-group-size 10 \
  --upload-mode staged \
  --max-package-bytes 200GiB \
  --warn-package-bytes 180GiB \
  --dry-run \
  --limit 1
```

Launch one real worker only after the dry-run output is reviewed:

```bash
MODAL_SOURCE_VOLUME_NAME="source-volume-name" \
  scripts/run_modal_volume_adapter.sh upload \
  --plan-path plans/source-aa-smoke.jsonl \
  --worker-count 10 \
  --worker-index 0 \
  --remote-group-size 10 \
  --upload-mode staged \
  --max-package-bytes 200GiB \
  --warn-package-bytes 180GiB \
  --no-dry-run \
  --limit 1
```

If Drive returns `userRateLimitExceeded` or broad upload-limit errors, do not scale by adding more Modal containers. Switch to serial remote rotation first:

```bash
RCLONE_TPSLIMIT=1 \
MODAL_MAX_CONTAINERS=1 \
MODAL_SOURCE_VOLUME_NAME="source-volume-name" \
  scripts/run_modal_volume_adapter.sh upload \
  --plan-path plans/source-units.jsonl \
  --worker-count 1 \
  --worker-index 0 \
  --remote-group-size 100 \
  --upload-mode staged \
  --max-uploads-per-remote 1 \
  --no-dry-run \
  --limit 100
```

In this mode, one worker owns the full plan and rotates across up to 100 service-account remotes. A transient Drive rate-limit response retries the same staged archive with bounded backoff; retire a remote only after retry exhaustion or an explicit account cap. The returned summary includes `active_remotes`, `retired_remotes`, and `remote_upload_counts`; inspect those before raising `--limit`, `--max-uploads-per-remote`, or worker count.

For very large sources or Drive-sensitive runs, use the archive spool workflow before asking the operator for final upload GO:

```text
source Modal Volume -> prepared tar.zst/index files in cache Modal Volume
cache Modal Volume -> Shared Drive drain, then remove local spool files after success
```

This is the generic **zip mode** workflow; see `docs/zip-mode.md` for the target-agnostic explanation. In the Modal CLI, `zip`, `zip-mode`, and `prepare-archives` are equivalent archive-spool preparation commands.

Use one `find-json-fast` inventory first when exact sizes are needed. Its resumable JSONL shards become the source of truth. The sane planner keeps small top-level folders whole, recursively splits oversized directories, and packs adjacent complete child folders under simultaneous byte, entry-count, and root-count limits. Package rows can contain `source_paths`; workers preserve those paths relative to the Modal Volume root so every archive is independently extractable.

Create a sane archive plan from an existing inventory:

```bash
MODAL_SOURCE_VOLUME_NAME="source-volume-name" \
  modal run adapters/modal_volume/modal_shared_drive_app.py \
  --command plan-sane-archives \
  --source-prefix "" \
  --dest-prefix source-volume-name \
  --inventory-path plans/source-find-fast.json \
  --plan-path plans/source-sane-archives.jsonl \
  --max-package-bytes 200GiB \
  --max-archive-entries 100000 \
  --max-roots-per-archive 1000 \
  --shared-drive-item-limit 400000
```

This planning command does not create archives or touch Drive. Require exact source/package byte coverage, `plan_complete=true`, `fits_shared_drive_item_limit=true`, and zero oversized-file exceptions before running zip workers. Use staged preparation when archive SHA-256 values are required in package indexes.

Prepare a limited archive spool:

```bash
MODAL_MAX_CONTAINERS=10 \
MODAL_CACHE_COMMIT_EVERY=25 \
MODAL_SOURCE_VOLUME_NAME="source-volume-name" \
  scripts/run_modal_volume_adapter.sh zip \
  --plan-path plans/source-units.jsonl \
  --worker-count 10 \
  --assignment-mode contiguous \
  --spool-name source-units-spool \
  --max-package-bytes 200GiB \
  --warn-package-bytes 180GiB \
  --no-dry-run \
  --limit 100
```

Spool paths mirror final Drive destination paths under `/cache/archive-spool/<spool-name>/...`. The cache volume must be large enough for the prepared compressed archives. For tens of TiB, start with small `--limit` values and inspect `/state/runs/prepare-worker-...` before scaling.

`MODAL_CACHE_COMMIT_EVERY` controls cache Volume commit frequency during archive preparation. Use a larger value for faster bulk spool creation and a smaller value when interruption/retry granularity matters more than throughput.

Clean an existing shared-drive destination prefix only when the human has explicitly approved destructive cleanup:

```bash
MODAL_SOURCE_VOLUME_NAME="source-volume-name" \
  scripts/run_modal_volume_adapter.sh cleanup \
  --dest-prefix source-volume-name \
  --allow-unsafe-delete \
  --no-dry-run
```

Drain prepared archives to Drive only after explicit operator GO:

```bash
RCLONE_TPSLIMIT=1 \
MODAL_MAX_CONTAINERS=10 \
MODAL_CACHE_COMMIT_EVERY=25 \
MODAL_SOURCE_VOLUME_NAME="source-volume-name" \
  scripts/run_modal_volume_adapter.sh upload-prepared \
  --plan-path plans/source-units.jsonl \
  --worker-count 10 \
  --remote-group-size 10 \
  --assignment-mode contiguous \
  --spool-name source-units-spool \
  --max-uploads-per-remote 1 \
  --no-dry-run \
  --limit 100
```

`upload-prepared` copies all package files to Drive first and deletes the local spool files after the package upload succeeds. This intentionally avoids per-file move semantics that can leave orphaned packages or missing indexes after a partial failure.

Verify the package folder with rclone before increasing workers:

```bash
rclone --config generated/rclone.conf lsf \
  "gdrive-sa001:source-volume-name/aa/example-package-folder" \
  --max-depth 1
```

Use `--no-dry-run` only after confirming the package unit, destination prefix, and cleanup plan. For real source uploads, avoid broad cleanup commands; cleanup automation is intentionally restricted to `_sdmig_smoke/...` unless an unsafe-delete override is explicitly passed.

## Reusable Migration Memory

Before adapting this workflow to a new source or target, read [docs/operational-learnings.md](docs/operational-learnings.md). It separates reusable migration invariants from Modal- and Workspace-specific commands.

The reusable code is in `migration_core/`. It must stay free of credentials, project IDs, source-provider SDK imports, and target-provider API calls. New adapters should import its path safety, byte parsing, contiguous planning, worker assignment, package-triplet naming, and retry helpers instead of reimplementing them.

For Modal staged archive work on the usual 512 GiB ephemeral disk, use `--max-package-bytes 200GiB` and `--warn-package-bytes 180GiB` as the initial safe values. A staged archive competes with source reads/FUSE cache for local disk. Raise the guard only after an operator measures peak disk use with a representative package and explicitly configures a larger `MODAL_EPHEMERAL_DISK` if required.

## Safety Rules

- Do not commit `.env`, `generated/`, `secrets/`, or logs.
- Do not paste access tokens or service-account JSON contents anywhere.
- Prefer unbilled dedicated projects for this workflow.
- Do not unlink billing from an existing project unless you know it has no unrelated workloads.
- Do not delete service accounts until migration verification is complete.
- If service-account keys are exposed, delete and recreate them.

## Cleanup

Follow the README's [cleanup sequence](README.md#cleanup). Deleting a local JSON file, a Modal volume copy, or the CLI login does not revoke a Google service-account key.
