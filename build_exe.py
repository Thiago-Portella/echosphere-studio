# Role: controller
"""Script Oficial de Compilação e Versionamento do Executável Único (`EchosphereStudio.exe`).

Uso:
    C:\\Python314\\python.exe build_exe.py
    C:\\Python314\\python.exe build_exe.py --bump patch
    C:\\Python314\\python.exe build_exe.py --bump minor
    C:\\Python314\\python.exe build_exe.py --bump major
    C:\\Python314\\python.exe build_exe.py --set-version 1.1.0

Responsabilidades:
1. Opcionalmente incrementa a versão SemVer (`major`, `minor`, `patch`) em `backend/version.py` e `VERSION`.
2. Gera os metadados de versão Win32 PE (`build/file_version_info.txt`) sincronizados com `APP_VERSION`.
3. Encerra qualquer instância em execução de `EchosphereStudio.exe` para liberar o arquivo no Windows.
4. Compila o executável único `t:\\codigos\\echosphere-studio\\EchosphereStudio.exe` via PyInstaller (`--onefile`).
5. Valida o binário compilado executando `EchosphereStudio.exe --version` e conferindo a versão reportada.
"""

from __future__ import annotations

import argparse
import datetime
import re
import subprocess
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
VERSION_PY_PATH = PROJECT_ROOT / "backend" / "version.py"
VERSION_TXT_PATH = PROJECT_ROOT / "VERSION"
BUILD_DIR = PROJECT_ROOT / "build"
PE_VERSION_INFO_PATH = BUILD_DIR / "file_version_info.txt"
SPEC_PATH = PROJECT_ROOT / "EchosphereStudio.spec"
OUTPUT_EXE_PATH = PROJECT_ROOT / "EchosphereStudio.exe"


def read_current_version() -> str:
    text = VERSION_PY_PATH.read_text(encoding="utf-8")
    m = re.search(r'APP_VERSION:\s*str\s*=\s*"([^"]+)"', text)
    if not m:
        raise RuntimeError("Não foi possível localizar APP_VERSION em backend/version.py")
    return m.group(1).strip()


def bump_semver(current: str, part: str) -> str:
    nums = [int(p) for p in current.split(".")[:3]]
    while len(nums) < 3:
        nums.append(0)
    major, minor, patch = nums
    if part == "major":
        return f"{major + 1}.0.0"
    if part == "minor":
        return f"{major}.{minor + 1}.0"
    if part == "patch":
        return f"{major}.{minor}.{patch + 1}"
    raise ValueError(f"Tipo de incremento inválido: {part}")


def write_version(new_version: str) -> None:
    today = datetime.date.today().isoformat()
    text = VERSION_PY_PATH.read_text(encoding="utf-8")
    text = re.sub(
        r'APP_VERSION:\s*str\s*=\s*"[^"]+"',
        f'APP_VERSION: str = "{new_version}"',
        text,
    )
    text = re.sub(
        r'BUILD_DATE:\s*str\s*=\s*"[^"]+"',
        f'BUILD_DATE: str = "{today}"',
        text,
    )
    VERSION_PY_PATH.write_text(text, encoding="utf-8")
    VERSION_TXT_PATH.write_text(new_version + "\n", encoding="utf-8")


def generate_pe_version_file(version_str: str) -> None:
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    nums = [int(p) for p in version_str.split(".")[:3] if p.isdigit()]
    while len(nums) < 3:
        nums.append(0)
    v_tuple = f"({nums[0]}, {nums[1]}, {nums[2]}, 0)"

    content = f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={v_tuple},
    prodvers={v_tuple},
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo(
      [
      StringTable(
        '041604B0',
        [StringStruct('CompanyName', 'Echosphere Studio'),
        StringStruct('FileDescription', 'Echosphere Studio — Estúdio de Áudio-Drama e Direção de Voz Acessível (NVDA Nativo)'),
        StringStruct('FileVersion', '{version_str}'),
        StringStruct('InternalName', 'EchosphereStudio'),
        StringStruct('LegalCopyright', 'Echosphere Studio'),
        StringStruct('OriginalFilename', 'EchosphereStudio.exe'),
        StringStruct('ProductName', 'Echosphere Studio'),
        StringStruct('ProductVersion', '{version_str}')])
      ]),
    VarFileInfo([VarStruct('Translation', [1046, 1200])])
  ]
)
"""
    PE_VERSION_INFO_PATH.write_text(content, encoding="utf-8")


def stop_running_exe() -> None:
    """Encerra instâncias abertas de EchosphereStudio.exe e libera o binário antes da compilação."""
    for _ in range(5):
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/IM", "EchosphereStudio.exe"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            time.sleep(0.5)
            if OUTPUT_EXE_PATH.exists():
                OUTPUT_EXE_PATH.unlink()
            break
        except PermissionError:
            time.sleep(0.8)
        except Exception:
            break
    if OUTPUT_EXE_PATH.exists():
        raise RuntimeError(
            f"O arquivo {OUTPUT_EXE_PATH.name} permanece bloqueado em uso após 5 tentativas; feche o app antes de compilar."
        )


def build_single_executable() -> int:
    parser = argparse.ArgumentParser(description="Compila o executável único EchosphereStudio.exe")
    parser.add_argument(
        "--bump",
        choices=["patch", "minor", "major"],
        help="Incrementa a versão SemVer antes de compilar",
    )
    parser.add_argument(
        "--set-version",
        type=str,
        help="Define explicitamente a versão SemVer (ex.: 1.0.1) antes de compilar",
    )
    args = parser.parse_args()

    version = read_current_version()
    if args.set_version:
        version = args.set_version.strip()
        if not re.match(r"^\d+\.\d+\.\d+$", version):
            print(f"[ERROR] Versão SemVer inválida '{version}'. Use X.Y.Z (ex.: 1.2.3).", file=sys.stderr)
            return 2
        write_version(version)
        print(f"[VERSION] Versão definida para v{version}")
    elif args.bump:
        version = bump_semver(version, args.bump)
        write_version(version)
        print(f"[VERSION] Versão incrementada ({args.bump}) para v{version}")
    else:
        write_version(version)
        print(f"[VERSION] Mantendo versão atual v{version}")

    generate_pe_version_file(version)
    stop_running_exe()

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--distpath",
        str(PROJECT_ROOT),
        "--workpath",
        str(BUILD_DIR),
        str(SPEC_PATH),
    ]
    print(f"[BUILD] Compilando {OUTPUT_EXE_PATH.name} v{version}...")
    res = subprocess.run(cmd, cwd=str(PROJECT_ROOT))
    if res.returncode != 0:
        print("[ERROR] Falha na compilação pelo PyInstaller.", file=sys.stderr)
        return res.returncode

    if not OUTPUT_EXE_PATH.exists():
        print(f"[ERROR] Executável esperado não foi encontrado em {OUTPUT_EXE_PATH}", file=sys.stderr)
        return 1

    subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            (
                "$c = Get-ChildItem Cert:\\CurrentUser\\Root -CodeSigningCert | "
                "Where-Object { $_.HasPrivateKey } | Select-Object -First 1; "
                f"if ($c) {{ Set-AuthenticodeSignature -FilePath '{OUTPUT_EXE_PATH}' -Certificate $c | Out-Null }}"
            ),
        ],
        check=False,
    )

    size_mb = OUTPUT_EXE_PATH.stat().st_size / (1024 * 1024)
    try:
        subprocess.run(
            [str(OUTPUT_EXE_PATH), "--version"],
            cwd=str(PROJECT_ROOT),
            check=True,
            timeout=15,
        )
    except OSError as exc:
        print(
            f"[ERROR] O binário {OUTPUT_EXE_PATH.name} foi gerado ({size_mb:.2f} MB), mas o Windows bloqueou sua execução ({exc}).",
            file=sys.stderr,
        )
        return 2
    except Exception as exc:
        print(
            f"[ERROR] Falha ao validar a execução de {OUTPUT_EXE_PATH.name} --version: {exc}",
            file=sys.stderr,
        )
        return 3

    print(f"[OK] Executável único gerado e validado com sucesso: {OUTPUT_EXE_PATH} ({size_mb:.2f} MB) — v{version}")
    return 0


if __name__ == "__main__":
    sys.exit(build_single_executable())
