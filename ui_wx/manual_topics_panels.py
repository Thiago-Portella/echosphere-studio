# Role: value
"""Referência completa de atalhos por painel, diálogos e Paleta de Comandos."""

from __future__ import annotations

from typing import Tuple

from ui_wx.manual_topics_howto import ManualTopic

PANEL_REFERENCE_TOPICS: Tuple[ManualTopic, ...] = (
    ManualTopic(
        id="ref-global",
        category="ROTEIRO",
        category_label="Global e Menus",
        title="Atalhos Globais do Estúdio e Navegação entre Painéis",
        shortcut_summary="Alt+1..5, F6/Ctrl+F6, /, Ctrl+Z/Y, Ctrl+Shift+Z, Ctrl+S/O/N/E/P, Alt+M, F1, Shift+F1, F9, F12",
        steps_spoken=(
            "Alt+1 abre o Roteiro Vivo, Alt+2 abre Efeitos da Cena, Alt+3 abre o Mixer, Alt+4 abre o Rack VST e Alt+5 abre Configurações. "
            "F6 e Shift+F6 ciclam painéis e Ctrl+F6 abre lista pesquisável. Barra abre a Paleta, Ctrl+Shift+Z abre o Histórico de Desfazer, "
            "F9 roda o Validador Pré-Voo, F1 lê ajuda rápida, Shift+F1 abre este Manual Interativo e F12 marca um bug na Caixa-Preta."
        ),
        details_text=(
            "GLOBAL E ARQUIVO:\n"
            "- Alt+1: Roteiro Vivo | Alt+2: Gerenciador de Efeitos | Alt+3: Mixer | Alt+4: Rack VST | Alt+5: Configurações\n"
            "- F6 / Shift+F6 / Ctrl+F6: Ciclar painel / lista pesquisável de painéis\n"
            "- /: Paleta de Comandos | Ctrl+N: Novo projeto | Ctrl+O: Abrir projeto | Ctrl+S: Salvar | Ctrl+E: Exportar\n"
            "- Ctrl+Z / Ctrl+Y: Desfazer / Refazer | Ctrl+Shift+Z: Histórico navegável | Ctrl+P: Perfil Vocal | Alt+M: Ficha Técnica\n"
            "- F1: Ajuda rápida falada | Shift+F1: Manual Interativo pesquisável | F9: Validador Pré-Voo\n"
            "- F12: Marcar bug na Caixa-Preta | Ctrl+Shift+D: Ligar/Desligar Modo Debug"
        ),
        example_command="/versao",
        keywords="atalhos globais paineis menu desfazer refazer historico salvar abrir debug caixa preta f1 shift+f1 f9 f12 ctrl+shift+z",
    ),
    ManualTopic(
        id="ref-script-nav",
        category="ROTEIRO",
        category_label="Roteiro Vivo (Alt+1)",
        title="Atalhos de Navegação, Reprodução e Edição no Roteiro Vivo (Alt+1)",
        shortcut_summary="Setas, Ctrl+Setas, Home/End, Shift+Setas, Esc, Espaço/Ctrl+Espaço, J/L, G/Shift+G/U/Q/C, V/B/Shift+V/Shift+L, A, F/Shift+F/N/Insert, R/Shift+R/I, Alt+Setas/L/V/M, W/D/H/Shift+H/P/Del/Ctrl+Bksp/Ctrl+M, S/Shift+S",
        steps_spoken=(
            "Cima e Baixo mudam de fala atravessando cenas; Esquerda e Direita vão palavra por palavra. "
            "Espaço toca ou pausa (Ctrl+Espaço contínuo), J e L saltam 2 palavras (L sobre palavras faz Comping), "
            "G gera voz, Shift+G força take, F edita texto e tags, Alt+Setas ajustam volume e pausa, "
            "Alt+L nivela diálogos, Alt+V edita expressão e léxico, A alinha coro, R grava microfone e S abre Rack VST."
        ),
        details_text=(
            "NAVEGAÇÃO, SELEÇÃO E BUSCA (Alt+1):\n"
            "- Cima/Baixo: Fala anterior/próxima (atravessa cenas) | Ctrl+Cima/Baixo: Cena | Esq/Dir: Palavra | Ctrl+Esq/Dir: Saltar 5 palavras | J/L: -/+ 2 palavras (L em seleção=Comping)\n"
            "- Home/End: Fala | Ctrl+Home/End: Cena | Ctrl+G: Salto direto | Ctrl+F / F3 / Shift+F3: Busca Unificada\n"
            "- Shift+Esq/Dir/Home/End: Selecionar palavras | Shift+Cima/Baixo ou Ctrl+Shift+Home/End: Selecionar falas | Escape: Limpar seleção\n\n"
            "REPRODUÇÃO, VOZES E EDIÇÃO:\n"
            "- Espaço / Shift+Espaço / Ctrl+Espaço: Tocar seleção/fala / Loop / Contínuo (inclui Pre-Roll)\n"
            "- G / Shift+G / U: Gerar voz (fala, trecho ou lote) / Novo Take / Fila | Q/Shift+Q/Ctrl+Q: Qualidade | C: Créditos\n"
            "- V / B / Shift+V: Minhas Vozes / Comunidade / Alternar elenco | Shift+L: Faixas/Coro | A/Shift+A/Ctrl+A: Alinhar coro\n"
            "- F / Shift+F: Editar texto e [tags] / Personagem | N: Colar roteiro | Insert/Shift+Insert: Inserir falas | Ctrl+M: Unir falas\n"
            "- R / Shift+R / I: Gravar microfone / Overdub / Importar áudio | P: Micro-Loop | Delete: Cortar palavra/trecho | Ctrl+Backspace: Apagar fala(s)\n"
            "- Alt+Cima/Baixo (Shift 3 dB): Volume por escopo | Alt+Esq/Dir (Shift 500ms): Pausa/sobreposição ou micro-pausa interna\n"
            "- Alt+L: Auto-Level | Alt+V: Expressão/Léxico | W: Automação Elástica | D/Shift+D/Ctrl+D: Higiene vocal | H/Shift+H: Detalhes / Comentário //\n"
            "- E / Alt+2: Efeitos | Tab/Shift+Tab: Saltar efeitos | Alt+E: Saída de fundo | Shift+Del: Remover efeito | Ctrl+C/V: Copiar/Colar\n"
            "- Alt+C: Cenas | Alt+M: Ficha Técnica | S / Shift+S: Rack VST fala/personagem | Shift+F10/Apps: Menu de Contexto"
        ),
        example_command="",
        keywords="roteiro vivo navegacao atalhos j l ctrl+g ctrl+m ctrl+f f3 espaco h shift+h s shift+s alt+l alt+v comping microfone overdub r q c",
    ),
    ManualTopic(
        id="ref-sfx-dialog",
        category="EFEITOS",
        category_label="Efeitos Sonoros (E / Alt+2)",
        title="Atalhos do Gerenciador de Efeitos Sonoros da Cena (E / Alt+2)",
        shortcut_summary="A/Insert, G, V, E/F2, Enter, Espaço, Esq/Dir, Alt+Esq/Dir, ,/., O, M, L, R, I, F, T, P, H, Ctrl+F/Z/Y, Delete",
        steps_spoken=(
            "No Roteiro Vivo, Tab e Shift+Tab pulam entre efeitos da cena, E ou Alt+2 abre o Gerenciador e Shift+Delete remove da palavra. "
            "No Gerenciador, Tab navega controles, Cima/Baixo navegam efeitos: A ou Insert adiciona áudio, G gera com IA, V abre VSTs, "
            "E ou F2 abre o Editor Cirúrgico, R alterna loop, Espaço muta, Esq/Dir muda volume, Alt+Setas ajusta Pre-Roll em ms e Delete remove."
        ),
        details_text=(
            "NO ROTEIRO VIVO (Alt+1):\n"
            "- Tab / Shift+Tab: Próximo/anterior efeito ancorado | E / Alt+2: Gerenciador Unificado de Efeitos da Cena\n"
            "- Alt+E: Definir ponto de saída para fundos ativos | Shift+Delete: Remover efeito da palavra\n\n"
            "NO GERENCIADOR DE EFEITOS (Alt+2):\n"
            "- Cima/Baixo/Home/End: Navegar efeitos | Tab/Shift+Tab: Navegar controles do diálogo | Ctrl+F: Filtrar | H: Detalhes\n"
            "- A ou Insert: Adicionar áudio | G: Gerar SFX com IA | V: Plugins VST do efeito | E ou F2: Editor Cirúrgico (Trim/Pitch/Reverse/Sidechain)\n"
            "- P: Preview | Ctrl+Espaço: Tocar/Pausar contínuo no contexto | Enter: Ir à palavra | Espaço: Mutar | Delete: Remover | Ctrl+Z / Ctrl+Y: Desfazer / Refazer\n"
            "- Esq/Dir ou [/]: Volume | Alt+Esq/Dir (Shift 10ms): Nudge Pre-Roll | , / . (Shift fim): Pan | O/Shift+O/Ctrl+O: Pre-Roll\n"
            "- M/Ctrl+M: RIPPLE/SOBREPOR | L/Shift+L/Ctrl+L: Camada | R: Loop Equal-Power | I/F: Fade-In/Out | T: Saída | Ctrl+C/V: Copiar/Colar"
        ),
        example_command="/sfx trovao -1.5s",
        keywords="gerenciador efeitos sfx ambiente musica pre-roll fade in out loop pan volume tab alt+2 e f2 cirurgico nudge",
    ),
    ManualTopic(
        id="ref-voices-dialogs",
        category="VOZES",
        category_label="Vozes e Perfil Vocal",
        title="Atalhos do Catálogo de Vozes (V), Perfil Vocal (Ctrl+P) e Faixas/Coro (Shift+L)",
        shortcut_summary="V, B, Shift+V, Ctrl+P, Shift+L, Alt+1..3 (Abas), F2/Ctrl+F2, F3/Ctrl+F3, F4/Ctrl+F, F5, F6, F7/Alt+F, F8/Alt+O, Del",
        steps_spoken=(
            "V abre Minhas Vozes e B abre Comunidade (Shift+V alterna no elenco). Nos catálogos: Alt+1 a 3 trocam de aba, "
            "F4 foca busca, F2 e Ctrl+F2 filtram, F3 e Ctrl+F3 limpam filtros ou filtram estilo/idade, F7 favorita, F8 ordena e Delete remove da conta. "
            "Em Shift+L (Faixas de Voz), Espaço muta, Enter define principal, M alterna Coro, E espalha estéreo, V abre VST, P ouve solo e Delete exclui."
        ),
        details_text=(
            "CATÁLOGO E DESIGN DE VOZES (V / B):\n"
            "- Alt+1 / Alt+2 / Alt+3: Abas Minhas Vozes / Comunidade / Criar Voz | Espaço: Amostra | H: Descrição completa\n"
            "- Enter / Ctrl+Enter / Shift+Enter: Escalar / Escalar e sintetizar / Adicionar como camada de coro\n"
            "- F4 ou Ctrl+F: Buscar | F2 / Ctrl+F2: Filtros / Lista de Gênero | F3 / Ctrl+F3: Limpar / Lista de Origem ou Idade\n"
            "- F5: Atualizar lista | F7 ou Alt+F: Favoritar / Remover da conta | Delete (Minhas Vozes): Remover voz da conta\n"
            "- F8 / Shift+F8 / Ctrl+F8 (ou Alt+O): Ordenação | F6 / Shift+F6 / Alt+PgDn/PgUp / Alt+Esq/Dir / Alt+M: Paginar Comunidade\n"
            "- Voice Design: F2/Ctrl+F2 (Gênero), F3/Ctrl+F3 (Idade), G (Gerar 3 takes), Ctrl+P ou F6 (Construtor de Perfil Vocal)\n\n"
            "FAIXAS DE VOZ / CORO (Shift+L):\n"
            "- Espaço: Ativar/Mutar | Enter: Principal | M: Coro vs Exclusivo | E/Shift+E: Espalhar estéreo | V: Rack VST da faixa\n"
            "- Esq/Dir ou [/]: Volume | ,/.: Pan | P: Solo | H: Detalhes | Delete: Excluir faixa | Tab/Shift+Tab: Controles"
        ),
        example_command="/comunidade narrador grave",
        keywords="vozes catalogo comunidade design perfil vocal faixas coro f2 f3 ctrl+f2 ctrl+f3 f4 f5 f6 f7 f8 ctrl+p shift+l spread",
    ),
    ManualTopic(
        id="ref-scenes-dialog",
        category="CENAS",
        category_label="Gerenciador de Cenas (Alt+C)",
        title="Atalhos do Gerenciador Estrutural de Cenas (Alt+C)",
        shortcut_summary="Alt+C, Enter, Insert / Shift+Insert, D (Dividir), M (Fundir), F2 / E, Alt+Setas ou [/], Delete",
        steps_spoken=(
            "Pressione Alt+C para abrir as cenas do projeto. Enter salta para a cena, Insert cria nova cena, D divide a cena "
            "na fala atual do roteiro, M funde com a cena vizinha, F2 edita título e ambiente e Alt+Setas ou colchetes reordena."
        ),
        details_text=(
            "GERENCIADOR DE CENAS (Alt+C):\n"
            "- Setas Cima/Baixo: Navegar pelas cenas | Tab/Shift+Tab: Controles | Enter: Ir para a cena selecionada\n"
            "- Insert / Shift+Insert: Criar nova cena depois / antes | D: Dividir cena na fala atual do cursor\n"
            "- M: Fundir com a cena adjacente | F2 ou E: Editar Título, Ambiente Acústico, IR e Crossfade (ms)\n"
            "- Alt+Seta Cima/Baixo ou [ / ]: Reordenar cena | Delete: Excluir cena | Ctrl+Z / Ctrl+Y: Desfazer / Refazer"
        ),
        example_command="/cena dividir",
        keywords="cenas dividir fundir renomear crossfade ambiente reordenar excluir alt+c",
    ),
    ManualTopic(
        id="ref-mixer-vst-settings",
        category="MIXER_VST",
        category_label="Mixer, VST e Config",
        title="Atalhos do Mixer (Alt+3), Rack VST (Alt+4) e Configurações (Alt+5)",
        shortcut_summary="Alt+3 (5/End/M/S/D/Shift+D/B/I/H/Shift+H), Alt+4 (L/Tab/Ctrl+Tab/A/Ctrl+A/Ins/Del/Esc/0-5/B/Shift+B/G/S/P), Alt+5 (Enter/Ctrl+Enter)",
        steps_spoken=(
            "No Mixer (Alt+3): M muta ou alterna Mono no Canal 5 Master, S sola, D alterna Ducking, Shift+D configura Ducking ou dBTP, "
            "B alterna comparação A/B, I alterna Inspeção Vertical, H lê saúde da mixagem e Shift+H lista anomalias. "
            "No Rack VST (Alt+4): L escolhe alvo, Tab navega controles e Ctrl+Tab lista plugins, A/Ctrl+A/Insert insere plugin, "
            "Delete remove, Escape volta, 0 a 5 filtram parâmetros, B alterna Bypass, Shift+B alterna A/B, G sonda compressão, S sola EQ e P abre Presets."
        ),
        details_text=(
            "MIXER (Alt+3): Cima/Baixo (camada 1..4 e 5 Master Bus; 5 ou End vai ao Master), Esq/Dir (dB, Shift fino), L/Shift+L/Ctrl+L (camada),\n"
            "  M (Mute ou Mono Check no Master), S (Solo), D (Auto-Ducking), Shift+D (Config Ducking / Teto dBTP), Enter/Ctrl+D (Alvo LUFS Master),\n"
            "  B (Comparação A/B), I (Inspeção Vertical), H (Saúde da Mixagem — Menu H), Shift+H (Inspetor de Anomalias), Espaço (Tocar), Tab (Controles), Esc (Voltar).\n\n"
            "RACK VST (Alt+4): L/Shift+L/Ctrl+L (alvo: Bus/Master/Personagem/Fala/Faixa/Efeito), Tab/Shift+Tab (controles), Ctrl+Tab (lista plugins na cadeia),\n"
            "  A / Ctrl+A / Insert (catálogo 60 plugins), Alt+Cima/Baixo (reordenar), Delete / Ctrl+Delete (remover / limpar cadeia), Escape (voltar ao Roteiro),\n"
            "  0..5 ou C/Shift+C/Ctrl+C (categoria), Esq/Dir e PgUp/PgDn (valor), Enter/H (detalhes), R/Shift+R (reset), B (Bypass), Shift+B (A/B), G (GR), S (Solo EQ), P/Shift+P (Presets), Espaço (Tocar).\n\n"
            "CONFIGURAÇÕES (Alt+5): Cima/Baixo/Home/End/PgUp/PgDn (navegar), Tab/Shift+Tab (controles), Enter/Espaço ou Esq/Dir (alternar), Shift+Enter (voltar), Ctrl+Enter (lista), H (ler item), F12 (bug), Esc (voltar)."
        ),
        example_command="/resumo mix",
        keywords="mixer vst configuracoes alt+3 alt+4 alt+5 bypass shift+b a/b sonda eq presets backup insert ctrl+a master mono",
    ),
    ManualTopic(
        id="ref-palette-sfx",
        category="PALETA",
        category_label="Paleta de Comandos (/)",
        title="Comandos da Paleta (/) para Efeitos, Fundos, Voz, Volume e Corte",
        shortcut_summary="/sfx, /ambiente, /musica, /parar musica, /volume, /pausa, /cortar silencio, /alinhar",
        steps_spoken=(
            "Pressione barra e digite comandos sem precisar de acentos. Use /sfx, /ambiente ou /musica com tempo negativo "
            "como -3s para Pre-Roll e sobrepor para não empurrar falas. Use /volume, /pausa, /cortar silencio e /alinhar."
        ),
        details_text=(
            "COMANDOS DE EDIÇÃO E ÁUDIO (/):\n"
            "- /sfx trovao -1.5s [sobrepor] [pan -1 -> +1]\n"
            "- /ambiente chuva -20db -3s | /musica suspense -14db -5s sobrepor | /parar musica | /parar ambiente\n"
            "- /gerar sfx <descrição> | /volume +3db | /volume fala -2db | /volume DETETIVE +2db\n"
            "- /pausa +500ms | /pausa -200ms | /interromper 300ms | /cortar -2s | /cortar silencio | /atenuar respiracoes\n"
            "- /automacao musica -14db 1.5s | /automacao ambiente abafar 800hz 2s | /respiracao suave | /roomtone ligar\n"
            "- /personagem NOME | /nova camada Rachel | /alinhar frases | /alinhar subblocos | /mover esquerda -> direita 3s"
        ),
        example_command="/ambiente chuva -3s",
        keywords="paleta comandos /sfx /ambiente /musica /volume /pausa /cortar /alinhar /mover",
    ),
    ManualTopic(
        id="ref-palette-mix-proj",
        category="PALETA",
        category_label="Paleta de Comandos (/)",
        title="Comandos da Paleta (/) para Mix, VST, Vozes, Projetos, Cenas e Manual",
        shortcut_summary="/plugin, /ducking, /solo, /mute, /criar voz, /novo projeto, /abrir, /cena, /exportar, /manual",
        steps_spoken=(
            "Na Paleta você também controla plugins com /plugin vozes compressor, mixagem com /solo, /mute, /ducking e /normalizar -16 lufs, "
            "vozes com /criar voz e /comunidade, projetos e cenas com /novo projeto, /abrir, /backups, /cena dividir, /exportar wav e /manual."
        ),
        details_text=(
            "COMANDOS DE MIX, VOZES E PROJETO (/):\n"
            "- /plugin vozes compressor | /bypass vozes | /remover plugin vozes | /eq voz cortar 250hz 4db\n"
            "- /solo vozes | /mute sfx | /ducking -14db | /normalizar -16 lufs | /resumo mix\n"
            "- /criar voz <descrição> | /comunidade <termo> | /buscar vozes <termo> | /creditos | /modo flash | /modo estudio\n"
            "- /novo projeto <nome> | /abrir <nome> | /salvar | /backups | /restaurar backup | /consolidar\n"
            "- /cena nova <título> | /cena dividir | /cena fundir | /cena renomear <título> | /ficha autor=\"Nome\" serie=\"Obra\"\n"
            "- /exportar wav | /exportar mp3 | /telemetria ligar | /marcar bug <nota> | /versao | /manual [busca]"
        ),
        example_command="/manual pre-roll",
        keywords="paleta comandos /plugin /ducking /solo /mute /criar voz /novo projeto /cena /exportar /manual",
    ),
)
