<div align="center">

<img src="custom_components/smb_backup/brand/icon@2x.png" alt="SMB Backup icon" width="160">

# SMB Backup for Home Assistant

[![Release](https://img.shields.io/github/v/release/chriss158/smb-backup)](https://github.com/chriss158/smb-backup/releases)
[![Tests](https://github.com/chriss158/smb-backup/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/chriss158/smb-backup/actions/workflows/test.yml)
[![Home Assistant 2026.12 or later](https://img.shields.io/badge/Home%20Assistant-2026.12%2B-18BCF2)](https://www.home-assistant.io)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

**Store Home Assistant backups on a host that is not always on.**

This custom integration adds an SMB (Samba) share as a backup location, and wakes the host with Wake-on-LAN when it is needed.

<!-- ha-marketplace:exclude-start -->

[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=chriss158&repository=smb-backup&category=integration)

<!-- ha-marketplace:exclude-end -->

</div>

## Features

- Wakes the host to store, download, restore, or delete a backup
- Shows your backups even while the host is off, without waking it
- Shows the free space on the share and can notify you when it is almost full
- Shows the date of the latest backup on the share
- Works without Wake-on-LAN and with several shares or folders

> [!TIP]
> **Is your NAS or server always on?** Then you probably do not need this integration. Home Assistant Operating System can use an SMB share as [network storage](https://www.home-assistant.io/common-tasks/os/#network-storage) for backups. Other installation types, such as Home Assistant Container, do not offer this.

## Requirements

- Home Assistant 2026.12 or newer
- An SMB share (SMB 2 or newer). Tested with Samba on Linux and Unraid, other hosts such as Windows should work as well.
- A user who can read, write, and delete files on the share, ideally one that can only access the backup share
- For Wake-on-LAN: the MAC address of the host

<!-- ha-marketplace:exclude-start -->

## Installation

1. In Home Assistant, go to **Settings** > **Marketplace** and select **Add from link**. This requires a GitHub account.
2. Enter `https://github.com/chriss158/smb-backup` and select **Add**.
3. Open **SMB Backup** in the list and select **Install**.

To install it manually, copy the folder `custom_components/smb_backup` to the folder `custom_components` in your configuration directory and restart Home Assistant.

<!-- ha-marketplace:exclude-end -->

## Setup

### 1. Add the share

Turn on the host, because the connection is tested. Then use this button, or go to **Settings** > **Devices & services**, select **Add integration**, and search for **SMB Backup**.

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=smb_backup)

<img src="images/setup.png" alt="Setup dialog with example values and the Wake-on-LAN section expanded" width="400">

| Field | Description |
| --- | --- |
| **Host** | Hostname or IP address |
| **Share** | Name of the share. For `\\nas\backup`, enter `backup`. |
| **Folder** | Existing folder in the share. Leave empty to use the share itself. |
| **Username**, **Password** | User with write access to the share |
| **MAC address** | Leave empty to never wake the host. |
| **Broadcast address** | Only change this if the [host does not wake up](https://github.com/chriss158/smb-backup/blob/main/docs/troubleshooting.md#the-host-does-not-wake-up). |
| **SMB port** | Usually 445 |

If several Home Assistant instances use the same share, give each of them its own folder. To change the settings later, select **Reconfigure** in the menu of the entry.

### 2. Turn on the backup location

**Automatic backups do not use the share yet.** Go to **Settings** > **System** > **Backups**, select **Configure backup settings**, and turn on **SMB Backup** under **Locations**. If automatic backups have never been set up, select **Set up backups** instead.

[![Open your Home Assistant instance and show an overview of your backups.](https://my.home-assistant.io/badges/backup.svg)](https://my.home-assistant.io/redirect/backup/)

To test it, select **Backup now**. If the host is off, it can take a few minutes until the upload starts.

> [!IMPORTANT]
> This integration is new. Keep a second backup location turned on.

### 3. Get notified when the share is almost full (optional)

Import this [blueprint](https://github.com/chriss158/smb-backup/blob/main/blueprints/low_free_space.yaml) and create an automation from it. It can send the notification to your phone, for example.

[![Open your Home Assistant instance and show the blueprint import dialog with a specific blueprint pre-filled.](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fchriss158%2Fsmb-backup%2Fblob%2Fmain%2Fblueprints%2Flow_free_space.yaml)

## Good to know

- **The host is not shut down** after a backup. Use the power settings of the host for that.
- **Waking the host** can take a few minutes. A notification is shown until it is ready.
- **Deleting a backup** also works while the host is off. The host is woken up, and the files are deleted in the background.
- **The schedule, encryption, and number of backups** are set in Home Assistant, not in this integration.
- **SMB 1** and shares without a username and password are not supported.

[How it works](https://github.com/chriss158/smb-backup/blob/main/docs/how-it-works.md) explains the details, including the sensors and the files on the share.

## Restoring without this integration

You can restore your backups even on a new installation without this integration. Copy the `.tar` file from the share and upload it to Home Assistant.

Encrypted backups also require the encryption key. Keep the [backup emergency kit](https://www.home-assistant.io/more-info/backup-emergency-kit/) in a safe place outside of Home Assistant.

## Troubleshooting

If a backup fails, the reason is shown under [**Settings** > **System** > **Logs**](https://my.home-assistant.io/redirect/logs/). [Troubleshooting](https://github.com/chriss158/smb-backup/blob/main/docs/troubleshooting.md) helps with common problems and describes how to report a new one.

## Removal

1. Go to [**Settings** > **Devices & services** > **SMB Backup**](https://my.home-assistant.io/redirect/integration/?domain=smb_backup) and delete the entry.
2. Open **SMB Backup** in the Marketplace and select **Uninstall** in the menu. If you installed it manually, delete the folder `custom_components/smb_backup`.
3. Restart Home Assistant.

The backups on the share are not deleted.

## Contributing

Bug reports and pull requests are welcome, see [CONTRIBUTING.md](CONTRIBUTING.md). Released under the [MIT License](LICENSE).
