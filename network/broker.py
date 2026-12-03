#!/usr/bin/python3 -I
"""One root-owned, socket-activated broker per pane. Never run a user's shell here."""
import array
import fcntl
import json
import os
from pathlib import Path
import select
import secrets
import signal
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import time

from netfilterqueue import NetfilterQueue

# -I excludes caller-controlled module lookup. Only a root-owned installation
# runs as a service; this also permits execution inside an isolated test sandbox.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from policy import Gate, RULES, nft

BASE = Path("/run/terminal9-network")


def log(message):
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} terminal9-broker[{os.getpid()}]: {message}"
    print(line, file=sys.stderr, flush=True)
    # StandardError=journal is configured, but socket-activated brokers have
    # been observed with stderr not reaching journald; send the record
    # directly as well so failures are always visible via journalctl.
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as journal:
            journal.connect("/dev/log")
            journal.send(line.encode())
    except OSError:
        pass
    try:
        with open(BASE / "broker.log", "a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        pass


def credentials(s):
    return struct.unpack("3i", s.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))


def listener(path, uid):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    s.bind(str(path))
    os.chmod(path, 0o600)
    os.chown(path, uid, -1)
    s.listen(4)
    return s


def bridge_child(link, nsfile, offline):
    # Keep the host network for pasta's outbound sockets, but confine all its
    # namespace capabilities to a NEW user namespace. Its inner uid 0 maps
    # to the pane owner, not host root for an ordinary desktop session.
    os.unshare(os.CLONE_NEWUSER)
    link.send(b"map")
    if link.recv(8) != b"mapped":
        raise RuntimeError("missing bridge identity mapping")
    os.setresgid(0, 0, 0)
    os.setresuid(0, 0, 0)
    maker = os.fork()
    if not maker:
        try:
            os.unshare(os.CLONE_NEWNET)
            ns = os.open("/proc/self/ns/net", os.O_RDONLY)
            link.sendmsg([b"N"], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", [ns]))])
        finally:
            os._exit(0)
    os.waitpid(maker, 0)
    if link.recv(8) != b"ready":
        raise RuntimeError("missing firewall readiness")
    link.close()
    if offline:
        while True:
            signal.pause()
    os.closerange(0, 2)
    # The broker owns shutdown; pasta need not open and watch the root-owned
    # handle directory after switching to the pane's unprivileged host UID.
    os.execv("/usr/bin/pasta", ["pasta", "-f", "--netns-only", "--no-netns-quit", "--config-net",
             "--runas", "0:0", "--no-map-gw", "-t", "none", "-u", "none", "-T", "none",
             "-U", "none", "--netns", str(nsfile)])


def default_route(family):
    return bool(subprocess.check_output(["/usr/sbin/ip", family, "route", "show", "default"]).strip())


def proc_starttime(pid):
    """Field 22 of /proc/<pid>/stat. Paired with the PID from SO_PEERCRED it
    identifies one process instance: a recycled PID has a different starttime,
    so it cannot be filtered by mistake when placed in the pane cgroup."""
    try:
        data = Path(f"/proc/{pid}/stat").read_bytes()
        return int(data.rsplit(b")", 1)[1].split()[19])
    except (OSError, IndexError, ValueError):
        return None


def sweep_stale_cgroups():
    """Remove cgroup/nft state orphaned by a crashed cgroup broker. Live panes
    keep their cgroup (rmdir fails while it has processes) and their table.
    A pane whose shell just exited can briefly have an empty cgroup; its
    broker removes the table moments later anyway, so a rare early sweep of
    that table is harmless — the pane is already gone."""
    root = Path("/sys/fs/cgroup/terminal9")
    if root.exists():
        for child in root.iterdir():
            try:
                child.rmdir()
            except OSError:
                pass
    try:
        out = subprocess.check_output(["/usr/sbin/nft", "-j", "list", "tables"],
                                      text=True, stderr=subprocess.DEVNULL)
        tables = json.loads(out).get("nftables", [])
    except Exception:
        return
    for entry in tables:
        name = entry.get("table", {}).get("name", "")
        if name.startswith("t9cg_") and not (root / name[5:]).exists():
            subprocess.run(["/usr/sbin/nft", "delete", "table", "inet", name],
                           check=False, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)


def run_cgroup(control, lease, pane_pid, pane_start, uid):
    """Host-network pane: same approve/deny gate, scoped by cgroupv2 match.

    Loopback is exempt so host-local apps (e.g. mixer -> 127.0.0.1) keep
    working; every other socket owned by the pane's cgroup is queued for
    approval. Inbound connections to pane listeners are dropped. Note that
    socket cgroupv2 only matches socket-backed packets.
    """
    sweep_stale_cgroups()
    gate = Gate(control)
    queue = NetfilterQueue()
    bound = False
    for _ in range(16):
        qnum = secrets.randbelow(60000) + 1024
        try:
            queue.bind(qnum, gate.packet, max_len=512, range=128)
            bound = True
            break
        except Exception:
            continue
    if not bound:
        raise RuntimeError("could not bind a NetfilterQueue for the pane")
    mode_path = None
    table = None
    pane_name = None
    cgname = None
    clean_shutdown = False
    try:
        with tempfile.TemporaryDirectory(prefix="pane-", dir=BASE) as tmp:
            p = Path(tmp)
            os.chmod(tmp, 0o711)
            pane = p.name
            # Cgroup/table names use underscores so they map 1:1 for sweeping.
            cgname = pane.replace("-", "_")
            pane_name = cgname
            cg_dir = Path("/sys/fs/cgroup/terminal9") / cgname
            cg_dir.mkdir(parents=True)
            if proc_starttime(pane_pid) != pane_start:
                raise RuntimeError("pane process identity changed before cgroup placement")
            # The peer is launch.py; exec preserves the PID through enter/shell.
            (cg_dir / "cgroup.procs").write_text(f"{pane_pid}\n")
            table = f"t9cg_{cgname}"
            match = f'socket cgroupv2 level 2 "terminal9/{cgname}"'
            nft(f"""table inet {table} {{
 chain outbound {{
  type filter hook output priority filter; policy accept;
  oifname "lo" accept
  ct direction reply accept
  ip6 hoplimit 255 icmpv6 type {{ nd-router-solicit, nd-neighbor-solicit, nd-neighbor-advert, nd-redirect }} accept
  {match} meta l4proto {{ tcp, udp, icmp, ipv6-icmp }} queue num {qnum}
  {match} drop
 }}
 chain inbound {{
  type filter hook input priority filter; policy accept;
  {match} ct direction reply accept
  {match} drop
 }}
}}""")
            mode_path = BASE / f"mode-cg-{pane}"
            with listener(p/"approve", 0) as admin, listener(mode_path, uid) as mode:
                control.send(json.dumps({"pane": pane, "mode": str(mode_path),
                                         "sandbox": False, "netns": False}).encode())
                log(f"cgroup pane ready pane={pane} queue={qnum}")
                while True:
                    for event in select.select([lease, control, admin, mode, queue.get_fd()],
                                               [], [], .25)[0]:
                        if event == lease:
                            clean_shutdown = True
                            return
                        elif event is control:
                            msg = control.recv(128)
                            if not msg:
                                return
                            try:
                                gate.decide(msg.decode("ascii"), False)  # user can deny, never grant
                            except UnicodeDecodeError:
                                pass  # malformed token; ignore rather than kill the pane
                        elif event is mode:
                            with mode.accept()[0] as client:
                                client.settimeout(1)
                                try:
                                    action = client.recv(16)
                                    if action == b"stats":
                                        client.send(json.dumps(gate.stats).encode())
                                        continue
                                    if action in (b"enable", b"disable") and credentials(client)[1] == 0:
                                        gate.set_enabled(action == b"enable")
                                    elif action != b"status":
                                        continue
                                    client.send(b"enabled" if gate.enabled else b"disabled")
                                except OSError:
                                    pass
                        elif event is admin:
                            with admin.accept()[0] as client:
                                client.settimeout(1)
                                if credentials(client)[1] == 0:
                                    try:
                                        token = client.recv(96).decode("ascii")
                                        client.send(b"ok" if gate.decide(token, True) else b"expired")
                                    except (OSError, UnicodeError):
                                        pass
                        else:
                            queue.run(block=False)
                    gate.expire()
    finally:
        log("cgroup broker shutting down")
        # On a clean lease close the GUI already destroyed the pane (shell
        # exited or the leaf was swapped/closed). cgroup.kill would murder
        # every program the user launched from that pane — cgroup membership
        # is inherited and survives setsid/daemonizing, so dev servers, IDEs
        # and helpers all die with the tab. Only fail closed (kill the pane)
        # when the broker exits abnormally: control loss or an internal error.
        if pane_name is not None:
            cg_dir = Path("/sys/fs/cgroup/terminal9") / pane_name
            if not clean_shutdown:
                try:
                    kill = cg_dir / "cgroup.kill"
                    if kill.exists():
                        kill.write_text("1")
                except OSError:
                    pass
            for _ in range(30):
                try:
                    cg_dir.rmdir()
                    break
                except OSError:
                    time.sleep(.1)
            try:
                Path("/sys/fs/cgroup/terminal9").rmdir()
            except OSError:
                pass
        if table is not None:
            try:
                subprocess.run(["/usr/sbin/nft", "delete", "table", "inet", table], check=False)
            except Exception:
                pass
        if mode_path is not None:
            mode_path.unlink(missing_ok=True)


def run():
    control = socket.fromfd(0, socket.AF_UNIX, socket.SOCK_SEQPACKET)
    pane_pid, uid, gid = credentials(control)
    control.settimeout(5)
    msg, fds, flags, _ = control.recvmsg(16, socket.CMSG_SPACE(4), socket.MSG_CMSG_CLOEXEC)
    sandbox = msg == b"S"
    netns_mode = msg == b"I"
    cgroup_mode = msg[:1] == b"L" and len(msg) == 9
    if (not (sandbox or netns_mode or cgroup_mode) or flags & socket.MSG_CTRUNC or
        len(fds) != 1 or
        fds[0][:2] != (socket.SOL_SOCKET, socket.SCM_RIGHTS) or len(fds[0][2]) != 4):
        raise ValueError("invalid pane request")
    pane_start = struct.unpack("<Q", msg[1:])[0] if cgroup_mode else 0
    lease = struct.unpack("i", fds[0][2])[0]
    if not stat.S_ISFIFO(os.fstat(lease).st_mode) or fcntl.fcntl(lease, fcntl.F_GETFL) & os.O_ACCMODE:
        raise ValueError("invalid pane lease")
    log(f"broker starting pid={pane_pid} uid={uid} gid={gid} "
        f"mode={'sandbox' if sandbox else 'netns' if netns_mode else 'cgroup'}")
    if cgroup_mode:
        run_cgroup(control, lease, pane_pid, pane_start, uid)
        return
    # pasta drops to the pane owner before opening its target. Pin the netns
    # in a private mount namespace instead of granting access to root's /proc.
    os.unshare(os.CLONE_NEWNS)
    subprocess.run(["/usr/bin/mount", "--make-rprivate", "/"], check=True)
    # Debian's pasta profile permits netns handles in /tmp; systemd gives this
    # service its own private /tmp. No AppArmor exceptions are needed.
    bridge_dir = tempfile.TemporaryDirectory(prefix="terminal9-bridge-", dir="/tmp")
    os.chmod(bridge_dir.name, 0o711)
    nsfile = Path(bridge_dir.name) / "net"
    nsfile.touch(mode=0o600)
    # The bridge starts on the host side and attaches only after the private
    # namespace, its default-drop firewall and NFQUEUE consumer are ready.
    families = [family for family in ("-4", "-6") if default_route(family)]
    log(f"default routes present: {families or 'none'}")
    if not families and not sandbox:
        raise RuntimeError("host has no default route for the bridge")
    setup, child_link = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    setup.settimeout(6)
    bridge = os.fork()
    if not bridge:
        setup.close()
        try:
            bridge_child(child_link, nsfile, not families)
        except Exception as e:
            print(f"Terminal9 bridge setup: {e}", file=sys.stderr, flush=True)
        os._exit(1)
    child_link.close()
    mode_path = None
    try:
        if setup.recv(8) != b"map":
            raise RuntimeError("bridge could not create its user namespace")
        proc = Path(f"/proc/{bridge}")
        (proc/"setgroups").write_text("deny")
        (proc/"uid_map").write_text(f"0 {uid} 1\n")
        (proc/"gid_map").write_text(f"0 {gid} 1\n")
        setup.send(b"mapped")
        msg, ancillary, flags, _ = setup.recvmsg(1, socket.CMSG_SPACE(4), socket.MSG_CMSG_CLOEXEC)
        if (msg != b"N" or flags & socket.MSG_CTRUNC or len(ancillary) != 1 or
            ancillary[0][:2] != (socket.SOL_SOCKET, socket.SCM_RIGHTS) or len(ancillary[0][2]) != 4):
            raise RuntimeError("bridge could not create its network namespace")
        ns = struct.unpack("i", ancillary[0][2])[0]
        try:
            os.setns(ns, os.CLONE_NEWNET)
        finally:
            os.close(ns)
        subprocess.run(["/usr/bin/mount", "--bind", "/proc/self/ns/net", str(nsfile)], check=True)
        nft(RULES)
        block = ("table inet sandbox_off {\nchain outbound { type filter hook output priority -200; policy drop; }\n"
                 "chain inbound { type filter hook input priority -200; policy drop; }\n}\n")
        net_on, net_request, net_deadline = False, None, 0
        gate = Gate(control)
        queue = NetfilterQueue()
        queue.bind(0, gate.packet, max_len=512, range=128)
        subprocess.run(["/usr/sbin/ip", "link", "set", "lo", "up"], check=True)
        setup.send(b"ready")
        setup.close()
        deadline = time.monotonic() + 6
        while not all(default_route(family) for family in families):
            if (time.monotonic() >= deadline or
                os.waitid(os.P_PID, bridge, os.WEXITED | os.WNOHANG | os.WNOWAIT)):
                raise RuntimeError("bridge did not install the pane default route")
            time.sleep(.05)
        log("pane default routes are ready")
        if sandbox:
            nft(block)
        with tempfile.TemporaryDirectory(prefix="pane-", dir=BASE) as tmp:
            p = Path(tmp)
            os.chmod(tmp, 0o711)
            mode_path = BASE / f"mode-{p.name}"
            with listener(p/"join", uid) as join, listener(p/"approve", 0) as admin, listener(mode_path, uid) as mode:
                control.send(json.dumps({"pane": p.name, "mode": str(mode_path),
                                         "sandbox": sandbox, "netns": netns_mode}).encode())
                log(f"pane ready pane={p.name} mode={mode_path} sandbox={sandbox}")
                registered = False
                while True:
                    if os.waitid(os.P_PID, bridge, os.WEXITED | os.WNOHANG | os.WNOWAIT):
                        raise RuntimeError("network bridge stopped")
                    readers = [lease, control, admin, mode, queue.get_fd()]
                    if not registered:
                        readers.append(join)
                    for event in select.select(readers, [], [], .25)[0]:
                        if event == lease:
                            return
                        elif event is control:
                            msg = control.recv(128)
                            if not msg:
                                return
                            try:
                                token = msg.decode("ascii")
                            except UnicodeDecodeError:
                                continue
                            if token == net_request:
                                net_request = None
                            gate.decide(token, False)  # user can deny, never grant
                        elif event is join:
                            with join.accept()[0] as client:
                                if credentials(client)[1] != uid:
                                    continue
                                ns = os.open("/proc/self/ns/net", os.O_RDONLY)
                                try:
                                    client.sendmsg([b"N"], [(socket.SOL_SOCKET, socket.SCM_RIGHTS,
                                                               array.array("i", [ns]))])
                                finally:
                                    os.close(ns)
                            registered = True
                        elif event is mode:
                            with mode.accept()[0] as client:
                                client.settimeout(1)
                                try:
                                    action = client.recv(16)
                                    if sandbox and action in (b"net-on", b"net-off", b"net-status"):
                                        if action == b"net-off":
                                            if net_on:
                                                nft(block)
                                            net_on, net_request = False, None
                                            for t, _, _ in list(gate.pending.values()):
                                                gate.decide(t, False)
                                            gate.allowed.clear()
                                            control.send(b'{"reset_requests":true}')
                                        elif action == b"net-on" and not net_on and not net_request:
                                            if not families:
                                                client.send(b"off (no uplink at startup)")
                                                continue
                                            net_request = secrets.token_hex(24)
                                            net_deadline = time.monotonic()+45
                                            control.send(json.dumps([net_request, "SANDBOX", "network access", None]).encode())
                                        client.send(b"on" if net_on else b"pending" if net_request else b"off")
                                        continue
                                    peer_uid = credentials(client)[1]
                                    # Sandbox panes may toggle their own gate
                                    # without root; other panes still need uid 0.
                                    if action in (b"enable", b"disable") and (
                                            peer_uid == 0 or (sandbox and peer_uid == uid)):
                                        gate.set_enabled(action == b"enable")
                                    elif action != b"status":
                                        continue
                                    client.send(b"enabled" if gate.enabled else b"disabled")
                                except OSError:
                                    pass
                        elif event is admin:
                            with admin.accept()[0] as client:
                                client.settimeout(1)
                                if credentials(client)[1] == 0:
                                    try:
                                        token = client.recv(96).decode("ascii")
                                        if sandbox and token == net_request and time.monotonic() < net_deadline:
                                            nft("delete table inet sandbox_off\n")
                                            net_on, net_request = True, None
                                            client.send(b"ok")
                                        else:
                                            client.send(b"ok" if gate.decide(token, True) else b"expired")
                                    except (OSError, UnicodeError):
                                        pass
                        else:
                            queue.run(block=False)
                    gate.expire()
                    if net_request and time.monotonic() >= net_deadline:
                        net_request = None
    finally:
        log("broker shutting down")
        setup.close()
        # Even if a descendant outlives its pane, no bridge or queue consumer
        # remains; the namespace firewall contains no permanent allow rules.
        try:
            os.kill(bridge, signal.SIGTERM)
        except ProcessLookupError:
            pass
        os.waitpid(bridge, 0)
        if mode_path is not None:
            mode_path.unlink(missing_ok=True)
        subprocess.run(["/usr/bin/umount", "-l", str(nsfile)], check=False)
        bridge_dir.cleanup()


if __name__ == "__main__":
    try:
        run()
    except Exception as e:
        log(f"broker failed: {e!r}")
        raise
