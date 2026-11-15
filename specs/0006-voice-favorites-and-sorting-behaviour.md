# Behaviour Spec 0006: Favoritar/Remover Vozes da Conta e Ordenação no Catálogo de Vozes

## Exemplo Concreto de Uso (Aprovado pelo Humano)
```python
# 1. Busca em Minhas Vozes com ordenação padrão pelas salvas mais recentemente ("recent")
res_recent = bm.search_elevenlabs_voices(q="", sort_by="recent", active_panel="VOICE_EXPLORER")
assert res_recent["ok"] is True
assert res_recent["sort_by"] == "recent"

# 2. Favoritar / Adicionar voz da comunidade apenas na conta (sem escalar personagem)
fav_add = bm.toggle_elevenlabs_voice_favorite(
    bm.ElevenLabsVoiceFavoriteToggleRequest(
        voice_id="comm_v_01_nordic",
        voice_name="Ragnar (Guerreiro Nórdico)",
        public_owner_id="pub_owner_nfkd_001",
        tab="COMMUNITY",
        active_panel="COMMUNITY_VOICES",
    )
)
assert fav_add["ok"] is True
assert fav_add["is_favorited"] is True

# 3. Desfavoritar / Remover voz da conta pelo mesmo comando de alternância
fav_rem = bm.toggle_elevenlabs_voice_favorite(
    bm.ElevenLabsVoiceFavoriteToggleRequest(
        voice_id=fav_add["voice_id"],
        voice_name="Ragnar (Guerreiro Nórdico)",
        public_owner_id="pub_owner_nfkd_001",
        tab="MY_VOICES",
        active_panel="VOICE_EXPLORER",
    )
)
assert fav_rem["ok"] is True
assert fav_rem["is_favorited"] is False
```

## Cenários Observáveis (Casos Antes da Aceitação)

### Cenário 1: Ordenação Padrão por Vozes Salvas Mais Recentemente na Aba Minhas Vozes
- **Dado (Given):** A conta do usuário possui vozes com diferentes carimbos de tempo (`created_at_unix`, `favorited_at_unix` ou `sharing.date_unix`) ou timestamps locais de adição/favorito.
- **Quando (When):** O usuário abre a aba `Minhas Vozes Salvas` (`Alt+1`) ou executa `search_elevenlabs_voices` com a ordenação padrão (`sort_by="recent"`).
- **Então (Then):** As vozes com data de salvamento/criação mais recente aparecem primeiro no topo da lista (antes das vozes mais antigas e das oficiais sem data de criação), e a descrição enxuta/detalhada informa quando a voz é favorita ou da conta.

### Cenário 2: Alternar Favorito na Aba Biblioteca da Comunidade (`F7` / `Alt+F`) Sem Fechar o Diálogo
- **Dado (Given):** O usuário está navegando na aba `Biblioteca da Comunidade` (`Alt+2`) sobre uma voz que ainda não está salva na conta.
- **Quando (When):** Pressiona `F7` ou `Alt+F`.
- **Então (Then):** A voz é adicionada à conta ElevenLabs (`POST /v1/voices/add/{public_owner_id}/{voice_id}`) e marcada como favorita sem alterar o personagem atual e sem fechar o `VoiceCatalogDialog`, anunciando no NVDA que a voz foi adicionada aos favoritos/conta; se pressionar `F7` ou `Alt+F` novamente na mesma voz, ela é removida da conta (`DELETE /v1/voices/{voice_id}`) e desfavoritada.

### Cenário 3: Remover ou Desfavoritar Voz na Aba Minhas Vozes (`F7` / `Alt+F` / `Delete`)
- **Dado (Given):** O usuário está na aba `Minhas Vozes Salvas` (`Alt+1`) sobre uma voz salva da comunidade/conta ou marcada como favorita.
- **Quando (When):** Pressiona `F7`, `Alt+F` ou `Delete` (na lista).
- **Então (Then):** Se a voz for uma voz salva da comunidade ou criada na conta (ou se o usuário acionar `Delete` / desfavoritar em voz copiada), ela é removida da conta (`DELETE /v1/voices/{voice_id}`) e da lista de favoritos, atualizando a lista imediatamente e mantendo o cursor na posição adjacente; se for uma voz oficial (`premade`) que não pode ser apagada da plataforma, alterna seu marcador de favorito local no SQLite.

### Cenário 4: Ciclagem e Seleção de Ordenação (`Alt+O` / `F8` e 5ª Lista no `F2`)
- **Dado (Given):** O usuário está na aba `Minhas Vozes Salvas` ou `Biblioteca da Comunidade`.
- **Quando (When):** Pressiona `Alt+O` ou `F8` (ou `Shift+Alt+O` / `Shift+F8` para retroceder, ou escolhe a 5ª lista `Ordenar por` no menu `F2`).
- **Então (Then):** Em `Minhas Vozes Salvas`, alterna entre `Salvas Mais Recentemente`, `Favoritas Primeiro`, `Padrão (Minhas -> Oficiais -> Pro)` e `Nome (A–Z)`. Na `Biblioteca da Comunidade`, alterna entre `Mais Recentes na Comunidade`, `Mais Populares (Clonagens)`, `Em Alta (Trending)` e `Nome (A–Z)`, reordenando a lista imediatamente e anunciando a nova ordenação e a primeira voz no NVDA.
