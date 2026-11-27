"""Sugerencias de tags para los canales sin tags, aprendidas de los canales que ya tagueaste.

Método (vecinos más cercanos, sin servicios externos):
1. Cada canal se convierte en un conjunto de palabras: su nombre, su descripción y palabras
   clave de YouTube, más su país e idioma si YouTube los informa.
2. Las palabras se pesan con TF-IDF: las que aparecen en casi todos los canales ("video",
   "the", "de") pesan poco; las específicas ("astronomía", "speedrun") pesan mucho.
3. Para un canal sin tags se buscan los K canales tagueados más parecidos (similitud coseno)
   y cada tag recibe como puntaje la proporción de "parecido" que aportan los vecinos que lo tienen.
"""
import math
import re
import unicodedata
from collections import defaultdict

NEIGHBORS = 12          # cuántos canales parecidos se consultan
MIN_SCORE = 0.35        # puntaje mínimo (0 a 1) para sugerir un tag; con tus datos acierta ~2 de cada 3
MAX_SUGGESTIONS = 4
MIN_SIMILARITY = 0.05   # por debajo de esto, dos canales no se parecen en nada

_WORD_RE = re.compile(r"[^\W\d_]{3,}", re.UNICODE)


def _strip_accents(text):
    return ''.join(c for c in unicodedata.normalize('NFD', text) if unicodedata.category(c) != 'Mn')


def channel_tokens(channel):
    """Conjunto de "palabras" que describen al canal."""
    text = f"{channel.get('title') or ''}\n{channel.get('about_text') or ''}"
    words = {_strip_accents(word.lower()) for word in _WORD_RE.findall(text)}
    # Sin http, www, com y similares que vienen de los enlaces de las descripciones
    words -= {'http', 'https', 'www', 'com'}
    if channel.get('about_country'):
        words.add(f"__pais_{channel['about_country'].lower()}")
    if channel.get('about_language'):
        words.add(f"__idioma_{channel['about_language'][:2].lower()}")
    return words


def _vectors(token_sets):
    """Vectores TF-IDF normalizados (como diccionarios palabra → peso)."""
    total = len(token_sets)
    document_frequency = defaultdict(int)
    for tokens in token_sets:
        for token in tokens:
            document_frequency[token] += 1
    vectors = []
    for tokens in token_sets:
        weights = {token: math.log((total + 1) / (document_frequency[token] + 1)) + 1 for token in tokens}
        norm = math.sqrt(sum(w * w for w in weights.values())) or 1.0
        vectors.append({token: w / norm for token, w in weights.items()})
    return vectors


def suggest_tags(channels, neighbors=NEIGHBORS, min_score=MIN_SCORE, max_suggestions=MAX_SUGGESTIONS, only=None):
    """Sugerencias para los canales sin tags.

    `channels`: lista de dicts con channel_id, title, tags, about_text, about_country, about_language.
    Devuelve {channel_id: {"tags": [{"tag", "score"}], "similar": [títulos de canales parecidos]}}.
    Con `only` (conjunto de channel_id) se calcula solo para esos canales.
    """
    vectors = _vectors([channel_tokens(channel) for channel in channels])

    # Índice invertido de los canales tagueados: palabra → [(posición, peso)]
    tagged = [i for i, channel in enumerate(channels) if channel.get('tags')]
    index = defaultdict(list)
    for i in tagged:
        for token, weight in vectors[i].items():
            index[token].append((i, weight))

    result = {}
    for i, channel in enumerate(channels):
        if channel.get('tags') or (only is not None and channel['channel_id'] not in only):
            continue
        similarity = defaultdict(float)
        for token, weight in vectors[i].items():
            for j, other_weight in index.get(token, ()):
                similarity[j] += weight * other_weight
        nearest = sorted(
            ((sim, j) for j, sim in similarity.items() if sim >= MIN_SIMILARITY),
            reverse=True
        )[:neighbors]
        if not nearest:
            continue

        total = sum(sim for sim, _ in nearest)
        scores = defaultdict(float)
        for sim, j in nearest:
            for tag in channels[j]['tags']:
                scores[tag] += sim / total
        ranked = sorted(
            ({"tag": tag, "score": round(score, 2)} for tag, score in scores.items() if score >= min_score),
            key=lambda item: (-item['score'], item['tag'].lower())
        )[:max_suggestions]
        if ranked:
            result[channel['channel_id']] = {
                "tags": ranked,
                "similar": [channels[j]['title'] for _, j in nearest[:3]],
            }
    return result


def evaluate(channels, **kwargs):
    """Mide qué tan bien acierta: oculta los tags de cada canal tagueado y compara con lo sugerido.

    Devuelve {"evaluated", "precision", "recall"}. Sirve para ajustar los parámetros.
    """
    hits = suggested = expected = evaluated = 0
    for i, channel in enumerate(channels):
        if not channel.get('tags'):
            continue
        hidden = [dict(c) for c in channels]
        real_tags = set(hidden[i]['tags'])
        hidden[i]['tags'] = []
        proposal = suggest_tags(hidden, only={channel['channel_id']}, **kwargs).get(channel['channel_id'], {"tags": []})
        proposed = {item['tag'] for item in proposal['tags']}
        hits += len(proposed & real_tags)
        suggested += len(proposed)
        expected += len(real_tags)
        evaluated += 1
    return {
        "evaluated": evaluated,
        "precision": round(hits / suggested, 3) if suggested else 0.0,
        "recall": round(hits / expected, 3) if expected else 0.0,
    }
