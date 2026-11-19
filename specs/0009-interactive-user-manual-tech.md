# Tech Spec 0009: Arquitetura do Manual Interativo e Catálogo Puro

## 1. Decisões Técnicas Congeladas
- **Decided:** Os tópicos estruturados e a lógica determinística de normalização e busca são isolados em módulos puros com papel `value` e `policy`, sem dependências de interface gráfica, disco ou relógio.
- **Decided:** O diálogo modal `UserManualDialog` possui papel `controller`, usa controles nativos Win32 acessíveis (`wx.TextCtrl`, `wx.Choice`, `wx.ListCtrl` com `wx.WANTS_CHARS`, `wx.TextCtrl` multilinha somente-leitura e `wx.Button`), aplica `schedule_safe_focus` e restaura o foco de origem ao encerrar.
- **Decided:** Todos os módulos novos respeitam o limite máximo de 250 linhas; por isso o acervo completo de tópicos é organizado em dados imutáveis dedicados e pesquisado pela política pura, mantendo cada módulo enxuto e coeso.
- **Decided:** A abertura por `Shift+F1`, `Ctrl+F1`, item do menu `Ajuda e Diagnóstico` e comando `/manual` na paleta preserva intacta a ajuda falada rápida de `F1` e o teto de linhas em `ui_wx/main_frame.py` e `ui_wx/dialogs/command_palette_dialog.py`.

## 2. Mapa de Módulos e Papéis (Proibido `utils`/`helpers`, Teto <= 250 linhas)

| Arquivo / Classe | Papel (`Role`) | Responsabilidade Única | Colaboradores Permitidos |
| :--- | :--- | :--- | :--- |
| `ui_wx/manual_topics_howto.py` | `value` | Definição imutável do tipo de tópico, categorias e primeiros tópicos práticos "Como Fazer" | Biblioteca padrão (`dataclasses`, `typing`) |
| `ui_wx/manual_topics_extra.py` | `value` | Bloco complementar de tópicos práticos "Como Fazer" para manter cada módulo <= 250 linhas | `ui_wx/manual_topics_howto.py` |
| `ui_wx/manual_topics_panels.py` | `value` | Definição imutável dos tópicos de referência de atalhos por painel e paleta | `ui_wx/manual_topics_howto.py` |
| `ui_wx/manual_catalog_policy.py` | `policy` | Normalização `NFKD`, busca ranqueada e formatação de fala do manual | `ui_wx/manual_topics_howto.py`, `ui_wx/manual_topics_extra.py`, `ui_wx/manual_topics_panels.py` |
| `ui_wx/dialogs/user_manual_dialog.py` | `controller` | Diálogo pesquisável Win32 acessível pelo NVDA para consulta e cópia de comandos | `ui_wx/manual_catalog_policy.py`, `ui_wx/focus_guard.py`, `ui_wx/controller.py` |
| `ui_wx/main_frame.py` | `controller` | Atalho `Shift+F1`/`Ctrl+F1`, item de menu e método `open_user_manual_dialog` | `ui_wx/dialogs/user_manual_dialog.py` |
| `ui_wx/dialogs/command_palette_dialog.py` | `controller` | Sugestão `/manual` e roteamento para `open_user_manual_dialog` | `ui_wx/main_frame.py` |
| `backend/services/command_parser.py` | `service` | Resposta textual direta para `/manual`, `/guia` e `/como fazer` | `ui_wx/manual_catalog_policy.py` |
