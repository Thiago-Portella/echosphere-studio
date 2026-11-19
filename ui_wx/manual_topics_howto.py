# Role: value
"""Estrutura imutável e guia prático 'Como Fazer...' do Manual Interativo."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Tuple


@dataclass(frozen=True)
class ManualTopic:
    id: str
    category: str
    category_label: str
    title: str
    shortcut_summary: str
    steps_spoken: str
    details_text: str
    example_command: str = ""
    keywords: str = ""


MANUAL_CATEGORIES: Tuple[Tuple[str, str], ...] = (
    ("ALL", "Todas as Categorias"),
    ("COMO_FAZER", "1. Como Fazer... (Guias Passo a Passo)"),
    ("ROTEIRO", "2. Roteiro Vivo e Edição de Falas (Alt+1)"),
    ("EFEITOS", "3. Efeitos Sonoros, Ambiências e Trilhas (E / Alt+2)"),
    ("VOZES", "4. Vozes, Elenco, Coro e Perfil Vocal (V / Shift+L / Ctrl+P)"),
    ("CENAS", "5. Gerenciador Estrutural de Cenas (Alt+C)"),
    ("MIXER_VST", "6. Mixer de 4 Camadas e 60 Plugins VST (Alt+3 / Alt+4)"),
    ("PALETA", "7. Paleta de Comandos em Linguagem Natural (/)"),
)

HOWTO_TOPICS: Tuple[ManualTopic, ...] = (
    ManualTopic(
        id="howto-new-script",
        category="COMO_FAZER",
        category_label="Como Fazer...",
        title="Como criar um projeto novo ou colar um roteiro com várias cenas",
        shortcut_summary="Ctrl+N (Novo projeto), N (Colar roteiro), Insert / Shift+Insert (Inserir falas)",
        steps_spoken=(
            "Pressione Ctrl+N para criar um projeto novo. Depois pressione N no Roteiro Vivo para colar o texto completo "
            "com linhas no formato CENA: Título e PERSONAGEM: [emoção] fala. Para acrescentar poucas falas depois ou antes da fala atual, "
            "use Insert ou Shift+Insert."
        ),
        details_text=(
            "1. Pressione Ctrl+N para iniciar um projeto em branco (ou digite /novo projeto Nome na Paleta /).\n"
            "2. Pressione N no Roteiro Vivo (Alt+1) para abrir a caixa de colar roteiro bruto.\n"
            "3. Escreva ou cole as falas usando o padrão:\n"
            "   CENA: O Encontro na Chuva\n"
            "   NARRADOR: [calm] A noite caiu pesada.\n"
            "   DETETIVE: [whispers] Alguém está lá fora.\n"
            "   CARLOS, ANA: [excited] Conseguimos!  (cria coro simultâneo)\n"
            "4. Use Insert para inserir falas abaixo da atual ou Shift+Insert para inserir acima.\n"
            "5. Pressione Ctrl+S para salvar seu projeto no banco SQLite."
        ),
        example_command="/novo projeto Minha Historia",
        keywords="criar projeto novo colar roteiro cenas inserir falas dialogos",
    ),
    ManualTopic(
        id="howto-tags-comments",
        category="COMO_FAZER",
        category_label="Como Fazer...",
        title="Como escrever emoções [tags], comentários internos // e editar personagens",
        shortcut_summary="F (Editar fala e tags), Shift+F (Trocar personagem), Shift+H / /comentario (Ler só comentário), Ctrl+F (Buscar)",
        steps_spoken=(
            "Pressione F na fala para editar o texto e escrever instruções entre colchetes como [whispers] ou [sad]. "
            "Tudo que vier depois de barra barra funciona como nota silenciosa que nunca é lida pela voz; pressione Shift+H ou digite /comentario para ouvir apenas o comentário da fala. "
            "Use Shift+F para trocar o nome do personagem e Ctrl+F para buscar texto, tags ou comentários."
        ),
        details_text=(
            "1. Na fala desejada, pressione F para abrir a edição rápida (Ctrl+Enter salva e já gera a voz).\n"
            "2. Coloque tags de atuação entre colchetes antes ou dentro da fala, ex.: [whispers], [angry], [sighs], [laughs].\n"
            "3. O NVDA não polui a navegação lendo as tags do texto: ele só avisa quando a tag muda em relação à fala anterior.\n"
            "4. Para anotações de direção que não devem virar áudio, adicione // sua nota no fim da fala. Use Shift+H ou /comentario na Paleta para ler apenas o comentário da fala.\n"
            "5. Use Shift+F para trocar o personagem da fala ou Ctrl+F (F3 / Shift+F3) para localizar falas e comentários."
        ),
        example_command="/personagem DETETIVE",
        keywords="emocao tag tags colchetes comentario direcao editar fala personagem f shift+f",
    ),
    ManualTopic(
        id="howto-voices-cast",
        category="COMO_FAZER",
        category_label="Como Fazer...",
        title="Como escolher, favoritar ou criar a voz de um personagem sem gastar créditos",
        shortcut_summary="V (Minhas Vozes), B (Comunidade), F2 (Filtros), F7 (Favoritar), Ctrl+P (Perfil Vocal)",
        steps_spoken=(
            "Pressione V para abrir o Catálogo de Vozes no personagem atual ou B para explorar vozes da comunidade. "
            "Navegar e ouvir amostras com Espaço tem custo zero. Use F2 para filtrar por idioma, gênero e idade, "
            "F7 para favoritar e Ctrl+P para montar um perfil vocal guiado."
        ),
        details_text=(
            "1. Posicione o cursor numa fala do personagem e pressione V (Minhas Vozes) ou B (Comunidade ElevenLabs).\n"
            "2. Pressione Espaço ou Enter na amostra para ouvir a prévia (custo zero de créditos).\n"
            "3. Pressione F2 para abrir Filtros Rápidos (Gênero, Idade, Idioma, Estilo e Ordenação) ou F3 para limpar.\n"
            "4. Pressione F7 (ou Alt+F) para favoritar ou adicionar à sua conta sem fechar o diálogo.\n"
            "5. Pressione Ctrl+P (ou F6 dentro da aba Criar Voz) para responder às 14 características em português; "
            "o estúdio cria o prompt técnico em inglês automaticamente."
        ),
        example_command="/criar voz homem grave de 45 anos voz rouca e calma",
        keywords="voz vozes catalogo comunidade criar voz design perfil filtro favorito custo zero",
    ),
    ManualTopic(
        id="howto-generate-segment",
        category="COMO_FAZER",
        category_label="Como Fazer...",
        title="Como gerar vozes em fila e regenerar só um trecho ou palavra ruim",
        shortcut_summary="G (Gerar/Regenerar trecho/Lote), Shift+G (Novo take), U (Fila), Q (Rascunho/Estúdio)",
        steps_spoken=(
            "Pressione G na fala para gerar em segundo plano sem travar a navegação, ou Shift+G para forçar um take inédito. "
            "Para corrigir só duas ou três palavras sem regravar a frase inteira, selecione as palavras e aperte G. "
            "Se selecionar várias falas, G gera todas em lote."
        ),
        details_text=(
            "1. Pressione Q para alternar entre Rascunho Rápido (0.5x crédito) e Estúdio Dramático (1x crédito).\n"
            "2. Na fala parada, pressione G para gerar com cache inteligente (ou Shift+G para ignorar cache e gerar take inédito).\n"
            "3. Para refazer só um pedaço que ficou estranho: marque o trecho com Shift+Seta Direita e aperte G.\n"
            "4. O sistema sintetiza apenas aquele pedaço com contexto gratuito ao redor e emenda sem estalos no take atual.\n"
            "5. Para gerar várias falas seguidas: selecione as falas com Shift+Seta Baixo e pressione G. Use U para ouvir a fila."
        ),
        example_command="/novo take",
        keywords="gerar voz elevenlabs take regenerar trecho lote fila background u q g shift+g",
    ),
    ManualTopic(
        id="howto-select-two-levels",
        category="COMO_FAZER",
        category_label="Como Fazer...",
        title="Como selecionar palavras ou falas inteiras e usar a seleção",
        shortcut_summary="Shift+Esq/Dir (Palavras), Shift+Cima/Baixo (Falas), Shift+Home/End, Escape (Limpar)",
        steps_spoken=(
            "Use Shift com Esquerda, Direita, Home ou End para selecionar palavras dentro da fala. "
            "Use Shift com Cima, Baixo ou Ctrl+Home/End para selecionar falas inteiras. "
            "Apenas Escape limpa a seleção; setas sem Shift mantêm a seleção guardada."
        ),
        details_text=(
            "1. Seleção de palavras: Shift+Seta Direita/Esquerda (ou Shift+Home/End).\n"
            "2. Seleção de falas: Shift+Seta Cima/Baixo (ou Ctrl+Shift+Home/End).\n"
            "3. Setas sem Shift não apagam a seleção: se o cursor estiver dentro dela, Espaço toca o trecho, Shift+Espaço toca em loop, "
            "G regenera, Delete corta e Alt+Cima/Baixo ajusta o volume só do trecho.\n"
            "4. Pressione Escape quando quiser limpar a seleção."
        ),
        example_command="",
        keywords="selecionar selecao palavras falas colchetes escape loop shift",
    ),
    ManualTopic(
        id="howto-cut-clean",
        category="COMO_FAZER",
        category_label="Como Fazer...",
        title="Como cortar palavras, respirações e silêncios sem cliques",
        shortcut_summary="P (Ouvir micro-loop), Delete (Cortar palavra/trecho), Ctrl+Backspace (Apagar fala)",
        steps_spoken=(
            "Navegue até a palavra com Esquerda e Direita, pressione P para ouvir em silêncio o ponto exato de corte "
            "e aperte Delete para cortar com cruzamento por zero e Ripple automático. Para apagar uma fala inteira, use Ctrl+Backspace. "
            "Na paleta, /cortar silencio e /atenuar respiracoes limpam o projeto."
        ),
        details_text=(
            "1. Use Setas Esquerda/Direita até a palavra ou selecione várias palavras com Shift+Seta Direita.\n"
            "2. Pressione P para ouvir o micro-loop de fronteira (o NVDA fica em silêncio cirúrgico para não atrapalhar).\n"
            "3. Pressione Delete para cortar a palavra ou o trecho selecionado puxando o restante do tempo (Ripple).\n"
            "4. Para remover uma fala inteira (ou várias falas selecionadas), pressione Ctrl+Backspace.\n"
            "5. Para limpar pausas longas ou respirações em todo o projeto, abra a Paleta (/) e use /cortar silencio ou /atenuar respiracoes."
        ),
        example_command="/cortar silencio",
        keywords="cortar palavra apagar fala silencio respiracao zero crossing p delete backspace ripple",
    ),
    ManualTopic(
        id="howto-volume-scope",
        category="COMO_FAZER",
        category_label="Como Fazer...",
        title="Como ajustar o volume de um personagem, de uma fala ou de uma palavra",
        shortcut_summary="Alt+Cima/Baixo (+/- 1 dB), Alt+Shift+Cima/Baixo (+/- 3 dB), /volume <alvo> <dB>",
        steps_spoken=(
            "Alt+Seta Cima e Alt+Seta Baixo ajustam o volume em silêncio com prévia imediata. Sem seleção, ajusta todas as falas "
            "daquele personagem. Com seleção de falas, ajusta só essas falas. Selecionando a fala inteira com Home e Shift+End, "
            "ajusta só essa fala; selecionando poucas palavras, aplica Clip Gain cirúrgico nelas."
        ),
        details_text=(
            "1. Passo fino: Alt+Seta Cima (+1 dB) e Alt+Seta Baixo (-1 dB). Passo largo: Alt+Shift+Setas (+/- 3 dB).\n"
            "2. O NVDA permanece em silêncio durante o ajuste para você ouvir a mudança real no áudio (só avisa nos limites -60/+24 dB).\n"
            "3. Escopo automático inteligente:\n"
            "   - Sem seleção (ou cursor fora dela): ajusta o personagem inteiro no projeto.\n"
            "   - Seleção de múltiplas falas: ajusta apenas as falas selecionadas.\n"
            "   - Todas as palavras de uma fala (Home depois Shift+End): ajusta só essa fala.\n"
            "   - Trecho parcial de palavras: aplica Clip Gain cirúrgico com rampa suave apenas naquelas palavras.\n"
            "4. Pressione H para conferir o volume exato em dB. Na Paleta (/), você também pode usar /volume fala -2db."
        ),
        example_command="/volume +3db",
        keywords="volume ganho db personagem fala palavra clip gain alt+seta h",
    ),
    ManualTopic(
        id="howto-pause-overlap",
        category="COMO_FAZER",
        category_label="Como Fazer...",
        title="Como aumentar a pausa dramática ou fazer um personagem interromper outro",
        shortcut_summary="Alt+Esq/Dir (+/- 100ms), Alt+Shift+Esq/Dir (+/- 500ms), /pausa <tempo>",
        steps_spoken=(
            "Na fala que entra depois, pressione Alt+Seta Direita para aumentar o silêncio antes dela em 100 milissegundos "
            "ou Alt+Seta Esquerda para aproximar ou até sobrepor no final da fala anterior, simulando uma interrupção. "
            "Com Shift o passo muda para 500 milissegundos, sempre com prévia da transição."
        ),
        details_text=(
            "1. Pare o cursor na fala cuja entrada você quer atrasar ou adiantar.\n"
            "2. Alt+Seta Direita aumenta a pausa antes da fala (+100ms); Alt+Shift+Seta Direita aumenta +500ms.\n"
            "3. Alt+Seta Esquerda reduz a pausa (-100ms) e pode levar a valores negativos, fazendo o personagem interromper a fala anterior.\n"
            "4. O estúdio reproduz em silêncio do NVDA a emenda entre o fim da fala anterior e o início da fala atual.\n"
            "5. Pressione H para ouvir quanto está a pausa/sobreposição atual, ou use /pausa +500ms e /interromper 300ms na Paleta."
        ),
        example_command="/pausa +500ms",
        keywords="pausa dramatica tempo silencio interrupcao sobrepor fala timing alt+esquerda alt+direita",
    ),
)
