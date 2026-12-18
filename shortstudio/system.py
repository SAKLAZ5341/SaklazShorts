"""Bilgisayarla ilgili yardımcılar: yerel ağ adresi, uyku engelleme, Windows güvenlik duvarı."""
import os
import socket
import subprocess
import sys
import threading
import time


# ------------------------------------------------------------------ ağ adresi
def _is_private(ip):
    p = [int(x) for x in ip.split(".")]
    return p[0] == 10 or (p[0] == 192 and p[1] == 168) or (p[0] == 172 and 16 <= p[1] <= 31)


def lan_ips():
    """Telefonun bağlanabileceği adresler, en olası olan başta.

    Sanal ağ kartları (Hyper-V, WSL, VirtualBox, VPN) varsa yanlış adres seçilebiliyor,
    o yüzden hepsini toplayıp ev Wi-Fi'sine benzeyenleri öne alıyoruz."""
    found = []

    def add(ip):
        if ip and ip not in found and not ip.startswith(("127.", "169.254.", "0.")):
            found.append(ip)

    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        default = s.getsockname()[0]
    except Exception:
        default = None
    finally:
        s.close()
    add(default)
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            add(info[4][0])
    except Exception:
        pass

    def rank(ip):
        if ip.startswith("192.168."):
            r = 0
        elif ip.startswith("10."):
            r = 1
        elif _is_private(ip):
            r = 3  # 172.16-31 çoğunlukla sanal ağ kartı
        else:
            r = 4
        return (r, 0 if ip == default else 1)

    found.sort(key=rank)
    return found or ["127.0.0.1"]


def lan_ip():
    return lan_ips()[0]


# ------------------------------------------------------------------ uyku engelleme
class KeepAwake:
    """İş sürerken ya da video yüklenirken Windows'un uyku moduna geçmesini engeller.
    Ekranın kapanmasına karışmaz, sadece bilgisayarın uyumasını durdurur."""

    def __init__(self):
        self.busy = 0
        self.last_activity = 0.0
        self._lock = threading.Lock()
        if os.name == "nt":
            threading.Thread(target=self._loop, daemon=True).start()

    def touch(self):
        self.last_activity = time.time()

    def enter(self):
        with self._lock:
            self.busy += 1

    def leave(self):
        with self._lock:
            self.busy = max(0, self.busy - 1)

    def active(self):
        return self.busy > 0 or time.time() - self.last_activity < 180

    def _loop(self):
        import ctypes
        ES_SYSTEM_REQUIRED = 0x00000001
        while True:
            try:
                if self.active():
                    # boşta kalma sayacını sıfırlar
                    ctypes.windll.kernel32.SetThreadExecutionState(ES_SYSTEM_REQUIRED)
            except Exception:
                pass
            time.sleep(20)


# ------------------------------------------------------------------ güvenlik duvarı
RULE_NAME = "Saklaz Short Studio"


def firewall_command(exe):
    """Programın eski izin/engel kurallarını siler, sadece aynı yerel ağdan
    (telefonun bağlandığı Wi-Fi) gelen bağlantılara izin veren kuralı ekler."""
    return (f'netsh advfirewall firewall delete rule name=all program="{exe}" & '
            f'netsh advfirewall firewall add rule name="{RULE_NAME}" dir=in action=allow '
            f'program="{exe}" enable=yes profile=any remoteip=localsubnet')


def can_fix_firewall():
    return os.name == "nt" and getattr(sys, "frozen", False)


def fix_firewall():
    """Yönetici izni penceresiyle güvenlik duvarı kuralını ekler. Dönüş: (başarılı, mesaj)."""
    if not can_fix_firewall():
        return False, "Bu ayar sadece Windows'ta kurulu programda yapılabilir."
    import ctypes
    exe = sys.executable
    params = "/c " + firewall_command(exe)
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", os.path.join(
        os.environ.get("SystemRoot", r"C:\Windows"), "System32", "cmd.exe"), params, None, 0)
    if rc <= 32:
        return False, "İzin verilmedi ya da pencere kapatıldı."
    return True, "İzin eklendi. Telefondan sayfayı yenile."


def firewall_rule_exists():
    """Kural var mı (bilinmiyorsa None)."""
    if os.name != "nt":
        return None
    try:
        r = subprocess.run(["netsh", "advfirewall", "firewall", "show", "rule", f"name={RULE_NAME}"],
                           capture_output=True, timeout=10, creationflags=0x08000000)
        return r.returncode == 0
    except Exception:
        return None
