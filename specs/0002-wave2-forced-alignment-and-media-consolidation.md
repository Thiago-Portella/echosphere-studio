# Spec 0002: Alinhamento Acústico Forçado (VAD + DTW + ONNX) e Consolidação/Limpeza de Takes (Onda 2)

- **Status:** Accepted
- **Data:** 2026-11-08

## 1. Proposal / PRD (O Porquê)

### 1.1. Contexto e Problema
1. No Python 3.14 e no `EchosphereStudio.exe` compilado, `faster_whisper` não está presente; assim, `WhisperAlignmentService` cai em uma divisão linear sintética que ignora pausas reais de respiração, silêncio inicial/final e velocidade variável de locução humana ao gravar microfone (`R`) ou importar `.wav` (`Ctrl+I`).
2. Cada edição de corte ou Clip Gain cria novos arquivos `take_<line>_<ts>.wav` em `assets/audio/`, acumulando arquivos órfãos sem ferramenta nativa de limpeza ou consolidação autônoma do projeto.

### 1.2. Condições de Sucesso (`**Decided**`)
- **Decided:** Implementar alinhamento forçado acústico nativo (`AcousticForcedAligner`) combinando detecção de atividade vocal (VAD por energia/ZCR), envelope silábico e **DTW (Dynamic Time Warping)** ponderado pelos pesos fonéticos das palavras do roteiro (com suporte a inferência ONNX via `onnxruntime` quando modelo ONNX local estiver disponível), cravando `start_ms` e `end_ms` reais de cada `WordToken` dentro do `.wav`.
- **Decided:** Implementar consolidação autônoma de projeto (`/consolidar` e `POST /api/projects/consolidate`) que copia os `.wav` ativos para `projects/<slug>_media/`, atualiza os caminhos do projeto e preserva portabilidade.
- **Decided:** Implementar coletor de lixo de takes órfãos (`/limpar takes` e `POST /api/projects/purge-orphans`) que remove de `assets/audio/` apenas os arquivos `take_*.wav` / `import_*.wav` que não estão referenciados por nenhum projeto em `projects/*.echo.json` nem pela pilha `undo_stack`/`redo_stack` em memória.

### 1.3. Não-Objetivos (Out of Scope)
- Exportação de sessão `.rpp` para o Reaper.

### 1.4. Alternativas Rejeitadas (`Rejected`)
- **Rejected:** *Executar binário externo de 500 MB do Whisper.cpp/PyTorch via subprocesso* — desnecessário para alinhar falas cujo texto já está no roteiro e pesaria excessivamente na distribuição.
- **Rejected:** *Exportar projeto `.rpp` para o Reaper* — descartado pelo usuário para manter 100% do fluxo de finalização dentro do Echosphere Studio.

---

## 2. Behaviour Spec (Comportamento Observável)

### Exemplo Concreto de Uso (Aprovado pelo Humano)
```text
# Na Paleta de Comandos ('/') ou Menu Arquivo:
/consolidar
-> "Projeto consolidado com sucesso: X arquivos copiados para projects/<slug>_media/."

/limpar takes
-> "Limpeza concluída: Y takes órfãos removidos (Z MB liberados)."
```

### Cenário 1: Alinhamento Forçado Respeitando Silêncio Inicial, Pausa Interna e Silêncio Final
- **Dado (Given):** Um arquivo `.wav` de `3000ms` contendo `400ms` de silêncio inicial, a locução de `"Olá"` (`400ms..1000ms`), uma pausa dramática de `600ms` (`1000ms..1600ms`), a locução de `"mundo"` (`1600ms..2500ms`) e `500ms` de silêncio final.
- **Quando (When):** `AcousticForcedAligner.align_waveform_to_text` alinha o áudio ao texto `"Olá mundo"`.
- **Então (Then):** A palavra `"Olá"` recebe timestamps concentrados na primeira ilha de voz (`~400ms..1000ms`) e `"mundo"` recebe timestamps concentrados na segunda ilha de voz (`~1600ms..2500ms`), sem colocar palavras dentro do buraco de silêncio.

### Cenário 2: Consolidação Autônoma de Mídias do Projeto (`/consolidar`)
- **Dado (Given):** Um projeto salvo referenciando takes e efeitos sonoros espalhados em pastas externas.
- **Quando (When):** `/consolidar` (`consolidate_project_media`) é executado.
- **Então (Then):** Todos os arquivos ativos existem dentro de `projects/<slug>_media/` e o projeto salvo aponta para as cópias consolidadas.

### Cenário 3: Limpeza Segura de Takes Órfãos (`/limpar takes`)
- **Dado (Given):** `assets/audio/` contém um `take_orfao.wav` não referenciado por nenhum projeto e um `take_ativo.wav` referenciado pelo projeto atual (ou pelo `undo_stack`).
- **Quando (When):** `/limpar takes` (`purge_orphan_takes`) é executado.
- **Então (Then):** `take_orfao.wav` é removido do disco e `take_ativo.wav` permanece intacto.

---

## 3. Tech Spec (Desenho Interno e Papéis)

| Arquivo | Papel (`Role`) | Responsabilidade Única (`<= 250` linhas) | Colaboradores |
| :--- | :--- | :--- | :--- |
| `backend/services/acoustic_forced_aligner.py` | `policy` | VAD acústico, detecção de ilhas vocais e alinhamento DTW sílaba-a-palavra | `numpy`, `scipy.signal`, `onnxruntime` |
| `backend/services/media_consolidator.py` | `service` | Consolidação de mídias do projeto e expurgo seguro de takes órfãos | `ProjectModel`, `Path`, `shutil` |
