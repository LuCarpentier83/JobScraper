"""Commandes utiles.

  python -m app.cli secret                → génère SECRET_KEY
  python -m app.cli telegram-chat-id       → trouve ton TELEGRAM_CHAT_ID
  python -m app.cli test-source "Airbus"   → teste une source sans rien enregistrer
  python -m app.cli scan                   → lance un scan complet maintenant
  python -m app.cli digest                 → envoie le résumé maintenant
  python -m app.cli rescore                → recalcule les scores après modif du profil
"""
from __future__ import annotations

import asyncio
import secrets
import sys

import httpx


def _settings():
    from .config import load_settings
    from .db import DB
    s = load_settings()
    s.apply_db(DB(s.db_path))
    return s


def cmd_secret() -> None:
    print("SECRET_KEY=" + secrets.token_urlsafe(48))


def cmd_telegram_chat_id() -> None:
    s = _settings()
    if not s.telegram_token:
        sys.exit("Renseigne d'abord le token Telegram dans Réglages (ou TELEGRAM_BOT_TOKEN dans .env), puis envoie /start à ton bot.")
    from .notify import detect_chat_ids
    try:
        chats = asyncio.run(detect_chat_ids(s.telegram_token))
    except ValueError as e:
        sys.exit(str(e))
    if not chats:
        sys.exit("Aucun message reçu. Ouvre ton bot dans Telegram, envoie-lui « /start », puis relance.")
    for c in chats:
        print(f"TELEGRAM_CHAT_ID={c['id']}    # {c['name']}")


async def _test_source(name: str) -> None:
    from .runner import Runner
    from .db import DB
    from .scoring import score_offer
    from .sources import build_source
    s = _settings()
    cfg = next((c for c in s.sources if c.get("name", "").lower() == name.lower()), None)
    if not cfg:
        avail = ", ".join(c.get("name", "?") for c in s.sources)
        sys.exit(f"Source « {name} » absente de la configuration active (SQLite / config.yaml). Disponibles : {avail}")
    src = build_source(cfg)
    async with Runner(s, DB(s.db_path)).client() as client:
        offers = await src.fetch(client)
        await src.enrich(client, offers[:3])
    print(f"{len(offers)} offres VIE trouvées sur {name}\n")
    for o in sorted(offers, key=lambda o: -score_offer(o, s.profile)[0])[:15]:
        sc, _ = score_offer(o, s.profile)
        print(f"  [{sc:3d}] {o['title'][:70]}  ·  {o.get('city') or ''}")
        print(f"        {o['url']}")


async def _scan() -> None:
    from .db import DB
    from .runner import Runner
    s = _settings()
    for r in await Runner(s, DB(s.db_path)).scan_all():
        print(r)


async def _digest() -> None:
    from .db import DB
    from .runner import Runner
    s = _settings()
    print(await Runner(s, DB(s.db_path)).send_digest(), "offres envoyées")


def cmd_rescore() -> None:
    from .db import DB
    from .runner import Runner
    s = _settings()
    print(Runner(s, DB(s.db_path)).rescore_all(), "scores modifiés")


def main() -> None:
    if len(sys.argv) < 2:
        print(__doc__)
        return
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "secret":
        cmd_secret()
    elif cmd == "telegram-chat-id":
        cmd_telegram_chat_id()
    elif cmd == "test-source" and args:
        asyncio.run(_test_source(" ".join(args)))
    elif cmd == "scan":
        asyncio.run(_scan())
    elif cmd == "digest":
        asyncio.run(_digest())
    elif cmd == "rescore":
        cmd_rescore()
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
