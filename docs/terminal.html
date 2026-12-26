"""Lance bot.py en envoyant ses messages vers ntfy au lieu de Telegram."""
import datetime, html, json, os, pathlib, re, runpy, sys, time
import requests

TOPIC = os.environ.get("NTFY_TOPIC", "").strip()
if not TOPIC:
    sys.exit("Le secret NTFY_TOPIC est vide ou absent du fichier .yml")

JOURNAL = pathlib.Path("docs/messages.json")
original = requests.Session.request


def enregistrer(texte):
    JOURNAL.parent.mkdir(exist_ok=True)
    try:
        liste = json.loads(JOURNAL.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        liste = []
    date = datetime.datetime.now(datetime.timezone.utc).isoformat()
    liste.append({"t": date, "m": texte})
    JOURNAL.write_text(json.dumps(liste[-400:], ensure_ascii=False), encoding="utf-8")


def envoyer(texte):
    titre, _, corps = texte.partition("\n")
    message = {"topic": TOPIC, "title": titre[:120],
               "message": corps.strip()[:3000] or titre}
    for essai in range(4):
        r = original(requests.Session(), "POST", "https://ntfy.sh/",
                     json=message, timeout=20)
        if r.ok:
            return
        time.sleep(5 * (essai + 1))
    sys.exit(f"ntfy refuse le message (code {r.status_code})")


def request(self, method, url, **kw):
    if "api.telegram.org" not in str(url):
        return original(self, method, url, **kw)
    donnees = kw.get("json") or kw.get("data") or kw.get("params") or {}
    texte = donnees.get("text", "") if isinstance(donnees, dict) else ""
    texte = html.unescape(re.sub(r"</?[a-zA-Z][^>]*>", "", texte)).strip()
    if texte:
        enregistrer(texte)
        envoyer(texte)
    rep = requests.Response()
    rep.status_code = 200
    rep._content = b'{"ok": true, "result": {}}'
    return rep


requests.Session.request = request
sys.argv = ["bot.py"] + sys.argv[1:]
runpy.run_path("bot.py", run_name="__main__")
