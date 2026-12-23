# Portalberry

Turn a Raspberry Pi 4B into a Skylanders Portal of Power, and pick your figures from a text menu on your Windows PC.

## You need

- Raspberry Pi 4B with Raspberry Pi OS
- Windows PC with [Python](https://www.python.org/), on the same network as the Pi
- A USB data cable from the Pi's USB-C port to your console or PC
- Your own figure files (`.sky`, `.dump`, `.bin` or `.dmp`)
- Optional: an ACR122U NFC reader to scan your figures

## Set up the Pi

Turn on USB gadget mode (this reboots the Pi):

```
printf '\n[all]\ndtoverlay=dwc2,dr_mode=peripheral\n' | sudo tee -a /boot/firmware/config.txt && sudo reboot
```

Copy `portalberry.py` to the Pi and install it:

```
sudo python3 portalberry.py --install
```

It now starts every time the Pi boots.

## Set up the PC

1. Put `portalberry_app.py` in a folder.
2. Create a `Figures` folder next to it and add your figure files. Subfolders show up in the menu.
3. Double-click `portalberry_app.py`. It finds the Pi by itself.

## Scanning figures (ACR122U)

1. Install the reader library: `pip install pyscard`
2. Plug in the reader and put a figure on it.
3. Press **S** and hold the figure still.

The figure is saved in `Figures/Scanned`, including its progress such as level and gold. The toy itself is only read, never changed. Scan Swap Force halves separately.

## Menu layout

Figures on the portal are listed at the top (select one to remove it). Below that are `Favorites`, then `Scanned`, then your own folders.

## Controls

| Key | Action |
| --- | --- |
| Up / Down | Move the `>` |
| Enter | Open a folder, add a figure, or remove one from the top list |
| F | Add or remove a favorite (marked `*`) |
| Backspace | Go back |
| S | Scan a figure (ACR122U) |
| Ctrl+Q | Save, remove all figures and quit |

Favorites appear in the `Favorites` folder. They are small links to your figure files, not copies, so progress stays in one file. Copy the whole `Figures` folder to keep them working.

Close the app with **Ctrl+Q** so your progress is saved.

## Using with Cemu

Plug the Pi into your PC. Use [Zadig](https://zadig.akeo.ie/) to install the **WinUSB** driver for **Spyro Porta** (`1430 0150`) only. In Cemu, turn **Emulate Skylander Portal** off.

## Troubleshooting

- **Searching for the Pi:** turn off any VPN and allow Python through the firewall. You can also run `python portalberry_app.py <Pi IP>`.
- **No USB device controller:** redo the gadget mode step.
- **Pi keeps restarting:** the USB port it's plugged into may not supply enough power. Use a USB-C power/data splitter.

## License and credits

- `portalberry.py`: GPL-3.0-or-later (see `COPYING`). Based on Skylanders Portal Emulator by Alexander Shaffer.
- `portalberry_app.py`: MIT, copyright Chifujimo.

Not affiliated with Activision.