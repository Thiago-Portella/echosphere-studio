# Spec 0001: Motor de Áudio Escalável por Cena, Bridge VST2 64-bit, DSP com Envelope Real, Room Tone e Trajetória de Pan (Onda 1)

- **Status:** Accepted
- **Data:** 2026-11-08

## 1. Proposal / PRD (O Porquê)

### 1.1. Contexto e Problema
Em episódios de áudio-drama de 30 a 60 minutos:
1. `AudioEngine.render_full_mix` aloca o episódio inteiro em arrays `float32` na RAM a cada edição e `_wav_ram_cache` cresce sem limite ao audicionar milhares de arquivos na biblioteca pessoal do usuário (`G:\Meu Drive\coisas do thiago\midias`).
2. `VstHostEngine` cataloga 34 DLLs VST2 64-bit (`assets/plugins/*.dll`), 21 Nyquist e 5 Nativos, mas o compressor aplica ganho sample-a-sample estático (sem filtro temporal real de `attack_ms`/`release_ms`) e não invoca `VSTPluginMain` nas DLLs.
3. Cortes (`Delete`) e pausas dramáticas (`Alt+Seta Direita`) em gravações humanas (`mic`/`file`) deixam buracos de zero digital absoluto (`0.0`), denunciando a edição.
4. Efeitos sonoros ancorados (`AnchoredEvent`) possuem apenas `pan` estático, impedindo movimentos contínuos (ex.: passos caminhando da esquerda para a direita).

### 1.2. Condições de Sucesso (`**Decided**`)
- **Decided:** Cache LRU de arquivos `.wav` em RAM com teto configurável padrão de **512 MB** (`LruWavCache`), convertendo mono para estéreo e fazendo resample para `44100 Hz`.
- **Decided:** Cache granular de sub-mixagem por Cena (`SceneMixCache`), re-renderizando apenas a(s) cena(s) cujo hash estrutural mudou.
- **Decided:** Processamento de plugins híbrido: ponte C ABI (`VSTPluginMain` 64-bit via `ctypes`) para as 34 DLLs VST2 em `assets/plugins/` com fallback determinístico para DSP matemático dotado de filtro IIR de envelope temporal (`attack_ms`/`release_ms`) e filtros Biquad Audio EQ Cookbook.
- **Decided:** Extração automática de *Room Tone* (piso de sala dos `150ms` mais silenciosos não-nulos) de takes `mic`/`file` para preencher cortes e pausas com crossfade zero-crossing, mantendo `0.0` nas vozes sintéticas da ElevenLabs (controlado por `project.settings.auto_room_tone_enabled = True`).
- **Decided:** Campo `pan_end: Optional[float] = None` em `AnchoredEvent` para trajetória contínua de Pan (`pan` inicial até `pan_end` final com lei de potência constante), ajustável em `SceneEventsManagerDialog` (`Shift+,`/`Shift+.`) com silêncio cirúrgico do NVDA e na Paleta (`/sfx <q> pan -0.8 a +0.8`).

### 1.3. Não-Objetivos (Out of Scope)
- Editor visual/modal de múltiplos keyframes de automação por curva Bezier.

### 1.4. Alternativas Rejeitadas (`Rejected`)
- **Rejected:** *Streaming puro de disco no callback PortAudio sem cache por cena* — causaria *underruns* e latência ao saltar entre palavras no Roteiro Vivo.
- **Rejected:** *Gerar ruído rosa sintético em pausas de vozes da ElevenLabs* — contaminaria a limpeza das vozes sintéticas.
- **Rejected:** *Diálogo modal dedicado para múltiplos keyframes de automação* — adicionaria paradas de `Tab` desnecessárias para o usuário de NVDA.

---

## 2. Behaviour Spec (Comportamento Observável)

### Exemplo Concreto de Uso (Aprovado pelo Humano)
```text
# No Gerenciador de Eventos da Cena (Ctrl+Tab / Shift+E):
',' / '.'          -> Ajusta Pan Inicial (-1.00 a +1.00) em silêncio cirúrgico do NVDA + Audition In-Place
'Shift+,'/'Shift+.' -> Ajusta Pan Final (pan_end: -1.00 a +1.00) criando trajetória L <-> R

# Na Paleta de Comandos ('/'):
/sfx passos pan -0.8 a +0.8
```

### Cenário 1: Evicção Determinística no Cache LRU de WAVs
- **Dado (Given):** Um `LruWavCache(max_bytes=1_000_000)` contendo 2 buffers de `600 KB`.
- **Quando (When):** O segundo buffer é inserido.
- **Então (Then):** O buffer mais antigo é descartado automaticamente e `current_bytes <= 1_000_000`.

### Cenário 2: Invalidação Seletiva por Cena (`SceneMixCache`)
- **Dado (Given):** Um projeto com 2 cenas renderizadas em `SceneMixCache`.
- **Quando (When):** Uma fala da Cena 2 tem seu `gain_db` alterado.
- **Então (Then):** A Cena 1 é reutilizada do cache (`cache_hit=True`) e apenas a Cena 2 é re-renderizada.

### Cenário 3: Compressor com Envelope Temporal Real (`attack_ms` / `release_ms`) e Bridge VST2
- **Dado (Given):** Um sinal com degrau abrupto de amplitude (`-30 dBFS -> -2 dBFS`) passando pelo compressor.
- **Quando (When):** Processado com `attack_ms=5.0` vs `attack_ms=80.0`.
- **Então (Then):** A redução de ganho nos primeiros `10ms` é mais suave com `attack_ms=80.0` do que com `attack_ms=5.0`, e nenhum sample contém `NaN` ou `Inf`.

### Cenário 4: Room Tone em Cortes de Microfone vs. Silêncio em Voz ElevenLabs
- **Dado (Given):** Um take gravado (`source_type="mic"`) com piso de sala em `-52 dBFS` e um take sintético (`source_type="elevenlabs"`).
- **Quando (When):** `RoomTonePolicy` gera preenchimento para uma pausa/corte de `200ms`.
- **Então (Then):** O take `mic` recebe preenchimento acústico contínuo com RMS compatível ao piso de sala do take, enquanto o take `elevenlabs` mantém `0.0` absoluto.

### Cenário 5: Trajetória de Pan Inicial $\rightarrow$ Pan Final (`pan_end`)
- **Dado (Given):** Um `AnchoredEvent` com `pan = -0.8` e `pan_end = +0.8`.
- **Quando (When):** Renderizado por `SpatialPainter.apply_spatial_preset`.
- **Então (Then):** O início do áudio tem energia predominante no canal esquerdo (`L > R`) e o final do áudio tem energia predominante no canal direito (`R > L`).

---

## 3. Tech Spec (Desenho Interno e Papéis)

| Arquivo | Papel (`Role`) | Responsabilidade Única (`<= 250` linhas) | Colaboradores |
| :--- | :--- | :--- | :--- |
| `backend/engine/lru_wav_cache.py` | `adapter` | Cache LRU em RAM limitado por bytes com leitura `soundfile`, mono->stereo e resample | `soundfile`, `scipy.signal` |
| `backend/engine/scene_mix_cache.py` | `service` | Assinatura de hash por `Scene` e armazenamento de buffers por cena | `ProjectModel`, `Scene` |
| `backend/engine/vst2_native_bridge.py` | `adapter` | Carregamento C ABI (`AEffect` / `VSTPluginMain`) 64-bit das DLLs em `assets/plugins/` | `ctypes` |
| `backend/engine/biquad_envelope_dsp.py` | `policy` | Seguidor de envelope IIR (`attack_ms`/`release_ms`), filtros Biquad e rampa `pan -> pan_end` | `numpy`, `scipy.signal` |
| `backend/engine/room_tone_policy.py` | `policy` | Extração de segmento de menor energia não-nula e loop com crossfade cosseno | `numpy` |
