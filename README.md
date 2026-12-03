# Terminal9

Terminal9 is a Linux terminal emulator written in C++ with GTK 3 and VTE. It
supports tabs, nested split panes, scrollback, Bash history suggestions, and —
new in 2.4, extended in 2.5 — per-pane network isolation with explicit
connection approval, encrypted command history, private-output mode, and an
offline sandbox mode with a host share folder and `.deb` extraction.

## Install (Debian/Ubuntu amd64)

The `.deb` is fully self-contained — it ships the terminal, all shell
integration, and the privileged network broker, and declares its own
dependencies:

```sh
sudo apt install ./terminal9_2.5_amd64.deb
```

That single command installs everything and activates the network broker
socket automatically. Launch `terminal9` from the application menu or run
`terminal9` in a shell.

## Panes and tabs

- **File menu** — new tab, new window, splits, close pane.
- **Right-click** inside the terminal for copy, paste, layout, and pane-mode
  actions.
- Each pane runs your configured shell (`$SHELL`, Bash when unset) in your
  home directory and gets its own network approval scope and pane ID.

## Keyboard shortcuts

| Action | Shortcut |
|---|---|
| New tab | Ctrl+Shift+T |
| New window | Ctrl+Alt+N |
| Split side by side | Ctrl+Shift+O |
| Split top and bottom | Ctrl+Shift+E |
| Focus next/previous pane | Alt+Arrow |
| Close pane or tab | Ctrl+Shift+W |
| Quit window | Ctrl+Shift+Q |
| Close windows spawned from this window | Ctrl+Shift+B |
| Close all other Terminal9 windows | Ctrl+Shift+N |
| Preferences | Ctrl+Shift+P |
| Zoom in / out / reset | Ctrl++ / Ctrl+- / Ctrl+0 |
| Fullscreen | F11 |
| Roll up to title bar | F12 |
| Copy / paste | Ctrl+Shift+C / Ctrl+Shift+V |
| Select text | Shift+Arrow |

Run `9help` in any pane for the full in-app reference.

## Network approval (new in 2.4)

Every pane's outbound connections are gated. When a program in a pane first
connects to a destination, Terminal9 shows a dialog with the protocol, IP,
port, and pane ID:

- **Approve…** — opens a masked sudo password dialog (fresh authentication;
  cached sudo credentials are not accepted). Grants that exact destination
  for that pane only.
- **Decline** or **Esc** — blocks the destination.

Unanswered requests expire after 45 seconds. Closing the pane revokes all its
grants.

### Pane network modes

| Command | Effect |
|---|---|
| *(default)* | Regular pane: host network, host loopback reachable, per-pane cgroup-scoped approval |
| `9netns` | Move pane into its own network namespace (pasta); `127.0.0.1` becomes pane-local |
| `9netns off` | Return the pane to the host network |
| `9sandbox` | Replace the pane with an offline bubblewrap sandbox (private namespaces, workspace-backed `/work`) |
| `9save` | Name and keep the current sandbox's workspace |
| `9open` | Reopen a saved sandbox in this pane |
| `9delete` | Permanently delete a saved sandbox |
| `9sandbox-net on` | Request network in the sandbox via host-side sudo approval |
| `9sandbox-net off` | Block sandbox traffic immediately |
| `9sandbox-net status` | Report `off`, `pending`, or `on` |
| `terminal9-networkctl status` | Show approval mode for this pane (no password) |
| `terminal9-networkctl disable` | Stop prompts in this pane only (sudo) |
| `terminal9-networkctl enable` | Require approval again, clearing prior grants (sudo) |

The same moves are available under the **Terminal** menu. See
[NETWORK.md](NETWORK.md) for the security model, boundaries, and
troubleshooting, and [SANDBOX.md](SANDBOX.md) for the sandbox filesystem,
share folder, networking, and `9install` details.

## Sandboxed panes

`9sandbox` replaces one pane with an offline bubblewrap sandbox: private
namespaces, no host home or session state, read-only system binds, and a
real host **workspace** under `~/.local/share/terminal9/sandboxes/` backing
`/work`, `/work/share`, `/usr/local`, `/opt`, and `/srv` — so files and
installs persist when you `9save` the sandbox and `9open` it later.
Unsaved workspaces are deleted when the pane closes. Inside the sandbox,
`9apt pkg` downloads `.deb` packages with dependencies into the share
folder and `9install file.deb` extracts them without root. The package also
ships a bundled **example** saved sandbox (open it with `9open`) containing
a small `sysmon` monitor at `/work/sysmon`. See [SANDBOX.md](SANDBOX.md).

## Encrypted command history

Each interactive Bash pane can persist history encrypted at rest
(AES-256-GCM). The first pane after install asks for your sudo password to
unlock; **Esc** gives a memory-only session for that pane. Up/Down browse
history, Right Arrow accepts gray inline suggestions one character at a
time, and commands that look like secrets are never saved.

`9signed-on` / `9signed-off` / `9signed-status` control hash-verification
enforcement for the privileged history helper (on by default). See
[SECURITY.md](SECURITY.md).

## Privacy and input safety

- `9private on` disables scrollback in the pane and marks it **private**;
  `9private off` asks before re-enabling buffering. `9private status` reports
  the setting. `9clear` clears screen and scrollback.
- Multiline pastes ask for confirmation (`9paste on|off|status`). Clipboard
  content containing control or bidirectional-formatting characters is
  rejected outright.

## Appearance

Monospace 10 by default, up to 10,000 lines of scrollback per pane, word wrap
at pane edges. **Edit → Preferences** (Ctrl+Shift+P) sets font, text color,
background color, or background picture; preferences persist across restarts.
The package also ships `wrap` (word-wraps piped output) and formatting
wrappers for interactive `apt`, `apt-cache`, and `dpkg` queries.

## Build from source

See [BUILD.md](BUILD.md) for prerequisites, targets, packaging, and tests.
Quick version:

```sh
sudo apt install build-essential pkg-config libgtk-3-dev libvte-2.91-dev \
  libgnutls28-dev python3-gi gir1.2-gtk-3.0 python3-netfilterqueue \
  nftables iproute2 passt libcap2-bin sudo bubblewrap python3-cryptography
make
./terminal9
make package   # builds terminal9_2.5_amd64.deb
```

For source installs that need the network broker without the deb, run
`sudo make install-network` (see NETWORK.md). `make test` runs the unit and
history tests; `sh tests/network-isolated.sh` exercises the real kernel
network paths in disposable namespaces.

## License

MIT — Copyright (c) 2026 Michael McClure (0hex01). See LICENSE.
