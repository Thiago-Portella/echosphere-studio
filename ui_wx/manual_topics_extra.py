# Role: value
"""Segundo bloco de receitas práticas 'Como Fazer...' do Manual Interativo."""

from __future__ import annotations

from typing import Tuple

from ui_wx.manual_topics_howto import ManualTopic

HOWTO_TOPICS_PART2: Tuple[ManualTopic, ...] = (
    ManualTopic(
        id="howto-sfx-preroll",
        category="COMO_FAZER",
        category_label="Como Fazer...",
        title="Como colocar efeito sonoro, ambiente ou música antes da fala (Pre-Roll)",
        shortcut_summary="E ou Alt+2 (Gerenciador de Efeitos -> A para arquivo, G para IA, O para Pre-Roll)",
        steps_spoken=(
            "Posicione na palavra onde o som entra e pressione E ou Alt+2 para abrir o Gerenciador de Efeitos. "
            "Aperte A ou Insert para escolher um arquivo do computador ou G para gerar efeito por IA. "
            "Para o som começar antes da voz, aperte O no gerenciador (Pre-Roll) ou digite /musica nome -5s sobrepor na Paleta."
        ),
        details_text=(
            "1. Navegue até a palavra exata onde o efeito ou fundo deve entrar.\n"
            "2. Pressione E (ou Alt+2) para abrir o Gerenciador Unificado de Efeitos da Cena.\n"
            "3. Pressione A (ou Insert) para escolher um arquivo de áudio do disco (ou G para gerar SFX com IA).\n"
            "4. Escolha se o efeito começa antes da palavra (Pre-Roll negativo, ex.: -1.5s ou -3s) e o modo:\n"
            "   - RIPPLE: empurra o início da fala para abrir espaço antes dela.\n"
            "   - OVERLAP (Sobrepor): começa enquanto o personagem anterior ainda fala.\n"
            "5. Na 1ª palavra da fala, Espaço toca estritamente a partir da voz, e Ctrl+Espaço toca incluindo o Pre-Roll."
        ),
        example_command="/musica suspense -5s sobrepor",
        keywords="efeito sfx musica ambiente pre-roll antes da fala ripple sobrepor overlap e alt+2 a g",
    ),
    ManualTopic(
        id="howto-ambience-exit",
        category="COMO_FAZER",
        category_label="Como Fazer...",
        title="Como trocar de música/ambiente sem corte seco ou encerrar fundo numa palavra",
        shortcut_summary="Alt+E (Marcar saída na palavra), R (Loop contínuo sem clique), I/F (Fade-in / Fade-out)",
        steps_spoken=(
            "Quando você ancora um novo ambiente ou música na mesma camada sem escolher sobrepor, o fundo anterior recebe "
            "crossfade automático até sumir. Para encerrar um fundo manualmente em uma palavra exata, pare nela e aperte Alt+E. "
            "No Gerenciador de Efeitos, R ativa loop contínuo sem cliques."
        ),
        details_text=(
            "1. Troca automática suave: ao inserir uma segunda música ou segundo ambiente na mesma cena em modo padrão (não OVERLAP), "
            "o anterior faz fade-out suave exatamente quando o novo entra.\n"
            "2. Saída manual em uma palavra: pare o cursor na palavra onde a chuva ou música deve parar e pressione Alt+E.\n"
            "3. Se houver 2 ou mais fundos tocando ao mesmo tempo, Alt+E abre uma lista para escolher qual deles encerrar.\n"
            "4. Dentro do Gerenciador de Efeitos (E / Alt+2), pressione R para ligar ou desligar loop contínuo equal-power, "
            "I / Shift+I / Ctrl+I para Fade-In e F / Shift+F / Ctrl+Shift+F para Fade-Out."
        ),
        example_command="/parar musica",
        keywords="parar musica ambiente crossfade loop ponto de saida alt+e r fade in out",
    ),
    ManualTopic(
        id="howto-clipboard-sfx",
        category="COMO_FAZER",
        category_label="Como Fazer...",
        title="Como copiar e colar efeitos prontos (com VST) ou arquivos direto do Explorer",
        shortcut_summary="Ctrl+C (Copiar efeito), Ctrl+V (Colar efeito/áudio/falas), Ctrl+Shift+V (Com opções), Ctrl+Shift+C (Texto)",
        steps_spoken=(
            "No Roteiro Vivo, Ctrl+C copia o efeito sonoro da palavra atual junto com volume, pan e plugins VST. "
            "Ctrl+V cola na nova palavra ou importa um arquivo de áudio copiado no Windows Explorer. "
            "Para copiar o texto falado em vez de um efeito, use Ctrl+Shift+C."
        ),
        details_text=(
            "1. Copiar um efeito já mixado: navegue até a palavra com o efeito (ou use Tab/Shift+Tab entre efeitos) e pressione Ctrl+C.\n"
            "2. Vá até outra palavra e pressione Ctrl+V para clonar o efeito com volume, pan, pré-rolagem e plugins VST.\n"
            "3. Colar áudio do Windows: copie um arquivo .wav/.mp3 no Windows Explorer e aperte Ctrl+V na palavra do roteiro "
            "para importar automaticamente para o projeto e ancorar com pré-escuta.\n"
            "4. Se quiser escolher camada ou Pre-Roll antes de colar o arquivo, pressione Ctrl+Shift+V.\n"
            "5. Para copiar o texto da fala ou seleção atual, use Ctrl+Shift+C."
        ),
        example_command="",
        keywords="copiar colar efeito clipboard explorer arquivo wav mp3 texto ctrl+c ctrl+v ctrl+shift+v",
    ),
    ManualTopic(
        id="howto-chorus-layers",
        category="COMO_FAZER",
        category_label="Como Fazer...",
        title="Como fazer dois personagens falarem juntos (Coro e Múltiplas Camadas)",
        shortcut_summary="Shift+L (Gerenciador de Faixas), A / Ctrl+A (Alinhar coro), Shift+R (Overdub)",
        steps_spoken=(
            "Escreva dois nomes separados por vírgula no personagem, como CARLOS, ANA: texto, ou pressione Shift+L numa fala "
            "para gerenciar várias faixas simultâneas. Pressione A para alinhar automaticamente o tempo do coro por frases "
            "ou sub-blocos, ou Shift+R para gravar um overdub por cima da voz atual."
        ),
        details_text=(
            "1. No roteiro, falas com múltiplos nomes (ex.: JOAO, MARIA: Agora!) geram automaticamente várias faixas na mesma fala.\n"
            "2. Pressione Shift+L para abrir o Gerenciador de Faixas e Camadas de Voz.\n"
            "3. Dentro de Shift+L: Espaço liga/desliga faixa, Enter torna principal, M alterna Modo Simultâneo (Coro) vs Take Exclusivo, "
            "Esquerda/Direita ajusta dB, vírgula/ponto ajusta Pan e P ouve solo.\n"
            "4. No Roteiro Vivo, pressione A (ou Ctrl+A) para alinhar as vozes do coro em Frases ou Sub-blocos curtos sem alterar velocidade.\n"
            "5. Na Paleta (/), você pode adicionar outra voz com /nova camada Rachel e alinhar com /alinhar subblocos."
        ),
        example_command="/alinhar subblocos",
        keywords="coro multiplas camadas faixas dois personagens juntos shift+l overdub alinhar",
    ),
    ManualTopic(
        id="howto-spatial-painter",
        category="COMO_FAZER",
        category_label="Como Fazer...",
        title="Como aplicar Pintura Acústica e Movimento 3D usando Plugins e Presets (Rack VST)",
        shortcut_summary="S (Rack VST da Fala), Shift+S (Rack VST do Personagem), A (Inserir Plugin), P (Presets Espaciais)",
        steps_spoken=(
            "A Pintura Acústica funciona diretamente como plugin e preset dentro do Rack VST (Alt+4): pressione S na fala para "
            "abrir o Rack nela (ou Shift+S para o personagem). Dentro do Rack, use P para escolher presets prontos como Telefone ou "
            "Movimento Esquerda para Direita, ou A para inserir o plugin Pintor Acústico e combinar vários efeitos."
        ),
        details_text=(
            "1. No Roteiro Vivo (Alt+1), pressione S para abrir o Rack VST (Alt+4) focado na fala atual, ou Shift+S para focar no personagem.\n"
            "2. Pressione P no Rack VST para aplicar Presets de Pintura Acústica prontos (Telefone/Rádio, Caverna, Atrás da Porta, Esquerda/Direita ou Movimento 3D).\n"
            "3. Você também pode pressionar A no Rack para inserir o plugin 'Pintor Acústico & Movimento 3D' e ajustar manualmente cada parâmetro (Pan inicial/final, distância, telefone, oclusão).\n"
            "4. Para remover qualquer efeito espacial da fala, selecione o plugin no Rack e pressione Delete (se a cadeia ficar vazia, a fala toca 100% seca no centro)."
        ),
        example_command="/empilhar telefone + mover esquerda -> direita 3s",
        keywords="pintura espacial empilhar vst plugin preset telefone radio caverna fora porta esquerda direita s shift+s p",
    ),
    ManualTopic(
        id="howto-mixer-ducking-vst",
        category="COMO_FAZER",
        category_label="Como Fazer...",
        title="Como mixar as 4 camadas, usar Auto-Ducking e colocar Plugins VST",
        shortcut_summary="Alt+3 (Mixer -> M Mute, S Solo, D Ducking, Shift+D Config, H Saúde), Alt+4 (Rack VST -> Tab Controles, Ctrl+Tab Lista, L Alvo, A/Ctrl+A/Ins, Del, Esc)",
        steps_spoken=(
            "Pressione Alt+3 para o Mixer de Vozes, SFX, Ambiência e Música (e 5ª linha Master Bus): M muta ou checa Mono no Master, S sola e D liga o Auto-Ducking. "
            "Pressione Alt+4 para o Rack de 60 Plugins VST, ou pressione S (fala) ou Shift+S (personagem) no Roteiro Vivo."
        ),
        details_text=(
            "1. Mixer (Alt+3): Setas Cima/Baixo escolhem a camada até a 5ª linha Master Bus; Esquerda/Direita ajustam o ganho (Shift para ajuste fino 0.5 dB).\n"
            "2. M alterna Mute (ou Checagem Mono no Master), S alterna Solo, D liga/desliga Auto-Ducking e Shift+D configura ataque, release, limiar e redução em dB.\n"
            "3. I alterna o Modo de Inspeção Vertical (Cima/Baixo = Volume, Esq/Dir = Pan) e H lê a Saúde da Mixagem (LUFS, Pico, Mascaramento).\n"
            "4. Rack VST (Alt+4): Tab navega os controles do painel, Ctrl+Tab abre a lista pesquisável de plugins na cadeia, L escolhe o Alvo (Bus, Master, Personagem, Fala ou Efeito), "
            "A/Ctrl+A/Insert abre os 60 plugins, Delete remove o plugin selecionado (Ctrl+Delete limpa a cadeia), Escape volta ao roteiro, 0..5 filtram parâmetros, B alterna Bypass com Auto-Gain Match, Shift+B compara A/B, G dispara Sonda de Compressão, S faz Solo de EQ e P/Shift+P abre ou salva Presets."
        ),
        example_command="/plugin vozes compressor",
        keywords="mixer camadas mute solo ducking abaixar musica vst plugin eq compressor reverb presets alt+3 alt+4",
    ),
    ManualTopic(
        id="howto-scenes-export",
        category="COMO_FAZER",
        category_label="Como Fazer...",
        title="Como dividir, fundir e organizar cenas e exportar o áudio final",
        shortcut_summary="Alt+C (Gerenciador de Cenas), Ctrl+E (Exportar áudio final e stems), /exportar wav",
        steps_spoken=(
            "Pressione Alt+C no Roteiro Vivo para abrir o Gerenciador de Cenas: D divide a cena atual exatamente na fala do cursor, "
            "M funde duas cenas, F2 renomeia e escolhe ambiente/crossfade, e Alt+Seta reordena. "
            "Quando tudo estiver pronto, pressione Ctrl+E para exportar a mixagem masterizada e faixas separadas."
        ),
        details_text=(
            "1. Cenas (Alt+C): Enter salta para a cena; Insert / Shift+Insert cria cena nova; D divide a cena na fala atual do roteiro; "
            "M funde com a próxima; F2 (ou E) edita título, ambiente acústico e tempo de crossfade; Alt+Cima/Baixo ou [ / ] reordena; Delete exclui.\n"
            "2. Exportação (Ctrl+E): escolha entre Mix Estéreo Masterizada, Stems Separados (Vozes, SFX, Ambiência, Música) e roteiro/legendas SRT.\n"
            "3. A normalização LUFS garante volume profissional sem clipping (você também pode ajustar com /normalizar -16 lufs na Paleta)."
        ),
        example_command="/exportar wav",
        keywords="cena dividir fundir renomear organizar exportar masterizar wav mp3 stems lufs alt+c ctrl+e",
    ),
    ManualTopic(
        id="howto-mic-overdub",
        category="COMO_FAZER",
        category_label="Como Fazer...",
        title="Como gravar sua própria voz no microfone, importar áudio externo e alinhar",
        shortcut_summary="R (Gravar fala), Shift+R (Overdub sobre vozes), I (Importar .wav/.mp3 na fala)",
        steps_spoken=(
            "Para gravar sua voz pelo microfone na fala atual, pressione R para iniciar e R novamente para parar e alinhar palavras. "
            "Use Shift+R para gravar um overdub ouvindo as vozes já existentes. Use I para importar uma gravação externa na fala."
        ),
        details_text=(
            "1. Posicione na fala e pressione R para começar a gravação ao vivo (R de novo encerra e executa alinhamento de palavras).\n"
            "2. Para gravar uma camada extra ouvindo quem já falou antes, pressione Shift+R (Overdub Multipista).\n"
            "3. Se você gravou o áudio fora do programa, pressione I na fala para importar um arquivo WAV ou MP3 externo."
        ),
        example_command="/overdub",
        keywords="microfone gravar voz overdub importar audio externo wav mp3 r shift+r i",
    ),
    ManualTopic(
        id="howto-undo-backups-autosave",
        category="COMO_FAZER",
        category_label="Como Fazer...",
        title="Como desfazer erros, restaurar backups automáticos e ativar Auto-Save",
        shortcut_summary="Ctrl+Z / Ctrl+Y (50 níveis), Alt+5 (Backups e Auto-Save), /backups, /restaurar backup",
        steps_spoken=(
            "Ctrl+Z desfaz até 50 operações e Ctrl+Y refaz. Em Configurações (Alt+5), você escolhe a frequência de Auto-Save "
            "e restaura pontos de backup automáticos salvos no banco SQLite sem perder seu trabalho."
        ),
        details_text=(
            "1. Errou um corte, exclusão ou edição? Pressione Ctrl+Z (e Ctrl+Y para refazer).\n"
            "2. Em Configurações (Alt+5), selecione o modo de Auto-Save (Contínuo 0s, 15s, 30s, 60s, 120s ou Manual).\n"
            "3. Para voltar a um estado anterior salvo automaticamente, acesse Pontos de Restauração em Alt+5 ou digite /backups e /restaurar backup."
        ),
        example_command="/backups",
        keywords="desfazer refazer backup restaurar autosave recuperar erro ctrl+z ctrl+y",
    ),
    ManualTopic(
        id="howto-cycle-dropdown-pattern",
        category="COMO_FAZER",
        category_label="Como Fazer...",
        title="Regra de Ouro da Ciclagem: Tecla, Shift+Tecla e Ctrl+Tecla (Lista Pesquisável)",
        shortcut_summary="<Tecla> (Avança +1), Shift+<Tecla> (Volta -1), Ctrl+<Tecla> (Abre lista pesquisável)",
        steps_spoken=(
            "Todo atalho que alterna opções segue a mesma regra: a tecla sozinha avança para a próxima opção, com Shift ela volta "
            "para a anterior e com Ctrl ela abre uma lista pesquisável posicionada no item atual."
        ),
        details_text=(
            "1. Avançar (+1): Q (Qualidade), A (Alinhamento de Coro), F6 (Painel), L (Camada/Alvo), C (Categoria VST), F8 (Ordenação de Voz).\n"
            "2. Voltar (-1): pressione a mesma tecla junto com Shift (Shift+Q, Shift+A, Shift+F6, Shift+L, Shift+C, Shift+F8).\n"
            "3. Lista Pesquisável: pressione com Ctrl (Ctrl+Q, Ctrl+A, Ctrl+F6, Ctrl+L, Ctrl+C, Ctrl+Enter nas Configurações); e para Plugins/Pintura Acústica use S (Fala) ou Shift+S (Personagem) no Rack VST (Alt+4)."
        ),
        example_command="",
        keywords="ciclagem ciclar padrao universal dropdown lista pesquisavel shift ctrl",
    ),
    ManualTopic(
        id="howto-studio-workstation-pro",
        category="COMO_FAZER",
        category_label="Como Fazer...",
        title="Acústica IR, Master Bus, SFX Cirúrgico, Auto-Level, Pronúncia e Pré-Voo",
        shortcut_summary="F9 (Pré-Voo) | Shift+H no Mixer (Anomalias) | E/F2 em Alt+2 (SFX Cirúrgico) | Alt+L (Auto-Level) | Alt+V (Expressão/Pronúncia) | Ctrl+Shift+Z (Histórico)",
        steps_spoken=(
            "Cada cena usa convolução acústica real do ambiente configurado em Alt+C. No Mixer (Alt+3), a 5ª linha controla "
            "o Master Bus (M testa Mono, B compara A/B e Shift+H lista picos/antifase para saltar com Enter). Em Alt+2, E/F2 abre o Editor Cirúrgico. "
            "No Roteiro Vivo, Alt+L nivela diálogos respeitando sussurros, Alt+V edita velocidade e léxico fonético, e F9 roda o Validador Pré-Voo."
        ),
        details_text=(
            "1. Acústica por Cena (Alt+C -> F2): o ambiente da cena aplica convolução IR e distância contínua com cauda natural.\n"
            "2. Master Bus (Alt+3 -> Canal 5): Setas ajustam ganho, M alterna checagem Mono, Shift+D cicla teto dBTP, B alterna A/B, Shift+H lista anomalias.\n"
            "3. SFX Cirúrgico (Alt+2 -> E/F2): edite Trim Start/End, Sync Point, Pitch, Velocidade, Reverse, Curva de Fade e Sidechain; Alt+Setas faz nudge em ms.\n"
            "4. Direção Vocal (Alt+1): Alt+Setas na 2ª+ palavra ajusta micro-pausa interna; L sobre palavras selecionadas faz Comping; Alt+L nivela diálogos; Alt+V edita léxico fonético.\n"
            "5. Segurança de Produção: F9 valida o projeto antes da exportação e Ctrl+Shift+Z abre o histórico navegável de Desfazer."
        ),
        example_command="/nivelar vozes",
        keywords="master mono pre-voo f9 convolucao ir pitch reverse trim comping auto-level pronuncia echopack alt+l alt+v shift+h",
    ),
)
