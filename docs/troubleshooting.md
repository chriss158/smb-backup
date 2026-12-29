# Troubleshooting

- [The host does not wake up](#the-host-does-not-wake-up)
- [A backup fails](#a-backup-fails)
- [Reporting a problem](#reporting-a-problem)

## The host does not wake up

- Check that Wake-on-LAN is enabled in the BIOS or UEFI and in the operating system of the host.
- Check the MAC address. It must belong to the network adapter that is connected to the network, usually by cable.
- If the host is in another subnet or VLAN, enter the broadcast address of that network, for example `192.168.20.255`. The router must also forward these packets, which many routers block by default.
- If Home Assistant runs in a Docker container, use the host network. Broadcasts usually do not leave a bridge network.

## A backup fails

The reason is shown under [**Settings** > **System** > **Logs**](https://my.home-assistant.io/redirect/logs/):

| Message | What to check |
| --- | --- |
| **Host not reachable** | The host is off, was not ready within 5 minutes, or blocks the SMB port. |
| **Wrong username or password** | Home Assistant asks for new credentials under **Settings**. |
| **Share, folder, or file not found** | Check the names of the share and the folder. The folder is not created automatically. |
| **No access to the share or folder** | The user needs permission to read, write, and delete files. |

## Reporting a problem

1. Go to [**Settings** > **Devices & services** > **SMB Backup**](https://my.home-assistant.io/redirect/integration/?domain=smb_backup) and select **Enable debug logging**.
2. Repeat the action that fails, then disable debug logging again to download the log.
3. Select **Download diagnostics** in the menu of the entry.
4. Open an [issue](https://github.com/chriss158/smb-backup/issues) and attach both files.

> [!WARNING]
> Host, username, password, and MAC address are removed from the diagnostics, but **not from the log**. The log can contain hostnames, IP addresses, and names of backups. Check it before you upload it.
