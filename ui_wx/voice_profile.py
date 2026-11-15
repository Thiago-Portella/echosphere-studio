# Role: policy
"""Construtor de Perfil de Voz (Voice Profile Builder) e Gerador de Prompt em Inglês para ElevenLabs Voice Design."""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple


VOICE_PROFILE_SECTIONS: List[Dict[str, Any]] = [
    {
        "id": "identidade",
        "title": "Identidade Vocal",
        "icon": "1",
        "fields": [
            {
                "id": "idade",
                "type": "slider",
                "label": "Idade aproximada",
                "min": 0,
                "max": 100,
                "defaultValue": 35,
                "leftLabel": "0 anos",
                "rightLabel": "100 anos",
            },
            {
                "id": "tipo_voz_classif",
                "type": "radio",
                "label": "Classificação da voz",
                "options": [
                    "Masculina",
                    "Feminina",
                    "Andrógina",
                    "Neutra",
                    "Infantil",
                    "Transmasculina",
                    "Transfeminina",
                    "Não binária",
                    "Indefinida",
                ],
            },
            {
                "id": "idioma_nativo",
                "type": "combobox",
                "label": "Idioma e Sotaque",
                "help": "Idioma principal e sotaque regional.",
                "options": [
                    "Português (Brasil) — Paulista",
                    "Português (Brasil) — Carioca",
                    "Português (Brasil) — Mineiro",
                    "Português (Brasil) — Gaúcho",
                    "Português (Brasil) — Baiano",
                    "Português (Brasil) — Nordestino",
                    "Português (Brasil) — Neutro",
                    "Português (Portugal)",
                    "Inglês (EUA)",
                    "Inglês (Reino Unido)",
                    "Inglês (Austrália)",
                    "Espanhol (Espanha)",
                    "Espanhol (México)",
                    "Espanhol (Argentina)",
                    "Francês (França)",
                    "Alemão",
                    "Italiano",
                    "Japonês",
                    "Mandarim",
                    "Coreano",
                    "Russo",
                    "Árabe",
                    "Hindi",
                    "Outro",
                ],
            },
        ],
    },
    {
        "id": "som_tecnica",
        "title": "Som e Técnica",
        "icon": "2",
        "fields": [
            {
                "id": "textura",
                "type": "checkbox",
                "label": "Textura da voz",
                "multi": True,
                "grid": True,
                "options": [
                    "Lisa",
                    "Aveludada",
                    "Áspera",
                    "Rouca",
                    "Metálica",
                    "Cristalina",
                    "Seca",
                    "Sedosa",
                    "Encorpada",
                    "Macia",
                    "Granulada",
                    "Arenosa",
                    "Pastosa",
                    "Fosca",
                    "Brilhante",
                    "Dura (hard)",
                    "Líquida",
                    "Sólida",
                    "Aérea",
                    "Densa",
                    "Vaporosa",
                    "Cremosa",
                    "Avelã",
                    "Gravel (pedregosa)",
                    "Suave",
                    "Estridente",
                ],
            },
            {
                "id": "clareza",
                "type": "slider",
                "label": "Clareza e Nitidez",
                "min": 0,
                "max": 100,
                "defaultValue": 70,
                "leftLabel": "Turva / embolada",
                "rightLabel": "Perfeitamente clara e articulada",
            },
            {
                "id": "ritmo",
                "type": "combobox",
                "label": "Ritmo de fala",
                "options": [
                    "Muito lento",
                    "Lento",
                    "Moderado",
                    "Acelerado",
                    "Muito rápido",
                    "Irregular",
                    "Cadenciado",
                    "Variável",
                    "Urgente",
                    "Pausado",
                    "Fluido",
                ],
            },
            {
                "id": "entonacao",
                "type": "checkbox",
                "label": "Padrões de entonação",
                "multi": True,
                "grid": True,
                "options": [
                    "Linear (neutra)",
                    "Melodiosa",
                    "Expressiva",
                    "Discreta",
                    "Firme",
                    "Emocional",
                    "Variada",
                    "Monótona",
                    "Cantada (sing-song)",
                    "Hipnótica",
                    "Descendente (finaliza caindo)",
                    "Ascendente (finaliza subindo)",
                    "Interrogativa (sobe no fim)",
                    "Declarativa (desce no fim)",
                    "Exclamativa",
                    "Irônica",
                    "Sarcástica",
                    "Afetiva",
                    "Envolvente",
                    "Assertiva",
                ],
            },
            {
                "id": "negativas",
                "type": "checkbox",
                "label": "Características a Evitar",
                "multi": True,
                "grid": True,
                "options": [
                    "Robótica",
                    "Exageradamente dramática",
                    "Infantil",
                    "Caricata",
                    "Irritante",
                    "Cansativa",
                    "Metálica",
                    "Rádio FM (locutor padrão)",
                    "Propaganda (vendedor)",
                    "Política (discurso)",
                    "Locutor esportivo",
                    "Narrador de reality show",
                    "Falsa / forçada",
                    "Mecânica",
                    "Sem emoção (monótona)",
                    "Agressiva",
                    "Seca",
                    "Fria (distante)",
                    "Afetada",
                    "Muito lenta (entediante)",
                    "Muito rápida (atropelada)",
                    "Sussurrada (baixa)",
                    "Gritada (alta)",
                    "Pastosa (embolada)",
                    "Nariz (nasal excessivo)",
                    "Estridente",
                    "Chiado (sibilância)",
                    "Tremida (instável)",
                    "Soprosa (excesso de ar)",
                    "Anasalada (excessiva)",
                    "Gutural",
                    "Faringeal (forçada)",
                    "Laringeal (apertada)",
                    "Muito doce (enjoativa)",
                    "Muito séria (carrancuda)",
                    "Muito informal (desleixada)",
                    "Sarcástica",
                    "Passivo-agressiva",
                    "Mansplainadora",
                    "Condescendente",
                    "Pedante",
                    "Arrogante",
                    "Submissa",
                    "Muito suave (sem pegada)",
                    "Digital / sintética",
                    "Robotizada (TTS)",
                    "Autotune (artificial)",
                    "Processada demais",
                    "Com sotaque muito carregado",
                    "Difícil de entender",
                    "Sem projeção (morna)",
                ],
            },
        ],
    },
    {
        "id": "personalidade",
        "title": "Personalidade e Expressão",
        "icon": "3",
        "fields": [
            {
                "id": "emocoes",
                "type": "checkbox",
                "label": "Emoções e Sensações",
                "help": "O que esta voz transmite e provoca no ouvinte.",
                "multi": True,
                "grid": True,
                "options": [
                    "Calma / Tranquilidade",
                    "Serenidade",
                    "Autoridade",
                    "Segurança",
                    "Confiança",
                    "Simpatia",
                    "Alegria",
                    "Entusiasmo",
                    "Curiosidade",
                    "Firmeza",
                    "Inteligência",
                    "Empatia",
                    "Paciência",
                    "Melancolia",
                    "Neutralidade",
                    "Contemplação",
                    "Determinação",
                    "Paixão",
                    "Solenidade",
                    "Sobriedade",
                    "Afeto",
                    "Compaixão",
                    "Esperança",
                    "Gratidão",
                    "Humor",
                    "Ironia",
                    "Sarcasmo",
                    "Nostalgia",
                    "Ansiedade",
                    "Preocupação",
                    "Tristeza",
                    "Raiva contida",
                    "Frustração",
                    "Desprezo",
                    "Desdém",
                    "Orgulho",
                    "Humildade",
                    "Ternura",
                    "Amorosidade",
                    "Seriedade",
                    "Leveza",
                    "Descontração",
                    "Foco",
                    "Disciplina",
                    "Vulnerabilidade",
                    "Resignação",
                    "Êxtase",
                    "Devoção",
                    "Fé",
                    "Ceticismo",
                    "Assertividade",
                    "Admiração",
                    "Conforto",
                    "Inspiração",
                    "Pertencimento",
                    "Acolhimento",
                    "Paz",
                    "Ênfase",
                    "Credibilidade",
                    "Comoção",
                    "Arrepio",
                    "Emoção",
                    "Reflexão",
                    "Encantamento",
                    "Hipnose",
                    "Fascínio",
                    "Respeito",
                    "Veneração",
                    "Proteção",
                    "Cuidado",
                    "Indignação",
                    "Motivação",
                    "Diversão",
                    "Suspense",
                    "Tensão",
                    "Calafrio",
                    "Conexão profunda",
                    "Vontade de agir",
                    "Clareza mental",
                    "Relaxamento",
                    "Maravilhamento",
                    "Introspecção",
                    "Atenção total",
                    "Sonolência",
                    "Irritação (negativo)",
                    "Indiferença (negativo)",
                ],
            },
            {
                "id": "autoridade",
                "type": "slider",
                "label": "Autoridade e Confiança",
                "min": 0,
                "max": 100,
                "defaultValue": 55,
                "leftLabel": "Insegura / submissa",
                "rightLabel": "Plena autoridade e confiança",
            },
            {
                "id": "arquetipo",
                "type": "checkbox",
                "label": "Arquétipo / persona",
                "help": "Qual persona ou profissional esta voz evoca?",
                "multi": True,
                "grid": True,
                "options": [
                    "Professor universitário",
                    "Professor de yoga",
                    "Pesquisador",
                    "Jornalista investigativo",
                    "Filósofo",
                    "Historiador",
                    "Amigo",
                    "Mentor sábio",
                    "Pai experiente",
                    "Mãe",
                    "Avô sábio",
                    "Contador de histórias",
                    "Palestrante",
                    "Cientista renomado",
                    "Cientista da computação",
                    "Cientista louco",
                    "Psicólogo",
                    "Monge contemplativo",
                    "Militar",
                    "Comandante militar",
                    "Narrador de audiobook",
                    "Narrador de documentários",
                    "Narrador esportivo",
                    "Narrador de trailers",
                    "Narrador onisciente",
                    "Locutor de rádio",
                    "Diplomata sereno",
                    "Advogado brilhante",
                    "Juiz soberano",
                    "Médico humanista",
                    "Terapeuta",
                    "Coach motivacional",
                    "Vendedor",
                    "Radialista",
                    "Político experiente",
                    "Ator",
                    "Dublador",
                    "Cantor",
                    "Poeta melancólico",
                    "Escritor",
                    "Bibliotecário erudito",
                    "Padre / Pastor",
                    "Rabino",
                    "Xamã ancestral",
                    "Guru espiritual",
                    "Executivo",
                    "CEO visionário",
                    "Líder sindical",
                    "Ativista apaixonado",
                    "Empreendedor",
                    "Consultor",
                    "Estrategista",
                    "Analista",
                    "Crítico",
                    "Comentarista",
                    "Âncora de telejornal",
                    "Repórter de guerra",
                    "Cineasta",
                    "Diretor",
                    "Roteirista",
                    "Designer",
                    "Arquiteto",
                    "Engenheiro",
                    "Matemático",
                    "Filantropo",
                    "Voluntário",
                    "Jardineiro",
                    "Chef de cozinha",
                    "Músico",
                    "Artista plástico",
                    "Fotógrafo",
                    "Viajante",
                    "Aventureiro",
                    "Nômade digital",
                    "Youtuber",
                    "Podcaster",
                    "Influenciador",
                    "Treinador esportivo",
                    "Mediador",
                    "Conciliador",
                    "Detetive perspicaz",
                    "Investigador",
                    "Explorador intrépido",
                    "Naturalista",
                    "Astronauta",
                    "Piloto",
                    "Capitão",
                    "Criptógrafo",
                    "Cartógrafo",
                    "Arqueólogo",
                    "Antropólogo",
                    "Sociólogo",
                    "Economista",
                    "Filólogo",
                    "Linguista",
                    "Tradutor",
                    "Intérprete",
                    "Apresentador de TV",
                    "Guia turístico",
                    "Voz de deus / onipotente",
                    "Voz de sistema / IA",
                    "Espião sedutor",
                    "Misterioso estranho",
                    "Herói épico",
                    "Vilão calculista",
                    "Aliado fiel",
                    "Sábio ancião",
                    "Jovem prodígio",
                    "Artista revolucionário",
                    "Mestre zen (sabedoria)",
                    "Hacker ético",
                ],
            },
        ],
    },
    {
        "id": "contexto",
        "title": "Contexto",
        "icon": "4",
        "fields": [
            {
                "id": "contexto_uso",
                "type": "combobox",
                "label": "Contexto de uso",
                "options": [
                    "Audiobook (ficção)",
                    "Audiobook (não-ficção)",
                    "Documentário",
                    "Podcast",
                    "Palestra / keynote",
                    "Sala de aula (EAD)",
                    "Entrevista",
                    "Conversa casual",
                    "Vídeo institucional",
                    "Vídeo para YouTube",
                    "Meditação guiada",
                    "Telejornal",
                    "Radiojornal",
                    "Comercial de rádio",
                    "Comercial de TV",
                    "Narração de games",
                    "Dublagem (filme)",
                    "Dublagem (animação)",
                    "Assistente virtual (IVA)",
                    "Chatbot de voz",
                    "Sistema de navegação (GPS)",
                    "Acessibilidade (leitores de tela)",
                    "Audioguia (museu)",
                    "Tour virtual",
                    "Vídeo de treinamento corporativo",
                    "Videocast",
                    "Live streaming",
                    "Storytelling",
                    "Audiodescrição",
                    "E-learning",
                    "Telemarketing",
                    "Central de atendimento",
                    "Voz corporativa (brand voice)",
                    "Voz de personagem",
                    "Narração esportiva",
                    "Comentário esportivo",
                    "Voz de trailer",
                    "Voz de GOD (videogame)",
                    "Narração de documentário naturalista",
                    "Voz de suspense / terror",
                    "Voz de fantasia / RPG",
                    "Voz de sci-fi",
                ],
            },
            {
                "id": "ouvinte",
                "type": "combobox",
                "label": "Público-alvo",
                "help": "Para quem a voz está falando.",
                "options": [
                    "Crianças",
                    "Adolescentes",
                    "Jovens adultos",
                    "Adultos",
                    "Idosos",
                    "Todas as idades",
                    "Acadêmicos",
                    "Profissionais",
                    "Entusiastas",
                    "Iniciantes",
                    "Pacientes",
                    "Clientes",
                    "Consumidores",
                    "Estudantes",
                    "Pesquisadores",
                    "Fãs",
                    "Seguidores",
                    "Leitores (audiobook)",
                    "Espectadores",
                    "Ouvintes de rádio",
                    "Telespectadores",
                    "Usuários de app",
                    "Motoristas (GPS)",
                    "Pessoas com deficiência visual",
                    "Público corporativo",
                    "Público geral",
                    "Comunidade científica",
                    "Amantes da literatura",
                    "Praticantes de meditação",
                    "Atletas",
                    "Viajantes",
                    "Investidores",
                    "Eleitores",
                    "Amigos",
                    "Familiares",
                    "Entrevistadores",
                    "Plateia (auditório)",
                    "Câmera (vídeo)",
                ],
            },
        ],
    },
    {
        "id": "extras",
        "title": "Observações",
        "icon": "5",
        "fields": [
            {
                "id": "observacoes",
                "type": "textarea",
                "label": "Observações adicionais",
                "help": "Qualquer nuance que não se encaixa acima.",
                "placeholder": "Descreva livremente características únicas desta voz...",
            },
        ],
    },
]


def normalize_nfkd(text: str) -> str:
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFKD", str(text))
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return stripped.lower().strip()


def build_default_voice_profile() -> Dict[str, Any]:
    return {
        "idade": 35,
        "tipo_voz_classif": "",
        "idioma_nativo": "",
        "textura": [],
        "clareza": 70,
        "ritmo": "",
        "entonacao": [],
        "negativas": [],
        "emocoes": [],
        "autoridade": 55,
        "arquetipo": [],
        "contexto_uso": "",
        "ouvinte": "",
        "observacoes": "",
    }


def normalize_voice_profile(raw: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    base = build_default_voice_profile()
    if not raw or not isinstance(raw, dict):
        return base

    def to_num(val: Any, fallback: int) -> int:
        if isinstance(val, (int, float)):
            return max(0, min(100, int(round(val))))
        if isinstance(val, str) and val.strip():
            try:
                return max(0, min(100, int(val.strip())))
            except ValueError:
                pass
        return fallback

    def to_str_list(val: Any) -> List[str]:
        if isinstance(val, list):
            return [str(v).strip() for v in val if str(v).strip()]
        if isinstance(val, str) and val.strip():
            return [s.strip() for s in val.split(",") if s.strip()]
        return []

    return {
        "idade": to_num(raw.get("idade"), base["idade"]),
        "tipo_voz_classif": str(raw.get("tipo_voz_classif") or "").strip(),
        "idioma_nativo": str(raw.get("idioma_nativo") or "").strip(),
        "textura": to_str_list(raw.get("textura")),
        "clareza": to_num(raw.get("clareza"), base["clareza"]),
        "ritmo": str(raw.get("ritmo") or "").strip(),
        "entonacao": to_str_list(raw.get("entonacao")),
        "negativas": to_str_list(raw.get("negativas")),
        "emocoes": to_str_list(raw.get("emocoes")),
        "autoridade": to_num(raw.get("autoridade"), base["autoridade"]),
        "arquetipo": to_str_list(raw.get("arquetipo")),
        "contexto_uso": str(raw.get("contexto_uso") or "").strip(),
        "ouvinte": str(raw.get("ouvinte") or "").strip(),
        "observacoes": str(raw.get("observacoes") or ""),
    }


def count_answered_in_section(section: Dict[str, Any], state: Dict[str, Any]) -> int:
    c = 0
    for f in section["fields"]:
        v = state.get(f["id"])
        ftype = f["type"]
        if ftype == "slider":
            c += 1
        elif ftype == "checkbox" and f.get("multi"):
            if isinstance(v, list) and len(v) > 0:
                c += 1
        elif ftype in ("radio", "combobox"):
            if isinstance(v, str) and v != "":
                c += 1
        elif ftype == "textarea":
            if isinstance(v, str) and v.strip() != "":
                c += 1
    return c


def compute_voice_profile_progress(state: Dict[str, Any]) -> Dict[str, int]:
    total = 0
    answered = 0
    for sec in VOICE_PROFILE_SECTIONS:
        total += len(sec["fields"])
        answered += count_answered_in_section(sec, state)
    pct = int(round((answered / total) * 100)) if total > 0 else 0
    return {"answered": answered, "total": total, "pct": pct}


def generate_voice_profile_json(state: Dict[str, Any]) -> Dict[str, Any]:
    obj: Dict[str, Any] = {}
    for sec in VOICE_PROFILE_SECTIONS:
        for f in sec["fields"]:
            fid = f["id"]
            val = state.get(fid)
            if val is None or val == "":
                continue
            if isinstance(val, str) and not val.strip():
                continue
            if isinstance(val, list) and len(val) == 0:
                continue
            obj[fid] = val
    return obj


def build_voice_profile_summary(state: Dict[str, Any]) -> str:
    prog = compute_voice_profile_progress(state)
    lines = [
        "=== RESUMO DO PERFIL DE VOZ ===",
        f"Total de campos preenchidos: {prog['answered']} de {prog['total']}",
    ]
    for sec in VOICE_PROFILE_SECTIONS:
        sec_lines = []
        for f in sec["fields"]:
            v = state.get(f["id"])
            if v is not None and v != "" and not (isinstance(v, list) and len(v) == 0) and not (isinstance(v, str) and not v.strip()):
                formatted = ", ".join(v) if isinstance(v, list) else str(v)
                sec_lines.append(f"  • {f['label']}: {formatted}")
        if sec_lines:
            lines.append(f"\n── {sec['title']} ──")
            lines.extend(sec_lines)
    return "\n".join(lines)


def describe_clarity(clareza: int) -> str:
    if clareza <= 25:
        return f"muffled and slurred articulation ({clareza}% clarity)"
    if clareza <= 50:
        return f"soft, relaxed diction ({clareza}% clarity)"
    if clareza <= 79:
        return f"clear and articulate diction ({clareza}% clarity)"
    return f"crisp, crystal-clear, and highly articulate diction ({clareza}% clarity)"


def describe_authority(autoridade: int) -> str:
    if autoridade <= 25:
        return f"hesitant and diffident vocal posture ({autoridade}% authority)"
    if autoridade <= 45:
        return f"understated and serene vocal presence ({autoridade}% authority)"
    if autoridade <= 69:
        return f"balanced and confident vocal presence ({autoridade}% authority)"
    if autoridade <= 89:
        return f"firm and authoritative vocal delivery ({autoridade}% authority)"
    return f"commanding, deeply authoritative, and unwavering vocal presence ({autoridade}% authority)"


PT_TO_EN_LANGUAGE: Dict[str, str] = {
    "portugues (brasil) — paulista": "native Brazilian Portuguese speaker with a Sao Paulo (Paulista) accent",
    "portugues (brasil) — carioca": "native Brazilian Portuguese speaker with a Rio de Janeiro (Carioca) accent",
    "portugues (brasil) — mineiro": "native Brazilian Portuguese speaker with a Minas Gerais (Mineiro) accent",
    "portugues (brasil) — gaucho": "native Brazilian Portuguese speaker with a Southern Brazilian (Gaucho) accent",
    "portugues (brasil) — baiano": "native Brazilian Portuguese speaker with a Bahia (Baiano) accent",
    "portugues (brasil) — nordestino": "native Brazilian Portuguese speaker with a Northeastern Brazilian (Nordestino) accent",
    "portugues (brasil) — neutro": "native Brazilian Portuguese speaker with a neutral accent",
    "portugues (brasil)": "native Brazilian Portuguese speaker",
    "portugues (portugal)": "native European Portuguese speaker",
    "ingles (eua)": "native American English speaker",
    "ingles (reino unido)": "native British English speaker",
    "ingles (australia)": "native Australian English speaker",
    "espanhol (espanha)": "native Castilian Spanish speaker",
    "espanhol (mexico)": "native Mexican Spanish speaker",
    "espanhol (argentina)": "native Rioplatense Argentine Spanish speaker",
    "frances (franca)": "native French speaker",
    "alemao": "native German speaker",
    "italiano": "native Italian speaker",
    "japones": "native Japanese speaker",
    "mandarim": "native Mandarin Chinese speaker",
    "coreano": "native Korean speaker",
    "russo": "native Russian speaker",
    "arabe": "native Arabic speaker",
    "hindi": "native Hindi speaker",
    "outro": "international speaker with a subtle cosmopolitan accent",
}

PT_TO_EN_TEXTURE: Dict[str, str] = {
    "lisa": "smooth",
    "aveludada": "velvety",
    "aspera": "rough",
    "rouca": "raspy and husky",
    "metalica": "metallic",
    "cristalina": "crystalline and bell-like",
    "seca": "dry",
    "sedosa": "silky",
    "encorpada": "full-bodied and resonant",
    "macia": "soft and cushioned",
    "granulada": "grainy",
    "arenosa": "sandy and textured",
    "pastosa": "thick and mellow",
    "fosca": "matte and dark-toned",
    "brilhante": "bright",
    "dura (hard)": "hard-edged",
    "liquida": "liquid and flowing",
    "solida": "solid and grounded",
    "aerea": "airy and breathy",
    "densa": "dense",
    "vaporosa": "ethereal and whispery",
    "cremosa": "creamy",
    "avela": "warm nutty-toned",
    "gravel (pedregosa)": "gravelly",
    "suave": "gentle and smooth",
    "estridente": "piercing and shrill",
    "grave": "deep and low-pitched",
    "quente": "warm",
}

PT_TO_EN_RHYTHM: Dict[str, str] = {
    "muito lento": "very slow and deliberate",
    "lento": "slow",
    "moderado": "moderate and steady",
    "acelerado": "fast-paced and brisk",
    "muito rapido": "very fast and rapid-fire",
    "irregular": "irregular and unpredictable",
    "cadenciado": "rhythmic and well-cadenced",
    "variavel": "dynamically varied",
    "urgente": "urgent and pressing",
    "pausado": "measured and unhurried",
    "fluido": "fluid and natural",
}


def _translate_term(raw: str, dictionary: Dict[str, str]) -> str:
    key = normalize_nfkd(raw)
    if key in dictionary:
        return dictionary[key]
    stripped = normalize_nfkd(re.sub(r"\s*\([^)]*\)", "", raw))
    if stripped in dictionary:
        return dictionary[stripped]
    return raw.strip().lower()


def build_natural_prompt_from_voice_profile(raw_profile: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    """Gera prompt descritivo em inglês otimizado para ElevenLabs Voice Design."""
    p = normalize_voice_profile(raw_profile)
    classif_lower = normalize_nfkd(p["tipo_voz_classif"])

    inferred_gender = ""
    g_label_en = "expressive"
    if classif_lower in ("masculina", "transmasculina"):
        inferred_gender = "male"
        g_label_en = "transmasculine male" if classif_lower == "transmasculina" else "male"
    elif classif_lower in ("feminina", "transfeminina"):
        inferred_gender = "female"
        g_label_en = "transfeminine female" if classif_lower == "transfeminina" else "female"
    elif classif_lower == "androgina":
        g_label_en = "androgynous"
    elif classif_lower in ("neutra", "nao binaria"):
        g_label_en = "gender-neutral"

    idade = int(p["idade"])
    is_minor = idade < 18 or classif_lower == "infantil"
    if is_minor or idade < 30:
        inferred_age = "young"
    elif idade >= 60:
        inferred_age = "old"
    else:
        inferred_age = "middle_aged"

    parts: List[str] = []
    if is_minor:
        safe_g = "male" if inferred_gender == "male" else "female" if inferred_gender == "female" else "androgynous"
        parts.append(
            f"Young adult {safe_g} voice with a high-pitched, light, bright, crystalline, and gentle youthful timbre"
        )
    elif idade < 30:
        parts.append(f"Young adult {g_label_en} voice around {idade} years old")
    elif idade >= 60:
        parts.append(f"Mature {g_label_en} voice around {idade} years old")
    else:
        parts.append(f"Adult {g_label_en} voice around {idade} years old")

    if p["idioma_nativo"]:
        parts.append(_translate_term(p["idioma_nativo"], PT_TO_EN_LANGUAGE))
    else:
        parts.append("native Brazilian Portuguese speaker")

    if p["arquetipo"]:
        parts.append(f"evoking the persona of {', '.join(p['arquetipo'])}")

    if p["textura"]:
        tex_en = [_translate_term(t, PT_TO_EN_TEXTURE) for t in p["textura"]]
        parts.append(f"with a {', '.join(tex_en)} vocal texture")

    parts.append(describe_clarity(int(p["clareza"])))

    if p["ritmo"]:
        rhythm_en = _translate_term(p["ritmo"], PT_TO_EN_RHYTHM)
        parts.append(f"speaking at a {rhythm_en} pace")

    if p["entonacao"]:
        parts.append(f"with {', '.join(p['entonacao'])} intonation")

    parts.append(describe_authority(int(p["autoridade"])))

    if p["emocoes"]:
        parts.append(f"conveying {', '.join(p['emocoes'])}")

    if p["contexto_uso"] and p["ouvinte"]:
        parts.append(f"ideal for {p['contexto_uso']} aimed at {p['ouvinte']}")
    elif p["contexto_uso"]:
        parts.append(f"ideal for {p['contexto_uso']}")
    elif p["ouvinte"]:
        parts.append(f"aimed at {p['ouvinte']}")

    if p["observacoes"] and p["observacoes"].strip():
        parts.append(p["observacoes"].strip().rstrip("."))

    if p["negativas"]:
        parts.append(f"strictly avoiding sounding {', '.join(p['negativas'])}")

    prompt = ", ".join(parts) + "."
    if len(prompt) > 950:
        sliced = prompt[:947]
        last_space = sliced.rfind(" ")
        prompt = (sliced[:last_space] if last_space > 800 else sliced).rstrip(",; ") + "."

    return {
        "prompt": prompt,
        "inferredGender": inferred_gender,
        "inferredAge": inferred_age,
    }
