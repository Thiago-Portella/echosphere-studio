# Proposal 0013: Estação de Trabalho Profissional (Acústica por Cena, Master & Inspetor, SFX Cirúrgico, Direção Vocal e Pré-Voo)

- **Status:** Accepted
- **Data:** 2026-11-18

## 1. Contexto e Problema (Por quê)
Embora o Echosphere Studio já possua síntese vocal, plugins e mixagem em quatro camadas, o fluxo profissional de áudio-drama ainda apresenta lacunas críticas: o ambiente acústico da cena funciona apenas como rótulo descritivo sem convolução real; o mixer oculta o barramento Master e não aponta exatamente onde ocorrem picos ou problemas de fase; efeitos sonoros ancorados sempre tocam o arquivo completo sem recorte não-destrutivo, variação anti-fadiga de pitch/velocidade ou sidechain; e faltam ferramentas de direção vocal como dicionário de pronúncia, micro-pausas entre palavras, comping por trecho, nivelamento dramático de diálogos, validação pré-voo, comparação A/B e pacotes portáteis.

## 2. Condições de Sucesso
- **Decided:** Cada cena aplica um barramento de convolução de resposta ao impulso conforme seu ambiente acústico (com suporte a arquivo personalizado e variação de envio conforme a distância contínua), além de cauda contínua, introdução, fechamento e ponte musical entre cenas.
- **Decided:** O Mixer exibe a quinta faixa dedicada ao canal Master com ganho, teto de pico verdadeiro, teste de compatibilidade mono, comparação entre dois estados de mixagem e inspetor de anomalias que salta direto para a fala e palavra exata do problema.
- **Decided:** Efeitos sonoros ancorados suportam edição cirúrgica não-destrutiva (recorte inicial e final, ponto de impacto, variação de afinação, velocidade, inversão reversa, curvas de desvanecimento, atenuação por impacto na trilha e ajuste fino contínuo de antecedência em milissegundos).
- **Decided:** A direção vocal conta com dicionário de pronúncia fonética aplicado apenas na síntese sem alterar roteiro ou legendas, micro-pausa contextual da segunda palavra em diante, parâmetros expressivos individuais por fala, costura de trechos entre takes e nivelamento automático que respeita sussurros, gritos e distância.
- **Decided:** O estúdio oferece validação pré-voo antes da exportação, importação de bíblia de elenco entre episódios, histórico navegável de desfazer e refazer, empacotamento portátil de projeto e renderização incremental por janela/cena.

## 3. Não-Objetivos (Out of Scope)
- Não será implementada busca semântica interna de efeitos sonoros dentro da interface do estúdio (descoberta externa permanece via ferramenta dedicada).
- Não será adicionada exportação de sessão multipista para programas externos nem laudo textual separado na caixa de exportação.
- Não será exigida gravação de microfone para usar nenhum dos recursos acima, que priorizam síntese, efeitos e mixagem.

## 4. Alternativas Rejeitadas (`Rejected`)
- **Rejected:** Criar uma quinta aba isolada apenas para medidores do canal Master — *Motivo:* Separa o controle mestre do equilíbrio das quatro camadas e adiciona mais uma parada de navegação desnecessária.
- **Rejected:** Igualar todas as falas exatamente ao mesmo nível de volume ignorando marcações de emoção — *Motivo:* Destruiria a dinâmica dramática de sussurros, gritos e falas distantes.
- **Rejected:** Alterar o esquema fixo das tabelas relacionais com dezenas de novas colunas individuais — *Motivo:* Eleva risco de incompatibilidade em projetos salvos e viola o limite estrito de linhas dos módulos de persistência.
