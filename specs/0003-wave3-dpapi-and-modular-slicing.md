# Spec 0003: Governança em Loop Fechado, Blindagem DPAPI e Fatiamento Modular (Fase 0 & Onda 3)

- **Status:** Accepted
- **Data:** 2026-11-08

## 1. Proposal / PRD (O Porquê)

### 1.1. Contexto e Problema
1. O repositório não possuía `docs/ARCHITECTURE.md`, `tools/dev.py check`, cabeçalhos `# Role:` nem proteção automatizada contra crescimento dos monolitos (`backend/main.py`, `elevenlabs_service.py`, `audio_engine.py`, `script_panel.py`, `voice_catalog_dialog.py`).
2. A chave de API da ElevenLabs em `data/elevenlabs_config.json` era gravada em texto puro (`{"api_key": "sk_..."}`), expondo a credencial em backups ou cópias da pasta `data/`.

### 1.2. Condições de Sucesso (`**Decided**`)
- **Decided:** Todo arquivo `.py` de produção declara `# Role: <entity|value|policy|port|adapter|service|controller>` nas primeiras 10 linhas.
- **Decided:** Arquivos novos têm teto estrito de **250 linhas**; arquivos legados acima de 250 linhas têm seu teto congelado em uma catraca (*Ratchet*) auditada por `tools/dev.py check` que impede qualquer crescimento e diminui conforme submódulos são extraídos.
- **Decided:** `docs/ARCHITECTURE.md` contém diagrama Mermaid, descrição textual numerada acessível para NVDA e tabela `"Onde vive"` validada contra o disco por `tools/dev.py check`.
- **Decided:** `backend/services/dpapi_vault.py` criptografa a chave da ElevenLabs via Windows DPAPI (`CryptProtectData` / `CryptUnprotectData` em `ctypes.windll.crypt32`), migrando automaticamente qualquer `"api_key"` em texto puro de `data/elevenlabs_config.json` para `"dpapi_encrypted_key"` e removendo o campo em texto aberto.
- **Decided:** Fatiar responsabilidades coesas dos monolitos em submódulos `<= 250 linhas`, mantendo 100% das fachadas públicas compatíveis com os testes existentes e o `StudioController`.

### 1.3. Alternativas Rejeitadas (`Rejected`)
- **Rejected:** *Mudar os caminhos públicos de importação nos 53 arquivos de teste* — geraria churn desnecessário e quebraria contratos públicos.
- **Rejected:** *Depender de pacote externo `pywin32` (`win32crypt`) não instalado no Python 3.14* — a API nativa `ctypes.windll.crypt32` do Windows resolve sem dependências extras e funciona dentro do PyInstaller.

---

## 2. Behaviour Spec (Comportamento Observável)

### Exemplo Concreto de Uso (Aprovado pelo Humano)
```powershell
C:\Python314\python.exe tools/dev.py doctor
C:\Python314\python.exe tools/dev.py build --if-stale
C:\Python314\python.exe tools/dev.py check
```

### Cenário 1: Verificação Completa do Gate Único (`tools/dev.py check`)
- **Dado (Given):** O repositório com cabeçalhos `# Role:`, tabela `"Onde vive"` atualizada em `docs/ARCHITECTURE.md` e nenhum arquivo violando o teto de linhas.
- **Quando (When):** `tools/dev.py check` (e `test_manual_sync.py`) é executado.
- **Então (Then):** Verifica papéis, nomes proibidos (`utils`/`helpers`), catraca de 250 linhas, higiene de comentários, sincronia de `docs/ARCHITECTURE.md` e suíte de testes com saída `0`.

### Cenário 2: Criptografia e Migração Transparente DPAPI da Chave ElevenLabs
- **Dado (Given):** Um arquivo `data/elevenlabs_config.json` legado contendo `{"api_key": "sk_test_1234567890"}`.
- **Quando (When):** `ElevenLabsDialogueService` carrega ou salva a configuração.
- **Então (Then):** O arquivo em disco passa a conter `"dpapi_encrypted_key"` (sem o texto `"sk_test_1234567890"` em claro no JSON), e `get_api_key()` retorna `"sk_test_1234567890"` descriptografado em memória.

---

## 3. Tech Spec (Desenho Interno e Papéis)

| Arquivo | Papel (`Role`) | Responsabilidade Única (`<= 250` linhas) | Colaboradores |
| :--- | :--- | :--- | :--- |
| `tools/governance_rules.py` | `policy` | Verificadores puros de `# Role:`, teto 250 linhas + catraca, proibição de `utils`/`helpers`, higiene de comentários e tabela `"Onde vive"` | `pathlib`, `re` |
| `tools/dev.py` | `controller` | Ponto de entrada CLI (`doctor`, `build --if-stale`, `check`) | `tools/governance_rules.py`, `pytest`, `build_exe.py` |
| `backend/services/dpapi_vault.py` | `adapter` | Criptografia/descriptografia Windows DPAPI via `ctypes.windll.crypt32` e migração de JSON | `ctypes`, `base64`, `json` |
