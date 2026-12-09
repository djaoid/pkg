# Macro Terminal sur iPhone, sans PC

Deux morceaux :
1. **Le serveur** (dossier `serveur`) tourne sur internet 24h/24 : il calcule tout et envoie les alertes Telegram.
2. **L'app iPhone** (dossier `ios`) est juste une fenêtre vers ce serveur. Marche en 4G et en Wi-Fi.

## Étape 1 — GitHub
Crée un dépôt **privé** sur github.com, envoie-y tout ce dossier (bouton « Add file > Upload files »).
Onglet **Actions > Construire l'app iOS > Run workflow**. Au bout de ~5 min, télécharge `MacroTerminal-ipa` (c'est un zip qui contient `MacroTerminal.ipa`).

## Étape 2 — Le serveur (Render.com, région Frankfurt)
New > Web Service > ton dépôt > Runtime **Docker**, dossier racine `serveur`.
Variable d'environnement : `MT_CODE` = un code secret de ton choix.
Ton adresse sera `https://xxxx.onrender.com/?k=TON_CODE`.
⚠ Choisis l'Europe : Binance bloque les serveurs aux USA.
⚠ Le plan gratuit s'endort sans visite et efface les fichiers (journal, réglages Telegram) à chaque redémarrage. Pour un vrai 24h/24 : plan payant + disque, ou Fly.io.

## Étape 3 — Sideloadly
Branche l'iPhone au PC une seule fois, ouvre Sideloadly, glisse `MacroTerminal.ipa`, entre ton Apple ID, Start.
iPhone : Réglages > Général > VPN et gestion de l'appareil > faire confiance.

## Étape 4 — Premier lancement
Colle ton adresse `https://xxxx.onrender.com/?k=TON_CODE`. Secouer l'iPhone = recharger.

## Limite à connaître
Avec un Apple ID gratuit, l'app **expire tous les 7 jours** : il faut la ré-installer avec Sideloadly (un PC est alors nécessaire, 2 min). Le serveur, lui, continue sans toi. Pour éviter ça : développeur Apple payant (99 €/an, 1 an) ou ajouter simplement l'adresse à l'écran d'accueil depuis Safari (aucune expiration).
