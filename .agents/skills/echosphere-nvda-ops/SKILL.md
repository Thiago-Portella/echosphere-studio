---
name: echosphere-nvda-ops
description: >-
  Procedimentos para compilar e lançar o executável único EchosphereStudio.exe visível no desktop real do usuário (WinSta0\Default) no Windows, gerenciar o versionamento SemVer obrigatório, executar o instrumento de voo único completo (tools/dev.py check), auditar a topologia Dual-SQLite (data/echosphere.db e logs/telemetry.db) e consultar a Caixa-Preta (SQLite WAL logs/telemetry.db e servidor MCP echosphere-telemetry). Use sempre que o usuário pedir para abrir o programa, compilar nova versão, rodar testes ou analisar logs.
---

# Operação, Build e Diagnóstico do Echosphere Studio (`EchosphereStudio.exe` + NVDA)

> **REGRA CRÍTICA:** O usuário utiliza **exclusivamente** o executável único compilado (`t:\codigos\echosphere-studio\EchosphereStudio.exe`).
> Jamais lance `python.exe main_wx.py` para o usuário. Toda modificação em `backend/`, `ui_wx/` ou `main_wx.py` exige **incrementar a versão SemVer e recompilar `EchosphereStudio.exe`** via `build_exe.py` antes de entregar ou abrir o programa.

---

## 1. Como Incrementar a Versão e Compilar o Executável Único (`EchosphereStudio.exe`)

Sempre que modificar qualquer código-fonte (`backend/`, `ui_wx/`, `main_wx.py`), execute a ferramenta CLI de build `echosphere-build.cmd` (que invoca `build_exe.py`) com a regra SemVer correspondente:

- **Bugfix, ajuste de fala/silêncio do NVDA ou melhoria interna (`PATCH` -> `1.0.X`):**
  ```powershell
  t:\codigos\echosphere-studio\echosphere-build.cmd --bump patch
  ```
- **Nova funcionalidade, novo diálogo, novo atalho ou comando na Paleta `/` (`MINOR` -> `1.X.0`):**
  ```powershell
  t:\codigos\echosphere-studio\echosphere-build.cmd --bump minor
  ```
- **Mudança arquitetural ou quebra de contrato (`MAJOR` -> `X.0.0`):**
  ```powershell
  t:\codigos\echosphere-studio\echosphere-build.cmd --bump major
  ```
- **Apenas recompilar mantendo a versão atual:**
  ```powershell
  t:\codigos\echosphere-studio\echosphere-build.cmd
  ```

O script `build_exe.py` atualiza automaticamente `backend/version.py`, `VERSION` e `build/file_version_info.txt`, encerra instâncias abertas de `EchosphereStudio.exe` e gera o binário único em `t:\codigos\echosphere-studio\EchosphereStudio.exe`.

Para conferir rapidamente a versão do executável compilado:
```powershell
.\EchosphereStudio.exe --version | Out-String
```
> Executáveis `--noconsole` exigem pipeline/redirecionamento (`| Out-String`) no PowerShell para anexar `stdout`.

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

## 3. Como Executar a Verificação Completa (`tools/dev.py check`) e Auditar a Topologia Dual-SQLite

No ambiente Windows deste projeto, os comandos `pytest` e `python` globais caem no alias da Microsoft Store. Sempre utilize `C:\Python314\python.exe` e execute o instrumento único completo (governança + todos os 7 shards isolados, proibido declarar sucesso por subconjunto):

```powershell
Set-Location "t:\codigos\echosphere-studio"
C:\Python314\python.exe tools/dev.py check
```

### Verificação de Isolamento de Plugins (`assets/plugins/`) e Higiene Dual-SQLite:
- Os **55 plugins importados** (`23` GVST `.dll` + `11` ReaPlugs `.dll` em `assets/plugins/`, e `21` Nyquist `.ny` em `assets/plugins/nyquist/`) somados aos `5` nativos totalizam **60 plugins DSP ativos**.
- Após construir o `.exe` ou rodar testes, audite `data/echosphere.db` e `logs/telemetry.db` (`data/sfx_catalog.db` está aposentado pela Spec 0007 e não deve existir):
  - `PRAGMA integrity_check` == `ok` e `PRAGMA foreign_key_check` == `0` violações nos 2 bancos;
  - Projetos do usuário íntegros em `data/echosphere.db`, chave `last_project` em `app_config` apontando para slug válido e `sfx_config` preservado;
  - `0` sessões efêmeras residuais (`is_ephemeral = 1 AND is_pinned = 0 AND has_bug_marker = 0`) em `logs/telemetry.db` e `0` WAVs órfãos (`take_*.wav` / `import_*.wav`) em `assets/audio/`.

### Checklist Obrigatório ao Criar ou Modificar Painéis/Diálogos (`ui_wx/`)
Todo teste de painel ou diálogo em `backend/tests/test_wx_frontend.py` deve verificar explicitamente os **6 invariantes de UI/NVDA**:
1. **`wx.WANTS_CHARS` ativo:** `assert bool(panel.list_ctrl.GetWindowStyleFlag() & wx.WANTS_CHARS)` em todas as listas principais.
2. **Latência de `sync_from_project() < 25ms` sem rede:** `sync_from_project()` não pode invocar `httpx.Client` na thread principal.
3. **Persistência Round-Trip real:** Após acionar qualquer item mutável (`activate_selected`, `ArrowLeft/Right`), chame `panel.sync_from_project()` e verifique se o valor na coluna da `list_ctrl` **e** no `state.project` permaneceu alterado (impedindo variáveis locais "fantasmas" que resetam ao trocar de aba).
4. **Atualização In-Place (`SetItem`):** Ao alterar um item em uma lista de tamanho fixo, o `list_ctrl` não deve executar `DeleteAllItems()` durante a edição, preservando o foco nativo sem cortar o `NvdaSpeaker`.
5. **Feedback em Listas Vazias:** Simular `WXK_LEFT`, `WXK_RIGHT`, `WXK_UP`, `WXK_DOWN` e `WXK_TAB` com a coleção vazia deve sempre produzir anúncio orientativo não vazio em `ctrl.speaker.last_announcement`.
6. **Contrato de Chaves Backend <-> UI:** Injetar dados não-default (ex.: créditos reais, dispositivos customizados) e verificar se a string renderizada na linha da tabela reflete exatamente os valores injetados (nunca caindo silenciosamente em fallback `"0"`).

---

## 4. Como Auditar a Caixa-Preta (SQLite WAL + MCP `echosphere-telemetry`) e Usar o Simulador

Quando o usuário disser que testou o programa e pedir para verificar comportamentos de bug:

1. Consulte preferencialmente as tools do servidor MCP `echosphere-telemetry` (`list_sessions`, `get_trace_timeline`, `query_events`, `reconstruct_bug_marker`, `audit_accessibility_tts`, `audit_acoustic_packs`) — ou inspecione `logs/telemetry.db` filtrando sessões reais (`is_ephemeral = 0`, `runtime_mode = "EXE_COMPILADO"`). Confirme `app_version` em `TELEMETRY_STATUS` e a integridade de marcadores `F12` (`has_bug_marker = 1`, protegidos por `enforce_retention`).
2. Para reproduzir programaticamente uma sequência de teclas ou comandos sem interface gráfica, utilize `state.telemetry.simulate_steps(...)` ou `POST /agent/diagnostic/simulate` enviando `{"steps": [{"action": "KEY", "key": "Tab"}, {"action": "KEY", "key": "Shift+Delete"}]}` e valide `sim["anomalies_detected"] == 0` além de `results` (`spoken`, `active_element_id`, `anomalies`).
3. Analise a sequência de eventos procurando por:
   - **Teclas Órfãs:** Eventos `KEY_PRESS` que não geraram nenhum `SCREEN_READER_OUTPUT` nem `AUDIO_STATE` subsequente.
   - **Vazamento de Foco ou Tecla:** Mudança `FOCUS_CHANGE` para um `wx.TextCtrl` seguida imediatamente da mesma tecla que abriu o diálogo.
   - **Gargalos de Latência (`dt > 100ms`):** Diferença de `timestamp_ms` alta entre `KEY_PRESS` e a resposta.
   - **Marcadores Explícitos (`USER_BUG_MARKER` / `F12` e `ANOMALY`).**
   - **Eventos ElevenLabs (`ELEVENLABS_*`) e Command Palette (`COMMAND_PALETTE_EXECUTED`).**
