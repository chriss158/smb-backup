# How it works

Home Assistant creates, encrypts, and restores the backups. The schedule, the content, and how many backups are kept are also set there, under [**Settings** > **System** > **Backups**](https://my.home-assistant.io/redirect/backup/).

SMB Backup only transfers the finished backups to and from the share, shows them in Home Assistant, and deletes them when Home Assistant requests it.

- [When the host is woken up](#when-the-host-is-woken-up)
- [Viewing backups while the host is off](#viewing-backups-while-the-host-is-off)
- [The sensors](#the-sensors)
- [Files on the share](#files-on-the-share)
- [Changing the settings](#changing-the-settings)

## When the host is woken up

The host is woken up to store, download, restore, or delete a backup. This includes old backups that Home Assistant deletes automatically. The integration then waits up to 5 minutes until the share is available, so a download or a restore can take a few minutes to start.

A notification is shown until the host is ready. If it cannot be reached, another notification shows the reason. Without a MAC address, the host is never woken up, and Home Assistant shows an error if it is off.

A backup that you delete while the host is off disappears immediately, but its files are deleted once the host is ready. If this fails or Home Assistant is restarted before that, the backup appears again. In this case, delete it again.

The host is not shut down afterwards. Use the power settings of the host for that.

## Viewing backups while the host is off

Home Assistant remembers which backups are on the share, so the **Backups** page also shows them while the host is off.

If you add or delete files directly on the share, the page may still show the old state. Open it again while the host is running to see the changes.

## The sensors

Each entry has two sensors:

- **Free space**: The space that is left for the user on the share.
- **Latest backup**: The date of the latest backup on the share.

They never wake the host, and they are not updated at regular intervals, because that could keep the host from going to sleep. In between, they show the last known value. Both are updated:

- after a backup was stored or deleted
- when you open the **Backups** page, if the host is running

The free space is also updated when Home Assistant starts, if the host is running. To update it more often, use the action `homeassistant.update_entity` in an automation.

To get a notification when the share is almost full, use the [blueprint](https://github.com/chriss158/smb-backup#3-get-notified-when-the-share-is-almost-full-optional).

## Files on the share

Each backup consists of two files with the same name:

- `.tar`: The backup itself, in the normal format of Home Assistant.
- `.json`: Information about the backup, such as its name and date. Without this file, Home Assistant does not show the backup.

A file ending in `.partial` is an unfinished upload. If one is left behind after the connection was lost, it can be deleted.

## Changing the settings

Select **Reconfigure** in the menu of the entry. The host must be running, because the connection is tested again. If you choose another share or folder, existing backups are not moved.
