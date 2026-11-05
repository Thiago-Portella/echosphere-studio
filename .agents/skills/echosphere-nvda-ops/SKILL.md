---
name: echosphere-nvda-ops
description: >-
  Procedimentos para compilar e lançar o executável único EchosphereStudio.exe visível no desktop real do usuário (WinSta0\Default) no Windows, gerenciar o versionamento SemVer obrigatório, executar a matriz completa de testes (incluindo os 60 plugins DSP, frontend wxPython e higiene de disco) e auditar os logs da Caixa-Preta (Flight Recorder JSONL). Use sempre que o usuário pedir para abrir o programa, compilar nova versão, rodar testes ou analisar logs.
---

# Operação, Build e Diagnóstico do Echosphere Studio (`EchosphereStudio.exe` + NVDA)

> **REGRA CRÍTICA:** O usuário utiliza **exclusivamente** o executável único compilado (`t:\codigos\echosphere-studio\EchosphereStudio.exe`).
> Jamais lance `python.exe main_wx.py` para o usuário. Toda modificação em `backend/`, `ui_wx/` ou `main_wx.py` exige **incrementar a versão SemVer e recompilar `EchosphereStudio.exe`** via `build_exe.py` antes de entregar ou abrir o programa.

---

## 1. Como Incrementar a Versão e Compilar o Executável Único (`EchosphereStudio.exe`)

Sempre que modificar qualquer código-fonte (`backend/`, `ui_wx/`, `main_wx.py`), execute o compilador oficial `build_exe.py` com a regra SemVer correspondente:

- **Bugfix, ajuste de fala/silêncio do NVDA ou melhoria interna (`PATCH` -> `1.0.X`):**
  ```powershell
  Set-Location "t:\codigos\echosphere-studio"
  C:\Python314\python.exe build_exe.py --bump patch
  ```
- **Nova funcionalidade, novo diálogo, novo atalho ou comando na Paleta `/` (`MINOR` -> `1.X.0`):**
  ```powershell
  Set-Location "t:\codigos\echosphere-studio"
  C:\Python314\python.exe build_exe.py --bump minor
  ```
- **Mudança arquitetural ou quebra de contrato (`MAJOR` -> `X.0.0`):**
  ```powershell
  Set-Location "t:\codigos\echosphere-studio"
  C:\Python314\python.exe build_exe.py --bump major
  ```
- **Apenas recompilar mantendo a versão atual:**
  ```powershell
  Set-Location "t:\codigos\echosphere-studio"
  C:\Python314\python.exe build_exe.py
  ```

O script `build_exe.py` atualiza automaticamente `backend/version.py`, `VERSION` e `build/file_version_info.txt`, encerra instâncias abertas de `EchosphereStudio.exe` e gera o binário único em `t:\codigos\echosphere-studio\EchosphereStudio.exe`.

Para conferir rapidamente a versão do executável compilado:
```powershell
t:\codigos\echosphere-studio\EchosphereStudio.exe --version
```

---

## 2. Como Abrir o Executável `EchosphereStudio.exe` no Desktop Visível do Usuário (`WinSta0\Default`)

O comando `run_command` executa em um desktop isolado do Windows (`WinSta0\exebox-...`). Para que a janela nativa apareça para o usuário e para o NVDA:

1. Encerre instâncias anteriores:
   ```powershell
   Stop-Process -Name EchosphereStudio, python, pythonw -Force -ErrorAction SilentlyContinue
   Set-Location "t:\codigos\echosphere-studio"
   ```
2. Lance `t:\codigos\echosphere-studio\EchosphereStudio.exe --debug` apontando explicitamente `STARTUPINFO.lpDesktop = "WinSta0\\Default"` com **`IsDaemon: true`** no `run_command`:
   ```powershell
   Add-Type @"
   using System;
   using System.Runtime.InteropServices;
   public class DefaultDeskLauncher {
       [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
       public struct STARTUPINFO {
           public int cb; public string lpReserved; public string lpDesktop; public string lpTitle;
           public int dwX; public int dwY; public int dwXSize; public int dwYSize;
           public int dwXCountChars; public int dwYCountChars; public int dwFillAttribute;
           public int dwFlags; public short wShowWindow; public short cbReserved2;
           public IntPtr lpReserved2; public IntPtr hStdInput; public IntPtr hStdOutput; public IntPtr hStdError;
       }
       [StructLayout(LayoutKind.Sequential)]
       public struct PROCESS_INFORMATION {
           public IntPtr hProcess; public IntPtr hThread; public int dwProcessId; public int dwThreadId;
       }
       [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
       public static extern bool CreateProcess(
           string lpApplicationName, string lpCommandLine, IntPtr lpProcessAttributes,
           IntPtr lpThreadAttributes, bool bInheritHandles, uint dwCreationFlags,
           IntPtr lpEnvironment, string lpCurrentDirectory, ref STARTUPINFO lpStartupInfo,
           out PROCESS_INFORMATION lpProcessInformation);
       public static int LaunchOnDefaultDesktop(string exe, string args, string workDir) {
           STARTUPINFO si = new STARTUPINFO();
           si.cb = Marshal.SizeOf(si);
           si.lpDesktop = "WinSta0\\Default";
           si.dwFlags = 1; si.wShowWindow = 5;
           PROCESS_INFORMATION pi;
           bool ok = CreateProcess(exe, "\"" + exe + "\" " + args, IntPtr.Zero, IntPtr.Zero, false, 0x01000010, IntPtr.Zero, workDir, ref si, out pi);
           if (!ok) ok = CreateProcess(exe, "\"" + exe + "\" " + args, IntPtr.Zero, IntPtr.Zero, false, 0x00000010, IntPtr.Zero, workDir, ref si, out pi);
           return ok ? pi.dwProcessId : -Marshal.GetLastWin32Error();
       }
   }
   "@
   $pidLaunched = [DefaultDeskLauncher]::LaunchOnDefaultDesktop("t:\codigos\echosphere-studio\EchosphereStudio.exe", "--debug", "t:\codigos\echosphere-studio")
   Write-Output "Launched EchosphereStudio.exe PID on WinSta0\Default: $pidLaunched"
   while ($true) { Start-Sleep -Seconds 60 }
   ```

---

## 3. Como Executar a Matriz Completa de Testes e Verificar Higiene de Disco

No ambiente Windows deste projeto, os comandos `pytest` e `python` globais caem no alias da Microsoft Store. Sempre execute os testes usando o interpretador Python 3.14 instalado (`C:\Python314\python.exe`):

```powershell
Set-Location "t:\codigos\echosphere-studio"
C:\Python314\python.exe -m pytest backend/tests/test_wx_frontend.py backend/tests/test_imported_plugins_integration.py backend/tests/test_prd_adversarial_audit.py backend/tests/test_echosphere_full.py backend/tests/test_challenger_m4_1_adversarial.py backend/tests/test_challenger_m5_1_adversarial.py -v -W ignore::DeprecationWarning
```

### Verificação de Isolamento de Plugins (`assets/plugins/`) e Higiene de `projects/`:
- Os **55 plugins importados** (`23` GVST `.dll` + `11` ReaPlugs `.dll` em `assets/plugins/`, e `21` Nyquist `.ny` em `assets/plugins/nyquist/`) somados aos `5` nativos totalizam **60 plugins DSP ativos**.
- Após rodar testes, verifique que `projects/` contém apenas os projetos persistentes legítimos do usuário e que `data/last_project.json` aponta para o último projeto real editado em `projects/`.
- Se precisar higienizar ou migrar campos em arquivos `projects/*.echo.json` existentes no disco, preserve sempre o timestamp original de modificação com `os.utime(path, (st.st_atime, st.st_mtime))`.

---

## 4. Como Auditar a Caixa-Preta (Flight Recorder) e Usar o Simulador (`POST /agent/diagnostic/simulate`)

Quando o usuário disser que testou o programa e pedir para verificar comportamentos de bug:

1. Liste os arquivos em `t:\codigos\echosphere-studio\logs\session_*.jsonl` ordenados por `LastWriteTime` para identificar a sessão real do usuário (diferenciando-a das sessões curtas geradas pelo `pytest`). Verifique no evento inicial `TELEMETRY_STATUS` os campos `app_version` e `runtime_mode: "EXE_COMPILADO"`.
2. Para reproduzir programaticamente uma sequência de teclas ou comandos sem interface gráfica, utilize `state.telemetry.simulate_steps(...)` ou `POST /agent/diagnostic/simulate` enviando `{"steps": [{"action": "KEY", "key": "Tab"}, {"action": "KEY", "key": "Shift+Delete"}]}` e valide `sim["anomalies_detected"] == 0` além de `results` (`spoken`, `active_element_id`, `anomalies`).
3. Analise a sequência de eventos procurando por:
   - **Teclas Órfãs:** Eventos `KEY_PRESS` que não geraram nenhum `SCREEN_READER_OUTPUT` nem `AUDIO_STATE` subsequente.
   - **Vazamento de Foco ou Tecla:** Mudança `FOCUS_CHANGE` para um `wx.TextCtrl` seguida imediatamente da mesma tecla que abriu o diálogo.
   - **Gargalos de Latência (`dt > 100ms`):** Diferença de `timestamp_ms` alta entre `KEY_PRESS` e a resposta.
   - **Marcadores Explícitos (`USER_BUG_MARKER` / `F12` e `ANOMALY`).**
   - **Eventos ElevenLabs (`ELEVENLABS_*`) e Command Palette (`COMMAND_PALETTE_EXECUTED`).**
