"""Sinoptik – provera verzije Python-a pre instalacije / pravljenja paketa.

Paket za šifrovanje baze (sqlcipher3-wheels) ima gotove Windows pakete samo za određene verzije Python-a.
Za noviju verziju pip pokušava da ga kompajlira i to na Windows-u bez kompajlera ne uspeva (problem iz v0.27.1).
Ova provera pada ODMAH, sa jasnom porukom, umesto da instalacija padne kasnije.

    python tools/check_python.py              proverava Python kojim je pokrenut
    python tools/check_python.py --version 3.15   proverava zadatu verziju (npr. pre menjanja CI-ja)

Izlaz 0 = podržano, 1 = nije podržano. Opseg mora da se slaže sa tools/pick_python.bat.
"""
import argparse
import subprocess
import sys
import tempfile

TESTED = ((3, 11), (3, 14))          # isto kao tools\pick_python.bat
CIPHER = "sqlcipher3-wheels"


def cp_tag(ver: tuple[int, int]) -> str:
    return f"{ver[0]}.{ver[1]}"


def wheel_exists(ver: tuple[int, int], platform: str = "win_amd64") -> bool:
    """True if PyPI has a ready-made sqlcipher3-wheels package for this Python on Windows (no compiling)."""
    with tempfile.TemporaryDirectory() as tmp:
        r = subprocess.run([sys.executable, "-m", "pip", "download", CIPHER, "--no-deps", "--only-binary", ":all:",
                            "--python-version", cp_tag(ver), "--implementation", "cp", "--platform", platform,
                            "--dest", tmp, "--quiet", "--disable-pip-version-check"],
                           capture_output=True, text=True)
        return r.returncode == 0


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):     # Windows konzola bez UTF-8: zameni znak umesto pada
        sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--version", help="verzija za proveru, npr. 3.15 (podrazumevano: ovaj Python)")
    a = ap.parse_args(argv)
    ver = tuple(int(x) for x in a.version.split(".")[:2]) if a.version else sys.version_info[:2]
    name = f"Python {cp_tag(ver)}"
    lo, hi = TESTED
    if ver < lo:
        print(f"GREŠKA: {name} je prestar – Sinoptik traži Python {cp_tag(lo)} – {cp_tag(hi)}.")
        return 1
    if ver <= hi:
        print(f"OK: {name} je podržan ({CIPHER} ima gotov paket).")
        return 0
    if not wheel_exists(ver):
        print(f"GREŠKA: {name} još nije podržan – {CIPHER} nema gotov Windows paket za {name}, pa šifrovana baza "
              f"ne bi radila (pip bi pokušao da ga kompajlira i pao).\n"
              f"Koristite Python {cp_tag(hi)}. Kada {CIPHER} objavi paket za {name}, proširite opseg u "
              f"tools/check_python.py (TESTED) i tools/pick_python.bat.")
        return 1
    print(f"GREŠKA: {CIPHER} sada ima paket za {name}, ali Sinoptik još nije proveren sa njim.\n"
          f"Proširite opseg u tools/check_python.py (TESTED) i tools/pick_python.bat i pustite testove.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
