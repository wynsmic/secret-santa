# Secret Santa

Tirage au sort sous contraintes et envoi des mails par Gmail, sans que personne (organisateur compris) ne voie le tirage.

- Exclusions par personne, y compris à sens unique ; échanges à deux interdits en option.
- Tirage uniforme parmi tous les tirages valides.
- Mail HTML avec une image par personne, intégrée au mail.
- Les mails envoyés sont effacés des « Envoyés » de l'organisateur (via IMAP), sauf le sien.
- Tirage gardé en local (`tirage.secret`, masqué) pour renvoyer un mail perdu sans le révéler.
- Un envoi interrompu reprend avec le même tirage.

## Mise en route

1. `cp participants.example.json participants.json`, puis remplis noms, emails, exclusions et images.
2. Crée un mot de passe d'application Gmail (validation en deux étapes requise) sur https://myaccount.google.com/apppasswords et mets-le dans `.env` :
   ```
   GMAIL_USER=toi@gmail.com
   GMAIL_APP_PASSWORD=abcd efgh ijkl mnop
   ```
3. Python 3.9+, aucune dépendance.

## Commandes

```
python3 secret_santa.py verifier          # contrôle la config, compte les tirages possibles, génère apercu.html
python3 secret_santa.py test [Nom]        # mail de test à l'organisateur seul, rendu comme pour <Nom>
python3 secret_santa.py test-nettoyage    # vérifie que l'effacement des Envoyés fonctionne
python3 secret_santa.py envoyer           # vrai tirage + envoi
python3 secret_santa.py renvoyer <Nom>    # renvoie son mail à quelqu'un, sans rien afficher
```
