# Role: value
"""Especificações dos 21 plugins Nyquist (.ny) e consolidação do catálogo importado."""

from __future__ import annotations

from typing import Any, Dict

from backend.engine.vst.catalog_native_specs import make_plugin_param
from backend.engine.vst.gvst_core_specs import GVST_CORE_SPECS
from backend.engine.vst.gvst_fx_specs import GVST_FX_SPECS
from backend.engine.vst.reaplugs_plugin_specs import REAPLUGS_SPECS

NYQUIST_SPECS: Dict[str, Dict[str, Any]] = {
    "clipfix": {
        "name": "ClipFix — Reconstrutor de Picos Estourados / Clipados (Nyquist)",
        "description": "Detecta topos de onda achatados por saturação e reconstrói a curvatura natural por interpolação.",
        "params": [
            make_plugin_param("threshold_pct", "Limiar de Detecção de Clipping", "Dinâmica", 95.0, 70.0, 99.9, 1.0, 0.2, "%"),
            make_plugin_param("reduce_gain_db", "Margem de Segurança (Headroom)", "Saída/Mix", -3.0, -12.0, 0.0, 0.5, 0.1, "dB"),
        ],
    },
    "noisegate": {
        "name": "NoiseGate Avançado — Porta de Ruído com Filtro (Nyquist)",
        "description": "Gate de precisão com filtro de corte grave integrado para limpeza profunda de gravações caseiras.",
        "params": [
            make_plugin_param("gate_thresh_db", "Limiar do Gate", "Principais", -42.0, -70.0, -15.0, 1.0, 0.5, "dB"),
            make_plugin_param("level_reduction_db", "Redução de Ruído", "Dinâmica", -24.0, -60.0, 0.0, 2.0, 0.5, "dB"),
            make_plugin_param("low_cut_hz", "Filtro de Corte Grave", "Frequências", 80.0, 20.0, 300.0, 5.0, 1.0, "Hz"),
        ],
    },
    "trimsilence": {
        "name": "TrimSilence — Atenuador de Bordas de Silêncio (Nyquist)",
        "description": "Suaviza e limpa resíduos de ruído nas bordas iniciais e finais de cada segmento de áudio.",
        "params": [
            make_plugin_param("threshold_db", "Limiar de Silêncio", "Principais", -48.0, -75.0, -20.0, 1.0, 0.5, "dB"),
            make_plugin_param("min_silence_ms", "Janela Mínima", "Dinâmica", 200.0, 20.0, 1000.0, 20.0, 5.0, "ms"),
        ],
    },
    "repair_channel": {
        "name": "RepairChannel — Reparador de Canal Estéreo Danificado (Nyquist)",
        "description": "Corrige falhas, cliques ou perda de sinal em um dos lados do par estéreo copiando ou interpolando do canal íntegro.",
        "params": [
            make_plugin_param("repair_mode", "Modo (1=Esq->Dir, 2=Dir->Esq, 3=Auto)", "Principais", 3.0, 1.0, 3.0, 1.0, 1.0, ""),
            make_plugin_param("blend_pct", "Intensidade do Reparo", "Saída/Mix", 100.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
    "pseudostereo": {
        "name": "PseudoStereo — Conversor Mono para Estéreo Amplo (Nyquist)",
        "description": "Transforma gravações mono em um campo estéreo rico e natural usando defasagem complementar sem cancelar em mono.",
        "params": [
            make_plugin_param("delay_ms", "Defasagem Acústica", "Espaço", 8.5, 1.0, 25.0, 0.5, 0.1, "ms"),
            make_plugin_param("effect_mix_pct", "Abertura Pseudo-Estéreo", "Saída/Mix", 65.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
    "widener": {
        "name": "StereoWidener — Expansor de Largura Estéreo (Nyquist)",
        "description": "Amplia a imagem estéreo de ambiências e trilhas musicais mantendo os graves centrados.",
        "params": [
            make_plugin_param("width_factor_pct", "Fator de Expansão Lateral", "Espaço", 145.0, 50.0, 250.0, 5.0, 1.0, "%"),
            make_plugin_param("crossover_hz", "Preservação de Graves Abaixo de", "Frequências", 180.0, 40.0, 500.0, 10.0, 2.0, "Hz"),
        ],
    },
    "basstocenter": {
        "name": "BassToCenter — Centralizador Acústico de Graves (Nyquist)",
        "description": "Direciona a energia de baixa frequência para o centro fantasma para dar clareza à mixagem binaural.",
        "params": [
            make_plugin_param("cutoff_hz", "Frequência Limite dos Graves", "Frequências", 150.0, 50.0, 400.0, 10.0, 2.0, "Hz"),
            make_plugin_param("mono_strength_pct", "Força de Centralização", "Espaço", 100.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
    "channel-mixer": {
        "name": "ChannelMixer — Matriz de Roteamento Estéreo L/R (Nyquist)",
        "description": "Permite misturar, inverter ou aplicar crossfeed binaural entre os canais esquerdo e direito.",
        "params": [
            make_plugin_param("left_to_left_pct", "Esquerda na Esquerda", "Espaço", 90.0, -100.0, 100.0, 5.0, 1.0, "%"),
            make_plugin_param("right_to_left_pct", "Direita na Esquerda (Crossfeed)", "Espaço", 15.0, -100.0, 100.0, 5.0, 1.0, "%"),
            make_plugin_param("left_to_right_pct", "Esquerda na Direita (Crossfeed)", "Espaço", 15.0, -100.0, 100.0, 5.0, 1.0, "%"),
            make_plugin_param("right_to_right_pct", "Direita na Direita", "Espaço", 90.0, -100.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
    "panlfo2a": {
        "name": "PanLFO — Movimento Panorâmico Automático por LFO (Nyquist)",
        "description": "Faz o som oscilar suavemente entre a esquerda e a direita para efeitos de voo, tontura ou espíritos.",
        "params": [
            make_plugin_param("lfo_freq_hz", "Velocidade de Oscilação", "Frequências", 0.6, 0.05, 5.0, 0.1, 0.02, "Hz"),
            make_plugin_param("pan_width_pct", "Amplitude do Movimento", "Espaço", 80.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
    "panramp": {
        "name": "PanRamp — Rampa de Travessia Panorâmica Contínua (Nyquist)",
        "description": "Move progressivamente o som de um ponto inicial a um ponto final do campo estéreo ao longo da fala/efeito.",
        "params": [
            make_plugin_param("start_pan", "Pan Inicial (-100=Esq, +100=Dir)", "Espaço", -80.0, -100.0, 100.0, 5.0, 1.0, "%"),
            make_plugin_param("end_pan", "Pan Final (-100=Esq, +100=Dir)", "Espaço", 80.0, -100.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
    "vocoder": {
        "name": "Vocoder Clássico — Voz de Robô / Ciborgue (Nyquist)",
        "description": "Aplica síntese vocoder por banco de filtros para transformar locuções em vozes mecânicas ou alienígenas.",
        "params": [
            make_plugin_param("carrier_hz", "Tom do Sintetizador (Carrier)", "Frequências", 110.0, 50.0, 350.0, 5.0, 1.0, "Hz"),
            make_plugin_param("bands", "Número de Bandas", "Frequências", 12.0, 4.0, 24.0, 1.0, 1.0, "bandas"),
            make_plugin_param("radar_mix_pct", "Mistura Vocoder", "Saída/Mix", 80.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
    "vocalrediso": {
        "name": "VocalRedIso — Isolador / Redutor de Voz Central (Nyquist)",
        "description": "Extrai ou atenua o canal central de diálogos/vocais em relação à ambiência lateral.",
        "params": [
            make_plugin_param("isolation_strength_pct", "Intensidade (Positivo=Isolar, Negativo=Remover)", "Principais", 75.0, -100.0, 100.0, 5.0, 1.0, "%"),
            make_plugin_param("low_cut_hz", "Limite Grave da Voz", "Frequências", 120.0, 50.0, 500.0, 10.0, 2.0, "Hz"),
            make_plugin_param("high_cut_hz", "Limite Agudo da Voz", "Frequências", 8000.0, 2000.0, 14000.0, 200.0, 50.0, "Hz"),
        ],
    },
    "dualtapedecks": {
        "name": "DualTapeDecks — Simulador de Fita Analógica / Wow & Flutter (Nyquist)",
        "description": "Recria a oscilação orgânica de gravadores de rolo antigos para flashbacks, fitas cassete ou diários de áudio.",
        "params": [
            make_plugin_param("wow_rate_hz", "Oscilação Lenta (Wow)", "Frequências", 1.5, 0.2, 6.0, 0.2, 0.05, "Hz"),
            make_plugin_param("flutter_depth_ms", "Profundidade da Instabilidade", "Espaço", 3.5, 0.2, 15.0, 0.5, 0.1, "ms"),
            make_plugin_param("warmth_pct", "Saturação de Fita Magnética", "Dinâmica", 50.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
    "delaypit": {
        "name": "DelayPitch — Eco com Mudança Progressiva de Tom (Nyquist)",
        "description": "Cada repetição do eco sobe ou desce de afinação, excelente para feitiços, quedas em abismos ou alucinações.",
        "params": [
            make_plugin_param("delay_ms", "Tempo entre Ecos", "Espaço", 220.0, 40.0, 800.0, 10.0, 2.0, "ms"),
            make_plugin_param("pitch_step_st", "Mudança de Tom por Eco", "Frequências", 2.0, -12.0, 12.0, 0.5, 0.1, "st"),
            make_plugin_param("feedback_pct", "Realimentação", "Espaço", 40.0, 10.0, 85.0, 5.0, 1.0, "%"),
        ],
    },
    "delayreb": {
        "name": "DelayReverb — Eco Difuso com Cauda de Reverb (Nyquist)",
        "description": "Combina repetições de delay com uma nuvem difusa de reverberação para grandes espaços abertos.",
        "params": [
            make_plugin_param("delay_ms", "Atraso Principal", "Espaço", 260.0, 50.0, 1000.0, 15.0, 3.0, "ms"),
            make_plugin_param("diffusion_pct", "Difusão da Cauda", "Espaço", 65.0, 0.0, 100.0, 5.0, 1.0, "%"),
            make_plugin_param("wet_mix", "Mistura (Wet)", "Saída/Mix", 30.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
    "bouncingball": {
        "name": "BouncingBall — Eco Acelerado de Bola Quicando (Nyquist)",
        "description": "Gera repetições que ficam progressivamente mais rápidas como um objeto quicando no chão.",
        "params": [
            make_plugin_param("initial_delay_ms", "Atraso do Primeiro Quique", "Espaço", 280.0, 50.0, 800.0, 15.0, 3.0, "ms"),
            make_plugin_param("bounces", "Número de Quiques", "Principais", 6.0, 2.0, 15.0, 1.0, 1.0, ""),
            make_plugin_param("decay_pct", "Amortecimento por Quique", "Dinâmica", 75.0, 30.0, 95.0, 5.0, 1.0, "%"),
        ],
    },
    "studiofadeout": {
        "name": "StudioFadeOut — Fade-Out Musical com Curva em S (Nyquist)",
        "description": "Aplica um encerramento suave na parte final do áudio com atenuação progressiva de agudos.",
        "params": [
            make_plugin_param("fade_tail_pct", "Porcentagem Final do Fade", "Principais", 35.0, 5.0, 100.0, 5.0, 1.0, "%"),
            make_plugin_param("high_cut_sweep_hz", "Filtro Suave Final", "Frequências", 2500.0, 500.0, 10000.0, 100.0, 25.0, "Hz"),
        ],
    },
    "firex": {
        "name": "FireX — Gerador Procedural de Fogueira e Crepitar de Fogo (Nyquist)",
        "description": "Sintetiza e mistura crepitar de brasas e chamas orgânicas na camada ou cena.",
        "params": [
            make_plugin_param("crackle_density_pct", "Densidade de Estalos da Brasa", "Principais", 60.0, 10.0, 100.0, 5.0, 1.0, "%"),
            make_plugin_param("flame_rumble_db", "Corpo Grave da Chama", "Frequências", -12.0, -30.0, 0.0, 1.0, 0.5, "dB"),
            make_plugin_param("mix_pct", "Nível da Fogueira na Mix", "Saída/Mix", 25.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
    "surf-lfo": {
        "name": "SurfLFO — Gerador de Ondas do Mar e Maré Costeira (Nyquist)",
        "description": "Sintetiza o vaivém rítmico de ondas quebrando na praia para ambiências litorâneas.",
        "params": [
            make_plugin_param("wave_period_s", "Período entre Ondas", "Espaço", 5.0, 1.5, 12.0, 0.5, 0.1, "s"),
            make_plugin_param("foam_bright_hz", "Brilho da Espuma", "Frequências", 1800.0, 500.0, 6000.0, 100.0, 25.0, "Hz"),
            make_plugin_param("mix_pct", "Nível do Mar na Mix", "Saída/Mix", 25.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
    "surf-oxy": {
        "name": "SurfOxy — Gerador de Vento Oceânico e Ressaca (Nyquist)",
        "description": "Gera rajadas atmosféricas de vento costeiro e ressaca marítima em estéreo.",
        "params": [
            make_plugin_param("wind_sweep_hz", "Frequência Central do Vento", "Frequências", 900.0, 200.0, 3500.0, 50.0, 10.0, "Hz"),
            make_plugin_param("stereo_spread_pct", "Abertura Estéreo Oceânica", "Espaço", 90.0, 0.0, 100.0, 5.0, 1.0, "%"),
            make_plugin_param("mix_pct", "Nível do Vento na Mix", "Saída/Mix", 25.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
    "chimesdelay3": {
        "name": "ChimesDelay — Textura Cristalina de Sinos de Vento Espaciais (Nyquist)",
        "description": "Adiciona ressonâncias harmônicas cristalinas moduladas para atmosferas mágicas e sonhos.",
        "params": [
            make_plugin_param("shimmer_freq_hz", "Frequência Cristalina", "Frequências", 2200.0, 800.0, 6000.0, 100.0, 25.0, "Hz"),
            make_plugin_param("delay_ms", "Espaçamento dos Sinos", "Espaço", 190.0, 50.0, 600.0, 10.0, 2.0, "ms"),
            make_plugin_param("mix_pct", "Mistura Cristalina (Wet)", "Saída/Mix", 30.0, 0.0, 100.0, 5.0, 1.0, "%"),
        ],
    },
}

IMPORTED_PLUGIN_SPECS: Dict[str, Dict[str, Any]] = {
    **GVST_CORE_SPECS,
    **GVST_FX_SPECS,
    **REAPLUGS_SPECS,
    **NYQUIST_SPECS,
}
