"""
serve.py : démarre l'app et le planificateur du mail dans un seul processus.

Sur le plan gratuit de Railway l'app s'endort : à son réveil, le mail du jeudi
doit partir sans attendre qu'une personne ouvre une page. Un seul processus,
car la mémoire y est limitée à 0,5 Go.
"""

import os
import sys

# Lus au lancement du processus, donc à poser avant tout import lourd. Sans eux,
# la mémoire libérée par un import n'est jamais rendue et l'app sature.
MEMORY = {"MALLOC_ARENA_MAX": "2", "ARROW_DEFAULT_MEMORY_POOL": "system"}

if __name__ == "__main__":
    if any(os.environ.get(k) != v for k, v in MEMORY.items()):
        os.environ.update(MEMORY)
        os.execv(sys.executable, [sys.executable] + sys.argv)

    from streamlit.web import cli

    from concert_radar import digest

    digest.start_scheduler()
    sys.argv = ["streamlit", "run", "app.py", "--server.port", os.environ.get("PORT", "8501"),
                "--server.address", "0.0.0.0", "--server.headless", "true"]
    sys.exit(cli.main())
