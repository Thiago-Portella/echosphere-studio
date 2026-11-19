# Tech Spec 0013: Arquitetura da Estação de Trabalho Profissional

## 1. Decisões Técnicas Congeladas
- **Decided:** Todos os módulos novos de política matemática e validação permanecem puros sem importação de entrada/saída nem relógio de sistema e respeitam estritamente o teto máximo de 250 linhas por arquivo.
- **Decided:** Arquivos legados próximos à catraca de linhas (`project.py`, `mixer_panel.py`, `script_panel.py`, `scene_events_dialog.py`, `main_frame.py`, `controller.py`) delegam toda lógica nova para os novos módulos de política, serviço e diálogos sem ultrapassar seus tetos congelados em `tools/governance_rules.py`.
- **Decided:** A persistência relacional em `data/echosphere.db` armazena os atributos estendidos de cena, fala e eventos cirúrgicos dentro dos envelopes JSON já existentes de `stems_json` e `settings_json` em `project_serializer.py`, garantindo retrocompatibilidade total sem migração destrutiva de tabelas.
- **Decided:** O envio acústico de cena e a transformação cirúrgica de efeitos operam em bloco de ponto flutuante `float32` com sanitização finita de `NaN` e `±Inf` e invalidação determinística do cache de cena e mixagem.

## 2. Mapa de Módulos e Papéis

| Arquivo / Classe | Papel (`Role`) | Responsabilidade Única | Colaboradores Permitidos |
| :--- | :--- | :--- | :--- |
| `backend/engine/scene_convolution_policy.py` | `policy` | Geração de respostas ao impulso por ambiente, convolução e atenuação por distância | `numpy`, `scipy.signal` |
| `backend/engine/sfx_surgical_dsp_policy.py` | `policy` | Corte não-destrutivo, variação de afinação/velocidade, reverso, curvas de fade e envelope sidechain | `numpy`, `scipy.signal` |
| `backend/engine/dialogue_leveler_policy.py` | `policy` | Léxico fonético, nivelamento dramático de falas, micro-pausa interna e comping por trecho | `backend.models.project`, `numpy` |
| `backend/engine/mix_anomaly_inspector_policy.py` | `policy` | Estágio Master com compatibilidade mono e varredura de anomalias acústicas e pré-voo | `backend.models.project`, `numpy` |
| `backend/services/workstation_pro_service.py` | `service` | Orquestração de Master, inspetor, pré-voo, nivelamento, micro-pausa, comping, A/B, bíblia e pacote portátil | Políticas acima, `AudioEngine`, `ProjectService` |
| `ui_wx/dialogs/sfx_surgical_dialog.py` | `controller` | Editor cirúrgico de efeito sonoro ancorado (`E` / `F2` em `Alt+2`) com prévia silenciosa | `StudioController`, `wx`, `focus_guard` |
| `ui_wx/dialogs/studio_diagnostics_dialogs.py` | `controller` | Diálogos de pré-voo/anomalias (`F9` / `Shift+H`), expressão por fala (`Alt+V`), pronúncia e bíblia de elenco | `StudioController`, `workstation_pro_service`, `wx` |
