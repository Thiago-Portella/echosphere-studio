# Role: value
"""Especificações semânticas dos plugins GVST de espaço, modulação e saturação."""

from __future__ import annotations

from typing import Any, Dict

from backend.engine.vst.catalog_native_specs import make_plugin_param

GVST_FX_SPECS: Dict[str, Dict[str, Any]] = {
    "gmonobass": {
        "name": "GMonoBass — Centralizador Mono de Graves (GVST)",
        "description": "Converte todas as frequências graves abaixo do corte em mono puro, mantendo o peso centralizado e firme.",
        "params": [
            make_plugin_param("crossover_hz", "Frequência de Transição (Crossover)", "Frequências", 140.0, 40.0, 400.0, 10.0, 2.0, "Hz"),
            make_plugin_param("sub_gain_db", "Reforço de Graves", "Principais", 1.5, -6.0, 6.0, 0.5, 0.1, "dB"),
        ],
    },
    "gmulti": {
        "name": "GMulti — Compressor Multibanda de 3 Bandas & Stereo Enhancer (GVST)",
        "description": "Controla separadamente graves, médios e agudos da voz ou mixagem com ajuste de abertura estéreo.",
        "params": [
            make_plugin_param("low_comp_db", "Compressão de Graves (<200 Hz)", "Dinâmica", -16.0, -40.0, 0.0, 1.0, 0.2, "dB"),
            make_plugin_param("mid_comp_db", "Compressão de Médios (Voz)", "Dinâmica", -18.0, -40.0, 0.0, 1.0, 0.2, "dB"),
            make_plugin_param("high_comp_db", "Compressão de Agudos / De-Esser", "Dinâmica", -18.0, -40.0, 0.0, 1.0, 0.2, "dB"),
            make_plugin_param("stereo_width_pct", "Abertura Estéreo", "Espaço", 115.0, 0.0, 200.0, 5.0, 1.0, "%"),
        ],
    },
    "gpitchgate": {
        "name": "GPitchGate — Pitch Shifter Acoplado a Noise Gate (GVST)",
        "description": "Dispara uma camada de afinação alterada sempre que o volume supera o limiar configurado.",
        "params": [
            make_plugin_param("pitch_shift_st", "Mudança de Tom (Semitons)", "Frequências", -5.0, -12.0, 12.0, 0.5, 0.1, "st"),
            make_plugin_param("gate_thresh_db", "Limiar do Gate", "Dinâmica", -35.0, -60.0, -5.0, 1.0, 0.5, "dB"),
            make_plugin_param("wet_mix", "Mistura do Pitch (Wet)", "Saída/Mix", 50.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
    "grect": {
        "name": "GRect — Retificador de Onda / Distorção Robótica Oitavada (GVST)",
        "description": "Dobra a frequência fundamental por retificação de onda para criar timbres cibernéticos ou transmissões danificadas.",
        "params": [
            make_plugin_param("rectify_amount", "Intensidade de Retificação", "Principais", 65.0, 0.0, 100.0, 5.0, 1.0, "%"),
            make_plugin_param("low_cut_hz", "Filtro de Limpeza Grave", "Frequências", 120.0, 20.0, 500.0, 10.0, 2.0, "Hz"),
            make_plugin_param("wet_mix", "Mistura (Wet)", "Saída/Mix", 45.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
    "grevdly": {
        "name": "GRevDly — Reverse Delay Sobrenatural / Sonhos e Fantasmas (GVST)",
        "description": "Inverte janelas temporais do áudio criando ecos reversos etéreos para cenas de magia, memória ou assombração.",
        "params": [
            make_plugin_param("grain_ms", "Janela de Inversão", "Espaço", 220.0, 50.0, 800.0, 20.0, 5.0, "ms"),
            make_plugin_param("feedback_pct", "Realimentação Reversa", "Espaço", 30.0, 0.0, 85.0, 5.0, 1.0, "%"),
            make_plugin_param("wet_mix", "Mistura Reversa (Wet)", "Saída/Mix", 35.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
    "gsatmax": {
        "name": "GSatMax — Maximizer com Saturação Harmônica Quente (GVST)",
        "description": "Adiciona calor analógico de fita/válvula e presença vocal antes do estágio limitador.",
        "params": [
            make_plugin_param("drive_db", "Saturação de Entrada (Drive)", "Dinâmica", 4.0, 0.0, 15.0, 0.5, 0.1, "dB"),
            make_plugin_param("warmth_pct", "Harmônicos Pares (Warmth)", "Frequências", 55.0, 0.0, 100.0, 5.0, 1.0, "%"),
            make_plugin_param("ceiling_db", "Teto Final", "Saída/Mix", -0.8, -12.0, -0.1, 0.2, 0.05, "dBFS"),
        ],
    },
    "gsnap": {
        "name": "GSnap — Quantizador de Pitch & Efeito Voz Sintética (GVST)",
        "description": "Trava a frequência fundamental em degraus discretos para criar vozes de androides ou correção estilizada.",
        "params": [
            make_plugin_param("snap_speed_pct", "Velocidade de Trava (Snap)", "Principais", 90.0, 0.0, 100.0, 5.0, 1.0, "%"),
            make_plugin_param("quantize_hz", "Frequência Base doRobô", "Frequências", 180.0, 60.0, 440.0, 10.0, 2.0, "Hz"),
            make_plugin_param("wet_mix", "Mistura (Wet)", "Saída/Mix", 75.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
    "gspace": {
        "name": "GSpace — Reverb Estéreo Acústico de Ambientes (GVST)",
        "description": "Simula reflexões acústicas densas de salões, templos e ambientes amplos.",
        "params": [
            make_plugin_param("room_size_pct", "Tamanho do Salão", "Espaço", 55.0, 5.0, 100.0, 5.0, 1.0, "%"),
            make_plugin_param("decay_s", "Tempo de Reverberação (Decay)", "Espaço", 1.8, 0.2, 6.0, 0.2, 0.05, "s"),
            make_plugin_param("damping_pct", "Amortecimento de Agudos", "Frequências", 50.0, 0.0, 100.0, 5.0, 1.0, "%"),
            make_plugin_param("wet_mix", "Mistura de Reverb (Wet)", "Saída/Mix", 25.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
    "gstereo": {
        "name": "GStereo — Alargador de Imagem Estéreo Mid-Side (GVST)",
        "description": "Expande ou estreita o palco sonoro estéreo manipulando o canal lateral (Side) sem perder a fase central.",
        "params": [
            make_plugin_param("width_pct", "Largura Estéreo (Width)", "Espaço", 140.0, 0.0, 250.0, 5.0, 1.0, "%"),
            make_plugin_param("center_gain_db", "Nível do Centro (Mid)", "Principais", 0.0, -12.0, 6.0, 0.5, 0.1, "dB"),
        ],
    },
    "gtrichorus": {
        "name": "GTriChorus — Tri-Chorus Estéreo de 3 Fases (GVST)",
        "description": "Chorus tridimensional rico com três linhas de atraso defasadas em 120 graus para ambiências e vozes etéreas.",
        "params": [
            make_plugin_param("depth_ms", "Profundidade Tri-Fase", "Espaço", 15.0, 1.0, 40.0, 1.0, 0.2, "ms"),
            make_plugin_param("rate_hz", "Taxa de Modulação", "Frequências", 0.9, 0.1, 5.0, 0.1, 0.05, "Hz"),
            make_plugin_param("wet_mix", "Mistura (Wet)", "Saída/Mix", 40.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
}
