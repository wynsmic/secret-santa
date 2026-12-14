#!/usr/bin/env python3
"""Secret Santa : tirage sous contraintes + envoi par Gmail, sans jamais afficher le tirage.

Commandes :
  python3 secret_santa.py verifier          vérifie la config, compte les tirages possibles, génère apercu.html
  python3 secret_santa.py test              envoie un mail de TEST à l'organisateur seul (vérifie Gmail)
  python3 secret_santa.py test-nettoyage    envoie un mail [TEST] à l'organisateur puis vérifie qu'il est bien effacé
  python3 secret_santa.py envoyer           fait le vrai tirage et envoie les mails (reprend là où il s'est arrêté si interrompu)
  python3 secret_santa.py renvoyer <Nom>    renvoie à <Nom> son mail (s'il l'a perdu), sans rien afficher
"""
import base64
import imaplib
import json
import re
import secrets
import smtplib
import sys
import time
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from pathlib import Path
from string import Template

ICI = Path(__file__).resolve().parent
CONFIG = ICI / "participants.json"
TEMPLATE = ICI / "template.html"
ENV = ICI / ".env"
TIRAGE = ICI / "tirage.secret"
APERCU = ICI / "apercu.html"
EXPEDITEUR = "Les lutins du Secret Santa"


# ---------------------------------------------------------------- config

def charger_config():
    if not CONFIG.exists():
        sys.exit("participants.json manquant : copie participants.example.json en participants.json et remplis-le.")
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    noms = [p["nom"] for p in cfg["participants"]]
    if len(set(noms)) != len(noms):
        sys.exit("Erreur : deux participants ont le même nom.")
    for p in cfg["participants"]:
        for x in p.get("exclus", []):
            if x not in noms:
                sys.exit(f"Erreur : {p['nom']} exclut « {x} », qui n'est pas dans la liste.")
    if cfg["evenement"]["organisateur"] not in noms:
        sys.exit("Erreur : l'organisateur n'est pas dans la liste des participants.")
    return cfg


def possibles(cfg):
    """Pour chaque donneur, l'ensemble des destinataires autorisés."""
    noms = [p["nom"] for p in cfg["participants"]]
    return {p["nom"]: set(noms) - {p["nom"]} - set(p.get("exclus", [])) for p in cfg["participants"]}


def valide(tirage, autorises, sans_paire):
    for donneur, dest in tirage.items():
        if dest not in autorises[donneur]:
            return False
        if sans_paire and tirage[dest] == donneur:
            return False
    return True


def tirer(cfg):
    """Tirage uniforme parmi tous les tirages valides (rejet d'échantillons aléatoires)."""
    autorises = possibles(cfg)
    sans_paire = cfg["evenement"].get("interdire_echanges_a_deux", True)
    noms = list(autorises)
    rng = secrets.SystemRandom()
    for _ in range(5_000_000):
        perm = noms[:]
        rng.shuffle(perm)
        tirage = dict(zip(noms, perm))
        if valide(tirage, autorises, sans_paire):
            return tirage
    sys.exit("Erreur : aucun tirage valide trouvé, les contraintes sont sans doute impossibles.")


def compter(cfg):
    """Nombre total de tirages valides (backtracking)."""
    autorises = possibles(cfg)
    sans_paire = cfg["evenement"].get("interdire_echanges_a_deux", True)
    noms = sorted(autorises, key=lambda n: len(autorises[n]))
    pris, choix, total = set(), {}, 0

    def rec(i):
        nonlocal total
        if i == len(noms):
            total += 1
            return
        d = noms[i]
        for r in autorises[d]:
            if r in pris or (sans_paire and choix.get(r) == d):
                continue
            pris.add(r); choix[d] = r
            rec(i + 1)
            pris.discard(r); del choix[d]

    rec(0)
    return total


# ---------------------------------------------------------------- tirage sauvegardé (masqué, pas chiffré)

def sauver_tirage(tirage):
    TIRAGE.write_text(base64.b64encode(json.dumps(tirage).encode()).decode())
    TIRAGE.chmod(0o600)


def lire_tirage():
    if not TIRAGE.exists():
        sys.exit("Aucun tirage enregistré : lance d'abord « envoyer ».")
    return json.loads(base64.b64decode(TIRAGE.read_text()))


# ---------------------------------------------------------------- mails

def construire(cfg, participant, destinataire, test=False, image_src="cid:pere-noel"):
    ev = cfg["evenement"]
    enfant = participant.get("enfant", False)
    nom = participant["nom"]
    html = Template(TEMPLATE.read_text(encoding="utf-8")).substitute(
        image_src=image_src, destinataire=destinataire, budget=ev["budget"],
        entete_enfant=(f'<div style="font-size:13px;letter-spacing:3px;text-transform:uppercase;'
                       f'color:#f8d9a0;margin-top:12px;">Secret Santa {ev["annee"]}</div>') if enfant else "",
        salut_enfant=(f'<div style="font-size:20px;color:#ffffff;margin-top:6px;">Ho ho ho, {nom}&nbsp;!</div>')
                     if enfant else "",
        intro_enfant=('<tr><td style="padding:26px 28px 0;text-align:center;font-size:17px;line-height:1.5;">'
                      "Les lutins ont fait le tirage en secret.<br>Cette année, c'est toi qui gâtes…</td></tr>")
                     if enfant else "")
    texte = "Noël à Meyssac\n\n"
    if enfant:
        texte += (f"Secret Santa {ev['annee']} — Ho ho ho, {nom} !\n"
                  "Les lutins ont fait le tirage en secret. Cette année, c'est toi qui gâtes…\n\n")
    texte += f"Ton destinataire : {destinataire}\n\nBudget : {ev['budget']}\n\nJoyeux Noël !"
    objet = "🎅 Noël à Meyssac"
    if participant.get("prenom_dans_objet"):
        objet += f" — pour {participant['nom']}"
    if test:
        objet = "[TEST] " + objet
    return objet, texte, html


def lire_env():
    if not ENV.exists():
        sys.exit("Fichier .env manquant.")
    env = {}
    for ligne in ENV.read_text().splitlines():
        if "=" in ligne and not ligne.strip().startswith("#"):
            k, v = ligne.split("=", 1)
            env[k.strip()] = v.strip()
    user, mdp = env.get("GMAIL_USER", ""), env.get("GMAIL_APP_PASSWORD", "").replace(" ", "")
    if not user or len(mdp) != 16:
        sys.exit("Renseigne GMAIL_USER et GMAIL_APP_PASSWORD (16 caractères) dans le fichier .env.")
    return user, mdp


def envoyer_un(smtp, user, cfg, participant, destinataire, test=False):
    objet, texte, html = construire(cfg, participant, destinataire, test)
    msg = EmailMessage()
    msg["From"] = formataddr((EXPEDITEUR, user))
    msg["To"] = formataddr((participant["nom"], participant["email"]))
    msg["Subject"] = objet
    msg["Message-ID"] = make_msgid(domain="secret-santa.local")
    msg.set_content(texte)
    msg.add_alternative(html, subtype="html")
    image = (ICI / "images" / participant["image"]).read_bytes()
    msg.get_payload()[1].add_related(image, "image", "jpeg", cid="<pere-noel>",
                                     filename=participant["image"], disposition="inline")
    smtp.send_message(msg)
    return msg["Message-ID"]


def dossiers_gmail(imap):
    """Retourne les noms IMAP des dossiers \\Sent et \\Trash (noms localisés par Gmail)."""
    trouves = {}
    _, lignes = imap.list()
    for l in lignes:
        l = l.decode()
        m = re.match(r'\((?P<attr>[^)]*)\) "[^"]*" (?P<nom>.+)$', l)
        if not m:
            continue
        for a in ("\\Sent", "\\Trash"):
            if a in m["attr"].split():
                trouves[a] = m["nom"]
    return trouves.get("\\Sent"), trouves.get("\\Trash")


def nettoyer_envoyes(user, mdp, message_ids):
    """Supprime définitivement les mails envoyés de « Messages envoyés » (Envoyés → Corbeille → effacé)."""
    if not message_ids:
        return
    imap = imaplib.IMAP4_SSL("imap.gmail.com")
    imap.login(user, mdp)
    envoyes, corbeille = dossiers_gmail(imap)
    if not envoyes or not corbeille:
        print("⚠️  Dossiers Envoyés/Corbeille introuvables : supprime les mails « Secret Santa » des Envoyés à la main, sans les ouvrir.")
        imap.logout()
        return

    def chercher(mid):
        _, data = imap.uid("SEARCH", "X-GM-RAW", f'"rfc822msgid:{mid.strip("<>")}"')
        return data[0].split()

    imap.select(envoyes)
    restants = list(message_ids)
    for _ in range(10):  # Gmail met parfois quelques secondes à classer les mails envoyés
        for mid in list(restants):
            uids = chercher(mid)
            if uids:
                for uid in uids:
                    imap.uid("COPY", uid, corbeille)
                    imap.uid("STORE", uid, "+FLAGS", r"(\Deleted)")
                restants.remove(mid)
        imap.expunge()
        if not restants:
            break
        time.sleep(3)

    imap.select(corbeille)
    for mid in message_ids:
        for uid in chercher(mid):
            imap.uid("STORE", uid, "+FLAGS", r"(\Deleted)")
    imap.expunge()
    imap.logout()
    if restants:
        print(f"⚠️  {len(restants)} mail(s) non retrouvé(s) dans les Envoyés : supprime les mails « Secret Santa » à la main, sans les ouvrir.")
    else:
        print(f"🧹 {len(message_ids)} mail(s) effacé(s) définitivement de tes Envoyés.")


# ---------------------------------------------------------------- commandes

def cmd_verifier():
    cfg = charger_config()
    autorises = possibles(cfg)
    print("Participants et nombre de destinataires possibles :")
    for nom, s in autorises.items():
        print(f"  {nom:<10} {len(s)}")
    n = compter(cfg)
    print(f"\nTirages valides possibles : {n}")
    if n == 0:
        sys.exit("❌ Contraintes impossibles.")
    tirage = tirer(cfg)
    assert valide(tirage, autorises, cfg["evenement"].get("interdire_echanges_a_deux", True))
    print("✅ Un tirage d'essai a été fait et respecte toutes les règles (il n'est ni affiché ni gardé).")
    for p in cfg["participants"]:
        if not (ICI / "images" / p["image"]).exists():
            sys.exit(f"❌ Image manquante pour {p['nom']} : images/{p['image']}")
    p0 = cfg["participants"][0]
    APERCU.write_text(construire(cfg, p0, "Père Noël (exemple)", image_src="images/" + p0["image"])[2], encoding="utf-8")
    print(f"👀 Aperçu du mail : {APERCU}")


def cmd_test(comme=None):
    """Envoie un mail de test À L'ORGANISATEUR SEUL, rendu comme pour <comme> (image, objet), avec un faux destinataire."""
    cfg = charger_config()
    user, mdp = lire_env()
    orga = next(p for p in cfg["participants"] if p["nom"] == cfg["evenement"]["organisateur"])
    modele = orga
    if comme:
        modele = next((p for p in cfg["participants"] if p["nom"].lower() == comme.lower()), None)
        if not modele:
            sys.exit(f"Participant inconnu : {comme}")
    faux = dict(modele, email=orga["email"])  # le mail part toujours vers l'organisateur
    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
        smtp.login(user, mdp)
        envoyer_un(smtp, user, cfg, faux, "Père Noël (ceci est un test)", test=True)
    imap = imaplib.IMAP4_SSL("imap.gmail.com")
    imap.login(user, mdp)
    envoyes, corbeille = dossiers_gmail(imap)
    imap.logout()
    print(f"✅ Mail de test envoyé à {orga['email']}.")
    print(f"✅ Connexion IMAP OK (Envoyés : {envoyes}, Corbeille : {corbeille}).")


def cmd_envoyer():
    cfg = charger_config()
    user, mdp = lire_env()
    noms = [p["nom"] for p in cfg["participants"]]
    if TIRAGE.exists():
        etat = lire_tirage()
        if set(etat["tirage"]) != set(noms):
            sys.exit("tirage.secret ne correspond plus à participants.json : rien n'est envoyé.")
        reste = [n for n in noms if n not in etat["envoyes"]]
        if not reste:
            sys.exit("Tous les mails de ce tirage sont déjà partis. Pour un mail perdu : « renvoyer <Nom> ».")
        print(f"Un envoi précédent s'est interrompu : {len(reste)} mail(s) restant(s) ({', '.join(reste)}), même tirage.")
    else:
        etat = {"tirage": tirer(cfg), "envoyes": []}
        sauver_tirage(etat)
        reste = noms
        print(f"Le tirage est fait. {len(reste)} mails vont partir de {user}.")
    if input("Tape OUI pour lancer : ").strip() != "OUI":
        sys.exit("Annulé.")
    orga = cfg["evenement"]["organisateur"]
    a_effacer = []
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
            smtp.login(user, mdp)
            for p in cfg["participants"]:
                if p["nom"] not in reste:
                    continue
                mid = envoyer_un(smtp, user, cfg, p, etat["tirage"][p["nom"]])
                etat["envoyes"].append(p["nom"])
                sauver_tirage(etat)
                print(f"  📨 envoyé à {p['nom']}")
                if p["nom"] != orga:  # le mail de l'organisateur est aussi dans sa boîte de réception : on le garde
                    a_effacer.append(mid)
                time.sleep(1)
    finally:  # même en cas d'erreur, on efface des Envoyés ce qui est déjà parti
        nettoyer_envoyes(user, mdp, a_effacer)
    print("🎄 Terminé ! Le tirage est gardé (masqué) dans tirage.secret pour pouvoir renvoyer un mail perdu.")


def cmd_test_nettoyage():
    """Envoie un mail [TEST] à l'organisateur puis l'efface (Envoyés + Corbeille) pour valider le nettoyage."""
    cfg = charger_config()
    user, mdp = lire_env()
    orga = next(p for p in cfg["participants"] if p["nom"] == cfg["evenement"]["organisateur"])
    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
        smtp.login(user, mdp)
        mid = envoyer_un(smtp, user, cfg, orga, "Test d'effacement (ce mail doit disparaître)", test=True)
    nettoyer_envoyes(user, mdp, [mid])
    imap = imaplib.IMAP4_SSL("imap.gmail.com")
    imap.login(user, mdp)
    envoyes, corbeille = dossiers_gmail(imap)
    for dossier in (envoyes, corbeille):
        imap.select(dossier, readonly=True)
        _, data = imap.uid("SEARCH", "X-GM-RAW", f'"rfc822msgid:{mid.strip("<>")}"')
        print(f"  {dossier} : {'❌ encore présent' if data[0].split() else '✅ absent'}")
    imap.logout()


def cmd_renvoyer(nom):
    cfg = charger_config()
    user, mdp = lire_env()
    tirage = lire_tirage()["tirage"]
    p = next((p for p in cfg["participants"] if p["nom"].lower() == nom.lower()), None)
    if not p:
        sys.exit(f"Participant inconnu : {nom}")
    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
        smtp.login(user, mdp)
        mid = envoyer_un(smtp, user, cfg, p, tirage[p["nom"]])
    print(f"📨 Mail renvoyé à {p['nom']} ({p['email']}).")
    if p["nom"] != cfg["evenement"]["organisateur"]:
        nettoyer_envoyes(user, mdp, [mid])


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args or args[0] not in ("verifier", "test", "test-nettoyage", "envoyer", "renvoyer"):
        print(__doc__)
    elif args[0] == "test-nettoyage":
        cmd_test_nettoyage()
    elif args[0] == "verifier":
        cmd_verifier()
    elif args[0] == "test":
        cmd_test(args[1] if len(args) > 1 else None)
    elif args[0] == "envoyer":
        cmd_envoyer()
    elif args[0] == "renvoyer":
        if len(args) < 2:
            sys.exit("Usage : python3 secret_santa.py renvoyer <Nom>")
        cmd_renvoyer(args[1])
