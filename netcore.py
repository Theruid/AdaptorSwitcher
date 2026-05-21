"""Networking helpers: PS calls, psutil snapshot, DNS, ping. No GUI."""
import subprocess, json, threading, os, sys, ctypes

try:
    import psutil
except ImportError:
    psutil = None

_NW = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0


def is_admin():
    try: return ctypes.windll.shell32.IsUserAnAdmin()
    except: return False

def run_as_admin():
    sc = os.path.abspath(sys.argv[0])
    p = " ".join([f'"{a}"' for a in sys.argv[1:]])
    ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, f'"{sc}" {p}', None, 1)
    sys.exit(0)


def _ps(cmd, timeout=10):
    return subprocess.run(["powershell", "-NoProfile", "-Command", cmd],
                          capture_output=True, text=True,
                          timeout=timeout, creationflags=_NW)


_dcache = {}
_dlock = threading.Lock()

def refresh_desc_cache():
    try:
        r = _ps('Get-NetAdapter|Select Name,InterfaceDescription,InterfaceIndex,MacAddress|ConvertTo-Json -Compress', 8)
        if r.returncode != 0: return
        d = json.loads(r.stdout)
        d = d if isinstance(d, list) else [d]
        with _dlock:
            _dcache.clear()
            for a in d:
                _dcache[a.get("Name", "")] = {
                    "desc": a.get("InterfaceDescription", ""),
                    "idx":  a.get("InterfaceIndex", 0),
                    "mac":  a.get("MacAddress", ""),
                }
    except Exception:
        pass


def fetch_all():
    if psutil is None:
        return _fetch_ps()
    try:
        st = psutil.net_if_stats()
        ad = psutil.net_if_addrs()
        io = psutil.net_io_counters(pernic=True)
    except Exception:
        return []
    with _dlock: cache = dict(_dcache)
    out = []
    for n, s in st.items():
        ipv4 = ""
        mac = cache.get(n, {}).get("mac", "")
        for a in ad.get(n, []):
            if getattr(a, "family", None) == 2 and not ipv4:
                ipv4 = a.address
            elif a.address and len(str(a.address)) == 17 and "-" in str(a.address) and not mac:
                mac = a.address
        bs = io[n].bytes_sent if n in io else 0
        br = io[n].bytes_recv if n in io else 0
        out.append({
            "Name": n,
            "Desc": cache.get(n, {}).get("desc", ""),
            "Status": "Up" if s.isup else "Disabled",
            "Speed": f"{s.speed} Mbps" if s.speed else "",
            "IPv4": ipv4, "Mac": mac,
            "Idx": cache.get(n, {}).get("idx", 0),
            "BS": bs, "BR": br,
        })
    return out


def _fetch_ps():
    sc = ('$a=Get-NetAdapter|Select Name,InterfaceDescription,Status,LinkSpeed,InterfaceIndex,MacAddress;'
          '$i=Get-NetIPAddress -EA 0|?{$_.AddressFamily -eq "IPv4"}|Select InterfaceIndex,IPAddress;'
          '$r=@();foreach($x in $a){$ip=($i|?{$_.InterfaceIndex -eq $x.InterfaceIndex}).IPAddress;'
          '$r+=[PSCustomObject]@{Name=$x.Name;Desc=$x.InterfaceDescription;Status=$x.Status;'
          'Speed=$x.LinkSpeed;IPv4=($ip -join ",");Idx=$x.InterfaceIndex;Mac=$x.MacAddress;BS=0;BR=0}};'
          '$r|ConvertTo-Json -Compress')
    try:
        r = _ps(sc, 10)
        if r.returncode != 0: return []
        d = json.loads(r.stdout)
        return d if isinstance(d, list) else [d]
    except Exception:
        return []


def toggle_adapter(name, is_up):
    cmd = "Disable-NetAdapter" if is_up else "Enable-NetAdapter"
    try:
        r = _ps(f'{cmd} -Name "{name}" -Confirm:$false', 20)
        return r.returncode == 0, r.stderr.strip()
    except Exception as e:
        return False, str(e)


def set_dns(name, servers):
    try:
        if servers is None:
            c = f'Set-DnsClientServerAddress -InterfaceAlias "{name}" -ResetServerAddresses'
        else:
            j = ",".join(f'"{s}"' for s in servers if s)
            c = f'Set-DnsClientServerAddress -InterfaceAlias "{name}" -ServerAddresses ({j})'
        r = _ps(c, 15)
        return r.returncode == 0, r.stderr.strip()
    except Exception as e:
        return False, str(e)


def get_dns(name):
    try:
        r = _ps(f'(Get-DnsClientServerAddress -InterfaceAlias "{name}" '
                f'-AddressFamily IPv4 -EA 0).ServerAddresses -join ","', 8)
        if r.returncode == 0:
            s = r.stdout.strip()
            return [x for x in s.split(",") if x] if s else []
    except Exception:
        pass
    return []


def ping_once(host, src=None):
    try:
        a = ["ping", "-n", "1", "-w", "1000"]
        if src: a += ["-S", src]
        a += [host]
        r = subprocess.run(a, capture_output=True, text=True,
                           timeout=2.5, creationflags=_NW)
        for t in r.stdout.split():
            tl = t.lower()
            if tl.startswith("time="):
                return int(tl[5:].rstrip("ms"))
            if tl.startswith("time<"):
                return 0
    except Exception:
        pass
    return None


def dns_query_time(server, host="example.com", timeout=2.0):
    """Send a UDP DNS A-query for `host` to `server`. Returns latency ms or None."""
    import socket, struct, random, time as _time
    if not server:
        return None
    try:
        txid = random.randint(0, 0xFFFF)
        flags = 0x0100  # standard recursive query
        header = struct.pack(">HHHHHH", txid, flags, 1, 0, 0, 0)
        qname = b""
        for part in host.split("."):
            if not part:
                continue
            qname += bytes([len(part)]) + part.encode("ascii")
        qname += b"\x00"
        question = qname + struct.pack(">HH", 1, 1)  # type A, class IN
        packet = header + question

        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(timeout)
        try:
            t0 = _time.time()
            s.sendto(packet, (server, 53))
            data, _ = s.recvfrom(512)
            dt = (_time.time() - t0) * 1000.0
            if len(data) < 2 or struct.unpack(">H", data[:2])[0] != txid:
                return None
            return int(round(dt))
        finally:
            s.close()
    except Exception:
        return None


def fmt_bytes(n):
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f} {u}" if u != "B" else f"{int(n)} {u}"
        n /= 1024
    return f"{n:.1f} PB"
