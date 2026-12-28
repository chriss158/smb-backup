<div align="center">

<img src="custom_components/smb_backup/brand/icon@2x.png" alt="SMB Backup icon" width="160">

# SMB Backup for Home Assistant

[![Release](https://img.shields.io/github/v/release/chriss158/smb-backup)](https://github.com/chriss158/smb-backup/releases)
[![Tests](https://github.com/chriss158/smb-backup/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/chriss158/smb-backup/actions/workflows/test.yml)
[![Home Assistant 2026.12 or later](https://img.shields.io/badge/Home%20Assistant-2026.12%2B-18BCF2)](https://www.home-assistant.io)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

**Store Home Assistant backups on a host that is not always on.**

Home Assistant creates the backups. This custom integration adds an SMB (Samba) share as a place to store them, and wakes the host with Wake-on-LAN when it is needed.

<!-- ha-marketplace:exclude-start -->

[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=chriss158&repository=smb-backup&category=integration)

<!-- ha-marketplace:exclude-end -->

</div>

> [!IMPORTANT]
> This integration is new. Home Assistant can store the same backup in several locations, so it is best to keep a second one turned on.

## Do you need this integration?

**Probably not, if your NAS or server is always on.** Home Assistant Operating System can store backups on an SMB share without a custom integration. Add the share as [network storage](https://www.home-assistant.io/common-tasks/os/#network-storage) with the usage **Backup**.

This integration is made for you if:

- the host with the share is turned off or asleep for part of the day, or
- your installation type does not offer network storage, for example Home Assistant Container. Wake-on-LAN is optional, so this also works with a host that is always on.

## Features

- Wakes the host when it is needed and waits until the share is available
- Shows your backups in Home Assistant even while the host is off, without waking it
- Shows the free space on the share as a sensor, with a [blueprint](#the-free-space-sensor) that notifies you when the share is almost full
- Works without Wake-on-LAN if no MAC address is entered
- Supports several shares or folders at the same time

## Requirements

- Home Assistant 2026.12 or newer
- A host with an SMB share that supports SMB 2 or newer. Tested with Samba on Linux and Unraid, other hosts such as Windows should work as well.
- A folder on the share, if you do not want to use the share itself. The folder is not created automatically.
- A user on the host who can read, write, and delete files on the share. A separate user that can only access the backup share is recommended.
- For Wake-on-LAN: a host with Wake-on-LAN enabled, and its MAC address

<!-- ha-marketplace:exclude-start -->

## Installation

### Marketplace

The [Marketplace](https://www.home-assistant.io/integrations/marketplace/) is part of Home Assistant. Adding a repository from a link requires a GitHub account.

1. Go to **Settings** > **Marketplace** and select **Add from link**.
2. Enter `https://github.com/chriss158/smb-backup` and select **Add**.
3. Open **SMB Backup** in the list and select **Install**.

### Manual

1. Copy the folder `custom_components/smb_backup` to the folder `custom_components` in the configuration directory of Home Assistant.
2. Restart Home Assistant.

<!-- ha-marketplace:exclude-end -->

## Setup

The host must be running during the setup, because the connection is tested.

1. Go to **Settings** > **Devices & services** and select **Add integration**.
2. Search for **SMB Backup** and fill in the form:
   - **Host**: Hostname or IP address.
   - **Share**: Name of the share, without the hostname. For `\\nas\backup`, enter `backup`.
   - **Folder**: Existing folder in the share, for example `home-assistant`. Leave empty to use the share itself.
   - **Username** and **Password**: User with write access to the share.
   - **Wake-on-LAN** > **MAC address**: Leave empty to never wake the host.
   - **Wake-on-LAN** > **Broadcast address**: Only change this if the host does not wake up. See [Troubleshooting](#the-host-does-not-wake-up).
   - **Advanced** > **SMB port**: Usually 445.

<img src="images/setup.png" alt="Setup dialog with example values and the Wake-on-LAN section expanded" width="400">

If several Home Assistant instances use the same share, give each of them its own folder.

To change the settings later, select **Reconfigure** in the menu of the entry. Existing backups are not moved.

## Turn on the backup location

After the setup, the share is available as a backup location, but **automatic backups do not use it yet**:

1. Go to **Settings** > **System** > **Backups**.
2. Select **Configure backup settings**. If automatic backups have never been set up, select **Set up backups** instead and follow the steps.
3. Under **Locations**, turn on **SMB Backup**. If you have added several shares or folders, the path is shown as well, for example **SMB Backup: \\\\nas\backup\home-assistant**.

To test it, select **Backup now**. If the host is off, it can take a few minutes until the upload starts.

## How it works

### What the integration does and does not do

The backup system of Home Assistant creates, encrypts, and restores the backups. The schedule, the content of the backups, and how many are kept are also set there, under **Settings** > **System** > **Backups**.

The integration only transfers the finished backups to and from the share, shows them in Home Assistant, and deletes them when Home Assistant requests it.

### When the host is woken up

The host is woken up to store, download, restore, or delete a backup. This includes old backups that Home Assistant deletes automatically. The integration then waits up to 5 minutes until the share is available.

The host is not shut down afterwards. Use the power settings of the host for that.

### Deleting while the host is off

With Wake-on-LAN, the backup disappears from Home Assistant immediately. The host is woken up, and the files on the share are deleted as soon as it is reachable. A notification is shown until then.

If this fails, a notification shows the reason, and the backup is visible in Home Assistant again. It also comes back if Home Assistant is restarted before the files are deleted. In both cases, delete it again.

Without a MAC address, the host cannot be woken up. Home Assistant then shows an error, and the backup is not deleted.

### Viewing backups while the host is off

Home Assistant remembers which backups are on the share, so the **Backups** page also shows them while the host is off.

If you add or delete files directly on the share, the page may still show the old state. Open it again while the host is running to see the changes.

### The free space sensor

Each entry has a sensor with the space that is left for the user on the share. It never wakes the host, and it is not updated at regular intervals, because that could keep the host from going to sleep. The value is updated:

- when Home Assistant starts, if the host is running
- after a backup was stored or deleted
- when you open the **Backups** page, if the host is running

In between, the sensor shows the last known value. To update it more often, use the action `homeassistant.update_entity` in an automation.

To get a notification when the share is almost full, for example on your phone, import this [blueprint](blueprints/low_free_space.yaml) and create an automation from it.

[![Open your Home Assistant instance and show the blueprint import dialog with a specific blueprint pre-filled.](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fchriss158%2Fsmb-backup%2Fblob%2Fmain%2Fblueprints%2Flow_free_space.yaml)

### Files on the share

Each backup consists of two files with the same name:

- `.tar`: The backup itself, in the normal format of Home Assistant.
- `.json`: Information about the backup, such as its name and date. Without this file, Home Assistant does not show the backup.

A file ending in `.partial` is an unfinished upload. If one is left behind after the connection was lost, it can be deleted.

## Restoring without this integration

The integration is not needed to restore a backup, for example on a new installation. Copy the `.tar` file from the share and upload it to Home Assistant.

Encrypted backups also require the encryption key. Keep the [backup emergency kit](https://www.home-assistant.io/more-info/backup-emergency-kit/) in a safe place outside of Home Assistant.

## Known limitations

- The host must be running when you add or change an entry.
- SMB 1 and shares without a username and password are not supported.
- The integration cannot shut down the host.
- Restoring or downloading a backup can take several minutes to start if the host has to be woken up first.

## Troubleshooting

### The host does not wake up

- Check that Wake-on-LAN is enabled in the BIOS or UEFI and in the operating system of the host.
- Check the MAC address. It must belong to the network adapter that is connected to the network, usually by cable.
- If the host is in another subnet or VLAN, enter the broadcast address of that network, for example `192.168.20.255`. The router must also forward these packets, which many routers block by default.
- If Home Assistant runs in a Docker container, use the host network. Broadcasts usually do not leave a bridge network.

### A backup fails

The reason is shown under **Settings** > **System** > **Logs**:

- **Host not reachable**: The host is off, was not ready within 5 minutes, or blocks the SMB port.
- **Wrong username or password**: Home Assistant asks for new credentials under **Settings**.
- **Share, folder, or file not found**: Check the names of the share and the folder.
- **No access to the share or folder**: The user needs permission to read, write, and delete files.

### Reporting a problem

1. Go to **Settings** > **Devices & services** > **SMB Backup** and select **Enable debug logging**.
2. Repeat the action that fails, then disable debug logging again to download the log.
3. Select **Download diagnostics** in the menu of the entry.
4. Open an [issue](https://github.com/chriss158/smb-backup/issues) and attach both files.

Host, username, password, and MAC address are removed from the diagnostics, but **not from the log**. The log can contain hostnames, IP addresses, and names of backups. Check it before you upload it.

## Removal

1. Go to **Settings** > **Devices & services** > **SMB Backup** and delete the entry.
2. Remove the files, depending on how the integration was installed:
   - **Marketplace**: Open **SMB Backup** in the Marketplace and select **Uninstall** in the menu.
   - **Manual**: Delete the folder `custom_components/smb_backup`.
3. Restart Home Assistant.

The backups on the share are not deleted.

## Contributing

Bug reports and pull requests are welcome. [CONTRIBUTING.md](CONTRIBUTING.md) describes how to set up a development environment.

## License

Released under the [MIT License](LICENSE).
