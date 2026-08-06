"""Vectorisation : remplit DocumentChunk.embedding pour les chunks qui n'en ont pas.

Rappel de l'etape 3 : aucune valeur par defaut n'a ete utilisee a l'ingestion.
Le champ est nullable et vaut NULL tant que le chunk n'est pas vectorise, ce
qui rend le critere de selection exact et non heuristique :

    DocumentChunk.objects.filter(embedding__isnull=True)

Consequence utile : la commande est REPRENABLE. Si un appel echoue au 3e lot
(quota, reseau), les lots deja ecrits gardent leur embedding et une relance
repart exactement d'ou ca s'est arrete, sans refaire ni payer les precedents.

    uv run python manage.py embed_chunks
    uv run python manage.py embed_chunks --limit 8   # un seul lot, pour tester
"""

from django.core.management.base import BaseCommand

from ai.models import DocumentChunk
from ai.rag_engine import TAILLE_LOT
from ai.rag_engine import embed_chunks as embed_textes


class Command(BaseCommand):
    help = "Calcule et enregistre l'embedding des DocumentChunk qui n'en ont pas."

    def add_arguments(self, parser):
        parser.add_argument(
            "--limit",
            type=int,
            default=0,
            help="Ne traiter que les N premiers chunks (0 = tous).",
        )

    def handle(self, *args, **options):
        chunks = list(
            DocumentChunk.objects.filter(embedding__isnull=True).order_by("id")
        )
        if options["limit"]:
            chunks = chunks[: options["limit"]]

        total = len(chunks)
        if not total:
            self.stdout.write(self.style.SUCCESS(
                "Aucun chunk sans embedding : rien a faire."
            ))
            return

        nb_lots = (total + TAILLE_LOT - 1) // TAILLE_LOT
        self.stdout.write(
            f"{total} chunk(s) a vectoriser, par lots de {TAILLE_LOT} "
            f"-> {nb_lots} appel(s) API"
        )

        traites = 0
        for debut in range(0, total, TAILLE_LOT):
            lot = chunks[debut:debut + TAILLE_LOT]
            numero = debut // TAILLE_LOT + 1

            vecteurs = embed_textes([c.content for c in lot])

            for chunk, vecteur in zip(lot, vecteurs):
                chunk.embedding = vecteur
            DocumentChunk.objects.bulk_update(lot, ["embedding"])

            traites += len(lot)
            self.stdout.write(
                f"  lot {numero}/{nb_lots} : {len(lot)} chunk(s) ecrit(s) "
                f"({traites}/{total})"
            )

        restants = DocumentChunk.objects.filter(embedding__isnull=True).count()
        self.stdout.write(self.style.SUCCESS(
            f"Termine : {traites} chunk(s) vectorise(s). "
            f"Reste {restants} chunk(s) sans embedding."
        ))
