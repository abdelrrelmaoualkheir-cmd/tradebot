r"""
BOT BOURSE TOUT-EN-UN : scan, alertes, portefeuille fictif, interface, widget
=============================================================================

GUIDE D'INSTALLATION (de préférence sur un ordinateur)

ETAPE 1 - TELEGRAM
  1. Dans Telegram, cherche @BotFather, envoie /newbot et suis les questions.
  2. Garde le TOKEN qu'il te donne. Ne le partage avec personne.
  3. Ouvre la conversation avec ton nouveau bot et envoie-lui "bonjour".
  4. Dans un navigateur, ouvre (en remplaçant TON_TOKEN) :
     https://api.telegram.org/botTON_TOKEN/getUpdates
  5. Repère "chat":{"id":123456789 : ce nombre est ton CHAT_ID.

ETAPE 2 - GITHUB
  1. Crée un compte sur github.com, puis un dépôt PUBLIC nommé "bot-bourse".
     Public = tout le monde peut voir le code et les résultats.
     N'écris donc jamais ton token dans un fichier.
  2. Add file > Create new file. Nom : bot.py
     Colle TOUT ce fichier, puis "Commit changes".

ETAPE 3 - LES SECRETS
  Settings > Secrets and variables > Actions > New repository secret.
  Crées-en trois, avec exactement ces noms :
     TELEGRAM_TOKEN     le token de BotFather
     TELEGRAM_CHAT_ID   ton chat id
     SEC_EMAIL          ton e-mail (la SEC demande un contact)

ETAPE 4 - L'AUTOMATISATION
  Add file > Create new file. Nom exact : .github/workflows/bot.yml
  Colle ce qui se trouve entre les deux lignes de tirets, sans les tirets :

-----------------------------------------------------------------------------
name: Bot bourse
on:
  schedule:
    - cron: '30 21 * * 1-5'
    - cron: '0 8 * * 6'
  workflow_dispatch:
    inputs:
      mode:
        description: Mode
        type: choice
        options: [test, hebdo, jour]
        default: test
permissions:
  contents: write
concurrency:
  group: bot-bourse
jobs:
  bot:
    runs-on: ubuntu-latest
    timeout-minutes: 45
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: '3.12'
      - run: pip install requests pandas numpy yfinance
      - name: Lancer le bot
        env:
          TELEGRAM_TOKEN: ${{ secrets.TELEGRAM_TOKEN }}
          TELEGRAM_CHAT_ID: ${{ secrets.TELEGRAM_CHAT_ID }}
          SEC_EMAIL: ${{ secrets.SEC_EMAIL }}
          MODE: ${{ github.event.inputs.mode || (github.event.schedule == '0 8 * * 6' && 'hebdo' || 'jour') }}
        run: python bot.py "$MODE"
      - name: Enregistrer les résultats
        run: |
          git config user.name "bot-bourse"
          git config user.email "bot@users.noreply.github.com"
          git add docs
          git diff --cached --quiet || git commit -m "Mise à jour"
          git push
-----------------------------------------------------------------------------

ETAPE 5 - PREMIER ESSAI
  Onglet Actions > Bot bourse > Run workflow. Lance dans cet ordre :
     1. test    vérifie Telegram, la SEC et Yahoo
     2. hebdo   fait le grand scan et crée le portefeuille fictif
     3. jour    envoie le point quotidien
  Attends le rond vert avant de passer au suivant. Si le rond est rouge,
  ouvre-le et copie les dernières lignes de l'erreur dans le chat.
  Vérifie qu'elles ne contiennent pas ton token.

ETAPE 6 - L'INTERFACE
  1. Settings > Pages > Deploy from a branch > main > /docs > Save.
  2. Ouvre https://TON_PSEUDO.github.io/bot-bourse/
  3. Dans Chrome sur Android : menu > Ajouter à l'écran d'accueil.

ETAPE 7 - LE WIDGET (facultatif)
  1. Installe KWGT, ajoute un widget KWGT vide à l'écran d'accueil et touche-le.
  2. Ajoute un élément Texte et mets cette formule :
     $wg("https://TON_PSEUDO.github.io/bot-bourse/widget.txt", raw)$

ENSUITE, tout est automatique : un point les soirs de semaine et un grand
scan le samedi. GitHub peut lancer les tâches avec du retard.

LIMITES A CONNAITRE
  - Seules les sociétés qui déposent leurs comptes à la SEC sont couvertes.
  - Les comptes sont annuels, donc parfois anciens de plusieurs mois.
  - Yahoo est une source non officielle : trous et erreurs possibles.
  - Le portefeuille fictif ignore frais, impôts, dividendes et divisions
    d'actions.
  - La note n'a pas été validée sur le passé. C'est une liste de pistes à
    étudier, pas une liste d'achats.
"""

import json
import os
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import requests
import yfinance as yf

# ===================== REGLAGES : tu peux modifier ici =====================
WATCHLIST = ["AAPL", "MSFT", "GOOGL", "AMZN", "NVDA"]
CA_MINIMUM = 100e6           # chiffre d'affaires annuel minimum, en dollars
NB_CANDIDATS = 300           # sociétés gardées après le premier tri
CAPI_MINIMUM = 200e6         # capitalisation minimum
VOLUME_MINIMUM = 1e6         # dollars échangés par jour, en moyenne
TAILLE_PORTEFEUILLE = 10
CAPITAL_FICTIF = 10000.0
POIDS = {
    "valorisation": 30,
    "qualite": 25,
    "solidite": 15,
    "momentum": 15,
    "comptes": 10,
    "dilution": 5,
}
# ===========================================================================

DOCS = Path("docs")
ETAT = DOCS / "state.json"
MAINTENANT = datetime.now(timezone.utc)

FLUX = {
    "rev": ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues"],
    "cogs": ["CostOfRevenue", "CostOfGoodsAndServicesSold"],
    "ni": ["NetIncomeLoss"],
    "cfo": ["NetCashProvidedByUsedInOperatingActivities"],
    "ebit": ["OperatingIncomeLoss"],
    "capex": ["PaymentsToAcquirePropertyPlantAndEquipment"],
    "dep": ["DepreciationDepletionAndAmortization", "DepreciationAndAmortization"],
    "sga": ["SellingGeneralAndAdministrativeExpense"],
}
BILAN = {
    "assets": ["Assets"],
    "ca": ["AssetsCurrent"],
    "cl": ["LiabilitiesCurrent"],
    "liab": ["Liabilities"],
    "equity": ["StockholdersEquity"],
    "re": ["RetainedEarningsAccumulatedDeficit"],
    "rec": ["AccountsReceivableNetCurrent"],
    "ppe": ["PropertyPlantAndEquipmentNet"],
    "ltd": ["LongTermDebtNoncurrent", "LongTermDebt"],
    "cash": ["CashAndCashEquivalentsAtCarryingValue"],
}
EVENEMENTS = {
    "1.01": "accord important signé",
    "1.03": "faillite ou redressement",
    "2.01": "acquisition ou cession terminée",
    "2.02": "publication de résultats",
    "4.01": "ALERTE : changement d'auditeur",
    "4.02": "ALERTE : anciens comptes jugés non fiables",
    "5.02": "changement de dirigeant",
}


# ------------------------------- Outils ------------------------------------

def nettoyer(x):
    """Convertit les valeurs en types compatibles avec le JSON."""
    if isinstance(x, dict):
        return {str(k): nettoyer(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [nettoyer(v) for v in x]
    if isinstance(x, (float, np.floating)):
        return round(float(x), 4) if np.isfinite(x) else None
    if isinstance(x, np.integer):
        return int(x)
    return x


def lire_etat():
    if ETAT.exists():
        return json.loads(ETAT.read_text(encoding="utf-8"))
    return {"classement": [], "portefeuille": None, "alertes": [],
            "vus": [], "derniere_seance": "", "marche": {}}


def pct(x):
    return "n.d." if x is None or not np.isfinite(x) else f"{x * 100:+.1f} %"


def telegram(texte):
    token = os.environ.get("TELEGRAM_TOKEN", "")
    chat = os.environ.get("TELEGRAM_CHAT_ID", "")
    if not token or not chat:
        raise SystemExit("Secrets TELEGRAM_TOKEN ou TELEGRAM_CHAT_ID manquants.")
    for i in range(0, len(texte), 3900):
        try:
            r = requests.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                json={"chat_id": chat, "text": texte[i:i + 3900]}, timeout=30)
        except requests.RequestException:
            # Pas de détail : l'adresse contient le token.
            raise SystemExit("Connexion à Telegram impossible.") from None
        if not r.ok:
            raise SystemExit(f"Telegram refuse le message (code {r.status_code}). "
                             "Vérifie le token et le chat id.")


def sec(url):
    """Lit une page de la SEC. Renvoie None si elle n'existe pas."""
    email = os.environ.get("SEC_EMAIL", "")
    if not email:
        raise SystemExit("Secret SEC_EMAIL manquant.")
    erreur = ""
    for essai in range(3):
        time.sleep(0.2)
        try:
            r = requests.get(url, timeout=60,
                             headers={"User-Agent": f"bot-bourse {email}"})
            if r.status_code == 404:
                return None
            if r.ok:
                return r
            erreur = f"code {r.status_code}"
        except requests.RequestException as e:
            erreur = type(e).__name__
        time.sleep(3 * (essai + 1))
    raise RuntimeError(f"La SEC ne répond pas ({erreur}) : {url}")


def societes():
    """Table des sociétés : index = numéro CIK, colonnes = ticker et nom."""
    r = sec("https://www.sec.gov/files/company_tickers.json")
    if r is None:
        raise RuntimeError("Liste des sociétés de la SEC introuvable.")
    df = pd.DataFrame(r.json().values())
    df = df.drop_duplicates("cik_str").set_index("cik_str")
    return df.rename(columns={"title": "nom"})[["ticker", "nom"]]


def cours(tickers):
    """Télécharge deux ans de cours et de volumes quotidiens."""
    tickers = list(dict.fromkeys(tickers))
    prix, volumes = [], []
    for i in range(0, len(tickers), 100):
        lot = tickers[i:i + 100]
        d = yf.download(lot, period="2y", auto_adjust=True,
                        progress=False, threads=True)
        if d is None or d.empty:
            continue
        c, v = d["Close"], d["Volume"]
        if isinstance(c, pd.Series):
            c, v = c.to_frame(lot[0]), v.to_frame(lot[0])
        prix.append(c)
        volumes.append(v)
        time.sleep(1)
    if not prix:
        raise RuntimeError("Yahoo n'a renvoyé aucun cours. Réessaie plus tard.")
    p = pd.concat(prix, axis=1).sort_index().dropna(axis=1, how="all")
    v = pd.concat(volumes, axis=1).sort_index()
    return p, v.reindex(columns=p.columns)


# ------------------------- Comptes et scores -------------------------------

def donnee_sec(tags, periode, unite="USD"):
    """Une donnée comptable pour toutes les sociétés, en une requête par tag."""
    total = pd.Series(dtype=float)
    for tag in tags:
        r = sec("https://data.sec.gov/api/xbrl/frames/us-gaap/"
                f"{tag}/{unite}/{periode}.json")
        if r is None:
            continue
        d = pd.DataFrame(r.json()["data"]).drop_duplicates("cik", keep="last")
        s = d.set_index("cik")["val"].astype(float)
        total = s if total.empty else total.combine_first(s)
    return total


def charger_comptes():
    # Les comptes annuels sont publiés dans les mois qui suivent la clôture.
    annee = MAINTENANT.year - (1 if MAINTENANT.month >= 4 else 2)
    colonnes = {}
    for suffixe, an in (("", annee), ("_p", annee - 1)):
        for nom, tags in FLUX.items():
            colonnes[nom + suffixe] = donnee_sec(tags, f"CY{an}")
        for nom, tags in BILAN.items():
            colonnes[nom + suffixe] = donnee_sec(tags, f"CY{an}Q4I")
        colonnes["actions" + suffixe] = donnee_sec(
            ["WeightedAverageNumberOfDilutedSharesOutstanding"],
            f"CY{an}", "shares")
    df = pd.DataFrame(colonnes)
    for s in ("", "_p"):
        df["liab" + s] = df["liab" + s].fillna(df["assets" + s] - df["equity" + s])
        for c in ("ltd", "capex", "cash"):
            df[c + s] = df[c + s].fillna(0)
    print(f"Comptes {annee} : {len(df)} sociétés lues")
    return df, annee


def piotroski(d):
    """Santé financière, de 0 à 9. Une donnée absente rapporte 0 point."""
    roa, roa_p = d.ni / d.assets, d.ni_p / d.assets_p
    marge, marge_p = 1 - d.cogs / d.rev, 1 - d.cogs_p / d.rev_p
    tests = [
        roa > 0,
        d.cfo > 0,
        roa > roa_p,
        d.cfo > d.ni,
        d.ltd / d.assets <= d.ltd_p / d.assets_p,
        d.ca / d.cl > d.ca_p / d.cl_p,
        d.actions <= d.actions_p * 1.01,
        marge > marge_p,
        d.rev / d.assets > d.rev_p / d.assets_p,
    ]
    return sum(t.astype(int) for t in tests)


def beneish(d):
    """Risque de manipulation des comptes : suspect au-dessus de -1,78."""
    def ratio(a, b):
        # Une donnée absente devient neutre (1). Les extrêmes sont bornés.
        return (a / b).replace([np.inf, -np.inf], np.nan).fillna(1).clip(0, 10)

    dsri = ratio(d.rec / d.rev, d.rec_p / d.rev_p)
    gmi = ratio(1 - d.cogs_p / d.rev_p, 1 - d.cogs / d.rev)
    aqi = ratio(1 - (d.ca + d.ppe) / d.assets,
                1 - (d.ca_p + d.ppe_p) / d.assets_p)
    sgi = ratio(d.rev, d.rev_p)
    depi = ratio(d.dep_p / (d.dep_p + d.ppe_p), d.dep / (d.dep + d.ppe))
    sgai = ratio(d.sga / d.rev, d.sga_p / d.rev_p)
    lvgi = ratio((d.ltd + d.cl) / d.assets, (d.ltd_p + d.cl_p) / d.assets_p)
    tata = ((d.ni - d.cfo) / d.assets).fillna(0)
    return (-4.84 + 0.92 * dsri + 0.528 * gmi + 0.404 * aqi + 0.892 * sgi
            + 0.115 * depi - 0.172 * sgai + 4.679 * tata - 0.327 * lvgi)


def rang(s):
    """Classe de 0 à 100 parmi les candidats. Donnée absente = 50."""
    s = s.replace([np.inf, -np.inf], np.nan)
    return (s.rank(pct=True) * 100).fillna(50)


def scanner():
    df, annee = charger_comptes()
    df = df.join(societes(), how="inner")
    suivie = df.ticker.isin(WATCHLIST)

    # Tri n°1 : seulement les comptes. L'exigence d'un actif et d'un passif
    # courants écarte la plupart des banques et des assurances.
    complet = (df[["rev", "ni", "cfo", "ebit", "assets", "ca", "cl", "actions"]]
               .notna().all(axis=1))
    df = df[complet & (df.assets > 0) & (df.actions > 0)
            & ((df.rev >= CA_MINIMUM) | suivie)].copy()
    if df.empty:
        raise RuntimeError("Aucune société avec des comptes complets.")
    nb_triees = len(df)
    df["piotroski"] = piotroski(df)
    df["beneish"] = beneish(df)
    df["tri"] = (rang(df.piotroski) + rang(df.ebit / df.assets)
                 + rang(df.cfo / df.assets))
    garde = set(df.nlargest(NB_CANDIDATS, "tri").index)
    garde |= set(df.index[df.ticker.isin(WATCHLIST)])
    df = df.loc[list(garde)].copy()

    # Tri n°2 : prix, taille et liquidité.
    prix, vol = cours(df.ticker.tolist() + ["^GSPC", "^VIX", "SPY"])
    p = prix.ffill(limit=5)
    df = df[df.ticker.isin(p.columns)].copy()
    df["prix"] = df.ticker.map(p.iloc[-1])
    df["echanges"] = df.ticker.map((prix * vol).tail(60).mean())
    df["capi"] = df.prix * df.actions
    suivie = df.ticker.isin(WATCHLIST)
    df = df[df.prix.notna() & (suivie | ((df.capi >= CAPI_MINIMUM)
            & (df.echanges >= VOLUME_MINIMUM) & (df.prix >= 3)))].copy()
    if df.empty:
        raise RuntimeError("Aucune société ne passe le second tri.")

    if len(p) > 252:
        momentum = p.iloc[-22] / p.iloc[-253] - 1
    else:
        momentum = pd.Series(dtype=float)
    df["momentum"] = df.ticker.map(momentum).astype(float)
    df["altman"] = (1.2 * (df.ca - df.cl) / df.assets
                    + 1.4 * df.re / df.assets
                    + 3.3 * df.ebit / df.assets
                    + 0.6 * df.capi / df.liab
                    + df.rev / df.assets)
    ve = df.capi + df.ltd - df.cash
    df["rdt_ebit"] = (df.ebit / ve).where(ve > 0)
    df["rdt_fcf"] = (df.cfo - df.capex) / df.capi
    df["dilution"] = df.actions / df.actions_p - 1

    # Notes par thème, de 0 à 100.
    df["n_valorisation"] = (rang(df.rdt_ebit) + rang(df.rdt_fcf)) / 2
    df["n_qualite"] = (df.piotroski / 9 * 100 + rang(df.ebit / df.assets)) / 2
    df["n_solidite"] = ((df.altman - 1) / 3 * 100).clip(0, 100).fillna(50)
    df["n_momentum"] = rang(df.momentum)
    df["n_comptes"] = (rang(-df.beneish)
                       + rang(-(df.ni - df.cfo) / df.assets)) / 2
    df["n_dilution"] = rang(-df.dilution)
    note = sum(df["n_" + k] * w for k, w in POIDS.items()) / sum(POIDS.values())

    # Plafonds : un risque grave ne doit pas être caché par la moyenne.
    note = note.where(~(df.altman < 1.81), note.clip(upper=50))
    note = note.where(~(df.beneish > -1.78), note.clip(upper=40))
    df["note"] = note
    df = df.sort_values("note", ascending=False)

    resultat = []
    for cik, x in df.iterrows():
        drapeaux = []
        if x.beneish > -1.78:
            drapeaux.append("Comptes à vérifier (Beneish)")
        if x.altman < 1.81:
            drapeaux.append("Fragilité financière (Altman)")
        if x.dilution > 0.05:
            drapeaux.append(f"Dilution de {x.dilution * 100:.0f} % sur un an")
        resultat.append({
            "cik": int(cik), "ticker": x.ticker, "nom": x.nom,
            "note": x.note, "prix": x.prix, "capi": x.capi,
            "piotroski": int(x.piotroski), "altman": x.altman,
            "beneish": x.beneish, "rdt_ebit": x.rdt_ebit,
            "rdt_fcf": x.rdt_fcf, "momentum": x.momentum,
            "themes": {k: x["n_" + k] for k in POIDS},
            "drapeaux": drapeaux,
        })
    return resultat, p, annee, nb_triees


# --------------------- Marché, portefeuille et risque ----------------------

def analyser_marche(p):
    sp = p["^GSPC"].dropna()
    r = sp.pct_change().dropna()
    # Volatilité pondérée : les jours récents comptent davantage (EWMA).
    vol = float(np.sqrt((r ** 2).ewm(alpha=0.06).mean().iloc[-1] * 252))
    vix = float(p["^VIX"].dropna().iloc[-1]) if "^VIX" in p else np.nan
    sous_tendance = sp.iloc[-1] < sp.tail(200).mean()
    if vix >= 30 or (vix >= 25 and sous_tendance):
        climat = "Stress"
    elif vix >= 20 or sous_tendance:
        climat = "Prudence"
    else:
        climat = "Calme"
    return {"climat": climat, "sp": float(sp.iloc[-1]),
            "variation": float(r.iloc[-1]), "vix": vix, "volatilite": vol,
            "date": str(sp.index[-1].date())}


def valoriser(pf, p):
    """Met à jour la valeur du portefeuille fictif et celle du S&P 500."""
    dernier = p.iloc[-1]

    def prix_de(t, ancien):
        x = dernier.get(t, np.nan)
        return float(x) if pd.notna(x) else ancien

    for t, ligne in pf["lignes"].items():
        ligne["prix"] = prix_de(t, ligne["prix"])
    pf["prix_spy"] = prix_de("SPY", pf["prix_spy"])
    pf["valeur"] = sum(x["nb"] * x["prix"] for x in pf["lignes"].values())
    pf["reference"] = pf["nb_spy"] * pf["prix_spy"]
    jour = str(p.index[-1].date())
    pf["historique"] = [h for h in pf["historique"] if h[0] != jour]
    pf["historique"].append([jour, pf["valeur"], pf["reference"]])


def reequilibrer(pf, classement, p):
    """Une fois par mois : dix meilleures notes, à parts égales."""
    mois = MAINTENANT.strftime("%Y-%m")
    if pf and pf["mois"] == mois:
        return pf, False
    choix = [x for x in classement if not x["drapeaux"]][:TAILLE_PORTEFEUILLE]
    if not choix:
        return pf, False
    if pf is None:
        spy = p["SPY"].dropna() if "SPY" in p else pd.Series(dtype=float)
        if spy.empty:
            raise RuntimeError("Cours de SPY absent : relance le mode hebdo.")
        prix_spy = float(spy.iloc[-1])
        pf = {"valeur": CAPITAL_FICTIF, "nb_spy": CAPITAL_FICTIF / prix_spy,
              "prix_spy": prix_spy, "historique": [], "lignes": {}}
    part = pf["valeur"] / len(choix)
    pf["lignes"] = {x["ticker"]: {"nb": part / x["prix"],
                                  "prix": float(x["prix"]),
                                  "achat": float(x["prix"])} for x in choix}
    pf["mois"] = mois
    return pf, True


def risque(pf, p):
    """Mauvaise journée typique (VaR, CVaR) et simulation sur un an."""
    tickers = [t for t in pf["lignes"] if t in p.columns]
    if not tickers:
        return {}
    r = p[tickers].pct_change(fill_method=None).tail(252).dropna()
    if len(r) < 60:
        return {}
    w = np.array([pf["lignes"][t]["nb"] * pf["lignes"][t]["prix"]
                  for t in tickers])
    w = w / w.sum()
    jour = r.to_numpy() @ w
    seuil = np.quantile(jour, 0.05)
    # Rendement moyen ramené à zéro : on simule le risque, pas des gains.
    log = np.log1p(jour)
    tirages = np.random.default_rng(42).choice(log - log.mean(), (5000, 252))
    fin = np.expm1(tirages.sum(axis=1))
    vol = r.std()
    parite = (1 / vol) / (1 / vol).sum()
    return {"var95": seuil, "cvar95": jour[jour <= seuil].mean(),
            "volatilite": jour.std() * np.sqrt(252),
            "mc_bas": np.quantile(fin, 0.05),
            "mc_haut": np.quantile(fin, 0.95),
            "poids_risque": parite.to_dict()}


# ------------------------------- Alertes -----------------------------------

def alertes_prix(tickers, p, v):
    sortie = []
    for t in tickers:
        if t not in p.columns:
            continue
        c = p[t].dropna()
        if len(c) < 70 or c.index[-1] != p.index[-1]:
            continue
        r = c.pct_change().dropna()
        ecart = r.iloc[-61:-1].std()
        if ecart > 0 and abs(r.iloc[-1]) > max(2.5 * ecart, 0.03):
            sortie.append(f"{t} : mouvement inhabituel ({pct(r.iloc[-1])})")
        x = v[t].dropna()
        if len(x) > 30:
            moyenne = x.iloc[-21:-1].mean()
            if moyenne > 0 and x.iloc[-1] > 2.5 * moyenne:
                sortie.append(f"{t} : volume {x.iloc[-1] / moyenne:.1f} fois "
                              "supérieur à la normale")
    return sortie


def alertes_resultats(tickers):
    sortie = []
    aujourdhui = MAINTENANT.date()
    for t in tickers:
        try:
            dates = (yf.Ticker(t).calendar or {}).get("Earnings Date") or []
            for d in dates[:1]:
                if 0 <= (d - aujourdhui).days <= 3:
                    sortie.append(f"{t} : résultats attendus le {d:%d/%m}, "
                                  "volatilité possible")
        except Exception as e:
            print(f"Calendrier indisponible pour {t} : {type(e).__name__}")
    return sortie


def achats_dirigeants(cik, numero, document):
    """Montant acheté en bourse (code P) dans un formulaire 4."""
    r = sec(f"https://www.sec.gov/Archives/edgar/data/{cik}/"
            f"{numero.replace('-', '')}/{document.split('/')[-1]}")
    if r is None:
        return 0.0
    total = 0.0
    for t in ET.fromstring(r.content).iter("nonDerivativeTransaction"):
        if t.findtext("transactionCoding/transactionCode") == "P":
            base = "transactionAmounts/"
            nb = t.findtext(base + "transactionShares/value") or 0
            prix = t.findtext(base + "transactionPricePerShare/value") or 0
            total += float(nb) * float(prix)
    return total


def alertes_sec(ciks, vus):
    """Événements importants (8-K) et achats de dirigeants (formulaire 4)."""
    sortie = []
    limite = str((MAINTENANT - timedelta(days=4)).date())
    for t, cik in ciks.items():
        try:
            r = sec(f"https://data.sec.gov/submissions/CIK{cik:010d}.json")
            if r is None:
                continue
            f = r.json()["filings"]["recent"]
            depots = zip(f["form"], f["filingDate"], f["accessionNumber"],
                         f["primaryDocument"], f["items"])
            for forme, date, numero, document, items in depots:
                if date < limite:
                    break
                if numero in vus:
                    continue
                if forme == "8-K":
                    textes = [EVENEMENTS[i.strip()] for i in items.split(",")
                              if i.strip() in EVENEMENTS]
                    if textes:
                        sortie.append(f"{t} : {', '.join(textes)} ({date})")
                elif forme == "4":
                    montant = achats_dirigeants(cik, numero, document)
                    if montant >= 10000:
                        sortie.append(f"{t} : un dirigeant a acheté pour "
                                      f"{montant:,.0f} $ d'actions ({date})")
                vus.append(numero)
        except Exception as e:
            print(f"Dépôts SEC ignorés pour {t} : {type(e).__name__}")
    return sortie


# ------------------------------ Interface ----------------------------------

PAGE = r"""<!doctype html>
<html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#101418"><title>Bot bourse</title>
<style>
*{box-sizing:border-box}
body{margin:0;background:#101418;color:#e8ecef;font:16px/1.5 system-ui,sans-serif}
main{max-width:680px;margin:auto;padding:20px 16px 96px}
h1{font-size:22px;margin:0}h2{font-size:17px;margin:28px 0 8px}
.gris{color:#98a4ae;font-size:14px}.gros{font-size:34px;font-weight:650}
.ligne{display:flex;justify-content:space-between;gap:12px;padding:11px 0;border-bottom:1px solid #252d34}
.ligne span:last-child{text-align:right;white-space:nowrap}
summary{cursor:pointer;list-style:none}summary::-webkit-details-marker{display:none}
details[open]{background:#182027;margin:0 -12px;padding:0 12px 12px;border-radius:8px}
.plus{color:#65c99a}.moins{color:#ee8479}.avis{color:#e9bd66}
nav{position:fixed;bottom:0;left:0;right:0;display:flex;background:#182027;border-top:1px solid #2b353d}
nav button{flex:1;padding:16px 2px;background:none;border:0;color:#98a4ae;font:inherit;font-size:14px;cursor:pointer}
nav button[aria-current=true]{color:#fff;font-weight:650}
button:focus-visible,summary:focus-visible{outline:2px solid #7db7e8;outline-offset:-2px}
svg{width:100%;height:150px;margin-top:12px}
</style></head><body><main id="vue">Chargement…</main>
<nav id="nav"></nav>
<script>
const vue=document.getElementById('vue'),nav=document.getElementById('nav');
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';');
const nb=(x,d=0)=>x==null?'n.d.':x.toLocaleString('fr-FR',{maximumFractionDigits:d});
const pc=x=>x==null?'n.d.':(x>0?'+':'')+nb(x*100,1)+' %';
const col=x=>`<span class="${x>=0?'plus':'moins'}">${pc(x)}</span>`;
const li=(a,b)=>`<div class="ligne"><span>${a}</span><span>${b}</span></div>`;
const liste=a=>a.length?a.map(x=>li(esc(x.texte),esc(x.date))).join(''):'<p class="gris">Rien à signaler.</p>';
let D;
function courbe(h){
  if(h.length<2)return '<p class="gris">La courbe apparaîtra après quelques séances.</p>';
  const t=h.flatMap(x=>[x[1],x[2]]),a=Math.min(...t),b=Math.max(...t);
  const l=i=>h.map((x,k)=>`${k/(h.length-1)*300},${95-(x[i]-a)/((b-a)||1)*90}`).join(' ');
  const s='fill="none" stroke-width="2" vector-effect="non-scaling-stroke"';
  return `<svg viewBox="0 0 300 100" preserveAspectRatio="none" role="img" aria-label="Portefeuille comparé au S&P 500">
  <polyline points="${l(2)}" stroke="#71808c" ${s}/><polyline points="${l(1)}" stroke="#65c99a" ${s}/></svg>
  <p class="gris">Vert : portefeuille fictif. Gris : S&P 500.</p>`;
}
const pages={
  "Aujourd'hui":()=>{const m=D.marche;return `<h1>${esc(m.climat||'Pas encore de données')}</h1>
   <p class="gris">Séance du ${esc(m.date)}</p>${li('S&P 500',col(m.variation))}${li('VIX',nb(m.vix,1))}
   ${li('Volatilité annualisée',pc(m.volatilite))}<h2>Meilleures notes</h2>
   ${D.classement.slice(0,3).map(x=>li(esc(x.ticker)+' · '+esc(x.nom),nb(x.note))).join('')}
   <h2>Dernières alertes</h2>${liste(D.alertes.slice(0,4))}`},
  'Classement':()=>`<h1>Classement</h1><p class="gris">Touche une société pour voir le détail.</p>`+
   D.classement.map(x=>`<details><summary class="ligne"><span><b>${esc(x.ticker)}</b> ${esc(x.nom)}</span><span>${nb(x.note)}</span></summary>
   ${x.drapeaux.map(f=>`<p class="avis">${esc(f)}</p>`).join('')}
   ${li('Prix',nb(x.prix,2)+' $')}${li('Capitalisation',nb(x.capi/1e9,1)+' Md$')}
   ${li('Piotroski',x.piotroski+' / 9')}${li('Altman',nb(x.altman,1))}${li('Beneish',nb(x.beneish,2))}
   ${li('Rendement EBIT / VE',pc(x.rdt_ebit))}${li('Rendement du cash-flow libre',pc(x.rdt_fcf))}${li('Momentum',col(x.momentum))}
   ${Object.entries(x.themes).map(([k,v])=>li('Note '+esc(k),nb(v))).join('')}</details>`).join(''),
  'Portefeuille':()=>{const p=D.portefeuille;if(!p)return '<h1>Portefeuille</h1><p>Lance le mode hebdo pour le créer.</p>';
   const r=p.risque||{};return `<h1>Portefeuille fictif</h1><div class="gros">${nb(p.valeur)} $</div>
   ${li('Depuis le départ',col(p.valeur/D.capital-1))}${li('S&P 500',col(p.reference/D.capital-1))}${courbe(p.historique)}
   <h2>Lignes</h2>${Object.entries(p.lignes).map(([t,x])=>li(esc(t),col(x.prix/x.achat-1))).join('')}
   <h2>Risque</h2>${li('Mauvaise journée (1 sur 20)',pc(r.var95))}${li('Moyenne de ces journées',pc(r.cvar95))}
   ${li('Simulation à un an, cas bas',pc(r.mc_bas))}${li('Simulation à un an, cas haut',pc(r.mc_haut))}
   <p class="gris">Simulation avec un rendement moyen nul : elle montre le risque, pas une prévision.</p>
   <h2>Poids à risque équilibré</h2>${Object.entries(r.poids_risque||{}).map(([t,x])=>li(esc(t),nb(x*100,1)+' %')).join('')}`},
  'Alertes':()=>`<h1>Alertes</h1>${liste(D.alertes)}`
};
function ouvrir(n){vue.innerHTML=pages[n]();scrollTo(0,0);
  [...nav.children].forEach(b=>b.setAttribute('aria-current',b.textContent===n))}
fetch('dashboard.json?'+Date.now()).then(r=>{if(!r.ok)throw 0;return r.json()}).then(d=>{
  D=d;for(const n in pages){const b=document.createElement('button');b.textContent=n;b.onclick=()=>ouvrir(n);nav.append(b)}
  ouvrir("Aujourd'hui")}).catch(()=>{vue.textContent='Données introuvables. Lance le mode hebdo dans GitHub Actions.'});
</script></body></html>"""


def ecrire(chemin, contenu):
    chemin.write_text(json.dumps(nettoyer(contenu), ensure_ascii=False,
                                 allow_nan=False), encoding="utf-8")


def enregistrer(etat):
    DOCS.mkdir(exist_ok=True)
    etat["vus"] = etat["vus"][-2000:]
    etat["alertes"] = etat["alertes"][:60]
    ecrire(ETAT, etat)
    ecrire(DOCS / "dashboard.json", {
        "capital": CAPITAL_FICTIF, "marche": etat["marche"],
        "classement": etat["classement"][:100],
        "portefeuille": etat["portefeuille"], "alertes": etat["alertes"]})
    (DOCS / "index.html").write_text(PAGE, encoding="utf-8")
    (DOCS / ".nojekyll").touch()
    m = etat["marche"]
    top = "\n".join(f"{x['ticker']}  {x['note']:.0f}"
                    for x in etat["classement"][:3])
    (DOCS / "widget.txt").write_text(
        f"{m['climat']}\nS&P 500  {pct(m['variation'])}\n"
        f"VIX  {m['vix']:.1f}\n{top}", encoding="utf-8")


# -------------------------------- Modes ------------------------------------

def mode_test():
    telegram("Test 1/3 : Telegram fonctionne.")
    telegram(f"Test 2/3 : la SEC répond, {len(societes())} sociétés listées.")
    p, _ = cours(["^GSPC", "^VIX", "SPY", "AAPL"])
    m = analyser_marche(p)
    telegram(f"Test 3/3 : Yahoo répond, climat {m['climat']}. "
             "Tu peux lancer le mode hebdo.")


def mode_hebdo():
    etat = lire_etat()
    classement, p, annee, nb_triees = scanner()
    etat["classement"] = classement
    etat["marche"] = analyser_marche(p)

    pf = etat["portefeuille"]
    if pf:
        manquants = [t for t in pf["lignes"] if t not in p.columns]
        if manquants:
            extra, _ = cours(manquants)
            p = p.join(extra.ffill(limit=5), how="left")
        valoriser(pf, p)
    pf, change = reequilibrer(pf, classement, p)
    if pf:
        valoriser(pf, p)
        pf["risque"] = risque(pf, p)
    etat["portefeuille"] = pf
    enregistrer(etat)

    lignes = [f"SCAN DE LA SEMAINE (comptes {annee})",
              f"{nb_triees} sociétés triées, {len(classement)} notées", ""]
    for i, x in enumerate(classement[:10], 1):
        lignes.append(f"{i}. {x['ticker']} {x['note']:.0f}/100, {x['nom']}")
    if pf:
        lignes += ["", f"Portefeuille fictif : {pf['valeur']:,.0f} $ "
                       f"(S&P 500 : {pf['reference']:,.0f} $)"]
        if change:
            lignes.append("Rééquilibré ce mois-ci : " + ", ".join(pf["lignes"]))
    lignes += ["", "Ce sont des pistes à étudier, pas des conseils d'achat."]
    telegram("\n".join(lignes))


def mode_jour():
    etat = lire_etat()
    pf = etat["portefeuille"]
    suivis = list(dict.fromkeys(
        WATCHLIST + [x["ticker"] for x in etat["classement"][:10]]
        + (list(pf["lignes"]) if pf else [])))
    prix, vol = cours(suivis + ["^GSPC", "^VIX", "SPY"])
    p = prix.ffill(limit=5)
    m = etat["marche"] = analyser_marche(p)

    nouvelles = []
    if m["date"] != etat["derniere_seance"]:
        nouvelles += alertes_prix(suivis, prix, vol)
        nouvelles += alertes_resultats(suivis)
        etat["derniere_seance"] = m["date"]
    table = societes().reset_index().set_index("ticker")["cik_str"]
    ciks = {t: int(table[t]) for t in suivis if t in table.index}
    nouvelles += alertes_sec(ciks, etat["vus"])
    jour = MAINTENANT.strftime("%d/%m")
    etat["alertes"] = ([{"date": jour, "texte": a} for a in nouvelles]
                       + etat["alertes"])
    if pf:
        valoriser(pf, p)
        pf["risque"] = risque(pf, p)
    enregistrer(etat)

    lignes = [f"POINT DU {jour} : climat {m['climat']}",
              f"S&P 500 {pct(m['variation'])}, VIX {m['vix']:.1f}", ""]
    lignes += ["- " + a for a in nouvelles] or ["Rien d'inhabituel."]
    if pf:
        lignes += ["", f"Portefeuille fictif : {pf['valeur']:,.0f} $ "
                       f"(S&P 500 : {pf['reference']:,.0f} $)"]
    telegram("\n".join(lignes))


if __name__ == "__main__":
    modes = {"test": mode_test, "hebdo": mode_hebdo, "jour": mode_jour}
    choix = sys.argv[1] if len(sys.argv) > 1 else "test"
    if choix not in modes:
        raise SystemExit("Mode inconnu. Utilise : test, hebdo ou jour.")
    modes[choix]()
