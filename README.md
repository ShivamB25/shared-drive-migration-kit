# Shared Drive Migration Kit

This repository sets up a Google shared drive as a large-scale migration target using Google Cloud service accounts and rclone.

The design is shared-drive-only:

- no My Drive upload target
- no domain-wide delegation for upload
- no required Workspace Admin SDK automation
- one Google Group grants all service accounts access to the shared drive
- one rclone Drive remote is generated per service-account key

The source side is intentionally adapter-shaped. A source adapter can upload from a local path, a Modal Volume worker, object storage, a remote host, or any other source that can produce a migration plan and feed rclone-compatible uploads.

For the deeper operator/agent runbook, see [AGENTS.md](AGENTS.md).

**Already have AutoRclone or other service-account JSON keys?** [Import those keys](#reuse-existing-service-account-keys) rather than bootstrapping new ones. If you only have a Cloud project or service-account emails, start with [project discovery](#2-create-or-select-a-gcp-project).

## Proven Setup

This workflow has been tested end-to-end in a private Google Workspace. Real project IDs, group emails, shared-drive IDs, local paths, and credential paths are intentionally omitted from this public guide.

```text
Google Cloud project: dedicated migration project
Billing: not linked, when organization policy allows it
Workspace group: migration-uploaders@example.com
Shared drive ID: configured in .env
Service accounts created: 100
Service-account keys created: 100
Group members added: 100
Reference rclone remote: gdrive_target:
```

Confirmed working commands:

```bash
rclone --config generated/gdrive_target.reference.conf lsf gdrive_target:
REMOTE_LIMIT=5 scripts/validate_rclone_remotes.sh
```

The Modal Volume source adapter has also been tested in a private environment:

```text
Modal auth: existing local Modal CLI profile
Planner: Modal SDK recursive Volume metadata listing
Worker shape: 10-worker plan, worker 0 launched alone
Package format: tar.zst
Metadata files: package.index.json and files.index.jsonl.zst
Upload mode tested: staged
Real test package: one package uploaded and verified with rclone
```

## Architecture

Target access flow:

```text
Google Cloud project
  -> 100 service accounts
  -> service-account JSON keys
  -> Google Group membership
  -> shared drive Content manager access
  -> rclone remotes using team_drive
```

Source adapter flow:

```text
source adapter
  -> planning manifest
  -> optional package step
  -> rclone upload
  -> shared drive target remotes
```

The target side is stable: service accounts, group access, rclone remotes, and shared-drive permissions. The source side is intentionally pluggable. A source adapter can be a local path, Modal Volume, object storage bucket, remote server, or any future source that can emit the same kind of package/upload plan.

## Source Adapter Decisions

Before running any source adapter, answer these questions and record the answers in `.env` or in the run notes:

- What source adapter is being used: `local-path`, `modal-volume`, or another adapter?
- What is the source root or prefix?
- What is the migration unit: one top-level folder, a fixed-depth folder, one file, or a custom manifest row?
- Should the target receive raw files, one archive per unit, or another package format?
- If packaging, should the package be `tar.zst`, `zip`, uncompressed `tar`, or source-native?
- Should each package include a small package index and a compressed file index next to the archive?
- What destination prefix should be used inside the shared drive?
- What is the maximum concurrency the source account allows?
- How many rclone/service-account remotes should each worker rotate through?
- Is the first run a dry-run, smoke run, single-worker run, or full run?

For very large sources with millions of files, prefer packaging units into archives instead of uploading raw files. This keeps the shared drive below item-count limits and makes migration verification easier.

Recommended migration operating style:

1. Trust the operator on source semantics and desired folder/package boundaries.
2. Verify platform behavior that can silently break a long migration.
3. Prefer API metadata for planning before reading file contents.
4. Run a synthetic smoke upload before touching source data.
5. Run one real worker with `--limit 1` before launching wider concurrency.
6. Keep cleanup narrow and prefix-scoped.

Why use a Google Group:

- shared drives allow far fewer direct members than effective group members
- a single group counts as one direct shared-drive member
- adding/removing migration service accounts becomes centralized
- future migrations can reuse the same pattern

## Required Tools

Verify these are installed:

```bash
gcloud version
rclone version
jq --version
python3 --version
```

On macOS, the scripts are written to work with the default older Bash where possible.

## Permissions Needed

These are separate permissions. The identities may belong to different Google accounts:

| Identity | Used for | Needs |
| --- | --- | --- |
| Cloud operator | Selecting the key-owning project, inspecting IAM, provisioning accounts and keys | Project visibility, plus IAM and API-enablement permissions for the operations you run |
| Workspace operator | Managing group membership and granting Shared Drive access | Permission to manage the selected group and Shared Drive; a Drive-scoped login for the Drive API scripts |
| Service accounts | rclone listings and uploads | A valid JSON key and the required access to the destination, typically through the group |

The Cloud operator does not gain Drive access by managing IAM. The Workspace operator does not gain access to a Cloud project by managing its group. Google Cloud CLI provides the Cloud Identity group commands; the Drive scripts use the Google Drive API, not a `gcloud drive` command. Modal has a separate login for its source and credential volumes.

## Google Limits That Matter

Current important shared-drive limits:

- shared drive item cap: `500,000` total items
- max folder nesting: `100` levels
- upload/copy limit: `750 GB` per user per 24 hours
- max individual upload/sync file size: `5 TB`
- direct shared-drive groups: `100`
- direct shared-drive members, groups plus individual accounts: `600`
- effective individuals through groups/direct users: `50,000`
- one group can be a member of up to `30,000` shared drives

Design implication: keep using a group for service accounts. Do not directly add all 100 service accounts to the shared drive unless there is a specific reason.

Service-account count is a Google Cloud project quota. Historically the common limit was 100 per project, and this repo has successfully created 100 in the confirmed project. For new organizations, verify the project quota named `Service Account Count`.

Primary references:

- https://support.google.com/a/users/answer/7338880
- https://support.google.com/a/users/answer/7212025
- https://developers.google.com/workspace/drive/api/guides/enable-shareddrives
- https://developers.google.com/workspace/drive/api/guides/limits
- https://docs.cloud.google.com/iam/docs/service-accounts-create

## Reuse Existing Service-Account Keys

Run from the repository root. Point at a private folder containing one downloaded JSON key per service account. No IAM changes, Google login, or changes to the default `gcloud` configuration are needed to generate local files.

```bash
keys_dir="/absolute/path/to/service-account-jsons"
drive_id="your-shared-drive-id"
root_folder_id="" # Or the ID of a folder inside this Shared Drive.
group_email="migration-uploaders@example.com"

umask 077
mkdir -p generated
work_dir="$(mktemp -d "$PWD/generated/imported-rclone.XXXXXX")"
scripts/generate_rclone_config.py \
  --keys-dir "$keys_dir" \
  --shared-drive-id "$drive_id" \
  --root-folder-id "$root_folder_id" \
  --out "$work_dir/rclone.conf"
rclone --config "$work_dir/rclone.conf" listremotes
```

`--keys-dir` imports top-level `*.json` files even if the default inventory exists. Use `--inventory-file` instead for an explicit inventory CSV with a `key_file` column. Without either flag, the CLI uses the configured inventory when present, otherwise `KEY_DIR`. Missing keys, duplicate service-account identities, and invalid JSON fail before replacing the config. `listremotes` checks only the config.

An active IAM key is not proof of Drive access. The key-owning project needs the Drive API; the accounts also need membership on the target Shared Drive. If they aren't members already, use the Workspace operator from [Login](#1-login) and the **new manifest**, not an older project's inventory:

```bash
# Preview exactly which accounts would be added. No Google API call.
GROUP_EMAIL="$group_email" INVENTORY_FILE="$work_dir/rclone.manifest.csv" \
  APPLY=0 scripts/add_service_accounts_to_group.sh

# First make a small, approved membership change before adding the full set.
CLOUDSDK_CORE_ACCOUNT="$workspace_operator" GROUP_EMAIL="$group_email" \
  INVENTORY_FILE="$work_dir/rclone.manifest.csv" LIMIT=1 APPLY=1 \
  scripts/add_service_accounts_to_group.sh
```

After checking the first account, use `LIMIT=0` for the full set. If CLI membership is blocked, `scripts/generate_workspace_group_artifacts.py --inventory-file "$work_dir/rclone.manifest.csv" --group-email "$group_email" --out-dir "$work_dir/workspace-group"` writes lists for manual entry. Then [grant the group access](#8-add-group-to-shared-drive), explicitly using `--shared-drive-id "$drive_id" --email "$group_email"` for this run.

For a personal Google Group, use the Google Groups UI for membership changes and [compare a members export offline](#verify-group-membership-from-a-csv-export). Enabling Cloud Identity does not make a personal group accessible to `gcloud`.

Check listing access against only the imported remotes. Set `REMOTE_LIMIT=0` after the first passes:

```bash
RCLONE_CONFIG_OUT="$work_dir/rclone.conf" LOG_FILE="$work_dir/validate.log" \
  REMOTE_LIMIT=1 scripts/validate_rclone_remotes.sh
```

For Modal, continue to [stage the credentials](#stage-credentials-in-modal). A read-only listing is not an upload test.

## Setup From Scratch

### 1. Login

Sign in to the account that can see the Cloud project and, if needed, a separate Workspace account that can manage the group and drive. `--no-activate` avoids changing your default `gcloud` account. Pick the same email in the browser as on the command line.

```bash
cloud_operator="cloud-operator@example.com"
workspace_operator="workspace-operator@example.com"

gcloud auth login "$cloud_operator" --no-activate
gcloud auth login "$workspace_operator" --no-activate --enable-gdrive-access --force
gcloud auth list
```

The second login requests Drive scope for the Drive API scripts; skip it if an authorized operator will handle the Shared Drive in the UI. The examples use `CLOUDSDK_CORE_ACCOUNT` on individual script invocations and `--account` on direct `gcloud` commands. Neither changes the global project or active account. For a completely separate login session, use a fresh private `CLOUDSDK_CONFIG` directory in a separate shell, then remove that directory after the job. Don't display or paste access tokens.

### 2. Create Or Select A GCP Project

List projects visible to the Cloud operator. Match the exact project ID and account, not just a similarly named project or the project in the default config.

```bash
gcloud projects list --account "$cloud_operator" \
  --format='table(projectId,name,lifecycleState)'

project_id="your-project-id"
gcloud projects describe "$project_id" --account "$cloud_operator"
gcloud iam service-accounts list --project "$project_id" --account "$cloud_operator"
```

If you're provisioning new accounts, prefer a dedicated migration project. Create it only after confirming the intended organization (or omit `--organization` for a standalone project if allowed):

```bash
project_id="sdmig-example-unique"
org_id="1234567890"
gcloud projects create "$project_id" --account "$cloud_operator" \
  --organization="$org_id" --name="Shared Drive Migration"
gcloud billing projects describe "$project_id" --account "$cloud_operator" \
  --format='json(projectId,billingEnabled,billingAccountName)'
```

The bootstrap enables its Cloud APIs in the explicit project on apply. An existing key project needs `drive.googleapis.com` to use those keys with Drive. Cloud Identity group operations may also require `cloudidentity.googleapis.com` in the appropriate API consumer project. For example, enable it explicitly if authorized:

```bash
gcloud services enable cloudidentity.googleapis.com \
  --project "$project_id" --account "$cloud_operator"
```

If APIs or key creation are restricted, ask the project or organization administrator. Don't attach billing, relax org policy, or bypass Workspace controls to get around an error.

### 3. Configure `.env`

Copy the template:

```bash
test -e .env || cp .env.example .env
```

Fill these values:

```bash
GOOGLE_CLOUD_PROJECT="your-project-id"
SA_PREFIX="drive-migrate"
SA_COUNT="100"
SA_START_INDEX="1"
SHARED_DRIVE_ID="your-shared-drive-id"
GROUP_EMAIL="migration-uploaders@your-domain.com"
SOURCE_PATH="/path/to/source-export"
DEST_PATH=""
APPLY="0"
```

`SHARED_DRIVE_ID` is the ID from the shared drive URL, not the visible drive name.

### 4. Preflight

```bash
CLOUDSDK_CORE_ACCOUNT="$cloud_operator" scripts/preflight.sh
```

This checks local tools, the selected gcloud identity and its access to the explicit `GOOGLE_CLOUD_PROJECT`, and the configured Shared Drive ID. It does not check whether a service account can list that drive.

### 5. Create Service Accounts And Keys

Dry-run first:

```bash
APPLY=0 scripts/bootstrap_gcp_service_accounts.sh
```

Apply:

```bash
CLOUDSDK_CORE_ACCOUNT="$cloud_operator" APPLY=1 scripts/bootstrap_gcp_service_accounts.sh
```

Outputs:

```text
secrets/service-accounts/drive-migrate-001.json
secrets/service-accounts/drive-migrate-002.json
...
generated/service_accounts.csv
```

Preview does not call Google or change existing local files. Apply uses `GOOGLE_CLOUD_PROJECT` without switching your default configuration. Keep the same `KEY_DIR` when resuming: existing local keys are checked against IAM, and the script refuses to issue another key when IAM already has a user-managed key but no matching private file is available. The inventory is published only after the requested range succeeds. Don't run concurrent bootstraps against the same accounts.

Keep `secrets/` private. These JSON files are credentials.

### 6. Create Or Use A Google Group

Create a Google Group in the Workspace domain, for example:

```text
migration-uploaders@example.com
```

Set it in `.env`:

```bash
GROUP_EMAIL="migration-uploaders@example.com"
```

If your active gcloud user can create Cloud Identity groups, create it with CLI:

```bash
CLOUDSDK_CORE_ACCOUNT="$workspace_operator" APPLY=0 scripts/create_google_group.sh
CLOUDSDK_CORE_ACCOUNT="$workspace_operator" APPLY=1 scripts/create_google_group.sh
```

By default, the script derives the organization domain from `GROUP_EMAIL`. You can override the domain or use a customer ID:

```bash
CLOUDSDK_CORE_ACCOUNT="$workspace_operator" GROUP_ORGANIZATION="example.com" APPLY=1 scripts/create_google_group.sh
CLOUDSDK_CORE_ACCOUNT="$workspace_operator" GROUP_CUSTOMER="C012abcde" APPLY=1 scripts/create_google_group.sh
```

Manual group creation is still fine when Workspace policy or permissions block CLI creation.

Generate group-member artifacts:

```bash
scripts/generate_workspace_group_artifacts.py
```

Important outputs:

```text
generated/group-email-batches/batch-001.csv
generated/group-email-batches/batch-002.csv
...
generated/workspace_group_emails_one_per_line.txt
generated/workspace_group_members.csv
generated/admin_directory_members.jsonl
```

Each `batch-*.csv` contains up to 10 comma-separated service-account emails for manual Google Group entry.

### 7. Add Service Accounts To The Google Group

Use the Workspace operator. The input can be the bootstrap inventory (`INVENTORY_FILE`) or a generated rclone manifest. Preview first, then apply a small batch:

The [Cloud Identity Groups API](https://docs.cloud.google.com/identity/docs/groups) works only with Google Groups for Business. For a personal group, use the manual workflow below. A project owner or service-account key does not confer permission to read or manage a group in either case.

```bash
APPLY=0 scripts/add_service_accounts_to_group.sh
```

Test only a few first, then add the rest:

```bash
CLOUDSDK_CORE_ACCOUNT="$workspace_operator" LIMIT=5 APPLY=1 scripts/add_service_accounts_to_group.sh
CLOUDSDK_CORE_ACCOUNT="$workspace_operator" LIMIT=0 APPLY=1 scripts/add_service_accounts_to_group.sh
```

The script treats existing membership as non-fatal and reports other failures. [Workspace external-member policy](https://knowledge.workspace.google.com/admin/groups/set-organization-wide-policies-for-using-groups#external) can block service accounts even when the operator can manage the group. Check the policy and the selected group rather than granting more Cloud IAM roles. In a confirmed run:

```text
processed: 100
added:     99
already:   1
failed:    0
```

Manual fallback:

1. Open Google Group member management.
2. Open `generated/group-email-batches/batch-001.csv`.
3. Copy the comma-separated line.
4. Paste it into the add-member UI.
5. Repeat through the last batch file.

#### Verify group membership from a CSV export

Use this for personal groups or whenever a Workspace roster is unavailable through the API. In the exact group you want to check, go to **Members → Export list**. [Google requires permission to manage members and view their email addresses](https://support.google.com/groups/answer/9903060). Keep the exported roster private.

Compare the export against a bootstrap inventory or the rclone manifest for the key set you actually intend to use:

```bash
scripts/compare_google_group_members.py \
  --inventory-file generated/rclone.manifest.csv \
  --members-csv "/path/to/exported-group-members.csv"
```

If you only have JSON keys, use `--keys-dir "/path/to/service-account-jsons"` **instead of** `--inventory-file`. For a localized header, pass `--members-email-column "Exact header text"`.

The comparison is local and case-insensitive. Use one key file or inventory row per expected service account; duplicate expected emails are rejected rather than silently reducing the count. The report prints missing expected addresses and only counts other members. Exit status `0` means every expected address is listed, `1` means at least one is missing, and `2` means the comparison could not run. Do not use `generated/workspace_group_members.csv` as a roster: it is a list of intended additions, not evidence that any accounts were added.

The result reflects the selected group's exported snapshot, not live or nested membership, group roles, or Shared Drive access. Verify the export came from the right group, and use `scripts/validate_rclone_remotes.sh` separately to check Drive listing access.

### 8. Add Group To Shared Drive

If you already have a shared drive, set `SHARED_DRIVE_ID` in `.env`.

If the Workspace operator can create Shared Drives, use the CLI to find a single visible name match or create a new drive:

```bash
CLOUDSDK_CORE_ACCOUNT="$workspace_operator" APPLY=0 scripts/create_shared_drive.py
CLOUDSDK_CORE_ACCOUNT="$workspace_operator" APPLY=1 WRITE_ENV=1 scripts/create_shared_drive.py
```

`WRITE_ENV=1` writes the selected ID back to `.env`. If several drives share the name, the CLI stops without creating a drive or writing `.env`; set `SHARED_DRIVE_ID` directly instead.

Then grant the group access as an operator who can manage the selected Shared Drive:

```bash
APPLY=0 scripts/grant_shared_drive_access.py
CLOUDSDK_CORE_ACCOUNT="$workspace_operator" APPLY=1 scripts/grant_shared_drive_access.py
```

Default role is `fileOrganizer` (Content manager). The script checks that the ID is a Shared Drive and reads existing access before creating a grant. The same role is a no-op. A different existing role is reported without changing it; review the intended role in Drive.

Manual fallback:

1. Open the destination shared drive.
2. Manage members.
3. Add `GROUP_EMAIL`.
4. Give it Content manager access.

### 9. Create A Single Reference rclone Remote

For debugging and handoff, keep one simple rclone config named `gdrive_target:`.

Current confirmed file:

```text
generated/gdrive_target.reference.conf
```

Example:

```ini
[gdrive_target]
type = drive
scope = drive
service_account_file = /absolute/path/to/secrets/service-accounts/drive-migrate-001.json
team_drive = your-shared-drive-id
```

Validate:

```bash
rclone --config generated/gdrive_target.reference.conf listremotes
rclone --config generated/gdrive_target.reference.conf lsf gdrive_target:
```

If `lsf` exits successfully with no output, the shared drive root may simply be empty.

### 10. Generate Full rclone Config

```bash
scripts/generate_rclone_config.py
```

Outputs:

```text
generated/rclone.conf
generated/rclone.manifest.csv
```

Remote names:

```text
gdrive-sa001:
gdrive-sa002:
...
gdrive-sa100:
```

Each remote uses:

```ini
type = drive
scope = drive
service_account_file = /absolute/path/to/service-account.json
team_drive = SHARED_DRIVE_ID
```

### 11. Validate Remotes

Validate first five:

```bash
REMOTE_LIMIT=5 scripts/validate_rclone_remotes.sh
```

Validate all:

```bash
scripts/validate_rclone_remotes.sh
```

If validation fails:

- confirm the service account is in the Google Group
- confirm the Google Group is on the shared drive
- wait for group/shared-drive permission propagation
- confirm `SHARED_DRIVE_ID`
- confirm the key file is valid JSON and not zero bytes

Check keys:

```bash
find secrets/service-accounts -name '*.json' | wc -l
jq -r '.client_email' secrets/service-accounts/drive-migrate-001.json
```

If a key is lost or malformed, first check the correct account and its user-managed key metadata. [Google only returns private key material at creation](https://cloud.google.com/iam/docs/keys-create-delete). Listing a key does not let you download it again. Restore a trusted local copy or explicitly rotate the key; don't overwrite the only known copy or blindly retry creation after a failed response. Verify the replacement with rclone before retiring a key that a live job still uses.

Read IAM metadata without printing a token or private key:

```bash
service_account="drive-migrate-001@your-project-id.iam.gserviceaccount.com"
gcloud iam service-accounts keys list --project "$project_id" \
  --account "$cloud_operator" --iam-account "$service_account" --managed-by user
```

No user-managed keys means there is nothing to recover for that account. If a key exists but the JSON is lost, IAM can show its ID, validity, and status, not its private key. Decide explicitly whether to issue and test a replacement; don't disable the old key until its consumers have moved.

## Upload Workflow

Set source path in `.env`:

```bash
SOURCE_PATH="/path/to/source-export"
DEST_PATH="optional-folder-inside-shared-drive"
```

Dry-run one remote:

```bash
DRY_RUN=1 scripts/rclone_copy_shared_drive.sh gdrive-sa001
```

Run one remote for real:

```bash
DRY_RUN=0 scripts/rclone_copy_shared_drive.sh gdrive-sa001
```

Create a top-level round-robin upload plan:

```bash
scripts/plan_round_robin_upload.py
```

Outputs:

```text
generated/upload_plan.csv
generated/upload_commands.sh
```

The generated commands include `--dry-run` by default. Review before removing `--dry-run`.

## Rclone Large Archive Defaults

The repo defaults are tuned for large `tar.zst` package uploads to Google shared drives, not many small-file copies. References: [rclone Google Drive docs](https://rclone.org/drive/) and [rclone install docs](https://rclone.org/install/).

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

Reasoning:

- rclone's Google Drive backend documents `--drive-chunk-size` as the upload chunk size and notes that larger chunks can improve upload performance at the cost of memory per transfer.
- Each Modal worker uploads one package at a time, so `RCLONE_TRANSFERS=1` keeps memory predictable while still allowing concurrency across workers and service accounts.
- `512M` is the default package-upload chunk size. Try `1G` only after confirming container memory and network behavior.
- `RCLONE_TPSLIMIT=5` and burst `0` reduce API spikes. Lower this to `2` or `3` if Drive returns rate-limit errors.
- Keep `RCLONE_DRIVE_STOP_ON_UPLOAD_LIMIT=0` for resumable package workers. `userRateLimitExceeded` is a transient Drive pacing response and should use rclone backoff/retries; `MODAL_MAX_BYTES_PER_REMOTE` provides the daily-account guard instead.
- A staged archive remains in cache while `RCLONE_RATE_LIMIT_RETRIES` applies capped exponential backoff to archive/index upload operations. This prevents a transient 403 from causing cache buildup behind a failed package.
- `MODAL_MAX_UPLOADS_PER_REMOTE=0` means unlimited successful packages per service-account remote. Set it to a small number when testing Drive behavior.
- Use direct rclone commands (`copy`, `copyto`, or `rcat`) for migration uploads. Avoid uploading through an rclone mount for this workflow.

The Modal image installs rclone with the official rclone install script because distribution packages can lag the current stable release.

## Modal Volume Adapter

Use the Modal adapter when source data lives in a Modal Volume and should be packaged inside Modal before upload. This avoids downloading the volume to the local machine.

Default shape:

```text
Modal Volume
  -> fixed-depth package units
  -> tar.zst archive per unit
  -> package.index.json per unit
  -> files.index.jsonl.zst per unit
  -> rclone rcat or copyto to shared drive
```

Example for a structure like `source-volume/language/podcast-folder/...`:

```bash
MODAL_SOURCE_VOLUME_NAME="source-volume-name"
MODAL_SOURCE_PREFIX="aa"
MODAL_UNIT_DEPTH="1"
MODAL_DEST_PREFIX="source-volume-name"
```

### Stage credentials in Modal

Use an authenticated Modal profile in the intended workspace and environment. Build the bundle from the **same manifest you validated**. For an imported run, keep `work_dir`, `drive_id`, and `root_folder_id` from the import steps:

```bash
scripts/generate_modal_rclone_bundle.py \
  --manifest "$work_dir/rclone.manifest.csv" \
  --out "$work_dir/modal-rclone-bundle" \
  --mount-path /creds/modal-rclone-bundle \
  --shared-drive-id "$drive_id" \
  --root-folder-id "$root_folder_id"
```

For a fresh setup using the default manifest, `scripts/generate_modal_rclone_bundle.py` uses `.env` and writes `generated/modal-rclone-bundle`. In both cases the output directory must not already exist; rebuild in a new parent directory rather than replacing an old bundle. Keep the basename `modal-rclone-bundle` and the mount path `/creds/modal-rclone-bundle`: the adapter uses that path for the config and manifest.

Choose a dedicated, access-restricted credentials volume, separate from the source volume. For an imported run:

```bash
export MODAL_CREDS_VOLUME_NAME="sdmig-imported-credentials"
MODAL_RCLONE_BUNDLE_DIR="$work_dir/modal-rclone-bundle" \
  scripts/upload_modal_rclone_bundle.sh
```

For the default local bundle path, run `scripts/upload_modal_rclone_bundle.sh` without the `MODAL_RCLONE_BUNDLE_DIR` override.

The uploader does not overwrite remote files unless `MODAL_RCLONE_REPLACE=1`. Replacement does not remove files from an old bundle that are absent from the new one. Prefer a new volume when rotating key sets. Keep the same `MODAL_CREDS_VOLUME_NAME` for the adapter. A Modal smoke dry run checks bundle mounting and remote selection; the real synthetic smoke below checks write access without uploading source data.

### Plan and test the upload

Discover a small package plan first:

```bash
MODAL_SOURCE_VOLUME_NAME="source-volume-name" \
  scripts/run_modal_volume_adapter.sh discover \
  --source-prefix aa \
  --unit-depth 1 \
  --dest-prefix source-volume-name \
  --plan-path plans/source-aa-smoke.jsonl \
  --limit 3
```

`discover` uses the authenticated Modal SDK/CLI profile and `Volume.listdir(..., recursive=True)` to read file metadata. No Modal token should be pasted into the repo or chat if `modal volume list` already works. The planner sums file-entry sizes from Modal metadata; it does not download file contents. A fallback `discover-mounted` command exists for comparing mounted filesystem behavior.

Run only worker 0 against the 10-worker plan:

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

Run worker 0 for one real package after the dry-run is reviewed:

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

Verify the destination package folder:

```bash
rclone --config generated/rclone.conf lsf \
  "gdrive-sa001:source-volume-name/aa/example-package-folder" \
  --max-depth 1
```

Run a tiny synthetic upload test instead of touching source data:

```bash
MODAL_SOURCE_VOLUME_NAME="source-volume-name" \
  scripts/run_modal_volume_adapter.sh smoke \
  --worker-count 1 \
  --worker-index 0 \
  --dest-prefix _sdmig_smoke \
  --no-dry-run
```

Clean only the exact smoke prefix after testing:

```bash
MODAL_SOURCE_VOLUME_NAME="source-volume-name" \
  scripts/run_modal_volume_adapter.sh cleanup \
  --dest-prefix "_sdmig_smoke/REPLACE_WITH_RUN_ID" \
  --no-dry-run
```

The adapter defaults to `MODAL_MAX_CONTAINERS=10`, `MODAL_WORKER_COUNT=10`, and `MODAL_REMOTE_GROUP_SIZE=10`. That means each Modal worker gets a lane of the plan and rotates through 10 rclone remotes/service accounts. Keep `--dry-run` until the plan, destination paths, and package format are confirmed.

For Drive-sensitive runs, prefer fewer upload workers with more service accounts per worker. This keeps package uploads serial or near-serial while still rotating through many service-account remotes:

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

In this mode, one Modal container processes all plan rows and rotates across up to 100 remotes. A transient `userRateLimitExceeded` retries the same staged archive with bounded backoff; a remote is retired only after the retry budget is exhausted or an explicit local account cap is reached. `--limit` caps package attempts; raise it only after checking the worker status JSONL under `/state/runs/worker-000/...`.

For very large source volumes, prefer a two-phase archive spool when Drive is unstable:

```text
/src Modal Volume -> tar.zst + indexes in /cache archive spool
/cache archive spool -> Shared Drive, then remove local spool files after successful upload
```

This is the generic **zip mode** workflow. See [docs/zip-mode.md](docs/zip-mode.md) for the target-agnostic version. In the Modal CLI, `zip`, `zip-mode`, and `prepare-archives` all prepare the same cache spool.

When exact source sizes are needed, run `find-json-fast` once and create a package plan with `plan-sane-archives`. Small top-level folders stay whole. Oversized folders recurse and are packed into contiguous batches of complete child folders. Every batch is an independently extractable `tar.zst`; normal planning never relies on multipart tar.

```bash
MODAL_SOURCE_VOLUME_NAME="source-volume-name" \
modal run adapters/modal_volume/modal_shared_drive_app.py \
  --command plan-sane-archives \
  --inventory-path plans/source-find-fast.json \
  --plan-path plans/source-sane-archives.jsonl \
  --dest-prefix SourceName \
  --max-package-bytes 200GiB \
  --max-archive-entries 100000 \
  --max-roots-per-archive 1000 \
  --shared-drive-item-limit 400000
```

This is a read-only source planning run. It writes only the plan and compact summary to the Modal state volume. Continue only when `plan_complete` and `fits_shared_drive_item_limit` are true and `unpackaged_oversized_file_count` is zero.

The source volume remains read-only. The cache volume must have enough capacity for the prepared archives. A source measured in tens of TiB can require many TiB of Modal Volume storage even with zstd compression, so start with small limits and inspect `/state/runs/prepare-worker-...` before scaling.

`MODAL_CACHE_COMMIT_EVERY` controls how often prepared files are committed to the cache volume. Larger values reduce Modal Volume commit overhead and are faster; smaller values reduce the amount of work that may need to be repeated if a worker is interrupted before its next commit.

Prepare archives into the cache volume without touching Drive:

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

Each worker gets a contiguous sorted slice of the plan, which keeps folder ranges together. The prepared spool layout mirrors the final Drive destination:

```text
/cache/archive-spool/<spool-name>/<unit>/<unit>.tar.zst
/cache/archive-spool/<spool-name>/<unit>/<unit>.package.index.json
/cache/archive-spool/<spool-name>/<unit>/<unit>.files.index.jsonl.zst
```

After the spool is prepared and reviewed, clean only the intended destination prefix if you want a fresh Drive target:

```bash
MODAL_SOURCE_VOLUME_NAME="source-volume-name" \
  scripts/run_modal_volume_adapter.sh cleanup \
  --dest-prefix source-volume-name \
  --allow-unsafe-delete \
  --no-dry-run
```

Drain prepared files to Drive only after an explicit operator GO:

```bash
RCLONE_TPSLIMIT=1 \
MODAL_MAX_CONTAINERS=10 \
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

`upload-prepared` copies the archive and index files to Drive, then removes the local spool files only after all files for that package have uploaded successfully. This is safer than per-file `moveto`, which can orphan an archive if an index upload fails.

Modal Volume size note: `modal volume ls --json` exposes direct file sizes, but directories report `0 B`; Modal's dashboard exposes whole-volume size, not recursive package-unit size. A one-container `inspect-metadata` probe confirmed `Volume.listdir()` directory entries also expose `size=0`, even with recursive listing. `modal shell --volume ... -c 'du -sh ...'` can compute a folder size by walking the mounted files, but that is computed work, not stored metadata. The adapter therefore calculates package-unit size by summing file-entry sizes from metadata. Real uploads also calculate the package index before archiving and skip units larger than `--max-package-bytes`.

```bash
MODAL_SOURCE_VOLUME_NAME="source-volume-name" \
  modal run adapters/modal_volume/modal_shared_drive_app.py \
  --command inspect-metadata \
  --source-prefix "/,aa,aa/example-unit" \
  --limit 8
```

Package naming:

```text
<unit>/<unit>.tar.zst
<unit>/<unit>.package.index.json
<unit>/<unit>.files.index.jsonl.zst
```

Size guards for Modal's usual 512 GiB ephemeral disk in `staged` mode:

```bash
--max-package-bytes 200GiB
--warn-package-bytes 180GiB
```

Upload modes:

```text
stream
  /src -> tar -> zstd -> rclone rcat

staged
  /src -> /cache/workers/<worker>/...tar.zst -> rclone copyto
```

`staged` mode uses `MODAL_CACHE_VOLUME_NAME`, default `sdmig-cache`, and writes worker-specific paths under `/cache/workers/000`, `/cache/workers/001`, etc. The source volume remains read-only. A staged worker holds source-read/FUSE cache and the archive on local worker disk, so do not raise the package guard without testing peak disk use and increasing `MODAL_EPHEMERAL_DISK` when needed.

## Reusable Migration Core

[`migration_core/`](migration_core/) is the source-independent layer used by the Modal adapter. It contains safe-path and byte parsing, deterministic contiguous package planning, worker assignment, package-triplet naming, and bounded retry primitives. New source adapters should import these helpers rather than duplicating migration mechanics.

Read [operational learnings](docs/operational-learnings.md) before adapting the workflow to another provider. It records the package-triplet completion invariant, inventory-first planning, staged-disk sizing, Drive pacing behavior, and recovery rules without relying on this repository's private migration state.

## Run the tests

From the repository root, run the full local suite with [uv](https://docs.astral.sh/uv/getting-started/installation/). The Modal archive planning tests import the Modal SDK, so a bare `python3 -m unittest discover -s tests` fails if that interpreter doesn't have `modal` installed.

```bash
uv run --no-project --python 3.12 --with 'modal==1.7.0' -- \
  python -W error::ResourceWarning -m unittest discover -s tests
```

Put `tar` and `zstd` on `PATH` to include the archive-and-restore test. The suite uses local fixtures and does not require Google or Modal login, credentials, or cloud resources. `uv` may download the interpreter or dependencies on the first run.

## Script Reference

```text
scripts/preflight.sh
  Checks local tools, explicit project access, and required target configuration.

scripts/bootstrap_gcp_service_accounts.sh
  Previews an explicit project or applies account/key provisioning and publishes a validated inventory.

scripts/generate_workspace_group_artifacts.py
  Produces batch files and CSV/JSONL group-member artifacts.

scripts/create_google_group.sh
  Optionally creates GROUP_EMAIL through gcloud identity groups.

scripts/add_service_accounts_to_group.sh
  Previews or applies Workspace group membership from a bootstrap inventory or rclone manifest.

scripts/compare_google_group_members.py
  Compares expected service-account emails with a Google Groups members export without Google API calls.

scripts/create_shared_drive.py
  Optionally creates or finds SHARED_DRIVE_NAME through the Drive API using gcloud auth.

scripts/grant_shared_drive_access.py
  Grants access only when the Shared Drive has no existing permission for the principal.

scripts/generate_rclone_config.py
  Generates one rclone remote per distinct identity from an inventory or --keys-dir.

scripts/validate_rclone_remotes.sh
  Runs rclone lsf against each generated remote.

scripts/rclone_copy_shared_drive.sh
  Runs a guarded rclone copy to one remote.

scripts/plan_round_robin_upload.py
  Assigns top-level source entries across generated remotes.

scripts/generate_modal_rclone_bundle.py
  Creates an ignored rclone/key bundle for Modal workers.

scripts/upload_modal_rclone_bundle.sh
  Uploads a private bundle without overwriting unless MODAL_RCLONE_REPLACE=1.

scripts/run_modal_volume_adapter.sh
  Runs the Modal Volume source adapter.
```

## Generated Files

Important generated files:

```text
generated/service_accounts.csv
generated/rclone.conf
generated/rclone.manifest.csv
generated/gdrive_target.reference.conf
generated/group-email-batches/batch-*.csv
generated/workspace_group_emails_one_per_line.txt
generated/upload_plan.csv
generated/upload_commands.sh
generated/modal-rclone-bundle/
logs/*.log
```

Important secret files:

```text
secrets/service-accounts/*.json
```

These paths are ignored by git.

## Safety

- Do not commit `.env`.
- Do not commit `secrets/`.
- Do not paste service-account JSON contents anywhere.
- Do not paste access tokens anywhere.
- Keep generated rclone configs private because they point to credential files.
- Prefer a dedicated unbilled migration project.
- Do not unlink billing from an existing project unless you know it has no unrelated workloads.
- Do not delete service accounts or keys until migration verification is complete.

## Cleanup

After migration verification and before deleting local backups:

1. Check which identities, keys, group memberships, and Modal volumes belong to this run. Don't delete a shared project or shared credential volume.
2. Revoke the migration keys you no longer need in IAM and remove the group's Drive access if it was dedicated to this run. Removing the local JSON alone does not revoke the key.
3. Remove the private copies from local storage and Modal, and remove any isolated `CLOUDSDK_CONFIG` directory. An isolated CLI session does not make JSON keys temporary: check their expiration in IAM and follow [Google's key lifecycle guidance](https://cloud.google.com/iam/docs/best-practices-for-managing-service-account-keys#key-expiry).

If any key was exposed, revoke it promptly and verify that dependent workloads use a replacement.

## Troubleshooting

### `gcloud` token refresh fails

Reauthenticate the exact account used for the failing step. For the Workspace Drive API operator:

```bash
gcloud auth login "$workspace_operator" --no-activate --enable-gdrive-access --force
```

Select that same account in the browser. For Cloud IAM, use the Cloud operator and omit `--enable-gdrive-access`.

### `PERMISSION_DENIED` enabling APIs

Check:

```bash
gcloud projects describe "$project_id" --account "$cloud_operator"
```

You need permission to enable services in that project.

### Group lookup says “permission denied” or “group not found”

For a Workspace group, confirm the full group email and the signed-in operator's roster permission. For personal Google Groups, the Cloud Identity API is unsupported even if it is enabled and the Cloud login works. Neither error proves that accounts are missing; use the [offline roster comparison](#verify-group-membership-from-a-csv-export).

### Service account key creation says account does not exist

Google IAM can lag immediately after account creation. Rerun:

```bash
CLOUDSDK_CORE_ACCOUNT="$cloud_operator" APPLY=1 scripts/bootstrap_gcp_service_accounts.sh
```

Resume with the same identity, project and key directory after IAM propagation. If key creation itself failed, check IAM for an already-issued key before attempting any replacement.

### Service account creation hits 429 quota

Google can throttle service-account creation per minute. Rerun:

```bash
CLOUDSDK_CORE_ACCOUNT="$cloud_operator" APPLY=1 scripts/bootstrap_gcp_service_accounts.sh
```

If it persists, check whether you've reached project capacity rather than a transient rate limit. Resume in a smaller `SA_COUNT` range only after confirming which accounts and keys already exist.

### rclone validates but upload fails

Check:

- group membership has propagated
- group has Content manager access to the shared drive
- `SHARED_DRIVE_ID` is correct
- destination path is valid
- shared drive is not near the 500,000 item cap

### `rclone lsf` succeeds with no output

That can mean the shared drive root is empty. Success exit code is what matters.

### Shared drive creation fails

The active Google account may not be allowed to create shared drives, or the Workspace admin may have disabled shared-drive creation. Create the shared drive manually, set `SHARED_DRIVE_ID` in `.env`, and continue from the group grant step.
