# Role: value
"""Especificações semânticas dos plugins GVST principais (gband a gmax)."""

from __future__ import annotations

from typing import Any, Dict

from backend.engine.vst.catalog_native_specs import make_plugin_param

GVST_CORE_SPECS: Dict[str, Dict[str, Any]] = {
    "gband": {
        "name": "GBand — Filtro Passa-Banda / Efeito Rádio e Telefone (GVST)",
        "description": "Isola uma faixa estreita de frequências, ideal para vozes pelo telefone, rádio amador ou interfone.",
        "params": [
            make_plugin_param("low_cut_hz", "Corte de Graves (Low Cut)", "Frequências", 350.0, 40.0, 2000.0, 20.0, 5.0, "Hz"),
            make_plugin_param("high_cut_hz", "Corte de Agudos (High Cut)", "Frequências", 3200.0, 800.0, 12000.0, 100.0, 20.0, "Hz"),
            make_plugin_param("mix", "Mistura (Dry/Wet)", "Saída/Mix", 100.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
    "gchorus": {
        "name": "GChorus — Chorus Estéreo de Espessamento Vocal (GVST)",
        "description": "Duplica e modula sutilmente a voz ou instrumento para criar efeito de coro ou dobra espacial.",
        "params": [
            make_plugin_param("depth_ms", "Profundidade de Modulação", "Espaço", 12.0, 1.0, 35.0, 1.0, 0.2, "ms"),
            make_plugin_param("rate_hz", "Velocidade do LFO (Rate)", "Frequências", 1.2, 0.1, 8.0, 0.2, 0.05, "Hz"),
            make_plugin_param("mix", "Mistura (Wet Mix)", "Saída/Mix", 35.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
    "gclip": {
        "name": "GClip — Ceifador de Picos & Soft Clipper Wave-Shaper (GVST)",
        "description": "Corta picos abruptos com curva suave ou rígida para aumentar o volume percebido sem estourar.",
        "params": [
            make_plugin_param("clip_ceiling_db", "Teto de Corte (Clip Ceiling)", "Principais", -1.5, -18.0, 0.0, 0.5, 0.1, "dBFS"),
            make_plugin_param("softness", "Suavidade do Joelho (Soft Knee)", "Dinâmica", 50.0, 0.0, 100.0, 5.0, 1.0, "%"),
            make_plugin_param("boost_db", "Ganho de Entrada", "Saída/Mix", 2.0, 0.0, 12.0, 0.5, 0.1, "dB"),
        ],
    },
    "gcomp": {
        "name": "GComp — Compressor Dinâmico com Limitador (GVST)",
        "description": "Compressor versátil para estabilizar a dinâmica de diálogos e efeitos sonoros.",
        "params": [
            make_plugin_param("threshold_db", "Limiar (Threshold)", "Principais", -18.0, -45.0, 0.0, 1.0, 0.2, "dB"),
            make_plugin_param("ratio", "Taxa de Compressão (Ratio)", "Dinâmica", 3.5, 1.0, 20.0, 0.5, 0.1, ":1"),
            make_plugin_param("attack_ms", "Ataque", "Dinâmica", 10.0, 0.5, 100.0, 2.0, 0.5, "ms"),
            make_plugin_param("release_ms", "Liberação (Release)", "Dinâmica", 100.0, 10.0, 1000.0, 10.0, 2.0, "ms"),
            make_plugin_param("makeup_db", "Ganho de Compensação (Makeup)", "Saída/Mix", 2.0, -6.0, 18.0, 0.5, 0.1, "dB"),
        ],
    },
    "gcomp2": {
        "name": "GComp2 — Compressor Transparente Rápido (GVST)",
        "description": "Compressor RMS simplificado de ajuste rápido para nivelamento automático de locuções.",
        "params": [
            make_plugin_param("threshold_db", "Limiar (Threshold)", "Principais", -16.0, -40.0, 0.0, 1.0, 0.2, "dB"),
            make_plugin_param("ratio", "Taxa (Ratio)", "Dinâmica", 2.5, 1.0, 15.0, 0.5, 0.1, ":1"),
            make_plugin_param("smoothness", "Suavidade Óptica", "Dinâmica", 60.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
    "gdelay": {
        "name": "GDelay — Delay Estéreo com Filtro de Feedback (GVST)",
        "description": "Gera repetições e ecos controlados para ambientes amplos, cavernas ou efeitos dramáticos.",
        "params": [
            make_plugin_param("delay_ms", "Tempo de Atraso (Delay)", "Espaço", 240.0, 10.0, 1500.0, 10.0, 2.0, "ms"),
            make_plugin_param("feedback_pct", "Realimentação (Feedback)", "Espaço", 35.0, 0.0, 90.0, 5.0, 1.0, "%"),
            make_plugin_param("tone_hz", "Filtro de Agudos do Eco", "Frequências", 4000.0, 500.0, 12000.0, 100.0, 25.0, "Hz"),
            make_plugin_param("wet_mix", "Mistura do Eco (Wet)", "Saída/Mix", 25.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
    "gduckdly": {
        "name": "GDuckDly — Ducking Delay Inteligente para Voz (GVST)",
        "description": "Abaixa automaticamente o volume do eco enquanto o personagem fala e faz o eco surgir apenas nas pausas.",
        "params": [
            make_plugin_param("delay_ms", "Tempo do Eco", "Espaço", 300.0, 30.0, 1200.0, 15.0, 3.0, "ms"),
            make_plugin_param("duck_threshold_db", "Limiar de Ducking da Voz", "Dinâmica", -24.0, -50.0, -5.0, 1.0, 0.5, "dB"),
            make_plugin_param("duck_amount_db", "Atenuação durante a Fala", "Dinâmica", -14.0, -36.0, 0.0, 1.0, 0.5, "dB"),
            make_plugin_param("wet_mix", "Nível do Eco nas Pausas", "Saída/Mix", 32.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
    "gform": {
        "name": "GForm — Modulador de Formantes Vocais & Criaturas (GVST)",
        "description": "Altera o tamanho percebido do trato vocal e a afinação para criar vozes de gigantes, monstros, crianças ou seres fantásticos.",
        "params": [
            make_plugin_param("formant_shift_st", "Deslocamento de Formante (Trato Vocal)", "Frequências", -3.0, -12.0, 12.0, 0.5, 0.1, "st"),
            make_plugin_param("pitch_shift_st", "Afinação (Pitch Shift)", "Principais", -2.0, -12.0, 12.0, 0.5, 0.1, "st"),
            make_plugin_param("resonance", "Ressonância Laríngea", "Frequências", 45.0, 0.0, 100.0, 5.0, 1.0, "%"),
            make_plugin_param("mix", "Mistura (Dry/Wet)", "Saída/Mix", 100.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
    "ggate": {
        "name": "GGate — Noise Gate Silenciador de Ruído de Fundo (GVST)",
        "description": "Atenua chiados e ruído de sala nos momentos de silêncio entre as palavras.",
        "params": [
            make_plugin_param("threshold_db", "Limiar de Abertura (Threshold)", "Principais", -40.0, -70.0, -10.0, 1.0, 0.5, "dB"),
            make_plugin_param("attack_ms", "Ataque de Abertura", "Dinâmica", 5.0, 0.5, 50.0, 1.0, 0.2, "ms"),
            make_plugin_param("release_ms", "Fechamento Suave (Release)", "Dinâmica", 85.0, 10.0, 500.0, 10.0, 2.0, "ms"),
            make_plugin_param("floor_db", "Atenuação no Silêncio (Floor)", "Dinâmica", -28.0, -60.0, 0.0, 2.0, 0.5, "dB"),
        ],
    },
    "ggrain": {
        "name": "GGrain — Ressintetizador Granular Sci-Fi (GVST)",
        "description": "Fragmenta o áudio em microgrãos para criar texturas futuristas, teletransporte ou desintegração dimensional.",
        "params": [
            make_plugin_param("grain_size_ms", "Tamanho do Grão", "Espaço", 45.0, 10.0, 200.0, 5.0, 1.0, "ms"),
            make_plugin_param("density_pct", "Densidade Granular", "Principais", 70.0, 10.0, 100.0, 5.0, 1.0, "%"),
            make_plugin_param("pitch_scatter", "Dispersão Harmônica", "Frequências", 15.0, 0.0, 100.0, 5.0, 1.0, "%"),
            make_plugin_param("wet_mix", "Mistura Granular (Wet)", "Saída/Mix", 45.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
    "ghi": {
        "name": "GHi — Filtro High-Pass Ressonante Anti-Pufes (GVST)",
        "description": "Remove subgraves, vento e pufes de microfone com controle de ressonância no ponto de corte.",
        "params": [
            make_plugin_param("cutoff_hz", "Frequência de Corte", "Frequências", 100.0, 20.0, 1000.0, 10.0, 2.0, "Hz"),
            make_plugin_param("resonance_q", "Ressonância (Q)", "Frequências", 1.2, 0.5, 6.0, 0.2, 0.05, "Q"),
            make_plugin_param("mix", "Mistura (Dry/Wet)", "Saída/Mix", 100.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
    "glow": {
        "name": "GLow — Filtro Low-Pass de Oclusão / Som Atrás da Parede (GVST)",
        "description": "Abafa os agudos para simular som vindo de outro cômodo, atrás de uma porta fechada ou debaixo d'água.",
        "params": [
            make_plugin_param("cutoff_hz", "Frequência de Corte de Agudos", "Frequências", 850.0, 150.0, 8000.0, 50.0, 10.0, "Hz"),
            make_plugin_param("resonance_q", "Ressonância (Q)", "Frequências", 1.0, 0.5, 5.0, 0.2, 0.05, "Q"),
            make_plugin_param("mix", "Mistura (Dry/Wet)", "Saída/Mix", 100.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
    "gmax": {
        "name": "GMax — Maximizer de Volume & Limitador de Segurança (GVST)",
        "description": "Eleva a densidade sonora de trilhas e efeitos impedindo qualquer ultrapassagem do teto digital.",
        "params": [
            make_plugin_param("drive_db", "Ganho de Impulso (Drive)", "Dinâmica", 3.0, 0.0, 15.0, 0.5, 0.1, "dB"),
            make_plugin_param("ceiling_db", "Teto de Saída (Ceiling)", "Saída/Mix", -0.5, -12.0, -0.1, 0.2, 0.05, "dBFS"),
            make_plugin_param("release_ms", "Tempo de Recuperação", "Dinâmica", 60.0, 10.0, 500.0, 10.0, 2.0, "ms"),
        ],
    },
}
