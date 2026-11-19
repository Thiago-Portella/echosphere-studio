# Behaviour Spec 0013: Fluxo Profissional de Acústica, Mixagem, Sonoplastia e Direção

## Exemplo Concreto de Uso (Aprovado pelo Humano)
```python
from backend.main import state
from backend.models.project import AnchoredEvent, DialogueLine, ProjectModel, Scene, Act, WordToken
from backend.services.workstation_pro_service import (
    auto_level_project_dialogues,
    inspect_mix_anomalies,
    run_preflight_check,
    update_master_bus_config,
)

project = ProjectModel(
    acts=[
        Act(
            id="act-1",
            title="Ato 1",
            scenes=[
                Scene(
                    id="sc-1",
                    title="Caverna",
                    environment_preset="Caverna / Subterrâneo",
                    reverb_wet_pct=25.0,
                    lines=[
                        DialogueLine(
                            id="ln-1",
                            speaker="ELENA",
                            text="[whispers] Cuidado com o eco.",
                            words=[WordToken(id="w-1", text="Cuidado", start_ms=0, end_ms=500)],
                        )
                    ],
                    scene_events=[
                        AnchoredEvent(
                            id="ev-1",
                            name="Trovão",
                            asset_path="",
                            trim_start_ms=100,
                            trim_end_ms=900,
                            pitch_semitones=-2.0,
                            speed_ratio=1.1,
                            reverse=False,
                            fade_curve="EXP",
                            sidechain_duck_db=-6.0,
                        )
                    ],
                )
            ],
        )
    ]
)
engine = state.audio_engine
res_master = update_master_bus_config(project, engine, gain_db=-1.0, ceiling_dbtp=-1.0, mono_check=True)
res_level = auto_level_project_dialogues(project, engine, scope="SCENE", target_lufs=-18.0)
res_inspect = inspect_mix_anomalies(project, engine)
res_preflight = run_preflight_check(project, engine, engine.base_dir)
assert res_master["ok"] and res_level["ok"] and res_inspect["ok"] and res_preflight["ok"]
```

## Cenários Observáveis (Casos Antes da Aceitação)

### Cenário 1: Acústica Real por Cena e Distância Contínua
- **Dado (Given):** Uma cena configurada com ambiente acústico distinto de estúdio seco e uma fala posicionada longe ou com distância maior que zero.
- **Quando (When):** O motor aplica o cálculo de envio e a convolução por resposta ao impulso da cena.
- **Então (Then):** A energia direta diminui gradualmente com filtro de absorção do ar e a proporção de reverberação da cena cresce proporcionalmente à distância, preservando valores finitos sem cliques.

### Cenário 2: Canal Master no Mixer, Compatibilidade Mono e Inspetor de Anomalias
- **Dado (Given):** Um projeto com sinal de voz e fundo contendo pico acima do limite ou inversão de fase em um trecho identificado.
- **Quando (When):** O usuário configura ganho, teto e checagem mono no canal Master e executa a inspeção de anomalias.
- **Então (Then):** O estágio Master limita os picos ao teto configurado, soma ambos os canais quando em modo mono e o inspetor lista cada anomalia com cena, fala, palavra e instante exato para salto imediato.

### Cenário 3: Edição Cirúrgica Não-Destrutiva de Efeitos Sonoros e Nudging Fino
- **Dado (Given):** Um arquivo de efeito sonoro ancorado com parâmetros de recorte inicial e final, alteração de afinação em semitons, variação de velocidade, inversão reversa, curva de desvanecimento e atenuação por impacto.
- **Quando (When):** O áudio do efeito é transformado na renderização ou o deslocamento temporal é ajustado em incrementos de cinquenta ou dez milissegundos.
- **Então (Then):** Apenas o trecho recortado é processado com a afinação, velocidade, inversão e curva solicitadas sem alterar o arquivo original no disco, gerando ainda envelope de redução sobre ambiência e música.

### Cenário 4: Dicionário de Pronúncia Fonética Transparente
- **Dado (Given):** Um projeto com entradas no dicionário de pronúncia fonética e uma fala contendo marcações entre colchetes e nomes próprios cadastrados.
- **Quando (When):** O texto é preparado para envio à síntese vocal.
- **Então (Then):** Somente a cópia enviada ao sintetizador recebe a grafia fonética mantendo marcações intocadas, enquanto o texto do roteiro e as legendas permanecem com a ortografia original.

### Cenário 5: Micro-Pausa Interna Contextual Entre Palavras
- **Dado (Given):** Uma fala com múltiplas palavras alinhadas e áudio válido, com o cursor posicionado na segunda palavra ou posterior.
- **Quando (When):** O usuário aciona o ajuste de ritmo para abrir ou fechar pausa antes da palavra selecionada.
- **Então (Then):** Uma pausa com ruído de sala contínuo é inserida ou reduzida exatamente antes daquela palavra com costura em cruzamento por zero, deslocando os tempos das palavras e falas seguintes sem reescrever o áudio anterior.

### Cenário 6: Parâmetros Expressivos por Fala e Comping Direto de Takes por Trecho
- **Dado (Given):** Uma fala com velocidade individual configurada e dois ou mais takes em suas faixas de voz com palavras alinhadas.
- **Quando (When):** O usuário seleciona um intervalo de palavras e aciona o comping entre takes.
- **Então (Then):** Apenas o trecho selecionado recebe o áudio correspondente do take doador com emenda em cruzamento por zero e desvanecimento suave de quinze milissegundos, preservando o restante do take principal.

### Cenário 7: Nivelamento Dramático Inteligente de Diálogos
- **Dado (Given):** Fala neutra, fala sussurrada e fala gritada ou distante com intensidades desiguais na mesma cena.
- **Quando (When):** O comando de nivelamento automático de diálogos é executado na cena ou seleção.
- **Então (Then):** Todas são alinhadas em torno do alvo definido mantendo a diferenciação dramática negativa para sussurros e distância e positiva para gritos dentro dos limites seguros.

### Cenário 8: Validador Pré-Voo e Correção Guiada
- **Dado (Given):** Um projeto contendo falas ainda em rascunho sintético, arquivo de efeito ausente no disco ou personagem sem voz escalada.
- **Quando (When):** O validador pré-voo é executado.
- **Então (Then):** Cada pendência aparece classificada por gravidade com descrição pronta para leitura de tela e identificador direto para salto ao item no roteiro.

### Cenário 9: Bíblia de Elenco entre Episódios, Histórico Navegável e Pacote Portátil
- **Dado (Given):** Um projeto origem configurado com elenco completo, perfis de voz, cadeias de efeitos e dicionário de pronúncia, além de ações acumuladas na pilha de desfazer.
- **Quando (When):** A bíblia é importada para um novo projeto e o projeto completo é empacotado e reaberto via pacote portátil.
- **Então (Then):** O novo projeto herda todo o elenco, cadeias, dicionário e ajustes de mixagem sem perda, o histórico permite saltar diretamente a qualquer passo anterior e o pacote portátil restaura todas as mídias em qualquer diretório.

### Cenário 10: Comparação Instantânea A/B e Pré-Roll na Reprodução Contínua
- **Dado (Given):** Configurações ativas no Mixer ou na cadeia de plugins de um alvo no Rack, além de um tempo de pré-rolagem configurado para reprodução contínua.
- **Quando (When):** O usuário salva ou alterna entre os estados A e B ou dispara a reprodução contínua a partir de uma fala.
- **Então (Then):** A troca A/B alterna instantaneamente os parâmetros invalidando o cache de mixagem, e a reprodução contínua recua pelo tempo de pré-rolagem configurado respeitando o início do projeto.
