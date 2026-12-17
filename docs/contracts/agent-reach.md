# Contrat — Agent Reach (recherche de contenu)

**Service :** `research/` (conteneur `mos-research`, réseau Docker `n8n_default`, port interne 8000, non exposé publiquement).
**Outil :** [Panniantong/Agent-Reach](https://github.com/Panniantong/Agent-Reach) (MIT), installé depuis la release GitHub. Ne pas utiliser le paquet PyPI `agent-reach` : c'est un autre projet.

## Appel

`POST http://mos-research:8000/research`

```json
{ "channel": "web | youtube | github | reddit", "action": "search", "query": "texte", "limit": 5 }
```

Réponse : `{ channel, action, query, result }`, où `result` est le JSON brut d'Agent Reach (`ok`, `items[]` avec `title`, `url`, `text`, `error`).

`GET /health` : version d'Agent Reach.

## Workflow n8n

`n8n/MOS-Recherche-de-contenu.json` — « Recherche de contenu - MOS », webhook `POST mos/research` (via le site : `/api/mos/research`).

Entrée : `{ "query": "...", "channels": ["web","youtube","reddit"], "limit": 5 }`.
Sortie : `{ success, query, total, results[] }` ; chaque recherche est enregistrée dans `mos.db`, table `mos_research`.

## Limites

- Reddit et X demandent une session connectée (`agent-reach login reddit`) ; X est marqué expérimental et n'est pas autorisé par le service.
- `web` utilise la recherche Exa ; `youtube` utilise yt-dlp (peut casser quand YouTube change).

## Accueil client (stratège MOS)

- Page : `web/accueil.html`, servie sur `https://mos.z12.agency/accueil.html`.
- `POST /api/mos/intake` → workflow « Accueil Client - MOS » : valide le formulaire, lit le site via `mos-research` (`web read`), enregistre la fiche dans `mos_intake`, premier message du stratège (images incluses).
- `POST /api/mos/chat` → workflow « Chat Client - MOS » : `{ session_id, message }`, historique dans `mos_chat_messages` (30 messages client max par session).
- Modèle : OpenRouter, `google/gemma-4-31b-it:free` puis repli `anthropic/claude-haiku-5.5`.
- nginx : `client_max_body_size 8m` sur `/api/mos/` (images).
