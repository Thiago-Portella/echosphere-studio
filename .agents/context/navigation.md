<!-- Context: navigation | Priority: high | Version: 1.0 | Updated: 2026-12-04 -->
# Context Navigation — Echosphere Studio

Índice MVI (*Project Intelligence*) para descoberta rápida de contexto antes de planejar, editar ou revisar.

| Priority | Documento | Escopo | Quando Carregar |
| :--- | :--- | :--- | :--- |
| Critical | [project-intelligence.md](project-intelligence.md) | Domínio, arquitetura 100% Python (`wxPython` + NVDA + DSP + Dual-SQLite), comandos de verificação e `Codebase References` | Sempre como primeiro carregamento antes de qualquer análise ou plano |
| Critical | [decisions-log.md](decisions-log.md) | Travas arquiteturais `**Decided**` (Dual-SQLite, SFX sem catálogo DB, Streaming DAW, Blindagem e Governança) | Antes de propor alterações de contrato, persistência, áudio ou UI |
| High | [living-notes.md](living-notes.md) | Armadilhas evitadas, invariantes de acessibilidade NVDA, latência zero, higiene de disco e regras de testes | Antes de implementar ou depurar UI `wxPython`, DSP, ElevenLabs ou telemetria |

## Referências Canônicas do Repositório
- Mapa completo de módulos e papéis (`Role`): [docs/ARCHITECTURE.md](../../docs/ARCHITECTURE.md)
- Regras globais do projeto e acessibilidade NVDA: [AGENTS.md](../../AGENTS.md)
- Manual interativo do usuário: [docs/MANUAL.md](../../docs/MANUAL.md)
- Especificações formais (Tríade `specs/0001`..`0016`): `specs/`
