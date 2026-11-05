# Project: Echosphere Studio — Voice Design (Criação por Prompt) & Community Shared Voices Library

## Architecture
- **Unified ElevenLabs Voice Architecture**:
  - Distinguishes clearly between private account voices (`GET /v1/voices`) and global public shared voices (`GET /v1/shared-voices`).
  - Provides Voice Design via natural language text prompts (`POST /v1/text-to-voice/create-previews` and `POST /v1/text-to-voice`), generating 3 audio previews and saving selected voices into the user's account and project cast.
  - Provides Community Voice Library exploration (`GET /v1/shared-voices`) with textual and faceted search (language, accent, gender, category, age) and zero-cost addition to account (`POST /v1/voices/add/{public_user_id}/{voice_id}`).
- **Zero-Cost Caching & RAM Playback Engine**:
  - Sample audition for both community voices and voice design takes is 100% free of TTS synthesis credits (Rule 5 AGENTS.md), saved in `assets/elevenlabs_previews/` and auditioned via the persistent `AudioEngine` PortAudio stream (`< 5ms` latency, Rule 3 AGENTS.md).
- **Offline & Simulation Fallback**:
  - Full local fallback synthesis for tests and offline usage: generates authentic 3-take formantic previews and curated community catalog without consuming API credits or requiring network access during `pytest` or `vitest`.
- **Accessible NVDA Focus Mode UI (Unified Voice Hub)**:
  - Evolves `VoiceCatalogModal.tsx` into a 3-tab accessible WAI-ARIA 1.2 modal:
    - Tab 1: `Minhas Vozes Salvas (Conta)` (preserves 100% of existing functionality).
    - Tab 2: `Biblioteca da Comunidade (Shared Library)` (live search, preview with `Space`/`Tab`, `Enter` to add & assign, `Ctrl+Enter` as layer).
    - Tab 3: `Criar Voz por Prompt (Voice Design)` (prompt description, auto-injection of current scene line as sample text, 3 takes audition, name input & save).
  - Navigation: `F4` / `Shift+F4` circular tab cycling (`+1` / `-1`), `Ctrl+F4` searchable `CycleDropdownModal`, `Ctrl+1..3` direct jump.
  - Strict accessibility: `role="application"`, zero browse mode, 30ms focus delay, aria-live optimistic announcements, focus restoration.
- **Natural Command Palette (`/`) & Telemetry**:
  - Commands with Unicode NFKD normalization: `/criar voz <prompt>`, `/comunidade <termo>`, `/buscar vozes <termo>`, `/adicionar voz comunidade <id/nome>`.
  - Structured events in `AgentTelemetryService` / `flightRecorder` with case-insensitive API key masking (`sk_`, `xi-`).

## Feature Inventory
| # | Feature | Description | Milestone | Source |
|---|---------|-------------|-----------|--------|
| 1 | Voice Design Previews Generation | Backend method & endpoint `POST /api/elevenlabs/voice-design/generate` calling `/v1/text-to-voice/create-previews`, decoding 3 base64 preview takes to WAV | M1 | Survey |
| 2 | Voice Design Preview Playback | Zero-cost auditioning of generated takes from `assets/elevenlabs_previews/design_{id}.wav` via persistent stream | M1 | Survey |
| 3 | Voice Design Save & Cast | Backend method & endpoint `POST /api/elevenlabs/voice-design/save` calling `/v1/text-to-voice`, updating account catalog, casting to character, undo snapshot | M1 | Survey |
| 4 | Shared Voices Search | Backend method & endpoint `GET /api/elevenlabs/community/voices` calling `/v1/shared-voices` with search, language, accent, gender, category filters | M1 | Survey |
| 5 | Shared Voices Preview Playback | Zero-cost auditioning of community `preview_url` cached in `assets/elevenlabs_previews/cdn_preview_{id}.wav` | M1 | Survey |
| 6 | Shared Voices Add to Account & Cast | Backend method & endpoint `POST /api/elevenlabs/community/add` calling `/v1/voices/add/{public_user_id}/{voice_id}`, updating account catalog & casting | M1 | Survey |
| 7 | Offline & Mock Simulation | Native fallback generating 3 formantic preview takes and curated community voices when API key is empty or in CI tests | M1 | Survey |
| 8 | Natural Command Palette Integration | `/criar voz <prompt>`, `/comunidade <termo>`, `/buscar vozes <termo>` with Unicode NFKD normalization in `command_parser.py` | M1 | Survey |
| 9 | Structured Telemetry & Key Masking | Logging `VOICE_DESIGN_*` and `COMMUNITY_VOICE_*` events with regex masking for `sk_` and `xi-` in `AgentTelemetryService` | M1 | Survey |
| 10 | TypeScript Types Definition | `ElevenLabsCommunityVoiceItem`, `VoiceDesignPreviewTake`, `VoiceDesignParams` in `src/types/project.ts` | M2 | Survey |
| 11 | Unified Voice Hub (3 Tabs WAI-ARIA) | Evolution of `VoiceCatalogModal.tsx` into 3 accessible tabs with role="tablist", role="tab", role="tabpanel" | M2 | Survey |
| 12 | Tab 1: Account Voices Preservation | 100% preservation of existing personal voice list, `F2` gender, `F3` category, Enter/Ctrl+Enter, Space/Tab | M2 | Survey |
| 13 | Tab 2: Community Shared Voices UI | Search input, faceted filters, preview audition with Space/Tab, Enter to add & assign, Ctrl+Enter as layer | M2 | Survey |
| 14 | Tab 3: Voice Design via Prompt UI | Form with prompt, sample text from current scene line, generation trigger, 3 takes selector, audition, name input & save | M2 | Survey |
| 15 | Universal Tab Navigation & Focus Guard | `F4`/`Shift+F4`, `Ctrl+F4` (`CycleDropdownModal`), `Ctrl+1..3`, 30ms focus delay, optimistic announcements, zero focus loss to `document.body` | M2 | Survey |
| 16 | Command Palette Suggestions & Telemetry | Adding suggestions to `CommandPaletteModal.tsx` and dispatching client flight recorder events | M2 | Survey |
| 17 | Backend Pytest Adversarial Suite | `backend/tests/test_voice_design_community.py` testing endpoints, mock/offline behavior, zero credits, disk hygiene | M3 | Survey |
| 18 | Frontend Vitest Component Suite | `src/tests/voice_design_community.test.tsx` testing tab navigation, accessibility, combobox, take selection | M3 | Survey |
| 19 | Full E2E & Build Integrity | Clean `npm run build`, full pytest suite passing with zero regressions, disk hygiene verified | M3 | Survey |

## Milestones
| # | Name | Scope | Dependencies | Status |
|---|------|-------|-------------|--------|
| M1 | Backend Voice Design, Shared Voices & Command Integration | `elevenlabs_service.py`, `main.py`, `command_parser.py`, `agent_telemetry.py`, offline simulation | none | DONE (b0997e94-e1d5-4760-aeaf-68cb9060ef26) |
| M2 | Frontend Unified Voice Hub & NVDA Focus Mode | `project.ts`, `VoiceCatalogModal.tsx` (3-tab Voice Hub), `CommandPaletteModal.tsx`, `FocusModeManager.tsx`, NVDA | none | DONE (0f57c1aa-f244-4f68-ba8a-adf749922288) |
| M3 | Unified Verification, Adversarial Testing & Forensic Audit | `test_voice_design_community.py`, `voice_design_community.test.tsx`, full pytest + vitest pass, clean `npm run build`, forensic audit | M1, M2 | DONE (reviewer_m3, challenger_m3, auditor_m3) |

## Interface Contracts
### Backend REST APIs ↔ Frontend React
- `POST /api/elevenlabs/voice-design/generate`:
  - Request: `{ prompt: str, preview_text?: str, gender?: str, age?: str, accent?: str, accent_strength?: float, active_panel?: str }`
  - Response: `{ ok: bool, previews: List[{ generated_voice_id: str, duration_secs: float, media_type: str }], spoken: str }`
- `POST /api/elevenlabs/voice-design/preview`:
  - Request: `{ generated_voice_id: str, active_panel?: str }`
  - Response: `{ ok: bool, spoken: str, credits_charged: 0.0 }`
- `POST /api/elevenlabs/voice-design/save`:
  - Request: `{ generated_voice_id: str, voice_name: str, voice_description?: str, target_speaker?: str, active_panel?: str }`
  - Response: `{ ok: bool, voice_id: str, voice_name: str, spoken: str, project: ProjectModel }`
- `GET /api/elevenlabs/community/voices`:
  - Query: `search?: str, page?: int, page_size?: int, gender?: str, age?: str, accent?: str, language?: str, category?: str`
  - Response: `{ ok: bool, items: List[ElevenLabsCommunityVoiceItem], total_count: int, has_more: bool, spoken: str }`
- `POST /api/elevenlabs/community/preview`:
  - Request: `{ voice_id: str, preview_url: str, voice_name?: str, active_panel?: str }`
  - Response: `{ ok: bool, spoken: str, credits_charged: 0.0 }`
- `POST /api/elevenlabs/community/add`:
  - Request: `{ public_owner_id: str, voice_id: str, new_name: str, target_speaker?: str, as_layer?: bool, active_panel?: str }`
  - Response: `{ ok: bool, voice_id: str, voice_name: str, spoken: str, project: ProjectModel }`

## Code Layout
- Backend Services:
  - `backend/services/elevenlabs_service.py` (Core Voice Design & Shared Voices methods)
  - `backend/main.py` (REST routes, Pydantic schemas, undo integration)
  - `backend/services/command_parser.py` (Natural commands with NFKD normalization)
  - `backend/services/agent_telemetry.py` & `backend/services/telemetry_service.py` (Telemetry events & masking)
- Frontend Components:
  - `src/types/project.ts` (Community voice and Voice Design interfaces)
  - `src/components/VoiceCatalogModal.tsx` (Unified 3-tab Voice Hub with WAI-ARIA 1.2)
  - `src/components/CommandPaletteModal.tsx` (Suggestions for new voice commands)
  - `src/accessibility/FocusModeManager.tsx` (Global focus, 30ms guard, shortcut routing)
  - `src/accessibility/AgentFlightRecorder.ts` (Client-side flight recorder events)
- Tests:
  - `backend/tests/test_voice_design_community.py` (Pytest backend unit & adversarial tests)
  - `src/tests/voice_design_community.test.tsx` (Vitest frontend UI & accessibility tests)
