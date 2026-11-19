# Role: service
from __future__ import annotations

import math
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
from scipy import signal

from backend.engine.biquad_envelope_dsp import apply_iir_compressor, apply_iir_noise_gate, apply_peaking_biquad
from backend.engine.spatial_stack_policy import (
    ACOUSTIC_PAINTER_PLUGIN_ID,
    ACOUSTIC_PAINTER_SPEC,
    process_acoustic_painter_plugin,
)
from backend.engine.vst2_native_bridge import Vst2NativeBridge
from backend.engine.vst_dsp_fallbacks_policy import (
    apply_chorus_or_tape,
    apply_gduckdly,
    apply_ggrain_or_grevdly,
    apply_gmonobass_or_basstocenter,
    apply_gmulti_multiband,
    apply_lookahead_limiter,
    apply_pitch_shift_preserve_duration,
    apply_sos_stereo,
    apply_spatial_pan_equal_power,
    apply_vocalrediso,
    normalize_stereo_f32,
    restore_stereo_shape,
    safe_butter,
)
from backend.models.project import PluginInstance, PluginParameter

_PROPRIETARY_HOST_ONLY_DLL_KEYS = frozenset({
    "reaeq", "reacomp", "realimit", "reaverb", "reaverbate",
    "readelay", "reapitch", "reavoice", "reavocode", "reasurround", "reasurround2",
})
_NO_AUTO_GAIN_KEYS = frozenset({
    "ggate", "noisegate", "trimsilence", "noise-gate-debreath",
    "glow", "gband", "acoustic-painter",
    "reasurround", "reasurround2", "panlfo2a", "panramp",
})


def _log_norm(val: float, lo: float, hi: float) -> float:
    v = max(lo, min(hi, float(val)))
    return math.log10(v / lo) / math.log10(hi / lo)


def _lin_norm(val: float, lo: float, hi: float) -> float:
    return max(0.0, min(1.0, (float(val) - lo) / max(1e-9, hi - lo)))



def _param(
    pid: str,
    name: str,
    category: str,
    value: float,
    min_value: float,
    max_value: float,
    step: float = 1.0,
    fine_step: float = 0.2,
    unit: str = "",
) -> PluginParameter:
    return PluginParameter(
        id=pid,
        name=name,
        category=category,
        value=value,
        min_value=min_value,
        max_value=max_value,
        step=step,
        fine_step=fine_step,
        unit=unit,
    )


class VstHostEngine:
    """
    Host Headless de Plugins VST/VST3, Nyquist (.ny) e Cadeia de Efeitos Nativos Acessível:
    - Escaneia plugins copiados para o workspace (assets/plugins e assets/plugins/nyquist)
      e fornece uma suíte completa de plugins nativos sempre disponíveis.
    - Classifica automaticamente qualquer parâmetro em 5 categorias semânticas:
      [Principais, Dinâmica, Frequências, Espaço, Saída/Mix] para evitar listas cegas no NVDA.
    - Aplica Auto-Gain Match (compensação automática de LUFS/RMS) para evitar distorção
      ou ilusão psicoacústica de volume ao ligar/desligar um efeito.
    """

    NATIVE_CATALOG: List[Dict[str, Any]] = [
        {
            "plugin_id": "native.vocal_clarity_eq",
            "name": "Equalizador de Clareza Vocal (3 Bandas + High-Pass)",
            "format": "NATIVE_DSP",
            "description": "Remove graves embolados e destaca a inteligibilidade da fala.",
            "default_params": [
                _param("low_cut_hz", "Corte de Graves (High-Pass)", "Frequências", 85.0, 20.0, 300.0, 5.0, 1.0, "Hz"),
                _param("mud_cut_db", "Corte de Embolamento (250 Hz)", "Frequências", -3.0, -12.0, 6.0, 0.5, 0.1, "dB"),
                _param("presence_boost_db", "Brilho e Presença (3.5 kHz)", "Principais", 2.5, -6.0, 9.0, 0.5, 0.1, "dB"),
            ],
        },
        {
            "plugin_id": "native.studio_compressor",
            "name": "Compressor Dinâmico Transparente",
            "format": "NATIVE_DSP",
            "description": "Nivela o volume da voz ou efeitos sonoros sem esmagar a interpretação.",
            "default_params": [
                _param("threshold_db", "Limiar (Threshold)", "Principais", -18.0, -45.0, 0.0, 1.0, 0.2, "dB"),
                _param("ratio", "Taxa de Compressão (Ratio)", "Dinâmica", 3.0, 1.0, 20.0, 0.5, 0.1, ":1"),
                _param("attack_ms", "Tempo de Ataque", "Dinâmica", 15.0, 1.0, 100.0, 2.0, 0.5, "ms"),
                _param("release_ms", "Tempo de Liberação (Release)", "Dinâmica", 120.0, 20.0, 1000.0, 10.0, 2.0, "ms"),
            ],
        },
        {
            "plugin_id": "native.story_reverb",
            "name": "Reverb Acústico de Cenário (Salas e Cavernas)",
            "format": "NATIVE_DSP",
            "description": "Cria sensação realista de espaço físico para áudio-dramas.",
            "default_params": [
                _param("room_size", "Tamanho do Ambiente", "Principais", 45.0, 5.0, 100.0, 5.0, 1.0, "%"),
                _param("damping", "Absorção de Agudos (Damping)", "Frequências", 60.0, 0.0, 100.0, 5.0, 1.0, "%"),
                _param("wet_mix", "Mistura de Efeito (Wet Mix)", "Espaço", 22.0, 0.0, 100.0, 2.0, 0.5, "%"),
            ],
        },
        {
            "plugin_id": "native.noise_gate_debreath",
            "name": "Redutor de Ruído de Fundo e Respirações (Gate Suave)",
            "format": "NATIVE_DSP",
            "description": "Atenua automaticamente o ruído de sala nos intervalos de fala.",
            "default_params": [
                _param("threshold_db", "Limiar de Silêncio", "Principais", -38.0, -65.0, -15.0, 1.0, 0.5, "dB"),
                _param("reduction_db", "Atenuação Máxima", "Dinâmica", -14.0, -40.0, 0.0, 1.0, 0.5, "dB"),
            ],
        },
        {
            "plugin_id": "native.master_limiter",
            "name": "Limitador de Segurança Broadcast (-1.0 dBTP)",
            "format": "NATIVE_DSP",
            "description": "Impede qualquer distorção digital e normaliza o volume para plataformas de podcast.",
            "default_params": [
                _param("ceiling_db", "Teto Máximo (Ceiling)", "Principais", -1.0, -6.0, -0.1, 0.2, 0.1, "dBFS"),
                _param("boost_db", "Ganho de Entrada (Drive)", "Dinâmica", 2.0, 0.0, 12.0, 0.5, 0.1, "dB"),
            ],
        },
        ACOUSTIC_PAINTER_SPEC,
    ]

    # Metadados semânticos e parâmetros acessíveis para os 55 plugins importados para assets/plugins
    IMPORTED_PLUGIN_SPECS: Dict[str, Dict[str, Any]] = {
        # --- SUÍTE GVST (Audacity) ---
        "gband": {
            "name": "GBand — Filtro Passa-Banda / Efeito Rádio e Telefone (GVST)",
            "description": "Isola uma faixa estreita de frequências, ideal para vozes pelo telefone, rádio amador ou interfone.",
            "params": [
                _param("low_cut_hz", "Corte de Graves (Low Cut)", "Frequências", 350.0, 40.0, 2000.0, 20.0, 5.0, "Hz"),
                _param("high_cut_hz", "Corte de Agudos (High Cut)", "Frequências", 3200.0, 800.0, 12000.0, 100.0, 20.0, "Hz"),
                _param("mix", "Mistura (Dry/Wet)", "Saída/Mix", 100.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        "gchorus": {
            "name": "GChorus — Chorus Estéreo de Espessamento Vocal (GVST)",
            "description": "Duplica e modula sutilmente a voz ou instrumento para criar efeito de coro ou dobra espacial.",
            "params": [
                _param("depth_ms", "Profundidade de Modulação", "Espaço", 12.0, 1.0, 35.0, 1.0, 0.2, "ms"),
                _param("rate_hz", "Velocidade do LFO (Rate)", "Frequências", 1.2, 0.1, 8.0, 0.2, 0.05, "Hz"),
                _param("mix", "Mistura (Wet Mix)", "Saída/Mix", 35.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        "gclip": {
            "name": "GClip — Ceifador de Picos & Soft Clipper Wave-Shaper (GVST)",
            "description": "Corta picos abruptos com curva suave ou rígida para aumentar o volume percebido sem estourar.",
            "params": [
                _param("clip_ceiling_db", "Teto de Corte (Clip Ceiling)", "Principais", -1.5, -18.0, 0.0, 0.5, 0.1, "dBFS"),
                _param("softness", "Suavidade do Joelho (Soft Knee)", "Dinâmica", 50.0, 0.0, 100.0, 5.0, 1.0, "%"),
                _param("boost_db", "Ganho de Entrada", "Saída/Mix", 2.0, 0.0, 12.0, 0.5, 0.1, "dB"),
            ],
        },
        "gcomp": {
            "name": "GComp — Compressor Dinâmico com Limitador (GVST)",
            "description": "Compressor versátil para estabilizar a dinâmica de diálogos e efeitos sonoros.",
            "params": [
                _param("threshold_db", "Limiar (Threshold)", "Principais", -18.0, -45.0, 0.0, 1.0, 0.2, "dB"),
                _param("ratio", "Taxa de Compressão (Ratio)", "Dinâmica", 3.5, 1.0, 20.0, 0.5, 0.1, ":1"),
                _param("attack_ms", "Ataque", "Dinâmica", 10.0, 0.5, 100.0, 2.0, 0.5, "ms"),
                _param("release_ms", "Liberação (Release)", "Dinâmica", 100.0, 10.0, 1000.0, 10.0, 2.0, "ms"),
                _param("makeup_db", "Ganho de Compensação (Makeup)", "Saída/Mix", 2.0, -6.0, 18.0, 0.5, 0.1, "dB"),
            ],
        },
        "gcomp2": {
            "name": "GComp2 — Compressor Transparente Rápido (GVST)",
            "description": "Compressor RMS simplificado de ajuste rápido para nivelamento automático de locuções.",
            "params": [
                _param("threshold_db", "Limiar (Threshold)", "Principais", -16.0, -40.0, 0.0, 1.0, 0.2, "dB"),
                _param("ratio", "Taxa (Ratio)", "Dinâmica", 2.5, 1.0, 15.0, 0.5, 0.1, ":1"),
                _param("smoothness", "Suavidade Óptica", "Dinâmica", 60.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        "gdelay": {
            "name": "GDelay — Delay Estéreo com Filtro de Feedback (GVST)",
            "description": "Gera repetições e ecos controlados para ambientes amplos, cavernas ou efeitos dramáticos.",
            "params": [
                _param("delay_ms", "Tempo de Atraso (Delay)", "Espaço", 240.0, 10.0, 1500.0, 10.0, 2.0, "ms"),
                _param("feedback_pct", "Realimentação (Feedback)", "Espaço", 35.0, 0.0, 90.0, 5.0, 1.0, "%"),
                _param("tone_hz", "Filtro de Agudos do Eco", "Frequências", 4000.0, 500.0, 12000.0, 100.0, 25.0, "Hz"),
                _param("wet_mix", "Mistura do Eco (Wet)", "Saída/Mix", 25.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        "gduckdly": {
            "name": "GDuckDly — Ducking Delay Inteligente para Voz (GVST)",
            "description": "Abaixa automaticamente o volume do eco enquanto o personagem fala e faz o eco surgir apenas nas pausas.",
            "params": [
                _param("delay_ms", "Tempo do Eco", "Espaço", 300.0, 30.0, 1200.0, 15.0, 3.0, "ms"),
                _param("duck_threshold_db", "Limiar de Ducking da Voz", "Dinâmica", -24.0, -50.0, -5.0, 1.0, 0.5, "dB"),
                _param("duck_amount_db", "Atenuação durante a Fala", "Dinâmica", -14.0, -36.0, 0.0, 1.0, 0.5, "dB"),
                _param("wet_mix", "Nível do Eco nas Pausas", "Saída/Mix", 32.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        "gform": {
            "name": "GForm — Modulador de Formantes Vocais & Criaturas (GVST)",
            "description": "Altera o tamanho percebido do trato vocal e a afinação para criar vozes de gigantes, monstros, crianças ou seres fantásticos.",
            "params": [
                _param("formant_shift_st", "Deslocamento de Formante (Trato Vocal)", "Frequências", -3.0, -12.0, 12.0, 0.5, 0.1, "st"),
                _param("pitch_shift_st", "Afinação (Pitch Shift)", "Principais", -2.0, -12.0, 12.0, 0.5, 0.1, "st"),
                _param("resonance", "Ressonância Laríngea", "Frequências", 45.0, 0.0, 100.0, 5.0, 1.0, "%"),
                _param("mix", "Mistura (Dry/Wet)", "Saída/Mix", 100.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        "ggate": {
            "name": "GGate — Noise Gate Silenciador de Ruído de Fundo (GVST)",
            "description": "Atenua chiados e ruído de sala nos momentos de silêncio entre as palavras.",
            "params": [
                _param("threshold_db", "Limiar de Abertura (Threshold)", "Principais", -40.0, -70.0, -10.0, 1.0, 0.5, "dB"),
                _param("attack_ms", "Ataque de Abertura", "Dinâmica", 5.0, 0.5, 50.0, 1.0, 0.2, "ms"),
                _param("release_ms", "Fechamento Suave (Release)", "Dinâmica", 85.0, 10.0, 500.0, 10.0, 2.0, "ms"),
                _param("floor_db", "Atenuação no Silêncio (Floor)", "Dinâmica", -28.0, -60.0, 0.0, 2.0, 0.5, "dB"),
            ],
        },
        "ggrain": {
            "name": "GGrain — Ressintetizador Granular Sci-Fi (GVST)",
            "description": "Fragmenta o áudio em microgrãos para criar texturas futuristas, teletransporte ou desintegração dimensional.",
            "params": [
                _param("grain_size_ms", "Tamanho do Grão", "Espaço", 45.0, 10.0, 200.0, 5.0, 1.0, "ms"),
                _param("density_pct", "Densidade Granular", "Principais", 70.0, 10.0, 100.0, 5.0, 1.0, "%"),
                _param("pitch_scatter", "Dispersão Harmônica", "Frequências", 15.0, 0.0, 100.0, 5.0, 1.0, "%"),
                _param("wet_mix", "Mistura Granular (Wet)", "Saída/Mix", 45.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        "ghi": {
            "name": "GHi — Filtro High-Pass Ressonante Anti-Pufes (GVST)",
            "description": "Remove subgraves, vento e pufes de microfone com controle de ressonância no ponto de corte.",
            "params": [
                _param("cutoff_hz", "Frequência de Corte", "Frequências", 100.0, 20.0, 1000.0, 10.0, 2.0, "Hz"),
                _param("resonance_q", "Ressonância (Q)", "Frequências", 1.2, 0.5, 6.0, 0.2, 0.05, "Q"),
                _param("mix", "Mistura (Dry/Wet)", "Saída/Mix", 100.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        "glow": {
            "name": "GLow — Filtro Low-Pass de Oclusão / Som Atrás da Parede (GVST)",
            "description": "Abafa os agudos para simular som vindo de outro cômodo, atrás de uma porta fechada ou debaixo d'água.",
            "params": [
                _param("cutoff_hz", "Frequência de Corte de Agudos", "Frequências", 850.0, 150.0, 8000.0, 50.0, 10.0, "Hz"),
                _param("resonance_q", "Ressonância (Q)", "Frequências", 1.0, 0.5, 5.0, 0.2, 0.05, "Q"),
                _param("mix", "Mistura (Dry/Wet)", "Saída/Mix", 100.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        "gmax": {
            "name": "GMax — Maximizer de Volume & Limitador de Segurança (GVST)",
            "description": "Eleva a densidade sonora de trilhas e efeitos impedindo qualquer ultrapassagem do teto digital.",
            "params": [
                _param("drive_db", "Ganho de Impulso (Drive)", "Dinâmica", 3.0, 0.0, 15.0, 0.5, 0.1, "dB"),
                _param("ceiling_db", "Teto de Saída (Ceiling)", "Saída/Mix", -0.5, -12.0, -0.1, 0.2, 0.05, "dBFS"),
                _param("release_ms", "Tempo de Recuperação", "Dinâmica", 60.0, 10.0, 500.0, 10.0, 2.0, "ms"),
            ],
        },
        "gmonobass": {
            "name": "GMonoBass — Centralizador Mono de Graves (GVST)",
            "description": "Converte todas as frequências graves abaixo do corte em mono puro, mantendo o peso centralizado e firme.",
            "params": [
                _param("crossover_hz", "Frequência de Transição (Crossover)", "Frequências", 140.0, 40.0, 400.0, 10.0, 2.0, "Hz"),
                _param("sub_gain_db", "Reforço de Graves", "Principais", 1.5, -6.0, 6.0, 0.5, 0.1, "dB"),
            ],
        },
        "gmulti": {
            "name": "GMulti — Compressor Multibanda de 3 Bandas & Stereo Enhancer (GVST)",
            "description": "Controla separadamente graves, médios e agudos da voz ou mixagem com ajuste de abertura estéreo.",
            "params": [
                _param("low_comp_db", "Compressão de Graves (<200 Hz)", "Dinâmica", -16.0, -40.0, 0.0, 1.0, 0.2, "dB"),
                _param("mid_comp_db", "Compressão de Médios (Voz)", "Dinâmica", -18.0, -40.0, 0.0, 1.0, 0.2, "dB"),
                _param("high_comp_db", "Compressão de Agudos / De-Esser", "Dinâmica", -18.0, -40.0, 0.0, 1.0, 0.2, "dB"),
                _param("stereo_width_pct", "Abertura Estéreo", "Espaço", 115.0, 0.0, 200.0, 5.0, 1.0, "%"),
            ],
        },
        "gpitchgate": {
            "name": "GPitchGate — Pitch Shifter Acoplado a Noise Gate (GVST)",
            "description": "Dispara uma camada de afinação alterada sempre que o volume supera o limiar configurado.",
            "params": [
                _param("pitch_shift_st", "Mudança de Tom (Semitons)", "Frequências", -5.0, -12.0, 12.0, 0.5, 0.1, "st"),
                _param("gate_thresh_db", "Limiar do Gate", "Dinâmica", -35.0, -60.0, -5.0, 1.0, 0.5, "dB"),
                _param("wet_mix", "Mistura do Pitch (Wet)", "Saída/Mix", 50.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        "grect": {
            "name": "GRect — Retificador de Onda / Distorção Robótica Oitavada (GVST)",
            "description": "Dobra a frequência fundamental por retificação de onda para criar timbres cibernéticos ou transmissões danificadas.",
            "params": [
                _param("rectify_amount", "Intensidade de Retificação", "Principais", 65.0, 0.0, 100.0, 5.0, 1.0, "%"),
                _param("low_cut_hz", "Filtro de Limpeza Grave", "Frequências", 120.0, 20.0, 500.0, 10.0, 2.0, "Hz"),
                _param("wet_mix", "Mistura (Wet)", "Saída/Mix", 45.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        "grevdly": {
            "name": "GRevDly — Reverse Delay Sobrenatural / Sonhos e Fantasmas (GVST)",
            "description": "Inverte janelas temporais do áudio criando ecos reversos etéreos para cenas de magia, memória ou assombração.",
            "params": [
                _param("grain_ms", "Janela de Inversão", "Espaço", 220.0, 50.0, 800.0, 20.0, 5.0, "ms"),
                _param("feedback_pct", "Realimentação Reversa", "Espaço", 30.0, 0.0, 85.0, 5.0, 1.0, "%"),
                _param("wet_mix", "Mistura Reversa (Wet)", "Saída/Mix", 35.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        "gsatmax": {
            "name": "GSatMax — Maximizer com Saturação Harmônica Quente (GVST)",
            "description": "Adiciona calor analógico de fita/válvula e presença vocal antes do estágio limitador.",
            "params": [
                _param("drive_db", "Saturação de Entrada (Drive)", "Dinâmica", 4.0, 0.0, 15.0, 0.5, 0.1, "dB"),
                _param("warmth_pct", "Harmônicos Pares (Warmth)", "Frequências", 55.0, 0.0, 100.0, 5.0, 1.0, "%"),
                _param("ceiling_db", "Teto Final", "Saída/Mix", -0.8, -12.0, -0.1, 0.2, 0.05, "dBFS"),
            ],
        },
        "gsnap": {
            "name": "GSnap — Quantizador de Pitch & Efeito Voz Sintética (GVST)",
            "description": "Trava a frequência fundamental em degraus discretos para criar vozes de androides ou correção estilizada.",
            "params": [
                _param("snap_speed_pct", "Velocidade de Trava (Snap)", "Principais", 90.0, 0.0, 100.0, 5.0, 1.0, "%"),
                _param("quantize_hz", "Frequência Base doRobô", "Frequências", 180.0, 60.0, 440.0, 10.0, 2.0, "Hz"),
                _param("wet_mix", "Mistura (Wet)", "Saída/Mix", 75.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        "gspace": {
            "name": "GSpace — Reverb Estéreo Acústico de Ambientes (GVST)",
            "description": "Simula reflexões acústicas densas de salões, templos e ambientes amplos.",
            "params": [
                _param("room_size_pct", "Tamanho do Salão", "Espaço", 55.0, 5.0, 100.0, 5.0, 1.0, "%"),
                _param("decay_s", "Tempo de Reverberação (Decay)", "Espaço", 1.8, 0.2, 6.0, 0.2, 0.05, "s"),
                _param("damping_pct", "Amortecimento de Agudos", "Frequências", 50.0, 0.0, 100.0, 5.0, 1.0, "%"),
                _param("wet_mix", "Mistura de Reverb (Wet)", "Saída/Mix", 25.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        "gstereo": {
            "name": "GStereo — Alargador de Imagem Estéreo Mid-Side (GVST)",
            "description": "Expande ou estreita o palco sonoro estéreo manipulando o canal lateral (Side) sem perder a fase central.",
            "params": [
                _param("width_pct", "Largura Estéreo (Width)", "Espaço", 140.0, 0.0, 250.0, 5.0, 1.0, "%"),
                _param("center_gain_db", "Nível do Centro (Mid)", "Principais", 0.0, -12.0, 6.0, 0.5, 0.1, "dB"),
            ],
        },
        "gtrichorus": {
            "name": "GTriChorus — Tri-Chorus Estéreo de 3 Fases (GVST)",
            "description": "Chorus tridimensional rico com três linhas de atraso defasadas em 120 graus para ambiências e vozes etéreas.",
            "params": [
                _param("depth_ms", "Profundidade Tri-Fase", "Espaço", 15.0, 1.0, 40.0, 1.0, 0.2, "ms"),
                _param("rate_hz", "Taxa de Modulação", "Frequências", 0.9, 0.1, 5.0, 0.1, 0.05, "Hz"),
                _param("wet_mix", "Mistura (Wet)", "Saída/Mix", 40.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        # --- SUÍTE REAPLUGS (REAPER) ---
        "reaeq": {
            "name": "ReaEQ — Equalizador Paramétrico de Precisão (ReaPlugs)",
            "description": "Equalizador cirúrgico multi-bandas para escultura tonal de vozes, efeitos e trilhas.",
            "params": [
                _param("hp_freq_hz", "Filtro High-Pass", "Frequências", 80.0, 20.0, 500.0, 5.0, 1.0, "Hz"),
                _param("low_mid_gain_db", "Ganho Médio-Grave (250 Hz)", "Frequências", -2.5, -15.0, 15.0, 0.5, 0.1, "dB"),
                _param("high_presence_db", "Presença e Ar (4 kHz)", "Principais", 2.0, -12.0, 12.0, 0.5, 0.1, "dB"),
                _param("output_gain_db", "Ganho de Saída", "Saída/Mix", 0.0, -12.0, 12.0, 0.5, 0.1, "dB"),
            ],
        },
        "reacomp": {
            "name": "ReaComp — Compressor Ultraconfigurável de Estúdio (ReaPlugs)",
            "description": "Compressor de referência com detecção RMS/Peak variável para controle absoluto de locuções.",
            "params": [
                _param("threshold_db", "Limiar (Threshold)", "Principais", -18.0, -50.0, 0.0, 1.0, 0.2, "dB"),
                _param("ratio", "Razão (Ratio)", "Dinâmica", 3.0, 1.0, 20.0, 0.5, 0.1, ":1"),
                _param("attack_ms", "Ataque", "Dinâmica", 12.0, 0.5, 150.0, 2.0, 0.5, "ms"),
                _param("release_ms", "Liberação (Release)", "Dinâmica", 110.0, 10.0, 1000.0, 10.0, 2.0, "ms"),
                _param("rms_size_ms", "Janela RMS", "Dinâmica", 15.0, 0.0, 100.0, 2.0, 0.5, "ms"),
            ],
        },
        "realimit": {
            "name": "ReaLimit — Limitador Brickwall de Masterização (ReaPlugs)",
            "description": "Limitador transparente de parede de tijolos para garantir conformidade de picos na master final.",
            "params": [
                _param("threshold_db", "Limiar de Limitação", "Dinâmica", -3.0, -24.0, 0.0, 0.5, 0.1, "dB"),
                _param("ceiling_db", "Teto Brickwall (Ceiling)", "Saída/Mix", -1.0, -12.0, -0.1, 0.2, 0.05, "dBFS"),
                _param("release_ms", "Recuperação Automática", "Dinâmica", 50.0, 5.0, 500.0, 5.0, 1.0, "ms"),
            ],
        },
        "reaverb": {
            "name": "ReaVerb — Reverb de Convolução e Espaços Reais (ReaPlugs)",
            "description": "Simula a resposta ao impulso acústica de ambientes reais com controle de pré-delay e absorção.",
            "params": [
                _param("room_size_pct", "Dimensão Acústica", "Espaço", 65.0, 10.0, 100.0, 5.0, 1.0, "%"),
                _param("pre_delay_ms", "Pré-Delay (Distância Inicial)", "Espaço", 25.0, 0.0, 150.0, 5.0, 1.0, "ms"),
                _param("damping_hz", "Corte de Absorção Aguda", "Frequências", 4500.0, 800.0, 12000.0, 100.0, 25.0, "Hz"),
                _param("wet_mix", "Mistura Convolutiva (Wet)", "Saída/Mix", 28.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        "reaverbate": {
            "name": "ReaVerbate — Reverb Algorítmico Rápido de Sala (ReaPlugs)",
            "description": "Reverb leve de baixíssima latência ótimo para dar ar natural a vozes secas ou efeitos pontuais.",
            "params": [
                _param("room_size_pct", "Tamanho da Sala", "Espaço", 45.0, 5.0, 100.0, 5.0, 1.0, "%"),
                _param("dampen_pct", "Amortecimento (Dampen)", "Frequências", 60.0, 0.0, 100.0, 5.0, 1.0, "%"),
                _param("stereo_width_pct", "Largura Estéreo", "Espaço", 100.0, 0.0, 150.0, 5.0, 1.0, "%"),
                _param("wet_mix", "Mistura (Wet)", "Saída/Mix", 20.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        "readelay": {
            "name": "ReaDelay — Multi-Tap Delay Estéreo (ReaPlugs)",
            "description": "Delay de múltiplos taps independentes para criar reflexões complexas de desfiladeiros, ruas e salões.",
            "params": [
                _param("tap1_ms", "Atraso Tap 1 (Esquerda)", "Espaço", 180.0, 10.0, 1000.0, 10.0, 2.0, "ms"),
                _param("tap2_ms", "Atraso Tap 2 (Direita)", "Espaço", 360.0, 10.0, 1500.0, 10.0, 2.0, "ms"),
                _param("feedback_pct", "Realimentação (Feedback)", "Espaço", 30.0, 0.0, 85.0, 5.0, 1.0, "%"),
                _param("lowpass_hz", "Filtro Low-Pass dos Taps", "Frequências", 3500.0, 500.0, 12000.0, 100.0, 25.0, "Hz"),
                _param("wet_mix", "Mistura Multi-Tap (Wet)", "Saída/Mix", 25.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        "reapitch": {
            "name": "ReaPitch — Pitch & Formant Shifter Profissional (ReaPlugs)",
            "description": "Altera afinação e formantes independentemente para caracterização vocal dramática sem perder dicção.",
            "params": [
                _param("shift_semitones", "Transposição (Semitons)", "Principais", -4.0, -24.0, 24.0, 0.5, 0.1, "st"),
                _param("formant_shift_st", "Correção/Deslocamento de Formante", "Frequências", -2.5, -12.0, 12.0, 0.5, 0.1, "st"),
                _param("wet_mix", "Mistura (Dry/Wet)", "Saída/Mix", 100.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        "reavoice": {
            "name": "ReaVoice — Harmonizador Coral de Múltiplas Vozes (ReaPlugs)",
            "description": "Gera vozes harmonizadas simultâneas para criar coros espectrais, multidões, entidades ou deuses.",
            "params": [
                _param("voice1_shift_st", "Voz Harmônica 1 (Semitons)", "Principais", 4.0, -12.0, 12.0, 0.5, 0.1, "st"),
                _param("voice2_shift_st", "Voz Harmônica 2 (Semitons)", "Principais", -5.0, -12.0, 12.0, 0.5, 0.1, "st"),
                _param("stereo_spread_pct", "Espalhamento Estéreo do Coro", "Espaço", 80.0, 0.0, 100.0, 5.0, 1.0, "%"),
                _param("wet_mix", "Nível das Harmonias (Wet)", "Saída/Mix", 45.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        "reavocode": {
            "name": "ReaVocode — Vocoder Modulador de Voz Sintética (ReaPlugs)",
            "description": "Modula uma portadora sintetizada pela envoltória da voz humana para criar robôs, IAs e comunicadores espaciais.",
            "params": [
                _param("carrier_freq_hz", "Frequência da Portadora", "Frequências", 130.0, 50.0, 400.0, 5.0, 1.0, "Hz"),
                _param("num_bands", "Bandas de Resolução", "Frequências", 16.0, 4.0, 32.0, 2.0, 1.0, "bandas"),
                _param("noise_mix_pct", "Mistura de Consoantes (Sibilância)", "Dinâmica", 15.0, 0.0, 60.0, 5.0, 1.0, "%"),
                _param("wet_mix", "Mistura Vocoder (Wet)", "Saída/Mix", 85.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        "reasurround": {
            "name": "ReaSurround — Panner Espacial Multicanal / Binaural (ReaPlugs)",
            "description": "Posiciona o som em ângulo azimutal, distância e difusão para imersão espacial com fones de ouvido.",
            "params": [
                _param("azimuth_deg", "Ângulo Azimutal (-180 a +180)", "Espaço", -35.0, -180.0, 180.0, 5.0, 1.0, "deg"),
                _param("distance_pct", "Distância do Ouvinte", "Espaço", 30.0, 0.0, 100.0, 5.0, 1.0, "%"),
                _param("diffusion_pct", "Difusão Espacial", "Espaço", 40.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        "reasurround2": {
            "name": "ReaSurroundPan — Espacializador 3D de Cena Sonora (ReaPlugs)",
            "description": "Controle tridimensional cartesiano (Eixo X, Profundidade Y e Elevação) com reflexões de sala integradas.",
            "params": [
                _param("x_pan", "Posição Lateral (Eixo X)", "Espaço", 35.0, -100.0, 100.0, 5.0, 1.0, "%"),
                _param("y_depth", "Profundidade Frontal/Traseira (Eixo Y)", "Espaço", 40.0, -100.0, 100.0, 5.0, 1.0, "%"),
                _param("elevation_pct", "Elevação Vertical (Eixo Z)", "Espaço", 25.0, 0.0, 100.0, 5.0, 1.0, "%"),
                _param("room_bleed_pct", "Reflexão Ambiental", "Saída/Mix", 20.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        # --- SUÍTE NYQUIST (.ny do Audacity) ---
        "clipfix": {
            "name": "ClipFix — Reconstrutor de Picos Estourados / Clipados (Nyquist)",
            "description": "Detecta topos de onda achatados por saturação e reconstrói a curvatura natural por interpolação.",
            "params": [
                _param("threshold_pct", "Limiar de Detecção de Clipping", "Dinâmica", 95.0, 70.0, 99.9, 1.0, 0.2, "%"),
                _param("reduce_gain_db", "Margem de Segurança (Headroom)", "Saída/Mix", -3.0, -12.0, 0.0, 0.5, 0.1, "dB"),
            ],
        },
        "noisegate": {
            "name": "NoiseGate Avançado — Porta de Ruído com Filtro (Nyquist)",
            "description": "Gate de precisão com filtro de corte grave integrado para limpeza profunda de gravações caseiras.",
            "params": [
                _param("gate_thresh_db", "Limiar do Gate", "Principais", -42.0, -70.0, -15.0, 1.0, 0.5, "dB"),
                _param("level_reduction_db", "Redução de Ruído", "Dinâmica", -24.0, -60.0, 0.0, 2.0, 0.5, "dB"),
                _param("low_cut_hz", "Filtro de Corte Grave", "Frequências", 80.0, 20.0, 300.0, 5.0, 1.0, "Hz"),
            ],
        },
        "trimsilence": {
            "name": "TrimSilence — Atenuador de Bordas de Silêncio (Nyquist)",
            "description": "Suaviza e limpa resíduos de ruído nas bordas iniciais e finais de cada segmento de áudio.",
            "params": [
                _param("threshold_db", "Limiar de Silêncio", "Principais", -48.0, -75.0, -20.0, 1.0, 0.5, "dB"),
                _param("min_silence_ms", "Janela Mínima", "Dinâmica", 200.0, 20.0, 1000.0, 20.0, 5.0, "ms"),
            ],
        },
        "repair_channel": {
            "name": "RepairChannel — Reparador de Canal Estéreo Danificado (Nyquist)",
            "description": "Corrige falhas, cliques ou perda de sinal em um dos lados do par estéreo copiando ou interpolando do canal íntegro.",
            "params": [
                _param("repair_mode", "Modo (1=Esq->Dir, 2=Dir->Esq, 3=Auto)", "Principais", 3.0, 1.0, 3.0, 1.0, 1.0, ""),
                _param("blend_pct", "Intensidade do Reparo", "Saída/Mix", 100.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        "pseudostereo": {
            "name": "PseudoStereo — Conversor Mono para Estéreo Amplo (Nyquist)",
            "description": "Transforma gravações mono em um campo estéreo rico e natural usando defasagem complementar sem cancelar em mono.",
            "params": [
                _param("delay_ms", "Defasagem Acústica", "Espaço", 8.5, 1.0, 25.0, 0.5, 0.1, "ms"),
                _param("effect_mix_pct", "Abertura Pseudo-Estéreo", "Saída/Mix", 65.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        "widener": {
            "name": "StereoWidener — Expansor de Largura Estéreo (Nyquist)",
            "description": "Amplia a imagem estéreo de ambiências e trilhas musicais mantendo os graves centrados.",
            "params": [
                _param("width_factor_pct", "Fator de Expansão Lateral", "Espaço", 145.0, 50.0, 250.0, 5.0, 1.0, "%"),
                _param("crossover_hz", "Preservação de Graves Abaixo de", "Frequências", 180.0, 40.0, 500.0, 10.0, 2.0, "Hz"),
            ],
        },
        "basstocenter": {
            "name": "BassToCenter — Centralizador Acústico de Graves (Nyquist)",
            "description": "Direciona a energia de baixa frequência para o centro fantasma para dar clareza à mixagem binaural.",
            "params": [
                _param("cutoff_hz", "Frequência Limite dos Graves", "Frequências", 150.0, 50.0, 400.0, 10.0, 2.0, "Hz"),
                _param("mono_strength_pct", "Força de Centralização", "Espaço", 100.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        "channel-mixer": {
            "name": "ChannelMixer — Matriz de Roteamento Estéreo L/R (Nyquist)",
            "description": "Permite misturar, inverter ou aplicar crossfeed binaural entre os canais esquerdo e direito.",
            "params": [
                _param("left_to_left_pct", "Esquerda na Esquerda", "Espaço", 90.0, -100.0, 100.0, 5.0, 1.0, "%"),
                _param("right_to_left_pct", "Direita na Esquerda (Crossfeed)", "Espaço", 15.0, -100.0, 100.0, 5.0, 1.0, "%"),
                _param("left_to_right_pct", "Esquerda na Direita (Crossfeed)", "Espaço", 15.0, -100.0, 100.0, 5.0, 1.0, "%"),
                _param("right_to_right_pct", "Direita na Direita", "Espaço", 90.0, -100.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        "panlfo2a": {
            "name": "PanLFO — Movimento Panorâmico Automático por LFO (Nyquist)",
            "description": "Faz o som oscilar suavemente entre a esquerda e a direita para efeitos de voo, tontura ou espíritos.",
            "params": [
                _param("lfo_freq_hz", "Velocidade de Oscilação", "Frequências", 0.6, 0.05, 5.0, 0.1, 0.02, "Hz"),
                _param("pan_width_pct", "Amplitude do Movimento", "Espaço", 80.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        "panramp": {
            "name": "PanRamp — Rampa de Travessia Panorâmica Contínua (Nyquist)",
            "description": "Move progressivamente o som de um ponto inicial a um ponto final do campo estéreo ao longo da fala/efeito.",
            "params": [
                _param("start_pan", "Pan Inicial (-100=Esq, +100=Dir)", "Espaço", -80.0, -100.0, 100.0, 5.0, 1.0, "%"),
                _param("end_pan", "Pan Final (-100=Esq, +100=Dir)", "Espaço", 80.0, -100.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        "vocoder": {
            "name": "Vocoder Clássico — Voz de Robô / Ciborgue (Nyquist)",
            "description": "Aplica síntese vocoder por banco de filtros para transformar locuções em vozes mecânicas ou alienígenas.",
            "params": [
                _param("carrier_hz", "Tom do Sintetizador (Carrier)", "Frequências", 110.0, 50.0, 350.0, 5.0, 1.0, "Hz"),
                _param("bands", "Número de Bandas", "Frequências", 12.0, 4.0, 24.0, 1.0, 1.0, "bandas"),
                _param("radar_mix_pct", "Mistura Vocoder", "Saída/Mix", 80.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        "vocalrediso": {
            "name": "VocalRedIso — Isolador / Redutor de Voz Central (Nyquist)",
            "description": "Extrai ou atenua o canal central de diálogos/vocais em relação à ambiência lateral.",
            "params": [
                _param("isolation_strength_pct", "Intensidade (Positivo=Isolar, Negativo=Remover)", "Principais", 75.0, -100.0, 100.0, 5.0, 1.0, "%"),
                _param("low_cut_hz", "Limite Grave da Voz", "Frequências", 120.0, 50.0, 500.0, 10.0, 2.0, "Hz"),
                _param("high_cut_hz", "Limite Agudo da Voz", "Frequências", 8000.0, 2000.0, 14000.0, 200.0, 50.0, "Hz"),
            ],
        },
        "dualtapedecks": {
            "name": "DualTapeDecks — Simulador de Fita Analógica / Wow & Flutter (Nyquist)",
            "description": "Recria a oscilação orgânica de gravadores de rolo antigos para flashbacks, fitas cassete ou diários de áudio.",
            "params": [
                _param("wow_rate_hz", "Oscilação Lenta (Wow)", "Frequências", 1.5, 0.2, 6.0, 0.2, 0.05, "Hz"),
                _param("flutter_depth_ms", "Profundidade da Instabilidade", "Espaço", 3.5, 0.2, 15.0, 0.5, 0.1, "ms"),
                _param("warmth_pct", "Saturação de Fita Magnética", "Dinâmica", 50.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        "delaypit": {
            "name": "DelayPitch — Eco com Mudança Progressiva de Tom (Nyquist)",
            "description": "Cada repetição do eco sobe ou desce de afinação, excelente para feitiços, quedas em abismos ou alucinações.",
            "params": [
                _param("delay_ms", "Tempo entre Ecos", "Espaço", 220.0, 40.0, 800.0, 10.0, 2.0, "ms"),
                _param("pitch_step_st", "Mudança de Tom por Eco", "Frequências", 2.0, -12.0, 12.0, 0.5, 0.1, "st"),
                _param("feedback_pct", "Realimentação", "Espaço", 40.0, 10.0, 85.0, 5.0, 1.0, "%"),
            ],
        },
        "delayreb": {
            "name": "DelayReverb — Eco Difuso com Cauda de Reverb (Nyquist)",
            "description": "Combina repetições de delay com uma nuvem difusa de reverberação para grandes espaços abertos.",
            "params": [
                _param("delay_ms", "Atraso Principal", "Espaço", 260.0, 50.0, 1000.0, 15.0, 3.0, "ms"),
                _param("diffusion_pct", "Difusão da Cauda", "Espaço", 65.0, 0.0, 100.0, 5.0, 1.0, "%"),
                _param("wet_mix", "Mistura (Wet)", "Saída/Mix", 30.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        "bouncingball": {
            "name": "BouncingBall — Eco Acelerado de Bola Quicando (Nyquist)",
            "description": "Gera repetições que ficam progressivamente mais rápidas como um objeto quicando no chão.",
            "params": [
                _param("initial_delay_ms", "Atraso do Primeiro Quique", "Espaço", 280.0, 50.0, 800.0, 15.0, 3.0, "ms"),
                _param("bounces", "Número de Quiques", "Principais", 6.0, 2.0, 15.0, 1.0, 1.0, ""),
                _param("decay_pct", "Amortecimento por Quique", "Dinâmica", 75.0, 30.0, 95.0, 5.0, 1.0, "%"),
            ],
        },
        "studiofadeout": {
            "name": "StudioFadeOut — Fade-Out Musical com Curva em S (Nyquist)",
            "description": "Aplica um encerramento suave na parte final do áudio com atenuação progressiva de agudos.",
            "params": [
                _param("fade_tail_pct", "Porcentagem Final do Fade", "Principais", 35.0, 5.0, 100.0, 5.0, 1.0, "%"),
                _param("high_cut_sweep_hz", "Filtro Suave Final", "Frequências", 2500.0, 500.0, 10000.0, 100.0, 25.0, "Hz"),
            ],
        },
        "firex": {
            "name": "FireX — Gerador Procedural de Fogueira e Crepitar de Fogo (Nyquist)",
            "description": "Sintetiza e mistura crepitar de brasas e chamas orgânicas na camada ou cena.",
            "params": [
                _param("crackle_density_pct", "Densidade de Estalos da Brasa", "Principais", 60.0, 10.0, 100.0, 5.0, 1.0, "%"),
                _param("flame_rumble_db", "Corpo Grave da Chama", "Frequências", -12.0, -30.0, 0.0, 1.0, 0.5, "dB"),
                _param("mix_pct", "Nível da Fogueira na Mix", "Saída/Mix", 25.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        "surf-lfo": {
            "name": "SurfLFO — Gerador de Ondas do Mar e Maré Costeira (Nyquist)",
            "description": "Sintetiza o vaivém rítmico de ondas quebrando na praia para ambiências litorâneas.",
            "params": [
                _param("wave_period_s", "Período entre Ondas", "Espaço", 5.0, 1.5, 12.0, 0.5, 0.1, "s"),
                _param("foam_bright_hz", "Brilho da Espuma", "Frequências", 1800.0, 500.0, 6000.0, 100.0, 25.0, "Hz"),
                _param("mix_pct", "Nível do Mar na Mix", "Saída/Mix", 25.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        "surf-oxy": {
            "name": "SurfOxy — Gerador de Vento Oceânico e Ressaca (Nyquist)",
            "description": "Gera rajadas atmosféricas de vento costeiro e ressaca marítima em estéreo.",
            "params": [
                _param("wind_sweep_hz", "Frequência Central do Vento", "Frequências", 900.0, 200.0, 3500.0, 50.0, 10.0, "Hz"),
                _param("stereo_spread_pct", "Abertura Estéreo Oceânica", "Espaço", 90.0, 0.0, 100.0, 5.0, 1.0, "%"),
                _param("mix_pct", "Nível do Vento na Mix", "Saída/Mix", 25.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
        "chimesdelay3": {
            "name": "ChimesDelay — Textura Cristalina de Sinos de Vento Espaciais (Nyquist)",
            "description": "Adiciona ressonâncias harmônicas cristalinas moduladas para atmosferas mágicas e sonhos.",
            "params": [
                _param("shimmer_freq_hz", "Frequência Cristalina", "Frequências", 2200.0, 800.0, 6000.0, 100.0, 25.0, "Hz"),
                _param("delay_ms", "Espaçamento dos Sinos", "Espaço", 190.0, 50.0, 600.0, 10.0, 2.0, "ms"),
                _param("mix_pct", "Mistura Cristalina (Wet)", "Saída/Mix", 30.0, 0.0, 100.0, 5.0, 1.0, "%"),
            ],
        },
    }

    def __init__(self, sample_rate: int = 44100) -> None:
        self.sr = sample_rate
        self.discovered_vst3: List[Dict[str, Any]] = []
        self.vst2_bridge = Vst2NativeBridge(sample_rate=sample_rate)

    def scan_available_plugins(self, vst3_folders: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        catalog = [
            {
                "plugin_id": item["plugin_id"],
                "name": item["name"],
                "format": item["format"],
                "description": item["description"],
                "vst3_path": None,
            }
            for item in self.NATIVE_CATALOG
        ]

        from backend.version import resolve_base_dir, resolve_bundle_dir

        workspace_plugins = resolve_base_dir() / "assets" / "plugins"
        bundle_plugins = resolve_bundle_dir() / "assets" / "plugins"
        default_folders = [r"C:\Program Files\Common Files\VST3"]
        if workspace_plugins.exists():
            default_folders.append(str(workspace_plugins))
        if bundle_plugins.exists() and str(bundle_plugins) not in default_folders:
            default_folders.append(str(bundle_plugins))

        folders = list(vst3_folders) if vst3_folders else default_folders
        for extra_p in (workspace_plugins, bundle_plugins):
            if extra_p.exists() and str(extra_p) not in [str(f) for f in folders]:
                folders.append(str(extra_p))

        self.discovered_vst3.clear()
        seen_ids = set(item["plugin_id"] for item in catalog)

        for folder in folders:
            p = Path(folder)
            if not p.exists():
                continue
            found_files: List[Path] = []
            for pat in ("*.vst3", "*.dll", "*.ny"):
                found_files.extend(sorted(p.rglob(pat)))

            for vst_file in found_files[:200]:
                suffix = vst_file.suffix.lower()
                stem_key = vst_file.stem.lower()
                norm_key = stem_key.replace(" ", "_")
                if suffix == ".vst3":
                    fmt = "VST3"
                    pid = f"vst3.{norm_key}"
                elif suffix == ".ny":
                    fmt = "NYQUIST_DSP"
                    pid = f"nyquist.{norm_key}"
                else:
                    fmt = "VST"
                    pid = f"vst3.{norm_key}"

                if pid in seen_ids:
                    continue
                seen_ids.add(pid)

                spec = self.IMPORTED_PLUGIN_SPECS.get(stem_key) or self.IMPORTED_PLUGIN_SPECS.get(norm_key)
                if spec:
                    entry_name = spec["name"]
                    entry_desc = spec["description"]
                else:
                    entry_name = f"{vst_file.stem} ({fmt})"
                    entry_desc = f"Plugin externo carregado do workspace ({vst_file.name})"

                entry = {
                    "plugin_id": pid,
                    "name": entry_name,
                    "format": fmt,
                    "description": entry_desc,
                    "vst3_path": str(vst_file),
                }
                self.discovered_vst3.append(entry)
                catalog.append(entry)

        return catalog

    def classify_parameter_category(self, param_name: str) -> str:
        """
        Classifica qualquer nome de parâmetro de um plugin VST3 em uma das categorias
        semânticas para navegação rápida por abas numéricas no NVDA.
        """
        low = param_name.lower()
        if any(k in low for k in ("freq", "hz", "cut", "shelf", "band", "q", "filter", "tone", "damp", "bass", "treble")):
            return "Frequências"
        if any(k in low for k in ("thresh", "ratio", "attack", "release", "knee", "comp", "gate", "limit", "drive")):
            return "Dinâmica"
        if any(k in low for k in ("room", "decay", "size", "delay", "feedback", "wet", "dry", "mix", "width", "pan")):
            return "Espaço"
        if any(k in low for k in ("out", "ceiling", "master", "makeup", "volume")):
            return "Saída/Mix"
        return "Principais"

    def _get_imported_key(self, plugin_id: str) -> str:
        if "." in plugin_id:
            return plugin_id.split(".", 1)[1].lower()
        return plugin_id.lower()

    def _is_limiter_plugin(self, plugin_id: str) -> bool:
        if not plugin_id:
            return False
        low = str(plugin_id).strip().lower()
        key = self._get_imported_key(plugin_id).replace("_", "-")
        return (
            low in ("native.master_limiter", ACOUSTIC_PAINTER_PLUGIN_ID)
            or "limiter" in low
            or "limit" in low
            or key in ("glimit", "gclip", "gmax", "gsatmax", "realimit", "mga-js-limiter")
        )

    def _is_auto_gain_exempt(self, plugin_id: str) -> bool:
        """Retorna True para limitadores, gates, oclusão/distância e espaciais onde Auto-Gain distorce a intenção."""
        if self._is_limiter_plugin(plugin_id):
            return True
        key = self._get_imported_key(plugin_id).replace("_", "-")
        return key in _NO_AUTO_GAIN_KEYS or key == "clipfix"

    def create_plugin_instance(self, plugin_id: str) -> PluginInstance:
        auto_gain = False if self._is_auto_gain_exempt(plugin_id) else True

        for item in self.NATIVE_CATALOG:
            if item["plugin_id"] == plugin_id:
                return PluginInstance(
                    instance_id=f"inst-{uuid.uuid4().hex[:6]}",
                    plugin_id=plugin_id,
                    name=item["name"],
                    format="NATIVE_DSP",
                    auto_gain_match=auto_gain,
                    parameters=[p.model_copy(deep=True) for p in item["default_params"]],
                )

        if not self.discovered_vst3:
            self.scan_available_plugins()

        for vst in self.discovered_vst3:
            if vst["plugin_id"] == plugin_id:
                params = self._inspect_vst3_parameters(vst["vst3_path"], plugin_id=plugin_id)
                return PluginInstance(
                    instance_id=f"inst-{uuid.uuid4().hex[:6]}",
                    plugin_id=plugin_id,
                    name=vst["name"],
                    format=vst.get("format", "VST3"),
                    vst3_path=vst["vst3_path"],
                    auto_gain_match=auto_gain,
                    parameters=params,
                )

        key = self._get_imported_key(plugin_id)
        spec = self.IMPORTED_PLUGIN_SPECS.get(key) or self.IMPORTED_PLUGIN_SPECS.get(key.replace("_", "-"))
        if spec:
            return PluginInstance(
                instance_id=f"inst-{uuid.uuid4().hex[:6]}",
                plugin_id=plugin_id,
                name=spec["name"],
                format="NYQUIST_DSP" if plugin_id.startswith("nyquist.") else "VST",
                auto_gain_match=auto_gain,
                parameters=[p.model_copy(deep=True) for p in spec["params"]],
            )

        return PluginInstance(
            instance_id=f"inst-{uuid.uuid4().hex[:6]}",
            plugin_id=plugin_id,
            name=f"Plugin {plugin_id}",
            format="NATIVE_DSP",
            auto_gain_match=auto_gain,
            parameters=[
                _param("mix", "Intensidade do Efeito (Mix)", "Principais", 50.0, 0.0, 100.0, 2.0, 0.5, "%")
            ],
        )

    def process_chain_with_auto_gain(
        self,
        audio: np.ndarray,
        chain: List[PluginInstance],
    ) -> Tuple[np.ndarray, float]:
        """
        Processa a cadeia de plugins e calcula o Auto-Gain Match (dB) seguro,
        ignorando gates/oclusão/espaciais/limitadores e impedindo clipping positivo.
        """
        if audio is None or audio.size == 0 or not chain:
            return audio, 0.0

        stereo_in, was_mono_1d = normalize_stereo_f32(audio)
        if all(inst.bypassed for inst in chain):
            if audio.ndim == 1 or (audio.ndim == 2 and audio.shape[1] == 2):
                return audio.copy(), 0.0
            return stereo_in, 0.0

        out: np.ndarray = stereo_in.copy()

        for inst in chain:
            if inst.bypassed:
                continue
            cur_in_rms = float(np.sqrt(np.mean(out ** 2)))
            cur_in_peak = float(np.max(np.abs(out)))
            raw_out = self._process_single_plugin(out, inst)
            out_stereo, _ = normalize_stereo_f32(raw_out)
            out = np.nan_to_num(out_stereo, nan=0.0, posinf=1.0, neginf=-1.0).astype(np.float32)

            if self._is_auto_gain_exempt(inst.plugin_id or ""):
                inst.compensation_gain_db = 0.0
                if cur_in_peak <= 1.0 and float(np.max(np.abs(out))) > 0.99:
                    over = np.abs(out) > 0.99
                    out[over] = np.sign(out[over]) * (0.99 + 0.009 * np.tanh((np.abs(out[over]) - 0.99) * 20.0))
                continue

            if inst.auto_gain_match and cur_in_rms > 1e-4:
                out_rms = float(np.sqrt(np.mean(out ** 2))) + 1e-6
                ratio = (cur_in_rms + 1e-6) / out_rms
                comp_db = max(-12.0, min(12.0, 20.0 * math.log10(ratio)))
                out_peak = float(np.max(np.abs(out)))
                if out_peak > 1e-6:
                    max_safe_peak = max(0.99, min(1.0, cur_in_peak))
                    max_safe_db = 20.0 * math.log10(max_safe_peak / out_peak)
                    comp_db = min(comp_db, max_safe_db)
                inst.compensation_gain_db = round(comp_db, 2)
                out = (out * (10.0 ** (comp_db / 20.0))).astype(np.float32)
            else:
                inst.compensation_gain_db = 0.0

        final_out = restore_stereo_shape(out, was_mono_1d)
        total_comp = round(float(sum(i.compensation_gain_db for i in chain if not i.bypassed)), 2)
        return final_out, total_comp

    def _ensure_stereo(self, audio: np.ndarray) -> Tuple[np.ndarray, bool]:
        return normalize_stereo_f32(audio)

    def _restore_shape(self, stereo: np.ndarray, was_mono: bool) -> np.ndarray:
        return restore_stereo_shape(stereo, was_mono)

    def _delay_line(self, sig: np.ndarray, delay_ms: float, feedback: float = 0.0, wet: float = 0.3) -> np.ndarray:
        d_samples = max(1, min(len(sig) - 1, int(self.sr * (delay_ms / 1000.0)))) if len(sig) > 2 else 1
        if len(sig) <= d_samples:
            return sig
        delayed = np.zeros_like(sig)
        delayed[d_samples:] = sig[:-d_samples]
        if feedback > 0.01 and len(sig) > d_samples * 2:
            delayed[d_samples * 2 :] += sig[: -d_samples * 2] * (feedback * 0.5)
        return ((1.0 - wet) * sig + wet * (sig + delayed * max(0.2, feedback))).astype(np.float32)

    def _pitch_resample(self, sig: np.ndarray, semitones: float) -> np.ndarray:
        return apply_pitch_shift_preserve_duration(sig, self.sr, semitones)

    def _safe_butter(self, n: int, Wn: Any, btype: str = "lowpass") -> np.ndarray:
        return safe_butter(self.sr, n, Wn, btype=btype)

    def _resolve_local_dll_path(self, inst: PluginInstance, key: str) -> Optional[Path]:
        if sys.platform != "win32":
            return None
        if inst.vst3_path and inst.vst3_path.lower().endswith(".dll"):
            p = Path(inst.vst3_path)
            if p.exists():
                return p
        pid = str(inst.plugin_id or "")
        if not pid.startswith("vst3.") and str(inst.format or "").upper() != "VST":
            return None
        for entry in self.discovered_vst3:
            if entry["plugin_id"] == pid and entry.get("vst3_path"):
                ep = Path(str(entry["vst3_path"]))
                if ep.suffix.lower() == ".dll" and ep.exists():
                    return ep
        from backend.version import resolve_base_dir, resolve_bundle_dir

        for folder in (resolve_base_dir() / "assets" / "plugins", resolve_bundle_dir() / "assets" / "plugins"):
            if not folder.exists():
                continue
            for dll_file in folder.glob("*.dll"):
                if dll_file.stem.lower() == key or dll_file.stem.lower().replace("_", "-") == key:
                    return dll_file
        return None

    def _map_params_to_vst2_norm(
        self, key: str, p: Dict[str, float], raw_params: List[PluginParameter]
    ) -> List[float]:
        def _gclip(pm: Dict[str, float]) -> List[float]:
            clip_pct = 100.0 * (10.0 ** (min(0.0, float(pm.get("clip_ceiling_db", -1.5))) / 20.0))
            return [_lin_norm(pm.get("boost_db", 2.0), 0.0, 12.0), _lin_norm(clip_pct, 0.0, 100.0), _lin_norm(pm.get("softness", 50.0), 0.0, 100.0), 0.0]

        def _ggate(pm: Dict[str, float]) -> List[float]:
            th = max(-100.0, min(-1.0, float(pm.get("threshold_db", -40.0))))
            return [max(0.0, min(1.0, 1.0 - 0.5 * math.log10(-th))), _lin_norm(pm.get("release_ms", 85.0), 10.0, 500.0), _lin_norm(pm.get("attack_ms", 5.0), 0.0, 30.0)]

        def _gmulti(pm: Dict[str, float]) -> List[float]:
            w = _lin_norm(pm.get("stereo_width_pct", 115.0), 0.0, 200.0)
            return [0.5, 0.2, 0.55, 0.4, _lin_norm(pm.get("low_comp_db", -16.0), -50.0, 0.0), 0.2, 0.3, 0.5, 0.0, 0.25, 0.0, _lin_norm(pm.get("mid_comp_db", -18.0), -50.0, 0.0), 0.2, 0.1, 0.2, w, 0.25, 0.0, _lin_norm(pm.get("high_comp_db", -18.0), -50.0, 0.0), 0.25, 0.05, 0.1, w, 0.25, 0.0, 1.0]

        def _gtri(pm: Dict[str, float]) -> List[float]:
            d, f, lvl = _lin_norm(pm.get("depth_ms", 15.0), 1.0, 40.0) * 0.4, _log_norm(pm.get("rate_hz", 0.9), 0.1, 10.0), _lin_norm(pm.get("wet_mix", 40.0), 0.0, 100.0) * 0.65
            return [0.0, 0.37, d, f, 0.0, lvl, 0.33, 0.51, d, f, 0.5, lvl, 0.49, 0.80, d, f, 1.0, lvl, 1.0]

        table: Dict[str, List[float]] = {
            "gband": [0.5, _log_norm(p.get("low_cut_hz", 350.0), 20.0, 20000.0), _log_norm(p.get("high_cut_hz", 3200.0), 20.0, 20000.0), 0.0],
            "ghi": [0.5, _log_norm(p.get("cutoff_hz", 100.0), 20.0, 20000.0), _lin_norm(max(1.0, p.get("resonance_q", 1.2)), 1.0, 6.0) * 0.4],
            "glow": [0.5, _log_norm(p.get("cutoff_hz", 850.0), 20.0, 20000.0), _lin_norm(max(1.0, p.get("resonance_q", 1.0)), 1.0, 5.0) * 0.4],
            "gchorus": [_lin_norm(p.get("depth_ms", 12.0), 1.0, 35.0) * 0.4, _log_norm(p.get("rate_hz", 1.2), 0.1, 10.0), 0.5, _lin_norm(p.get("mix", 35.0), 0.0, 100.0)],
            "gclip": _gclip(p),
            "gcomp": [0.5, 0.5, _lin_norm(p.get("attack_ms", 10.0), 0.0, 100.0) * 0.4, _lin_norm(p.get("release_ms", 100.0), 10.0, 1000.0) * 0.5, _lin_norm(p.get("threshold_db", -18.0), -36.0, 0.0), _lin_norm(p.get("ratio", 3.5), 1.0, 15.0), 1.0, 0.5, 1.0, _lin_norm(p.get("makeup_db", 2.0), -12.0, 12.0)],
            "gcomp2": [0.5, 0.0, 1.0, 0.0, _lin_norm(abs(p.get("threshold_db", -16.0)), 0.0, 40.0), _lin_norm(p.get("ratio", 2.5), 1.0, 15.0), _lin_norm(p.get("smoothness", 60.0), 0.0, 100.0), 0.5],
            "gdelay": [_lin_norm(p.get("delay_ms", 240.0), 1.0, 2000.0), _lin_norm(p.get("feedback_pct", 35.0), 0.0, 100.0) * 0.85, max(0.05, _lin_norm(p.get("wet_mix", 25.0), 0.0, 100.0)), 1.0],
            "gduckdly": [_lin_norm(p.get("delay_ms", 300.0), 1.0, 2000.0), 0.7, 0.1, 0.1, _lin_norm(abs(p.get("duck_amount_db", -14.0)), 0.0, 36.0), _lin_norm(p.get("wet_mix", 32.0), 0.0, 100.0), 1.0, 1.0],
            "gform": [_lin_norm(p.get("formant_shift_st", -3.0), -12.0, 12.0), _lin_norm(p.get("pitch_shift_st", -2.0), -12.0, 12.0), 0.0, 0.15, 0.9, 0.0],
            "ggate": _ggate(p),
            "ggrain": [_lin_norm(p.get("density_pct", 70.0), 10.0, 100.0), _lin_norm(p.get("grain_size_ms", 45.0), 10.0, 200.0), 0.2, 0.5, _lin_norm(p.get("pitch_scatter", 15.0), 0.0, 100.0) * 0.5, 0.21, 0.1, 0.0, _lin_norm(p.get("wet_mix", 45.0), 0.0, 100.0)],
            "gmax": [_lin_norm(p.get("drive_db", 3.0), 0.0, 24.0), _lin_norm(p.get("ceiling_db", -0.5), -6.0, 0.0), _lin_norm(p.get("release_ms", 60.0), 10.0, 500.0)],
            "gmonobass": [_log_norm(p.get("crossover_hz", 140.0), 20.0, 2000.0), 0.0],
            "gmulti": _gmulti(p),
            "gpitchgate": [0.2, 0.8, 0.0, 0.0, 0.3, 0.1],
            "grect": [1.0 - _lin_norm(p.get("wet_mix", 45.0), 0.0, 100.0) * 0.35, _lin_norm(p.get("rectify_amount", 65.0), 0.0, 100.0) * _lin_norm(p.get("wet_mix", 45.0), 0.0, 100.0) * 0.65],
            "grevdly": [_lin_norm(p.get("grain_ms", 220.0), 5.0, 1000.0), 1.0, _lin_norm(p.get("wet_mix", 35.0), 0.0, 100.0), 1.0],
            "gsatmax": [_lin_norm(p.get("warmth_pct", 55.0), 0.0, 100.0), _lin_norm(p.get("drive_db", 4.0), 0.0, 24.0), _lin_norm(p.get("ceiling_db", -0.8), -6.0, 0.0), 0.25],
            "gsnap": [0.2, 0.7, 0.2, _lin_norm(p.get("snap_speed_pct", 90.0), 0.0, 100.0), 0.5, _lin_norm(p.get("wet_mix", 75.0), 0.0, 100.0)],
            "gspace": [0.5, 0.5, 0.5, _lin_norm(p.get("room_size_pct", 55.0), 5.0, 100.0), _lin_norm(p.get("decay_s", 1.8), 0.2, 6.0) * 0.6, 1.0, 1.0, 1.0, 0.3, 0.7, 0.75, 0.75, _lin_norm(100.0 - p.get("damping_pct", 50.0), 0.0, 100.0) * 0.75, _lin_norm(p.get("wet_mix", 25.0), 0.0, 100.0), 1.0],
            "gstereo": [0.5, 0.4, 0.0, _lin_norm(p.get("width_pct", 140.0), 0.0, 200.0), _lin_norm(p.get("width_pct", 140.0), 0.0, 200.0)],
            "gtrichorus": _gtri(p),
        }
        return table.get(key) or [(pm.value - pm.min_value) / max(1e-6, pm.max_value - pm.min_value) for pm in raw_params]

    def _try_native_dll(
        self, inst: PluginInstance, key: str, params: Dict[str, float], stereo: np.ndarray
    ) -> Optional[np.ndarray]:
        dll_path = self._resolve_local_dll_path(inst, key)
        if dll_path is None or self.vst2_bridge.is_blacklisted(dll_path):
            return None
        norm_vals = self._map_params_to_vst2_norm(key, params, inst.parameters)
        vst_res = self.vst2_bridge.process_dll(dll_path, stereo, norm_vals)
        if vst_res is None:
            return None
        n = stereo.shape[0]
        if key in ("gduckdly", "grevdly") and n < int(self.sr * 0.6) and np.allclose(vst_res, stereo, atol=1e-6):
            if float(params.get("wet_mix", 32.0)) > 1.0:
                return None
        if key in ("gband", "ghi", "glow"):
            mix = max(0.0, min(1.0, float(params.get("mix", 100.0)) / 100.0))
            if mix < 0.999:
                return ((1.0 - mix) * stereo + mix * vst_res).astype(np.float32)
        return vst_res

    def _process_single_plugin(self, audio: np.ndarray, inst: PluginInstance) -> np.ndarray:
        if audio is None or audio.size == 0:
            return audio
        stereo, was_mono = self._ensure_stereo(audio)
        n = stereo.shape[0]
        params = {p.id: p.value for p in inst.parameters}
        extra_params = getattr(inst, "params", None) or (inst.__pydantic_extra__ or {}).get("params")
        if isinstance(extra_params, dict):
            for k, v in extra_params.items():
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    params[str(k)] = float(v)
        pid = inst.plugin_id
        key = self._get_imported_key(pid).replace("_", "-")
        if pid == ACOUSTIC_PAINTER_PLUGIN_ID:
            return self._restore_shape(process_acoustic_painter_plugin(stereo, params, self.sr), was_mono)

        # Prioriza execução real nas DLLs VST 2.4 locais no Windows com fallback automático para DSP Python
        if key not in _PROPRIETARY_HOST_ONLY_DLL_KEYS or (
            inst.vst3_path and not self.vst2_bridge.is_blacklisted(Path(inst.vst3_path))
        ):
            dll_out = self._try_native_dll(inst, key, params, stereo)
            if dll_out is not None:
                return self._restore_shape(dll_out, was_mono)

        # --- NATIVE & FALLBACK PLUGINS ---
        if pid == "native.vocal_clarity_eq" or key == "reaeq":
            low_cut = max(20.0, min(500.0, params.get("low_cut_hz", params.get("hp_freq_hz", 85.0))))
            out = self._apply_sos(stereo, self._safe_butter(2, low_cut, btype="highpass"))
            out = apply_peaking_biquad(out, sr=self.sr, freq_hz=250.0, gain_db=params.get("mud_cut_db", -2.5), q=1.2)
            out = apply_peaking_biquad(out, sr=self.sr, freq_hz=3500.0, gain_db=params.get("presence_boost_db", params.get("high_presence_db", 2.5)), q=0.9)
            out_gain_db = params.get("output_gain_db", 0.0)
            return self._restore_shape((out * (10.0 ** (out_gain_db / 20.0))).astype(np.float32), was_mono)

        if pid == "native.studio_compressor" or key in ("gcomp", "gcomp2", "reacomp"):
            out = apply_iir_compressor(
                stereo, sr=self.sr, threshold_db=params.get("threshold_db", -18.0),
                ratio=max(1.1, params.get("ratio", 3.0)), attack_ms=params.get("attack_ms", 15.0),
                release_ms=params.get("release_ms", 120.0), makeup_db=params.get("makeup_db", 1.5),
            )
            return self._restore_shape(out, was_mono)

        if pid == "native.story_reverb" or key in ("gspace", "reaverb", "reaverbate"):
            room = params.get("room_size", params.get("room_size_pct", 50.0)) / 100.0
            wet = params.get("wet_mix", 25.0) / 100.0
            pre_ms = params.get("pre_delay_ms", 20.0)
            d1 = max(1, int(self.sr * ((pre_ms / 1000.0) + 0.025 * room)))
            d2 = max(2, int(self.sr * ((pre_ms / 1000.0) + 0.061 * room)))
            wet_sig = np.zeros_like(stereo)
            if n > d1:
                wet_sig[d1:] += stereo[:-d1] * (0.45 * room)
            if n > d2:
                wet_sig[d2:] += stereo[:-d2] * (0.28 * room)
            damp_hz = max(600.0, min(14000.0, params.get("damping_hz", 5500.0)))
            wet_sig = self._apply_sos(wet_sig, self._safe_butter(1, damp_hz, btype="lowpass"))
            return self._restore_shape(((1.0 - wet) * stereo + wet * (stereo + wet_sig)).astype(np.float32), was_mono)

        if pid == "native.noise_gate_debreath" or key in ("ggate", "noisegate", "trimsilence"):
            out = apply_iir_noise_gate(
                stereo, sr=self.sr,
                threshold_db=params.get("threshold_db", params.get("gate_thresh_db", -40.0)),
                reduction_db=params.get("reduction_db", params.get("floor_db", params.get("level_reduction_db", -20.0))),
                attack_ms=params.get("attack_ms", 4.0), release_ms=params.get("release_ms", 90.0),
            )
            if "low_cut_hz" in params:
                out = self._apply_sos(out, self._safe_butter(2, max(20.0, min(400.0, params["low_cut_hz"])), btype="highpass"))
            return self._restore_shape(out, was_mono)

        if pid == "native.master_limiter" or key in ("gclip", "gmax", "gsatmax", "realimit"):
            return self._restore_shape(apply_lookahead_limiter(stereo, self.sr, key, params), was_mono)

        if key == "gband":
            low_c = max(30.0, min(3000.0, params.get("low_cut_hz", 350.0)))
            high_c = max(low_c + 200.0, min(18000.0, params.get("high_cut_hz", 3200.0)))
            mix = params.get("mix", 100.0) / 100.0
            filtered = self._apply_sos(stereo, self._safe_butter(2, [low_c, high_c], btype="bandpass"))
            return self._restore_shape((1.0 - mix) * stereo + mix * filtered, was_mono)

        if key == "ghi":
            mix = params.get("mix", 100.0) / 100.0
            filtered = self._apply_sos(stereo, self._safe_butter(2, max(20.0, min(2000.0, params.get("cutoff_hz", 100.0))), btype="highpass"))
            return self._restore_shape((1.0 - mix) * stereo + mix * filtered, was_mono)

        if key == "glow":
            mix = params.get("mix", 100.0) / 100.0
            filtered = self._apply_sos(stereo, self._safe_butter(2, max(100.0, min(12000.0, params.get("cutoff_hz", 850.0))), btype="lowpass"))
            return self._restore_shape((1.0 - mix) * stereo + mix * filtered, was_mono)

        if key in ("gchorus", "gtrichorus", "dualtapedecks"):
            return self._restore_shape(apply_chorus_or_tape(stereo, self.sr, key, params), was_mono)

        if key in ("gdelay", "readelay", "delayreb"):
            d_ms = params.get("delay_ms", params.get("tap1_ms", 220.0))
            fb = params.get("feedback_pct", 35.0) / 100.0
            wet = params.get("wet_mix", 25.0) / 100.0
            out = self._delay_line(stereo, d_ms, fb, wet)
            if "tap2_ms" in params:
                out[:, 1] = self._delay_line(stereo[:, 1], params["tap2_ms"], fb, wet)
            return self._restore_shape(out, was_mono)

        if key == "gduckdly":
            return self._restore_shape(apply_gduckdly(stereo, self.sr, params), was_mono)

        if key in ("gform", "reapitch", "gpitchgate"):
            shift_st = params.get("pitch_shift_st", params.get("shift_semitones", -3.0))
            formant_st = params.get("formant_shift_st", -2.0)
            mix = params.get("mix", params.get("wet_mix", 100.0)) / 100.0
            shifted = self._pitch_resample(stereo, shift_st)
            f_center = max(250.0, min(4000.0, 900.0 * (2.0 ** (formant_st / 12.0))))
            sos = self._safe_butter(2, [max(100.0, f_center * 0.7), min(8000.0, f_center * 1.4)], btype="bandpass")
            formant_layer = self._apply_sos(shifted, sos) * 0.6 + shifted * 0.7
            return self._restore_shape((1.0 - mix) * stereo + mix * formant_layer, was_mono)

        if key == "reavoice":
            wet = params.get("wet_mix", 45.0) / 100.0
            v1 = self._pitch_resample(stereo[:, 0], params.get("voice1_shift_st", 4.0))
            v2 = self._pitch_resample(stereo[:, 1], params.get("voice2_shift_st", -5.0))
            return self._restore_shape((1.0 - wet * 0.5) * stereo + wet * np.column_stack([v1, v2]), was_mono)

        if key in ("ggrain", "grevdly"):
            return self._restore_shape(apply_ggrain_or_grevdly(stereo, self.sr, key, params), was_mono)

        if key in ("gmonobass", "basstocenter"):
            return self._restore_shape(apply_gmonobass_or_basstocenter(stereo, self.sr, key, params), was_mono)

        if key == "gmulti":
            return self._restore_shape(apply_gmulti_multiband(stereo, self.sr, params), was_mono)

        if key in ("gstereo", "widener"):
            width = params.get("width_pct", params.get("width_factor_pct", 135.0)) / 100.0
            mid = 0.5 * (stereo[:, 0] + stereo[:, 1])
            side = 0.5 * (stereo[:, 0] - stereo[:, 1]) * width
            if side.max() == 0.0 and width > 1.0 and n > 32:
                side = np.roll(mid, 18) * 0.18 * (width - 1.0)
            return self._restore_shape(np.column_stack([mid + side, mid - side]), was_mono)

        if key in ("grect", "gsnap", "vocoder", "reavocode"):
            freq = max(50.0, min(600.0, params.get("quantize_hz", params.get("carrier_hz", params.get("carrier_freq_hz", 140.0)))))
            wet = params.get("wet_mix", params.get("radar_mix_pct", 75.0)) / 100.0
            t = np.arange(n, dtype=np.float32) / float(self.sr)
            carrier = np.sign(np.sin(2.0 * np.pi * freq * t)) * 0.5 + 0.5 * np.sin(2.0 * np.pi * freq * 2.0 * t)
            smooth_env = self._apply_sos(np.abs(stereo), signal.butter(2, 120.0, btype="lowpass", fs=self.sr, output="sos")) * 2.2
            mod = np.column_stack([smooth_env[:, 0] * carrier, smooth_env[:, 1] * carrier])
            return self._restore_shape((1.0 - wet) * stereo + wet * mod, was_mono)

        if key in ("reasurround", "reasurround2", "panlfo2a", "panramp"):
            return self._restore_shape(apply_spatial_pan_equal_power(stereo, self.sr, key, params), was_mono)

        if key == "clipfix":
            thresh = params.get("threshold_pct", 95.0) / 100.0
            headroom = 10.0 ** (params.get("reduce_gain_db", -3.0) / 20.0)
            peak = float(np.max(np.abs(stereo))) + 1e-6
            clipped = np.abs(stereo) >= (peak * thresh)
            out = stereo.copy()
            if np.any(clipped):
                smoothed = self._apply_sos(out, signal.butter(2, 6000.0, btype="lowpass", fs=self.sr, output="sos"))
                out[clipped] = smoothed[clipped]
            return self._restore_shape(out * headroom, was_mono)

        if key == "repair-channel":
            mode = int(round(params.get("repair_mode", 3.0)))
            blend = max(0.0, min(1.0, params.get("blend_pct", 100.0) / 100.0))
            out = stereo.copy()
            if mode == 1:
                out[:, 1] = (1.0 - blend) * out[:, 1] + blend * out[:, 0]
            elif mode == 2:
                out[:, 0] = (1.0 - blend) * out[:, 0] + blend * out[:, 1]
            else:
                avg = 0.5 * (out[:, 0] + out[:, 1])
                out[:, 0] = (1.0 - blend) * out[:, 0] + blend * (0.7 * out[:, 0] + 0.3 * avg)
                out[:, 1] = (1.0 - blend) * out[:, 1] + blend * (0.7 * out[:, 1] + 0.3 * avg)
            return self._restore_shape(out, was_mono)

        if key == "pseudostereo":
            d_ms = params.get("delay_ms", 8.5)
            mix = params.get("effect_mix_pct", 65.0) / 100.0
            d_samp = max(1, min(n - 1, int(self.sr * (d_ms / 1000.0)))) if n > 2 else 1
            side = np.roll(stereo[:, 0], d_samp) * mix * 0.45
            return self._restore_shape(np.column_stack([stereo[:, 0] + side, stereo[:, 1] - side]), was_mono)

        if key == "channel-mixer":
            ll = params.get("left_to_left_pct", 100.0) / 100.0
            rl = params.get("right_to_left_pct", 0.0) / 100.0
            lr = params.get("left_to_right_pct", 0.0) / 100.0
            rr = params.get("right_to_right_pct", 100.0) / 100.0
            return self._restore_shape(np.column_stack([stereo[:, 0] * ll + stereo[:, 1] * rl, stereo[:, 0] * lr + stereo[:, 1] * rr]), was_mono)

        if key == "vocalrediso":
            return self._restore_shape(apply_vocalrediso(stereo, self.sr, params), was_mono)

        if key == "delaypit":
            d_ms = params.get("delay_ms", 220.0)
            fb = params.get("feedback_pct", 40.0) / 100.0
            pitched = self._pitch_resample(stereo, params.get("pitch_step_st", 2.0))
            d_samp = max(1, min(n - 1, int(self.sr * (d_ms / 1000.0)))) if n > 2 else 1
            out = stereo.copy()
            if n > d_samp:
                out[d_samp:] += pitched[:-d_samp] * fb
            return self._restore_shape(out, was_mono)

        if key == "bouncingball":
            init_ms = params.get("initial_delay_ms", 280.0)
            bounces = int(max(2, min(12, round(params.get("bounces", 6.0)))))
            decay = params.get("decay_pct", 75.0) / 100.0
            out, offset, cur_ms, amp = stereo.copy(), 0, init_ms, decay
            max_step = max(1, n // (bounces + 1))
            for _ in range(bounces):
                offset += min(max_step, max(1, int(self.sr * (cur_ms / 1000.0))))
                if offset >= n:
                    break
                out[offset:] += stereo[:-offset] * amp
                cur_ms *= 0.72
                amp *= decay
            return self._restore_shape(out, was_mono)

        if key == "studiofadeout":
            tail_pct = max(0.05, min(1.0, params.get("fade_tail_pct", 35.0) / 100.0))
            curve_shape = float(params.get("curve_shape", 0.0))
            high_cut = max(200.0, min(float(self.sr) * 0.48, float(params.get("high_cut_sweep_hz", 2500.0))))
            tail_len = max(1, min(n, int(n * tail_pct)))
            out = stereo.copy()
            base_curve = 0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, tail_len, dtype=np.float32)))
            curve = np.power(np.clip(base_curve, 0.0, 1.0), max(0.25, 1.0 + curve_shape * 0.5)).astype(np.float32)
            out[-tail_len:] = self._apply_sos(out[-tail_len:], signal.butter(1, high_cut, btype="lowpass", fs=self.sr, output="sos")) * curve[:, None]
            return self._restore_shape(out, was_mono)

        if key in ("firex", "surf-lfo", "surf-oxy", "chimesdelay3"):
            mix = params.get("mix_pct", 25.0) / 100.0
            rng = np.random.default_rng(42)
            t = np.arange(n, dtype=np.float32) / float(self.sr)
            if key == "firex":
                tex = rng.normal(0.0, 0.08, size=(n, 2)).astype(np.float32) * 0.3 + (rng.random((n, 2)) > 0.992).astype(np.float32) * 0.35
            elif key == "surf-oxy":
                surf_gain = 10.0 ** ((float(params.get("surf_level_db", -12.0)) + 12.0) / 20.0)
                wind_f = max(100.0, min(float(self.sr) * 0.45, float(params.get("wind_sweep_hz", 900.0))))
                spread = max(0.0, min(1.0, float(params.get("stereo_spread_pct", 90.0)) / 100.0))
                sos_wind = signal.butter(2, [max(40.0, wind_f * 0.4), min(float(self.sr) * 0.48, max(max(40.0, wind_f * 0.4) + 50.0, wind_f * 1.6))], btype="bandpass", fs=self.sr, output="sos")
                p1, p2 = rng.normal(0.0, 0.12, size=n).astype(np.float32), rng.normal(0.0, 0.12, size=n).astype(np.float32)
                tex = np.column_stack([signal.sosfilt(sos_wind, p1), signal.sosfilt(sos_wind, (1.0 - spread) * p1 + spread * p2)]).astype(np.float32) * surf_gain
            elif key == "surf-lfo":
                lfo = (0.5 + 0.5 * np.sin(2.0 * np.pi * (1.0 / max(1.0, params.get("wave_period_s", 5.0))) * t))[:, None]
                nyq = float(self.sr) * 0.48
                tex = self._apply_sos(rng.normal(0.0, 0.12, size=(n, 2)).astype(np.float32), signal.butter(2, [min(200.0, nyq * 0.4), min(1800.0, nyq)], btype="bandpass", fs=self.sr, output="sos")) * lfo
            else:
                freq = params.get("shimmer_freq_hz", 2200.0)
                shimmer = (0.12 * np.sin(2.0 * np.pi * freq * t) + 0.08 * np.sin(2.0 * np.pi * (freq * 1.498) * t)) * np.exp(-2.5 * np.mod(t, 0.45))
                tex = np.column_stack([shimmer, np.roll(shimmer, max(1, int(0.04 * self.sr)))])
            return self._restore_shape((1.0 - mix * 0.3) * stereo + mix * tex.astype(np.float32), was_mono)

        mix_val = params.get("mix", params.get("wet_mix", 50.0)) / 100.0
        gain_lin = 10.0 ** (params.get("output_gain_db", 0.0) / 20.0)
        wet_sig = self._apply_sos(stereo, signal.butter(1, 100.0, btype="highpass", fs=self.sr, output="sos")) * gain_lin
        return self._restore_shape((1.0 - mix_val) * stereo + mix_val * wet_sig, was_mono)

    def _inspect_vst3_parameters(self, vst3_path: Optional[str], plugin_id: Optional[str] = None) -> List[PluginParameter]:
        for raw_key in filter(None, [
            self._get_imported_key(plugin_id) if plugin_id else None,
            Path(vst3_path).stem.lower() if vst3_path else None,
        ]):
            spec = (
                self.IMPORTED_PLUGIN_SPECS.get(raw_key)
                or self.IMPORTED_PLUGIN_SPECS.get(raw_key.replace("_", "-"))
                or self.IMPORTED_PLUGIN_SPECS.get(raw_key.replace(" ", "_"))
            )
            if spec:
                return [p.model_copy(deep=True) for p in spec["params"]]
        return [
            _param("mix", "Mix (Dry / Wet)", "Espaço", 50.0, 0.0, 100.0, 2.0, 0.5, "%"),
            _param("output_gain_db", "Ganho de Saída", "Principais", 0.0, -24.0, 12.0, 1.0, 0.2, "dB"),
        ]

    def _apply_sos(self, audio: np.ndarray, sos: np.ndarray) -> np.ndarray:
        if audio.ndim == 2 and audio.shape[1] >= 2:
            return apply_sos_stereo(audio, sos)
        stereo, was_mono = self._ensure_stereo(audio)
        out = apply_sos_stereo(stereo, sos)
        return self._restore_shape(out, was_mono)
