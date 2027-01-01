# TeleSort

**Sort the files from your Telegram chats into folders, with backup.** For Windows and Ubuntu, with a web page for your phone.

### [Download the latest version](https://github.com/abilassg/TeleSort/releases/latest)

| File | For |
|---|---|
| `TeleSort-…-Setup.exe` | Windows 10 and 11, installed |
| `TeleSort-…-Portable.exe` | Windows 10 and 11, runs without installing |
| `TeleSort-…-Ubuntu.tar.gz` | Ubuntu with Docker, also gives the web page |

![Folders in Drive](docs/drive.png)

> TeleSort is an **unofficial** app that uses the Telegram API. It is not affiliated with Telegram. Please read the [Disclaimer](#disclaimer).

## What it does

- **Library:** shows the files of the chats you tick, in one list, with search and filters.
- **Drive:** your own folders. Move a file there and a copy goes to your own private Telegram channel. The original message stays where it is. Only between two private channels of your own that you mark as Elite is a file moved instead of copied, after the new copy was checked.
- **No delete button for your files:** the app never deletes a chat, a channel, or the last copy of a file.
- **Backup of PC folders** to your channel, with versions (V1, V2, ...). For each folder you choose what happens when you delete a file on the PC: it goes to Trash in Drive, or it stays in Drive.
- **Offline copies:** chosen Drive folders are also kept on your PC, in case the account is ever lost.
- **Lists:** every sorted file with its links, as an Excel file and as a web page.
- **Several devices** with the same account share their sorting.
- **Web page** for your phone and other computers, through [Tailscale](https://tailscale.com) (Ubuntu version).

| | |
|---|---|
| ![Files of one chat](docs/library.png) | ![Backup](docs/backup.png) |

<img src="docs/phone.png" alt="The web page on a phone" width="260">

All names and files in these pictures are invented.

## Install

**You need your own free Telegram key** (api_id and api_hash). TeleSort shows how to get it from [my.telegram.org](https://my.telegram.org/apps) the first time it starts. The key and your sign-in stay on your computer. Never send them to anyone.

**Windows, installed:** open `TeleSort-…-Setup.exe`. It needs no administrator password.

**Windows, portable:** put `TeleSort-…-Portable.exe` in a folder of its own, or on a USB drive, and open it. It makes the folder `TeleSort Portable` next to itself. To update, replace the one file. To remove it, close TeleSort and delete both. The folder `Data` inside holds your Telegram sign-in, so do not give it to anyone.

Windows may show "Windows protected your PC", because the files are not signed with a paid certificate. Choose **More info**, then **Run anyway**, only if you downloaded the file from this page.

**Ubuntu:** install [Docker](https://docs.docker.com/engine/install/ubuntu/), save the `.tar.gz` in Downloads, and run:

```bash
cd ~/Downloads && T=$(mktemp -d) && tar xzf "$(ls -t TeleSort-*-Ubuntu.tar.gz | head -1)" -C "$T" && bash "$T/telesort/install.sh"; rm -rf "$T"
```

Everything goes in `~/docker/telesort`. The details are in [MANUAL.txt](MANUAL.txt).

**To update** any version, install the new one over the old one. Your list and sign-in stay. Update all your devices at the same time.

## Privacy

TeleSort talks only to Telegram. There is no other server, no account with the developer, and no statistics. Your list and sign-in stay on your computer. A copy of the list goes to a private channel in your own Telegram account, so your devices can share it.

## Disclaimer

- TeleSort is an unofficial app. It uses the Telegram API and is not made, approved or supported by Telegram.
- Use it only for files you own or have permission to keep and share. You are responsible for following copyright law and the terms of Telegram.
- Telegram may limit or ban accounts under its own rules. Keep a second copy of important files.
- Do not use it for spam, for collecting other people's content in bulk, or for sharing pirated files.
- The app is free and comes as it is, without any warranty. The developer is not responsible for lost files, blocked accounts or misuse.

Messages that disappear by themselves, and chats that do not allow saving, are left alone.

## How it was made

Designed and directed by [abilassg](https://github.com/abilassg). The code was written with AI (Claude). It has been tested with a simulated Telegram, but it has not been reviewed by an independent programmer. Please report problems under Issues. Do not post your api_id, api_hash, phone number or sign-in files there.

The first idea came from [Tele2Drive](https://github.com/dimzfrantic/Tele2Drive). TeleSort uses none of its code.

## Build it yourself

- Ubuntu package: `bash package.sh`
- Windows files, made on Linux: `bash windows/build.sh` (needs Python 3 and NSIS)

Both put their files in the folder `dist`.

## Licence

Licensed under the [Apache License 2.0](LICENSE). See also [NOTICE](NOTICE). Parts made by others keep their own licences: [THIRD-PARTY.md](THIRD-PARTY.md).

The name TeleSort and the TeleSort logo are not covered by this licence. Changed versions must use another name and logo. You may say that your version is based on TeleSort.
