# Role: value
"""Constantes de painéis, ajuda contextual e estrutura de job de geração."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional

PANEL_ORDER: List[str] = ["SCRIPT", "MIXER", "VST_RACK", "SETTINGS"]

PANEL_LABELS: Dict[str, str] = {
    "SCRIPT": "1. Roteiro Vivo & Direção de Diálogo",
    "MIXER": "2. Mixer de 4 Camadas",
    "VST_RACK": "3. Host Acessível de Plugins VST3",
    "SETTINGS": "4. Configurações & Modo Debug",
}

PANEL_HELP: Dict[str, str] = {
    "SCRIPT": (
        "Ajuda do Roteiro Vivo: Setas Cima e Baixo navegam entre Falas, atravessando cenas. "
        "Esquerda e Direita navegam Palavra por Palavra; J volta 2 palavras e L avança 2 palavras (ou faz Comping sobre palavras selecionadas com 2+ takes). "
        "Home/End vão ao início/fim da fala; Ctrl+Home/End e Ctrl+Cima/Baixo navegam pela cena e entre cenas; Ctrl+G faz Salto Direto; Ctrl+F e F3/Shift+F3 buscam no roteiro. "
        "Alt+Cima/Baixo ajustam volume em 1 dB (Shift: 3 dB) por escopo; Alt+Esquerda/Direita ajustam pausa/sobreposição ou micro-pausa interna em 100ms (Shift: 500ms). "
        "Alt+L aplica Auto-Level dramático; Alt+V edita Expressão e Léxico Fonético; W abre Automação Elástica; D/Shift+D/Ctrl+D controlam Higiene Vocal. "
        "Shift+Esq/Dir/Home/End selecionam palavras; Shift+Cima/Baixo e Ctrl+Shift+Home/End selecionam falas; Escape limpa a seleção. "
        "Espaço toca/pausa a fala ou seleção; Shift+Espaço toca em loop; Ctrl+Espaço reproduz contínuo (com Pre-Roll). "
        "G gera voz em 2º plano (ou trecho/lote); Shift+G força Novo Take; U consulta a fila; Q/Shift+Q/Ctrl+Q alterna Qualidade; C consulta créditos. "
        "R grava no microfone e Shift+R grava Overdub; I importa WAV/MP3; N cola roteiro bruto; Insert/Shift+Insert insere falas depois/antes; "
        "F edita texto/tags; Shift+F edita personagem; H lê detalhes e Shift+H lê apenas o comentário; Ctrl+M une falas. "
        "V abre Minhas Vozes, B abre Comunidade, Shift+V alterna voz no elenco, Ctrl+P abre Perfil Vocal, Shift+L abre Faixas/Coro e A/Shift+A/Ctrl+A alinha o coro. "
        "Ctrl+C/Ctrl+Shift+C copiam efeito/texto; Ctrl+V/Ctrl+Shift+V colam efeito, áudio ou falas. "
        "E ou Alt+2 abre Efeitos da Cena; Tab/Shift+Tab navegam efeitos na cena; Alt+E marca ponto de saída; Shift+Delete remove efeito da palavra. "
        "P ouve Micro-Loop; Delete corta palavra/trecho; Ctrl+Backspace apaga fala(s); Alt+C abre Cenas; Alt+M abre Ficha Técnica; S/Shift+S abrem Rack VST da fala/personagem. "
        "Globais: / Paleta, Ctrl+Z/Y Desfazer/Refazer, Ctrl+Shift+Z Histórico, F9 Pré-Voo, F12 Caixa-Preta, Ctrl+Shift+D Debug, Shift+F10/Apps Menu."
    ),
    "MIXER": (
        "Ajuda do Mixer de 4 Camadas e Master Bus: Setas Cima e Baixo (ou L/Shift+L/Ctrl+L) escolhem entre Vozes, SFX, Ambiência, Música e Canal 5 Master Bus (5 ou End vão direto ao Master). "
        "Setas Esquerda e Direita ajustam o ganho em 1.5 dB (Shift: 0.5 dB). "
        "Nos stems: M alterna Mute, S alterna Solo, D ativa/desativa Auto-Ducking Espectral e Shift+D configura parâmetros de Ducking. "
        "No Canal 5 Master Bus: M alterna Checagem Mono, Shift+D/D ciclam teto dBTP e Enter/Ctrl+D escolhem alvo LUFS/dBTP. "
        "Tecla B alterna comparação A/B instantânea; I alterna Inspeção Vertical (Cima/Baixo=Volume, Esq/Dir=Pan). "
        "Tecla H (ou Menu Ajuda H) lê o Resumo de Saúde da Mixagem; Shift+H abre o Inspetor de Anomalias. "
        "Tab/Shift+Tab navegam controles; Espaço/Ctrl+Espaço reproduzem áudio; Escape volta ao Roteiro Vivo."
    ),
    "VST_RACK": (
        "Ajuda do Host de Plugins VST3: L/Shift+L/Ctrl+L alternam Camadas e Alvos (Bus, Master, Personagem, Fala, Faixa, Efeito). "
        "A, Ctrl+A ou Insert abrem o catálogo pesquisável para inserir plugin (incluindo Pintor Acústico & Movimento 3D). "
        "Tab/Shift+Tab navegam controles internos (incluindo seletor de Plugin na Cadeia); Ctrl+Tab abre lista pesquisável de plugins na cadeia. "
        "Alt+Cima/Baixo reordenam o plugin; Delete remove o plugin (Ctrl+Delete limpa a cadeia). "
        "R restaura o parâmetro ao padrão (Shift+R restaura todos); P/Shift+P abrem Presets de Cadeia e Pintura Acústica. "
        "0 a 5 e C/Shift+C/Ctrl+C filtram parâmetros por categoria; Cima/Baixo/Home/End escolhem parâmetro; Esq/Dir e PgUp/PgDn ajustam valor. "
        "Enter ou H lê detalhes; B alterna Bypass com Auto-Gain Match; Shift+B alterna comparação A/B; G sonda GR; S sola banda de EQ. "
        "Espaço/Ctrl+Espaço reproduzem áudio; Escape volta ao Roteiro Vivo."
    ),
    "SETTINGS": (
        "Ajuda das Configurações, ElevenLabs e Modo Debug: Setas Cima/Baixo/Home/End/PgUp/PgDn navegam pelas 15 opções e Tab/Shift+Tab percorrem controles. "
        "Enter, Espaço ou Setas Esq/Dir alternam a opção (Shift+Enter retrocede, Ctrl+Enter abre lista pesquisável), H lê o item e Escape volta ao Roteiro Vivo."
        "Globais: F9 Pré-Voo, Ctrl+Shift+Z Histórico de Desfazer, Ctrl+Shift+D Modo Debug e F12 marca bug na Caixa-Preta."
    ),
}


@dataclass
class GenJob:
    id: str
    kind: str  # 'line' | 'segment'
    line_id: str
    speaker: Optional[str] = None
    force_new: bool = False
    start_word_id: Optional[str] = None
    end_word_id: Optional[str] = None
    segment_text: Optional[str] = None
    label: str = "personagem"
    auto_play: bool = False
