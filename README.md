# Adaptor Switcher

A lightweight Windows desktop widget to quickly enable/disable network adapters (Ethernet, Wi-Fi, etc.) with a single click.

## Features

- View all network adapters with status, speed, MAC address, and IP info
- One-click enable/disable toggle for each adapter
- **Favorites** tab to pin adapters you use often
- **DNS Switcher** tab — apply Cloudflare, Google, Quad9, OpenDNS, AdGuard, Shecan, Electro, Custom, or Automatic (DHCP) per adapter
- **Live ping monitor** per active adapter (8.8.8.8, bound to each adapter's IP)
- **Network usage** per adapter — live ↓ / ↑ rates and session totals
- **Auto-refresh** toggle (live polling, no manual refresh)
- **Tray icon** — minimize to system tray with right-click menu
- Fast: uses `psutil` for polling instead of repeated PowerShell calls
- Modern dark-themed UI, draggable, always-on-top
- Auto-elevates to Administrator (required for toggling adapters and changing DNS)

## Requirements

- Windows 10/11
- Python 3.8+
- Administrator privileges (the app will prompt for elevation)

## Installation

```bash
pip install -r requirements.txt
```

## Usage

```bash
python main.py
```

The app will automatically request Administrator privileges on launch.
