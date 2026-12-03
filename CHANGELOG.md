# Changelog

## 2.5

### Added

- **Sandbox save/open.** Every sandbox is backed by a workspace directory
  under `~/.local/share/terminal9/sandboxes/` that bind-mounts `/work`,
  `/work/share`, `/usr/local`, `/opt`, and `/srv`, so files and installs
  persist on the host. `9save` names and keeps the current workspace;
  `9open` shows a picker of saved sandboxes and swaps the pane into one.
  `sandbox.conf` inside each workspace records name, creation time, and
  pane state (`net`, `private`) so reopened sandboxes restore their
  configuration. Unsaved workspaces are still deleted when the pane
  closes.
- `9delete` inside a sandbox pane permanently deletes a saved sandbox
  chosen from a picker (the live workspace is never listed).
- The package ships a bundled **example** saved sandbox — seeded into
  each user's sandboxes folder on install — containing a small `sysmon`
  system monitor at `/work/sysmon`.
- Sandbox panes get writable install prefixes backed by the workspace —
  `/usr/local`, `/opt`, `/srv` — plus disposable `/etc`/`/var` tmpfs, so
  source installers and `make install`-style commands have real paths.
- `9install file.deb` inside a sandbox extracts a package payload into
  `/work` without needing root (`dpkg -i` cannot run sandboxed) and lists
  the executables it contains.
- `9apt pkg [pkg...]` inside a sandbox downloads `.deb` packages and their
  dependencies into `/work/share/apt` via `apt-get --download-only`,
  using the host's apt lists bound read-only. Nothing is installed;
  extract results with `9install`. Requires sandbox network
  (`9sandbox-net on`).
- GUI lifecycle logging to `~/.local/state/terminal9/gui.log` for pane
  actions, mode swaps, spawns, and close decisions.
- Broker lifecycle logging to `/run/terminal9-network/broker.log` and the
  journal for pane/broker debugging.

### Fixed

- Multiline paste no longer collapses line breaks: VTE's paste API rewrites
  every LF to CR, which mangled pasted text for apps that distinguish them.
  Terminal9 now feeds multiline pastes itself — real LF wrapped in
  bracketed-paste markers for raw-mode readers (shells, editors), plain LF
  for canonical line readers — while single-line pastes keep the VTE path.
- A pane spawn could kill its lease write end when a previous pane's term
  was destroyed: VTE closes the passed `fd_array` entries after spawning,
  freeing the fd number for reuse by a later pane's `pipe2()`, after which
  the older pane's destroy handler closed the new pane's lease — the
  broker exited before `enter` could join and the window died. The lease
  read end is now handed to VTE as a disposable duplicate.
- Broker mode-control socket names are now pane-unique instead of keyed by
  network-namespace inode, removing a collision when an inode is reused
  across pane swaps.
- `enter` retries the broker `join` connect briefly on ENOENT/ECONNREFUSED
  instead of failing instantly on startup races.
- Running `terminal9` inside a sandbox now prints a clear explanation
  instead of GTK's raw "cannot open display" warning.

## 2.4

### Added — network isolation and approval

- **Per-pane network approval gate.** Every new outbound destination (protocol,
  numeric IP, port) from a pane requires an explicit decision before packets
  are released. Decline or **Esc** blocks the destination; the first packets
  wait for the decision rather than failing.
- **Three pane network modes:**
  - *Regular panes* stay on the host network. Each pane's processes are placed
    in a dedicated cgroup v2 and an nftables `socket cgroupv2` match scopes the
    approval gate to that pane only. Host loopback keeps working; inbound
    connections to pane listeners are dropped.
  - `9netns` moves the pane's shell into its own Linux network namespace via
    pasta. `127.0.0.1` becomes pane-local; the host loopback is unreachable.
  - `9sandbox` adds a bubblewrap filesystem sandbox on top of the namespace —
    private PID/mount/user namespaces, empty `/work` home, no host home,
    display, session bus, or SSH agent. Network starts off, including
    loopback; `9sandbox-net on` requests access through a host-side sudo
    dialog the sandbox cannot approve itself. Each sandbox gets a private
    host share directory (shown in the pane header) bind-mounted at
    `/work/share` for moving files in and out.
- **Pane-scoped grants.** An approval covers one exact destination in one pane
  — not a hostname, not other panes. Closing the pane revokes its permissions
  even if a background process survives.
- **`terminal9-networkctl`** — per-pane `status` (no password), `disable`, and
  `enable`. Enable/disable require fresh sudo authentication; disabling clears
  state and enabling starts with an empty destination list.
- **Root broker architecture.** A systemd socket-activated broker
  (`terminal9-network.socket` / `terminal9-network@.service`) owns nftables
  rules, namespace lifecycle, and approval state. Panes never hold privileges;
  the small `enter` helper is the only setcap binary and drops all
  capabilities (including the bounding set) before exec.
- **Fail-closed design.** Unrecognized protocols, fragments, and extension
  headers are dropped. Broker failure kills the pane cgroup rather than
  falling back to unfiltered network. Unanswered requests expire after 45
  seconds; declined destinations are suppressed for 5 seconds.

### Added — history, privacy, and input safety

- **Encrypted Bash history at rest.** Commands are stored AES-256-GCM in
  `~/.local/state/terminal9/history.enc` (16 MiB rolling vault, atomic writes,
  per-pane locking). Encryption/decryption happens only in the root-owned,
  hash-verified `history-helper`; keys live root-only at
  `/var/lib/terminal9/history-keys/<uid>` with 90-day rotation and archival of
  retired keys. Unlock requires fresh sudo authentication per pane; **Esc**
  gives a memory-only session.
- **Signed-artifact enforcement.** The helper verifies its own SHA-256 against
  `/usr/libexec/terminal9-network/manifest.sha256` before unlocking.
  `9signed-on` / `9signed-off` / `9signed-status` control the policy (off
  requires sudo and is intended for emergency recovery only).
- **Secret-pattern filtering.** Commands that look like credentials (tokens,
  password assignments, bearer headers, private key blocks, secret-related
  CLI flags) still run but are never persisted; Terminal9 prints a warning.
- **History suggestions.** Gray inline completion from Bash history; Right
  Arrow accepts one character at a time, typing re-searches, Enter runs the
  line. Integrated with ble.sh when present.
- **`9private on|off|status`** — disables scrollback in the pane and marks the
  header private. Turning privacy off asks for confirmation before re-enabling
  buffering; existing scrollback is only discarded after confirmation.
- **`9clear`** — clears the visible screen and scrollback in the pane.
- **Multiline paste confirmation.** Multiline pastes prompt by default;
  `9paste on|off|status` controls the preference across instances. Paste is
  rejected entirely if the clipboard contains escape/control or
  bidirectional-formatting characters.

### Added — interface

- Tabs, nested split panes (side-by-side and top/bottom), per-pane zoom,
  fullscreen (F11), roll-up title bar (F12).
- Window management hotkeys: close windows spawned from this window
  (Ctrl+Shift+B) and close all other Terminal9 windows (Ctrl+Shift+N), both
  matched by exact process name.
- Appearance preferences (font, colors, background) persist across restarts.
- Context menu exposes copy/paste, layout, network-mode moves, sandbox
  replacement, privacy, and clear actions.
- Debian package helpers: `wrap` word-wraps piped output; `apt`, `apt-cache`,
  and interactive `dpkg -l/--list` output is formatted.
- `9help` prints the full shortcut and command reference.

### Changed — packaging

- **Self-contained `.deb`.** The package now ships the entire network stack
  (`/usr/libexec/terminal9-network/`), systemd units
  (`/etc/systemd/system/terminal9-network.*`), `terminal9-networkctl`, and
  declares real dependencies (`python3`, `python3-gi`, `python3-netfilterqueue`,
  `nftables`, `iproute2`, `passt`, `bubblewrap`, `sudo`, `libcap2-bin`,
  `systemd`). `postinst` grants the `enter` file capability and enables the
  broker socket; `postrm` disables it. A single `dpkg -i`/`apt install`
  fully activates the terminal — no source checkout or `make install-network`
  required.
- `make install-network` remains for source-tree installs.

### Fixed

- Pane accept loop could spin at 100% CPU when the pane-service fd was closed
  before VTE's asynchronous spawn consumed it; lease fds now live until pane
  destroy.
- Esc (SIGINT via `stty intr`) and Ctrl+C at the shell no longer kill the pane:
  the approval monitor and history session ignore terminal-generated signals,
  so they can't trigger broker teardown.
- `9netns`, `9netns off`, and `9sandbox` pane swaps no longer cascade into
  closing the whole window.
- `terminal9-networkctl disable` now reaches the broker — the mode socket path
  survives sudo's environment reset.
- `enter` drops `CAP_SYS_ADMIN` and `CAP_SETPCAP` from the capability bounding
  set before exec, and carries `cap_sys_admin,cap_setpcap=ep`.
- Clean pane exit no longer runs `cgroup.kill`, so programs launched from a
  pane (editors, dev servers, IDEs) are not terminated when a tab closes or a
  mode swap occurs; the kill remains for abnormal broker exits (fail-closed).
- Approval dialogs: closing a dialog reliably denies the request (blocking
  send, bounded wait, broker-side 45 s expiry as backstop).
- Privacy toggle preserves the pane-mode label (`· netns`, `· sandbox`).
- `9netns on` accepted; usage strings and About version corrected.
- Debug output gated behind `TERMINAL9_DEBUG`; turning privacy off requires
  confirmation.
