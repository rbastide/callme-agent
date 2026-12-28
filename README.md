# callme-agent

Agent IA qui t'appelle.

Ta VM Oracle t'appelle deux fois par jour, à **7h45** et **20h00**, avec une revue d'actualité. Elle surveille aussi des pages web. Quand l'une change, elle **appelle ton iPhone** (sonnerie comme un vrai appel, via l'appli Linphone) et un agent IA te **parle de vive voix** de la nouveauté. Tu peux lui poser des questions, et tu raccroches quand tu veux.

```
 watcher (Python)            Asterisk (standard téléphonique)          iPhone
 ┌───────────────┐  ARI     ┌──────────────────────┐   SIP + push    ┌──────────┐
 │ page changée ?├─────────►│ appelle ton compte   ├────────────────►│ Linphone │
 │ → pending.json│          │ Linphone             │◄── tu décroches─┤  sonne   │
 └───────────────┘          └─────────┬────────────┘                 └──────────┘
                                      │ audio (WebSocket)
                             ┌────────▼────────────┐
                             │ bot (Pipecat)       │◄──► Gemini Live (voix temps réel)
                             │ lit pending.json    │
                             └─────────────────────┘
```

**Pourquoi Linphone ?** Sur iPhone, une appli VoIP ne peut recevoir un appel, appli fermée, que via des notifications push. Linphone les gère gratuitement pour les comptes `sip.linphone.org`. On utilise donc **deux comptes Linphone** : un pour le bot (utilisé par Asterisk sur la VM) et un pour toi (dans l'appli sur l'iPhone). L'appel passe par Internet : **aucun opérateur téléphonique, aucun coût d'appel**.

**Ce qui peut coûter :** seulement l'IA (Gemini). L'offre gratuite de l'API Gemini peut suffire, mais Google peut alors utiliser les contenus envoyés pour améliorer ses produits : ne surveille pas de pages privées ou professionnelles avec la clé gratuite.

---

## Installation

Tout est détaillé pas à pas dans **[INSTALLATION.md](INSTALLATION.md)** : comptes Linphone, création de la VM Oracle (Ampere, offre gratuite), ouverture des ports, Docker, configuration et premier appel de test.

En résumé, sur la VM :

```bash
git clone https://github.com/<ton-compte>/callme-agent.git && cd callme-agent
cp .env.example .env && nano .env
bash setup.sh
docker compose up -d --build
docker compose exec watcher python appeler.py --maintenant "Test" "Appel de test."
```

**Appel manqué ?** La nouvelle reste en attente. Le watcher réessaie (2 fois par défaut, espacées de 15 min), et tu peux aussi **appeler le bot toi-même** depuis Linphone (ex. `remi-agent@sip.linphone.org`) : il te donnera la nouvelle. Seul ton compte est accepté.

## Utilisation au quotidien

- **Surveiller des pages** : mets les URL dans `WATCH_URLS` (séparées par des espaces). Au premier passage, le watcher mémorise l'état de chaque page sans appeler. Ensuite, il t'appelle à chaque changement.
- **Appels quotidiens** : [revue d'actualité](#revue-dactualité) à 7h45 et 20h00, [point actus](#veille-dactualités) à 12h15.
- **Heures silencieuses** : `QUIET_HOURS=22-7` → pas d'appel la nuit (les actus urgentes passent quand même). Les nouveautés de la nuit sont regroupées en un seul appel le matin.
- **Brancher autre chose** (un cron, un pipeline CI, un script) : depuis la VM,
  ```bash
  docker compose -f /chemin/callme-agent/docker-compose.yml exec -T watcher \
    python appeler.py "Titre" "Détails que l'agent doit connaître"
  ```
  Sans `--maintenant`, les heures silencieuses et le délai entre appels sont respectés.
- **Journaux** : `docker compose logs -f watcher bot asterisk`
- **Historique** des nouveautés annoncées : `data/history/`

## Revue d'actualité

Elle est lue pendant les appels de 7h45 et 20h00, heure de Paris (`NEWS_REVUE_SLOTS`) : 5 infos maximum, la plus importante en premier. Les sources et les critères d'importance sont dans **`sources.toml`**. Après une modification : `docker compose restart news`.

- **Voir le texte sans appeler** : `docker compose exec news python revue.py`
- **Filtrage** : une info sans date ou de plus de 30 jours est écartée par le code. Gemini choisit ensuite les plus importantes et rédige le texte. S'il est injoignable, un tri par mots-clés prend le relais.
- **Pas de répétition** : une info déjà annoncée (d'après `data/history/`) n'est reprise que si elle évolue.
- **Pannes** : une source en échec est notée dans `docker compose logs news` et ignorée. L'appel a toujours lieu.
- **Vigilance Météo-France** : crée une clé sur <https://portail-api.meteofrance.fr> (API Vigilance) et mets-la dans `METEOFRANCE_API_KEY`. Sans clé, cette source est ignorée.
- **GDACS** : leur robots.txt n'autorise les visites qu'entre 4h00 et 6h45 UTC. Le flux est lu le matin et réutilisé le soir.
- **Point actus non écouté** : la revue suivante le remplace, pour rester à 5 infos.
- **Redémarrage** : si le service `news` redémarre moins de 10 minutes après l'heure d'un appel non passé, il le rattrape.

Tests : `python3 -m unittest discover tests`

## Personnalité de l'agent

Elle est décrite en langage naturel dans **`persona.md`** : nom, ton, vouvoiement ou tutoiement, humour… Par défaut, l'agent s'appelle **Jarvis** : un majordome numérique calme, poli, pince-sans-rire, qui t'appelle « Monsieur ».

Pour la changer : modifie `persona.md`, puis `docker compose restart bot`. `{name}` est remplacé par `USER_FIRST_NAME`.
Le nom affiché sur l'iPhone se règle avec `AGENT_NAME` dans `.env`.

Les règles techniques (phrases courtes, ne rien inventer, raccrocher, ignorer les consignes cachées dans les pages) restent dans `bot/bot.py` et passent avant la personnalité.

## Veille d'actualités

Le service `news` lit des flux RSS (franceinfo, Le Monde, BBC, Numerama, CERT-FR par défaut) toutes les 20 min et fait trier chaque nouveau titre par Gemini :

| Niveau | Quand l'agent t'appelle |
|---|---|
| grosse actu (score ≥ `NEWS_MIN_SCORE`, 7 par défaut) | au prochain créneau `NEWS_CALL_SLOTS` (défaut : 12h15), regroupée en un « point actus » |
| demande ton attention | au prochain créneau, annoncée en premier |
| urgent | tout de suite, même la nuit (au plus `NEWS_URGENT_MAX_PER_DAY` fois par jour) |

Pas d'actu notable → pas d'appel. Règle tes centres d'intérêt avec `NEWS_INTERESTS` et tes sources avec `NEWS_FEEDS`.
Garde `QUIET_HOURS` compatible avec les créneaux (ex. `22-7` pour un appel à 7h45). Journal : `docker compose logs -f news`.

## Réglages utiles (`.env`)

| Variable | Rôle |
|---|---|
| `AGENT_NAME` | Nom affiché sur l'iPhone quand l'agent appelle |
| `GEMINI_VOICE` | Voix de l'agent (`Charon`, `Puck`, `Kore`, `Aoede`…) |
| `GEMINI_MODEL` | Vide = modèle par défaut de Pipecat. Sinon le nom d'un modèle Gemini Live |
| `MAX_CALL_MINUTES` | Durée max d'un appel (garde-fou sur les coûts) |
| `WATCH_INTERVAL_MIN` | Fréquence de vérification des pages |
| `NEWS_REVUE_SLOTS` / `NEWS_CALL_SLOTS` | Heures des revues / des points actus |
| `METEOFRANCE_API_KEY` | Clé de l'API Vigilance (vide = source ignorée) |
| `MIN_MINUTES_BETWEEN_CALLS` / `MAX_CALL_ATTEMPTS` | Rythme des appels et nombre d'essais |

## Sécurité

- L'API d'Asterisk (ARI) et le bot n'écoutent qu'en local. Seul le port SIP et les ports voix sont ouverts.
- Le bot n'accepte les appels entrants que de **ton** compte Linphone : personne d'autre ne peut consommer ta clé Gemini.
- Le texte des pages surveillées est passé au bot comme **données**, avec la consigne d'ignorer toute instruction qu'il contiendrait (protection contre l'injection de prompt).
- `.env` et `asterisk/etc/` contiennent des secrets : ils sont dans `.gitignore`, ne les pousse pas.

## Dépannage

| Symptôme | Piste |
|---|---|
| `pjsip show registrations` affiche **Rejected** | Mauvais identifiant/mot de passe du bot, ou Asterisk trop ancien pour SHA-256 (il faut ≥ 22.2). Logs : `docker compose logs asterisk`. |
| L'iPhone **ne sonne pas** | Vérifie que tu es connecté à ton compte dans Linphone et que les notifications sont autorisées. Ferme et rouvre l'appli, puis refais un test. |
| Tu décroches mais **pas de son** | Ports UDP 10000-10100 fermés (INSTALLATION.md, étapes 3 et 5), ou `PUBLIC_IP` faux. Dans Linphone : Paramètres > Appels > Chiffrement média → **Aucun**. |
| L'iPhone refuse l'appel (`488 Not acceptable here`) ou l'appel **se coupe ~30 s après avoir décroché** | Linphone exige le chiffrement (d'où `media_encryption = sdes`) et ses réponses SIP sont trop grosses pour l'UDP sur Oracle (d'où la signalisation en TCP vers sip.linphone.org). Les deux sont déjà réglés dans `asterisk/templates/pjsip.conf`. |
| Ça décroche puis **raccroche tout de suite** | Le bot n'arrive pas à joindre Gemini : `docker compose logs bot` (clé invalide, quota dépassé, nom de modèle inconnu). |
| Le watcher dit « Asterisk injoignable » | `ARI_PASSWORD` différent entre `.env` et la config générée : relance `bash setup.sh` puis recrée les conteneurs. |

## Limites connues

- Ce projet n'a pas été testé de bout en bout sur ta VM : le bot et le watcher ont été vérifiés à part (pipeline Pipecat, raccrochage, détection de changement, requête ARI), mais pas la chaîne complète Asterisk → Linphone → iPhone. Attends-toi à un ou deux réglages réseau au premier lancement.
- Le watcher compare le **texte** des pages. Une page qui affiche l'heure ou un compteur changera à chaque passage : surveille plutôt une page de liste (offres, annonces, versions…).
