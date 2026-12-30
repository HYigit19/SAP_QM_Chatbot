#!/bin/sh
# Lädt das lokale Sprachmodell einmalig herunter. Nur dieser Schritt braucht Internet.
# Aufruf:  ./modell-laden.sh            (nimmt LOCAL_MODEL aus .env)
#          ./modell-laden.sh <modell>
set -eu
cd "$(dirname "$0")"
MODEL="${1:-$(grep -E '^LOCAL_MODEL=' .env | cut -d= -f2-)}"
[ -n "$MODEL" ] || { echo "Kein Modell angegeben und LOCAL_MODEL fehlt in .env." >&2; exit 1; }
VOLUME=sapchat_modelle
echo "Lade $MODEL in das Volume $VOLUME ..."
docker run -d --rm --name sapchat-modell-laden -v "$VOLUME:/root/.ollama" ollama/ollama >/dev/null
trap 'docker stop sapchat-modell-laden >/dev/null' EXIT
sleep 3
docker exec sapchat-modell-laden ollama pull "$MODEL"
echo "Fertig. Jetzt: docker compose up -d"
