# How it works

Home Assistant creates, encrypts, and restores the backups. The schedule, the content, and how many backups are kept are also set there, under **Settings** > **System** > **Backups**.

SMB Backup only transfers the finished backups to and from the share, shows them in Home Assistant, and deletes them when Home Assistant requests it.

- [When the host is woken up](#when-the-host-is-woken-up)
- [Viewing backups while the host is off](#viewing-backups-while-the-host-is-off)
- [Deleting while the host is off](#deleting-while-the-host-is-off)
- [The free space sensor](#the-free-space-sensor)
- [Files on the share](#files-on-the-share)
- [Changing the settings](#changing-the-settings)

## When the host is woken up

The host is woken up to store, download, restore, or delete a backup. This includes old backups that Home Assistant deletes automatically. The integration then waits up to 5 minutes until the share is available, so a download or a restore can take a few minutes to start.

The host is not shut down afterwards. Use the power settings of the host for that.

## Viewing backups while the host is off

Home Assistant remembers which backups are on the share, so the **Backups** page also shows them while the host is off.

If you add or delete files directly on the share, the page may still show the old state. Open it again while the host is running to see the changes.

## Deleting while the host is off

With Wake-on-LAN, the backup disappears from Home Assistant immediately. The host is woken up, and the files on the share are deleted as soon as it is reachable. A notification is shown until then.

If this fails, a notification shows the reason, and the backup is visible in Home Assistant again. It also comes back if Home Assistant is restarted before the files are deleted. In both cases, delete it again.

Without a MAC address, the host cannot be woken up. Home Assistant then shows an error, and the backup is not deleted.

## The free space sensor

Each entry has a sensor with the space that is left for the user on the share. It never wakes the host, and it is not updated at regular intervals, because that could keep the host from going to sleep. The value is updated:

- when Home Assistant starts, if the host is running
- after a backup was stored or deleted
- when you open the **Backups** page, if the host is running

In between, the sensor shows the last known value. To update it more often, use the action `homeassistant.update_entity` in an automation.

### Notification when the share is almost full

Import this [blueprint](../blueprints/low_free_space.yaml) and create an automation from it. It can send the notification to your phone, for example.

[![Open your Home Assistant instance and show the blueprint import dialog with a specific blueprint pre-filled.](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fchriss158%2Fsmb-backup%2Fblob%2Fmain%2Fblueprints%2Flow_free_space.yaml)

## Files on the share

Each backup consists of two files with the same name:

- `.tar`: The backup itself, in the normal format of Home Assistant.
- `.json`: Information about the backup, such as its name and date. Without this file, Home Assistant does not show the backup.

A file ending in `.partial` is an unfinished upload. If one is left behind after the connection was lost, it can be deleted.

## Changing the settings

Select **Reconfigure** in the menu of the entry. The host must be running, because the connection is tested again. If you choose another share or folder, existing backups are not moved.
