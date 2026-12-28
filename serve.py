"""
serve.py : démarre l'app et le planificateur du mail dans un seul processus.

Sur le plan gratuit de Railway l'app s'endort : à son réveil, le mail du jeudi
doit partir sans attendre qu'une personne ouvre une page. Un seul processus,
car la mémoire y est limitée à 0,5 Go.
"""

import os
import sys

from streamlit.web import cli

from concert_radar import digest

if __name__ == "__main__":
    digest.start_scheduler()
    sys.argv = ["streamlit", "run", "app.py", "--server.port", os.environ.get("PORT", "8501"),
                "--server.address", "0.0.0.0", "--server.headless", "true"]
    sys.exit(cli.main())
