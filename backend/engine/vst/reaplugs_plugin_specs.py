# Role: value
"""Especificações semânticas dos 11 plugins da suíte ReaPlugs (REAPER)."""

from __future__ import annotations

from typing import Any, Dict

from backend.engine.vst.catalog_native_specs import make_plugin_param

REAPLUGS_SPECS: Dict[str, Dict[str, Any]] = {
    "reaeq": {
        "name": "ReaEQ — Equalizador Paramétrico de Precisão (ReaPlugs)",
        "description": "Equalizador cirúrgico multi-bandas para escultura tonal de vozes, efeitos e trilhas.",
        "params": [
            make_plugin_param("hp_freq_hz", "Filtro High-Pass", "Frequências", 80.0, 20.0, 500.0, 5.0, 1.0, "Hz"),
            make_plugin_param("low_mid_gain_db", "Ganho Médio-Grave (250 Hz)", "Frequências", -2.5, -15.0, 15.0, 0.5, 0.1, "dB"),
            make_plugin_param("high_presence_db", "Presença e Ar (4 kHz)", "Principais", 2.0, -12.0, 12.0, 0.5, 0.1, "dB"),
            make_plugin_param("output_gain_db", "Ganho de Saída", "Saída/Mix", 0.0, -12.0, 12.0, 0.5, 0.1, "dB"),
        ],
    },
    "reacomp": {
        "name": "ReaComp — Compressor Ultraconfigurável de Estúdio (ReaPlugs)",
        "description": "Compressor de referência com detecção RMS/Peak variável para controle absoluto de locuções.",
        "params": [
            make_plugin_param("threshold_db", "Limiar (Threshold)", "Principais", -18.0, -50.0, 0.0, 1.0, 0.2, "dB"),
            make_plugin_param("ratio", "Razão (Ratio)", "Dinâmica", 3.0, 1.0, 20.0, 0.5, 0.1, ":1"),
            make_plugin_param("attack_ms", "Ataque", "Dinâmica", 12.0, 0.5, 150.0, 2.0, 0.5, "ms"),
            make_plugin_param("release_ms", "Liberação (Release)", "Dinâmica", 110.0, 10.0, 1000.0, 10.0, 2.0, "ms"),
            make_plugin_param("rms_size_ms", "Janela RMS", "Dinâmica", 15.0, 0.0, 100.0, 2.0, 0.5, "ms"),
        ],
    },
    "realimit": {
        "name": "ReaLimit — Limitador Brickwall de Masterização (ReaPlugs)",
        "description": "Limitador transparente de parede de tijolos para garantir conformidade de picos na master final.",
        "params": [
            make_plugin_param("threshold_db", "Limiar de Limitação", "Dinâmica", -3.0, -24.0, 0.0, 0.5, 0.1, "dB"),
            make_plugin_param("ceiling_db", "Teto Brickwall (Ceiling)", "Saída/Mix", -1.0, -12.0, -0.1, 0.2, 0.05, "dBFS"),
            make_plugin_param("release_ms", "Recuperação Automática", "Dinâmica", 50.0, 5.0, 500.0, 5.0, 1.0, "ms"),
        ],
    },
    "reaverb": {
        "name": "ReaVerb — Reverb de Convolução e Espaços Reais (ReaPlugs)",
        "description": "Simula a resposta ao impulso acústica de ambientes reais com controle de pré-delay e absorção.",
        "params": [
            make_plugin_param("room_size_pct", "Dimensão Acústica", "Espaço", 65.0, 10.0, 100.0, 5.0, 1.0, "%"),
            make_plugin_param("pre_delay_ms", "Pré-Delay (Distância Inicial)", "Espaço", 25.0, 0.0, 150.0, 5.0, 1.0, "ms"),
            make_plugin_param("damping_hz", "Corte de Absorção Aguda", "Frequências", 4500.0, 800.0, 12000.0, 100.0, 25.0, "Hz"),
            make_plugin_param("wet_mix", "Mistura Convolutiva (Wet)", "Saída/Mix", 28.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
    "reaverbate": {
        "name": "ReaVerbate — Reverb Algorítmico Rápido de Sala (ReaPlugs)",
        "description": "Reverb leve de baixíssima latência ótimo para dar ar natural a vozes secas ou efeitos pontuais.",
        "params": [
            make_plugin_param("room_size_pct", "Tamanho da Sala", "Espaço", 45.0, 5.0, 100.0, 5.0, 1.0, "%"),
            make_plugin_param("dampen_pct", "Amortecimento (Dampen)", "Frequências", 60.0, 0.0, 100.0, 5.0, 1.0, "%"),
            make_plugin_param("stereo_width_pct", "Largura Estéreo", "Espaço", 100.0, 0.0, 150.0, 5.0, 1.0, "%"),
            make_plugin_param("wet_mix", "Mistura (Wet)", "Saída/Mix", 20.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
    "readelay": {
        "name": "ReaDelay — Multi-Tap Delay Estéreo (ReaPlugs)",
        "description": "Delay de múltiplos taps independentes para criar reflexões complexas de desfiladeiros, ruas e salões.",
        "params": [
            make_plugin_param("tap1_ms", "Atraso Tap 1 (Esquerda)", "Espaço", 180.0, 10.0, 1000.0, 10.0, 2.0, "ms"),
            make_plugin_param("tap2_ms", "Atraso Tap 2 (Direita)", "Espaço", 360.0, 10.0, 1500.0, 10.0, 2.0, "ms"),
            make_plugin_param("feedback_pct", "Realimentação (Feedback)", "Espaço", 30.0, 0.0, 85.0, 5.0, 1.0, "%"),
            make_plugin_param("lowpass_hz", "Filtro Low-Pass dos Taps", "Frequências", 3500.0, 500.0, 12000.0, 100.0, 25.0, "Hz"),
            make_plugin_param("wet_mix", "Mistura Multi-Tap (Wet)", "Saída/Mix", 25.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
    "reapitch": {
        "name": "ReaPitch — Pitch & Formant Shifter Profissional (ReaPlugs)",
        "description": "Altera afinação e formantes independentemente para caracterização vocal dramática sem perder dicção.",
        "params": [
            make_plugin_param("shift_semitones", "Transposição (Semitons)", "Principais", -4.0, -24.0, 24.0, 0.5, 0.1, "st"),
            make_plugin_param("formant_shift_st", "Correção/Deslocamento de Formante", "Frequências", -2.5, -12.0, 12.0, 0.5, 0.1, "st"),
            make_plugin_param("wet_mix", "Mistura (Dry/Wet)", "Saída/Mix", 100.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
    "reavoice": {
        "name": "ReaVoice — Harmonizador Coral de Múltiplas Vozes (ReaPlugs)",
        "description": "Gera vozes harmonizadas simultâneas para criar coros espectrais, multidões, entidades ou deuses.",
        "params": [
            make_plugin_param("voice1_shift_st", "Voz Harmônica 1 (Semitons)", "Principais", 4.0, -12.0, 12.0, 0.5, 0.1, "st"),
            make_plugin_param("voice2_shift_st", "Voz Harmônica 2 (Semitons)", "Principais", -5.0, -12.0, 12.0, 0.5, 0.1, "st"),
            make_plugin_param("stereo_spread_pct", "Espalhamento Estéreo do Coro", "Espaço", 80.0, 0.0, 100.0, 5.0, 1.0, "%"),
            make_plugin_param("wet_mix", "Nível das Harmonias (Wet)", "Saída/Mix", 45.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
    "reavocode": {
        "name": "ReaVocode — Vocoder Modulador de Voz Sintética (ReaPlugs)",
        "description": "Modula uma portadora sintetizada pela envoltória da voz humana para criar robôs, IAs e comunicadores espaciais.",
        "params": [
            make_plugin_param("carrier_freq_hz", "Frequência da Portadora", "Frequências", 130.0, 50.0, 400.0, 5.0, 1.0, "Hz"),
            make_plugin_param("num_bands", "Bandas de Resolução", "Frequências", 16.0, 4.0, 32.0, 2.0, 1.0, "bandas"),
            make_plugin_param("noise_mix_pct", "Mistura de Consoantes (Sibilância)", "Dinâmica", 15.0, 0.0, 60.0, 5.0, 1.0, "%"),
            make_plugin_param("wet_mix", "Mistura Vocoder (Wet)", "Saída/Mix", 85.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
    "reasurround": {
        "name": "ReaSurround — Panner Espacial Multicanal / Binaural (ReaPlugs)",
        "description": "Posiciona o som em ângulo azimutal, distância e difusão para imersão espacial com fones de ouvido.",
        "params": [
            make_plugin_param("azimuth_deg", "Ângulo Azimutal (-180 a +180)", "Espaço", -35.0, -180.0, 180.0, 5.0, 1.0, "deg"),
            make_plugin_param("distance_pct", "Distância do Ouvinte", "Espaço", 30.0, 0.0, 100.0, 5.0, 1.0, "%"),
            make_plugin_param("diffusion_pct", "Difusão Espacial", "Espaço", 40.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
    "reasurround2": {
        "name": "ReaSurroundPan — Espacializador 3D de Cena Sonora (ReaPlugs)",
        "description": "Controle tridimensional cartesiano (Eixo X, Profundidade Y e Elevação) com reflexões de sala integradas.",
        "params": [
            make_plugin_param("x_pan", "Posição Lateral (Eixo X)", "Espaço", 35.0, -100.0, 100.0, 5.0, 1.0, "%"),
            make_plugin_param("y_depth", "Profundidade Frontal/Traseira (Eixo Y)", "Espaço", 40.0, -100.0, 100.0, 5.0, 1.0, "%"),
            make_plugin_param("elevation_pct", "Elevação Vertical (Eixo Z)", "Espaço", 25.0, 0.0, 100.0, 5.0, 1.0, "%"),
            make_plugin_param("room_bleed_pct", "Reflexão Ambiental", "Saída/Mix", 20.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
}
