"""Network printers given by IP address and port (v0.40.1).

A laboratory's order printer can be a Windows printer (by name, as before) or a network printer reached directly:
an IP address or host name and a port, 9100 by default (HP JetDirect, "raw" printing). The order is rendered to
PDF as for any printer and sent to that port wrapped in PJL (ENTER LANGUAGE=PDF), which the HP LaserJet Pro
4003dn and M404dn of the laboratories understand. Nothing has to be installed in Windows for it.

The setting is kept as text in the same place as a printer name: "tcp://host:port". Everything that talks to the
printer goes through send(); another way of sending (IPP on port 631, PCL) can be added there if direct PDF
does not work on a device.
"""
from __future__ import annotations

import ipaddress
import re
import socket

PREFIX = "tcp://"
DEFAULT_PORT = 9100
TIMEOUT = 5.0                       # seconds for connecting and for each block sent
PROBE_TIMEOUT = 4.0                 # Provera i dijagnostika: is the printer there at all. v0.60.1: Windows tries a
                                    # refused connection again for about 2 s, so 2 s told "ne odgovara" for "odbija vezu"
UEL = b"\x1b%-12345X"               # PJL Universal Exit Language
_LABEL = re.compile(r"^(?!-)[A-Za-z0-9-]{1,63}(?<!-)$")


class PrintError(Exception):
    """The printer did not get the page; the text says why, in words for the user."""


def host_problem(host: str) -> str:
    """'' if host is a usable IP address or host name, otherwise what is wrong with it."""
    host = (host or "").strip()
    if not host:
        return "Upišite IP adresu ili naziv štampača."
    try:
        ipaddress.ip_address(host)
        return ""
    except ValueError:
        pass
    if host.replace(".", "").isdigit():
        return f"„{host}” nije ispravna IP adresa (četiri broja od 0 do 255, npr. 10.0.12.34)."
    labels = host.rstrip(".").split(".")
    if len(host) > 253 or not all(_LABEL.match(p) for p in labels):
        return f"„{host}” nije ispravna IP adresa ni naziv računara."
    return ""


def port_problem(port) -> str:
    try:
        p = int(port)
    except (TypeError, ValueError):
        return "Port mora biti broj."
    return "" if 1 <= p <= 65535 else "Port mora biti između 1 i 65535."


def target(host: str, port: int = DEFAULT_PORT) -> str:
    """The text that is stored. IPv6 addresses go in brackets so that the port stays separate."""
    host = host.strip()
    if ":" in host:
        host = f"[{host}]"
    return f"{PREFIX}{host}:{int(port)}"


def parse(value: str | None) -> tuple[str, int] | None:
    """(host, port) of a stored network printer; None if the value is a Windows printer name (or empty)."""
    value = (value or "").strip()
    if not value.lower().startswith(PREFIX):
        return None
    rest = value[len(PREFIX):]
    if rest.startswith("["):
        host, _, tail = rest[1:].partition("]")
        port = tail[1:] if tail.startswith(":") else ""
    else:
        host, _, port = rest.rpartition(":") if ":" in rest else (rest, "", "")
    try:
        port_n = int(port) if port else DEFAULT_PORT
    except ValueError:
        return None
    if host_problem(host) or port_problem(port_n):
        return None
    return host, port_n


def is_network(value: str | None) -> bool:
    return (value or "").strip().lower().startswith(PREFIX)


def shown(value: str | None) -> str:
    """How the printer is named to the user: a Windows name as it is, a network printer as host:port."""
    p = parse(value)
    if p is None:
        return (value or "").strip()
    host, port = p
    return f"{'[' + host + ']' if ':' in host else host}:{port}"


def pjl_pdf(pdf: bytes, job: str = "Sinoptik") -> bytes:
    """A PDF as one PJL job for the printer's raw port."""
    job = re.sub(r'[^A-Za-z0-9 _.-]', "_", job)[:40] or "Sinoptik"
    head = (UEL + b"@PJL\r\n" + f'@PJL JOB NAME="{job}"\r\n'.encode("ascii") + b"@PJL ENTER LANGUAGE=PDF\r\n")
    tail = UEL + b"@PJL\r\n" + f'@PJL EOJ NAME="{job}"\r\n'.encode("ascii") + UEL
    return head + pdf + tail


def _why(e: BaseException, host: str, port: int) -> str:
    where = f"{host}:{port}"
    if isinstance(e, socket.gaierror):
        return f"Naziv „{host}” nije pronađen u mreži. Proverite naziv ili upišite IP adresu."
    if isinstance(e, (socket.timeout, TimeoutError)):
        return (f"Štampač {where} ne odgovara (čekano {TIMEOUT:g} s). Proverite da li je uključen i povezan na "
                "mrežu i da li je adresa tačna.")
    if isinstance(e, ConnectionRefusedError):
        return (f"Štampač {where} je odbio vezu. Proverite port (za HP je obično 9100) i da li je na štampaču "
                "uključena štampa preko porta 9100 (Raw/JetDirect).")
    if isinstance(e, (ConnectionResetError, BrokenPipeError)):
        return f"Štampač {where} je prekinuo vezu pre kraja slanja."
    return f"Štampač {where} nije dostupan ({e})."


def send_raw(host: str, port: int, data: bytes, timeout: float = TIMEOUT) -> None:
    """data to host:port as it is. Raises PrintError."""
    try:
        with socket.create_connection((host, port), timeout=timeout) as s:
            s.sendall(data)
            try:
                s.shutdown(socket.SHUT_WR)
            except OSError:
                pass
    except OSError as e:
        raise PrintError(_why(e, host, port)) from e


def send(value: str, pdf: bytes, job: str = "Sinoptik", timeout: float = TIMEOUT) -> None:
    """A rendered PDF to the network printer `value` ("tcp://host:port"). The one place where the way of sending
    is chosen: now PDF in PJL on the raw port."""
    p = parse(value)
    if p is None:
        raise PrintError(f"„{value}” nije ispravno podešen mrežni štampač.")
    send_raw(p[0], p[1], pjl_pdf(pdf, job), timeout)


def probe(value: str, timeout: float = PROBE_TIMEOUT) -> tuple[bool, str]:
    """(reachable, text) for Provera i dijagnostika: only opens and closes the connection, prints nothing."""
    p = parse(value)
    if p is None:
        return False, f"„{value}” nije ispravno podešen mrežni štampač"
    host, port = p
    try:
        with socket.create_connection((host, port), timeout=timeout):
            pass
    except OSError as e:
        if isinstance(e, (socket.timeout, TimeoutError)):
            return False, f"{host}:{port} ne odgovara (čekano {timeout:g} s)"
        if isinstance(e, ConnectionRefusedError):
            return False, f"{host}:{port} odbija vezu (proverite port)"
        if isinstance(e, socket.gaierror):
            return False, f"naziv „{host}” nije pronađen"
        return False, f"{host}:{port} nije dostupan ({e})"
    return True, f"{host}:{port} dostupan"
