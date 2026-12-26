# Linux without Docker

Tested on Ubuntu 24.04 x64.

1. Install the [ChatGPT Linux app](https://learn.chatgpt.com/docs/linux/linux-app).
2. Install the tools that call-meat runs it with:

   ```sh
   sudo apt install xvfb xauth openbox dbus xclip at-spi2-core pulseaudio pulseaudio-utils x11vnc novnc websockify
   ```

   If your desktop uses PipeWire, check what `apt` wants to remove before you agree. You can [unpack PulseAudio](#without-installing-system-packages) instead.

3. Install call-meat with [uv](https://docs.astral.sh/uv/) and Python 3.11 to 3.13:

   ```sh
   uv tool install --python 3.12 git+https://github.com/insearcher/call-meat
   call-meat setup
   call-meat serve
   ```

The settings are in `~/.config/call-meat/config.toml`, the sign-ins in `~/.local/share/call-meat`. `call-meat start`, `stop`, `logs` and `config` exist only in the Docker version.

To start the service with the system, copy [call-meat.service](../deploy/call-meat.service) to `~/.config/systemd/user/` and run `systemctl --user enable --now call-meat`.

If the app can't open its sign-in page, run `call-meat login chatgpt --browser`. Choose **Copy sign-in link** in the app and paste the link into the empty Chrome window. Keep the link to yourself: it signs in to your account.

## Without installing system packages

Unpack the app and the Ubuntu x64 packages of PulseAudio into folders of your own, then set `app` and `pulse_root` in `config.toml`.

Ubuntu 24.04 and later let only programs with an AppArmor profile open the app's sandbox. The ChatGPT package installs that profile, an unpacked copy doesn't have it. If `call-meat check` says that the app is closed, install the package or use Docker.
