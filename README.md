# callme-agent

Agent IA qui t'appelle.

Ta VM Oracle surveille des pages web. Quand l'une change, elle **appelle ton iPhone** (sonnerie comme un vrai appel, via l'appli Linphone) et un agent IA te **parle de vive voix** de la nouveauté. Tu peux lui poser des questions, et tu raccroches quand tu veux.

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

## 1. Créer les deux comptes Linphone (gratuit)

1. Sur <https://subscribe.linphone.org>, crée un compte pour le **bot** (ex. `remi-agent`).
2. Crée un second compte pour **toi** (ex. `remi-iphone`).
3. Mots de passe : évite les caractères `;` et `$` (ou mets la valeur entre apostrophes dans `.env`).

## 2. Préparer l'iPhone

1. Installe **Linphone** depuis l'App Store.
2. Connecte-toi avec **ton** compte (`remi-iphone`), pas celui du bot.
3. Autorise les **notifications** quand l'appli le demande (indispensable pour que ça sonne appli fermée).
4. Test rapide : depuis un autre appareil ou un ami avec Linphone, appelle ton compte appli fermée. Si ça sonne, la partie iPhone est prête.

## 3. Récupérer une clé Gemini

Sur <https://aistudio.google.com/apikey>, crée une clé API.

## 4. Ouvrir les ports sur Oracle Cloud

Il faut ouvrir **UDP 5060** (SIP) et **UDP 10000-10100** (la voix), à deux endroits :

**a) Dans la console Oracle** : Networking > Virtual Cloud Networks > ton VCN > Security Lists > Default > *Add Ingress Rules* :
- Source `0.0.0.0/0`, protocole **UDP**, port de destination `5060`
- Source `0.0.0.0/0`, protocole **UDP**, ports de destination `10000-10100`

**b) Sur la VM** (les images Ubuntu d'Oracle ont un pare-feu iptables qui bloque tout par défaut) :

```bash
sudo iptables -L INPUT --line-numbers      # repère le numéro de la ligne "REJECT"
# Insère les règles AVANT la ligne REJECT (ici on suppose qu'elle est en position 6)
sudo iptables -I INPUT 6 -p udp --dport 5060 -j ACCEPT
sudo iptables -I INPUT 6 -p udp --dport 10000:10100 -j ACCEPT
sudo netfilter-persistent save
```

Rien d'autre n'est exposé : l'API d'Asterisk (8088) et le bot (7860) n'écoutent que sur `127.0.0.1`, et ne gênent pas ton portfolio.

## 5. Installer

Sur une VM Ubuntu neuve, installe d'abord Docker (Compose est inclus) :

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER   # puis déconnecte-toi / reconnecte-toi
```

Ensuite :

```bash
git clone https://github.com/<ton-compte>/callme-agent.git
cd callme-agent
cp .env.example .env
nano .env            # remplis PUBLIC_IP, les comptes Linphone, GOOGLE_API_KEY, ARI_PASSWORD, WATCH_URLS
bash setup.sh        # génère la config Asterisk à partir de .env
docker compose up -d --build
```

À chaque modification de `.env` : `bash setup.sh && docker compose up -d --force-recreate`.

> Le fichier `.gitattributes` force les fins de ligne Linux : sans lui, Git sous Windows pourrait convertir `setup.sh` en CRLF et le casser sur la VM.

## 6. Vérifier

```bash
# Version d'Asterisk : il faut >= 22.6 (canal WebSocket + authentification SHA-256)
docker compose exec asterisk asterisk -rx "core show version"

# Le bot doit être "Registered" auprès de sip.linphone.org
docker compose exec asterisk asterisk -rx "pjsip show registrations"

# Le canal WebSocket doit être chargé
docker compose exec asterisk asterisk -rx "module show like websocket"
```

## 7. Premier appel de test

```bash
docker compose exec watcher python appeler.py --maintenant "Test" "Ceci est un appel de test de ton agent."
```

Ton iPhone sonne. Décroche : l'agent te salue et t'annonce le test. Dis « au revoir » : il raccroche tout seul.

**Appel manqué ?** La nouvelle reste en attente. Le watcher réessaie (2 fois par défaut, espacées de 15 min), et tu peux aussi **appeler le bot toi-même** depuis Linphone (`remi-agent@sip.linphone.org`) : il te donnera la nouvelle. Seul ton compte est accepté.

## 8. Utilisation au quotidien

- **Surveiller des pages** : mets les URL dans `WATCH_URLS` (séparées par des espaces). Au premier passage, le watcher mémorise l'état de chaque page sans appeler. Ensuite, il t'appelle à chaque changement.
- **Heures silencieuses** : `QUIET_HOURS=22-8` → pas d'appel la nuit. Les nouveautés de la nuit sont regroupées en un seul appel le matin.
- **Brancher autre chose** (un cron, un pipeline CI, un script) : depuis la VM,
  ```bash
  docker compose -f /chemin/callme-agent/docker-compose.yml exec -T watcher \
    python appeler.py "Titre" "Détails que l'agent doit connaître"
  ```
  Sans `--maintenant`, les heures silencieuses et le délai entre appels sont respectés.
- **Journaux** : `docker compose logs -f watcher bot asterisk`
- **Historique** des nouveautés annoncées : `data/history/`

## Réglages utiles (`.env`)

| Variable | Rôle |
|---|---|
| `GEMINI_VOICE` | Voix de l'agent (`Charon`, `Puck`, `Kore`, `Aoede`…) |
| `GEMINI_MODEL` | Vide = modèle par défaut de Pipecat. Sinon le nom d'un modèle Gemini Live |
| `MAX_CALL_MINUTES` | Durée max d'un appel (garde-fou sur les coûts) |
| `WATCH_INTERVAL_MIN` | Fréquence de vérification des pages |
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
| L'image Asterisk ne démarre pas (`exec format error`) | L'image n'existe pas pour ARM (Ampere). Dis-le-moi, je te fais un Dockerfile qui compile Asterisk. |
| L'iPhone **ne sonne pas** | Vérifie que tu es connecté à ton compte dans Linphone et que les notifications sont autorisées. Fais le test de la section 2. |
| Tu décroches mais **pas de son** | Ports UDP 10000-10100 fermés (section 4), ou `PUBLIC_IP` faux. Dans Linphone : Paramètres > Appels > Chiffrement média → **Aucun**. |
| Ça décroche puis **raccroche tout de suite** | Le bot n'arrive pas à joindre Gemini : `docker compose logs bot` (clé invalide, quota dépassé, nom de modèle inconnu). |
| Le watcher dit « Asterisk injoignable » | `ARI_PASSWORD` différent entre `.env` et la config générée : relance `bash setup.sh` puis recrée les conteneurs. |

## Limites connues

- Ce projet n'a pas été testé de bout en bout sur ta VM : le bot et le watcher ont été vérifiés à part (pipeline Pipecat, raccrochage, détection de changement, requête ARI), mais pas la chaîne complète Asterisk → Linphone → iPhone. Attends-toi à un ou deux réglages réseau au premier lancement.
- Le watcher compare le **texte** des pages. Une page qui affiche l'heure ou un compteur changera à chaque passage : surveille plutôt une page de liste (offres, annonces, versions…).
