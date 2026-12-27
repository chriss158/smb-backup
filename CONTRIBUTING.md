# Contributing

Bug reports and pull requests are welcome. For larger changes, please open an [issue](https://github.com/chriss158/smb-backup/issues) first.

## Development environment

The instructions are written for Linux. You need [Git](https://git-scm.com) and [uv](https://docs.astral.sh/uv/getting-started/installation/), which also installs the right Python version if it is missing.

```bash
git clone https://github.com/chriss158/smb-backup.git
cd smb-backup
uv sync
```

`uv sync` creates the folder `.venv` with Home Assistant and all development tools.

## Checks

GitHub runs these checks for every pull request:

```bash
uv run ruff check .              # Linting
uv run ruff format .             # Formatting
uv run mypy custom_components    # Type checking
uv run pytest                    # Tests
```

Tests that need a real SMB share are skipped unless the [local Samba server](#local-samba-server) is running.

## Running Home Assistant

Create a configuration folder with a link to the integration. Git ignores this folder.

```bash
mkdir config
ln -s ../custom_components config/custom_components
touch config/automations.yaml
cat > config/configuration.yaml <<'EOF'
frontend:
config:
backup:
automation: !include automations.yaml

http:
  server_host: 127.0.0.1

logger:
  default: info
  logs:
    custom_components.smb_backup: debug
EOF
```

Start Home Assistant and open <http://localhost:8123>:

```bash
uv run hass -c config
```

Restart it after every change to the code. Never restore a backup in this instance, because that could overwrite the linked source code.

## Local Samba server

A local server allows testing without a NAS. It runs without root and is only reachable from your own computer. Install Samba with the package manager of your distribution, then create the configuration:

```bash
BASE="$HOME/smb-backup-test"
mkdir -p "$BASE"/{share,private,run,state,cache,lock,ncalrpc}
cat > "$BASE/smb.conf" <<EOF
[global]
  server role = standalone server
  interfaces = 127.0.0.1
  bind interfaces only = yes
  smb ports = 14450
  private dir = $BASE/private
  pid directory = $BASE/run
  state directory = $BASE/state
  cache directory = $BASE/cache
  lock directory = $BASE/lock
  ncalrpc dir = $BASE/ncalrpc
  passdb backend = tdbsam:$BASE/private/passdb.tdb
  disable netbios = yes
  load printers = no
  server min protocol = SMB2
[backup]
  path = $BASE/share
  read only = no
EOF
```

Set a password for your user. Choose a new one, not the password of your account:

```bash
pdbedit -s "$BASE/smb.conf" -a -u "$(id -un)"
```

Start the server, Ctrl+C stops it:

```bash
smbd -F --no-process-group -s "$BASE/smb.conf" --debug-stdout -d1
```

### Running all tests

Create a file named `.env` in the project folder. Git ignores it.

```bash
SMB_TEST_USERNAME=your-user
SMB_TEST_PASSWORD=your-test-password
```

Then run the tests with it:

```bash
uv run --env-file .env pytest
```

### Using the server in Home Assistant

Add the integration with the host `127.0.0.1`, the share `backup`, your user, and the port `14450` in the section **Advanced**. Leave the folder and the MAC address empty.

## Creating a release

Only maintainers can create releases. The Marketplace offers the latest GitHub release as an update. Changes that only affect the documentation do not need one.

1. Choose the version: increase the last number for bug fixes (`0.10.1`) and the middle number for new features (`0.11.0`).
2. Set `version` in `custom_components/smb_backup/manifest.json`. This is the only place that contains the version. Commit and push it to `main`:

   ```bash
   git add custom_components/smb_backup/manifest.json
   git commit -m "Bump version to 0.11.0"
   git push
   ```

3. Wait until all [checks](https://github.com/chriss158/smb-backup/actions) of this commit have passed.
4. Create the release with the [GitHub CLI](https://cli.github.com). The tag must be the same as the version in the manifest, without a leading `v`:

   ```bash
   gh release create 0.11.0 --target main --title "0.11.0" --notes "Short summary.

   - Describe each change from the point of view of the users"
   ```

## Guidelines

- Showing the list of backups or the free space must never wake the host.
- The setup must succeed even if the host is off.
- An incomplete upload must never appear as a valid backup.
- `smbprotocol` is a blocking library. Call it with `hass.async_add_executor_job`, never in the event loop.
- Add a test for every change in behavior, including errors.
- Never commit or log passwords, MAC addresses, or hostnames.
- Texts shown to users belong in `translations/`, in English and German. Blueprints cannot be translated and are written in English.
- Never move or rename a published blueprint or its inputs, and give new inputs a default. Otherwise, existing automations stop working.
