# Behaviour Spec 0009: Manual Interativo Pesquisável ("Como Fazer...") e Guia Completo

## Exemplo Concreto de Uso (Aprovado pelo Humano)
```python
from ui_wx.manual_catalog_policy import search_manual_topics

topics = search_manual_topics("musica antes da fala", category="COMO_FAZER")
assert topics and "Pre-Roll" in topics[0].title
```

## Cenários Observáveis (Casos Antes da Aceitação)

### Cenário 1: Busca normalizada por objetivo prático e filtro por categoria
- **Dado (Given):** O catálogo de tópicos do manual carregado em memória com receitas passo a passo e referências por painel.
- **Quando (When):** O consumidor chama `search_manual_topics("musica antes da fala", category="COMO_FAZER")` ou busca sem acentos por `"cortar palavra"`, `"coro"` ou `"ducking"`.
- **Então (Then):** A função retorna os tópicos correspondentes ordenados por relevância sem exigir acentuação exata, respeitando o filtro de categoria.

### Cenário 2: Abertura, navegação, leitura, cópia e fechamento do diálogo interativo
- **Dado (Given):** A janela principal aberta no Echosphere Studio com foco no painel de roteiro vivo.
- **Quando (When):** O usuário aciona o atalho de Manual Interativo ou o item do menu de ajuda, digita um termo de busca, pressiona Enter para ouvir a explicação, copia o comando de exemplo e fecha com Escape.
- **Então (Then):** O diálogo registra mudança de foco na caixa-preta, anuncia os resultados encontrados, lê o passo a passo completo, copia o comando para a área de transferência e restaura o foco ao controle de origem ao fechar.

### Cenário 3: Comando natural na paleta e no interpretador
- **Dado (Given):** O interpretador de comandos naturais e a paleta de comandos abertos pelo usuário.
- **Quando (When):** O usuário executa `/manual`, `/guia` ou `/como fazer pre-roll`.
- **Então (Then):** O interpretador retorna ação estruturada com a orientação do tópico mais relevante, e a paleta fecha e abre o diálogo do Manual Interativo pré-filtrado.

### Cenário 4: Integridade do documento externo completo de manual
- **Dado (Given):** O arquivo de documentação `docs/MANUAL.md` no repositório.
- **Quando (When):** O usuário ou o teste de especificação inspeciona o conteúdo do manual externo.
- **Então (Then):** O arquivo contém todas as seções principais: Visão Geral, Guia Prático "Como Fazer...", Referência Completa de Atalhos por Janela/Painel e Guia Completo da Paleta de Comandos (`/`).
