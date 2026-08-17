# PAS alpine : psycopg2-binary ne publie de roues (wheels) precompilees que
# pour la libc GNU (manylinux), pas pour la musl d'Alpine. Sur alpine, pip
# tenterait de le compiler depuis les sources et echouerait faute de gcc et de
# pg_config. slim est base sur Debian : la roue s'installe directement.
FROM python:3.13-slim AS builder

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

WORKDIR /app

RUN uv venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Copie des seuls fichiers de dependances d'abord : cette couche est mise en
# cache et n'est reconstruite que si pyproject.toml ou uv.lock changent, pas a
# chaque modification de code.
COPY pyproject.toml uv.lock* ./
COPY README.md .
COPY src ./src

RUN uv pip install --no-cache .

FROM python:3.13-slim AS production

WORKDIR /app

# Sorties Python non tamponnees : sans ca, les logs Django/gunicorn peuvent
# rester bloques dans le tampon et ne jamais apparaitre dans `docker logs`.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/opt/venv/bin:$PATH"

COPY --from=builder /opt/venv /opt/venv

COPY . .

# Utilisateur non root (equivalent Debian de addgroup/adduser -S d'Alpine).
# --create-home est necessaire : gunicorn 26 ouvre un "control server" qui
# ecrit dans le repertoire personnel de l'utilisateur. Sans ce dossier, il
# logue "[ERROR] Control server error: Permission denied: '/home/django'" a
# chaque demarrage (l'application repond quand meme, mais le log est pollue).
RUN groupadd --system django \
    && useradd --system --gid django --create-home --home-dir /home/django django \
    && chown -R django:django /app

USER django

# 7860 = port attendu par Hugging Face Spaces (etape 12). En local,
# docker-compose impose PORT=8000 et publie 8000.
EXPOSE 7860

# collectstatic AVANT gunicorn, et non pendant la construction de l'image :
# WhiteNoise recense le contenu de STATIC_ROOT au demarrage de l'application,
# donc les fichiers doivent s'y trouver avant que gunicorn ne serve la premiere
# requete. Les trois etapes sont enchainees par && : si une migration ou la
# collecte echoue, le conteneur s'arrete au lieu de servir une application a
# moitie prete.
CMD ["sh", "-c", "python manage.py migrate --noinput && python manage.py collectstatic --noinput && gunicorn --bind 0.0.0.0:${PORT:-7860} --workers 2 --threads 4 django_intro.wsgi:application"]
