"""Ingestion des PDF du corpus : PDF -> texte -> nettoyage -> chunks -> DocumentChunk.

Deux regles decidees apres le test de retrieval de l'etape 5, qui a montre sur
des mesures ce que le decoupage generique coutait :
- les chunks de sommaire ne sont plus seulement signales, ils sont FILTRES et
  n'arrivent jamais en base (voir _traiter) ;
- le guide Socalfi est decoupe par entree de lexique et non a la fenetre
  glissante (voir DECOUPAGE_PAR_ENTREE et _est_titre_entree).

Cette commande NE CALCULE AUCUN EMBEDDING. Extraire/decouper et vectoriser
sont deux problemes differents ; les separer rend chacun deboguable seul.
Les chunks sont donc crees avec embedding = NULL, et l'etape 4 les remplira
(DocumentChunk.objects.filter(embedding__isnull=True)).

Exemples :
    uv run python manage.py ingest_docs --dry-run Le_surendettement_guide.pdf
    uv run python manage.py ingest_docs --replace Le_surendettement_guide.pdf
    uv run python manage.py ingest_docs                 # tout le corpus
"""

import re
from collections import Counter
from pathlib import Path

from django.core.files import File
from django.core.management.base import BaseCommand, CommandError
from pypdf import PdfReader

from ai.models import Document, DocumentChunk

# Dossier des PDF sources : ai/Docs/
# __file__ = ai/management/commands/ingest_docs.py -> parents[2] = ai/
DOCS_DIR = Path(__file__).resolve().parents[2] / "Docs"

# Corpus retenu. Les deux PDF fiscaux presents dans ai/Docs/
# (brochure_de_la_fiscalite_francaise_2023.pdf et Brochure-IR-2026.pdf)
# sont volontairement EXCLUS.
CORPUS = [
    "Le_surendettement_guide.pdf",
    "guide_credit_consommation_socalfi.pdf",
    "20250918_Document_reflexion_Open_banking_France.pdf",
]

# Taille de chunk en MOTS. La fenetre avance de (CHUNK_SIZE - CHUNK_OVERLAP),
# donc chaque chunk partage ses 50 premiers mots avec le precedent. Ce
# chevauchement evite qu'une phrase coupee en deux devienne introuvable :
# elle reste entiere dans au moins un des deux chunks.
CHUNK_SIZE = 400
CHUNK_OVERLAP = 50

# Fichiers decoupes par ENTREE et non a la fenetre glissante. Reserve au guide
# Socalfi, qui commence par un lexique de 49 termes : c'est le seul fichier du
# corpus dont la structure le justifie (voir _est_titre_entree pour les
# mesures). Les deux autres restent en decoupage generique.
DECOUPAGE_PAR_ENTREE = {"guide_credit_consommation_socalfi.pdf"}

# Seuils de detection d'un titre d'entree, calibres dans _est_titre_entree.
MAX_MOTS_TITRE_ENTREE = 4
PONCT_FINALE = ".;:,!?)"
# Un bloc de 5 mots ou moins n'est qu'un titre orphelin : on le fusionne.
MIN_MOTS_BLOC = 5

# --- Nettoyage generique (aucune regle propre a un fichier precis) ---

# Ligne issue de la chaine de production graphique : nom de fichier de PAO
# (.indd = InDesign) ou ligne reduite a un horodatage d'export.
RE_LIGNE_PRODUCTION = re.compile(
    r"\.indd\b|^\s*\d{2}/\d{2}/\d{4}\s+\d{2}:\d{2}",
    re.IGNORECASE,
)

# Zone a usage prive d'Unicode (U+E000-U+F8FF). Aucun caractere de cette plage
# n'a de sens defini : leur apparence depend d'une police installee chez celui
# qui a fabrique le PDF. Ici ce sont des puces de liste tirees de polices
# symbole (Symbol, Wingdings) : mesure sur le corpus, 32 occurrences dans
# 12 chunks sur 45, soit U+F0F0 (guide surendettement), U+F0A7 et U+F0B7
# (guide Socalfi).
#
# Deux raisons de les traiter, pas seulement l'esthetique :
# 1) Pour un LLM, ce sont des tokens sans signification, payes au prix des
#    autres et qui n'apportent rien au sens du passage.
# 2) Ils font LEVER UNE EXCEPTION a tout affichage vers une console Windows
#    (UnicodeEncodeError, codec cp1252) : un simple print du chunk plante.
#
# Remplaces par un tiret ASCII et non par une espace : le tiret conserve
# l'information "element de liste", et ne peut planter aucun affichage.
RE_USAGE_PRIVE = re.compile(r"[-]")
REMPLACEMENT_USAGE_PRIVE = "-"

# Une ligne est consideree comme un titre courant si, une fois normalisee,
# elle est courte ET revient sur au moins la MOITIE des pages. Le seuil est
# proportionnel et non fixe : un vrai titre courant est imprime sur presque
# toutes les pages, alors qu'un libelle de schema peut se repeter 3-4 fois
# sans etre du bruit. Mesure sur Le_surendettement_guide.pdf (12 pages) :
# 'le surendettement' 11x (= en-tete), 'fin de la procedure' 4x (= contenu).
ENTETE_MAX_MOTS = 6
ENTETE_MIN_REPETITIONS_PLANCHER = 4

# --- Detection des chunks a faible valeur informative ---

LIGNE_COURTE_MAX_MOTS = 8
# Ligne se terminant par un nombre isole de 1 a 3 chiffres : la signature
# d'une entree de sommaire ("Comment deposer un dossier ? 4").
RE_LIGNE_NUMEROTEE = re.compile(r"\s\d{1,3}\s*$")
# Seuil cale sur des mesures reelles, pas choisi a vue : sur
# Le_surendettement_guide.pdf, le chunk contenant le sommaire est a 26 % et
# tous les autres entre 0 % et 2 %. 15 % laisse de la marge des deux cotes.
SEUIL_LIGNES_NUMEROTEES = 0.15
MIN_LIGNES_POUR_JUGER = 5
# NB : la proportion de "lignes courtes" est mesuree et affichee, mais N'ENTRE
# PAS dans la decision : elle ne discrimine rien (60 % sur le chunk sommaire,
# mais 90 % et 73 % sur des chunks de prose parfaitement normaux). Le retour
# a la ligne d'un PDF rend presque toutes les lignes courtes.


def _normaliser_ligne(ligne):
    """Reduit une ligne a sa forme comparable : minuscules, sans chiffres ni ponctuation.

    Permet de reconnaitre que "Le surendettement2" et "Le surendettement 3"
    sont le meme titre courant, a la pagination pres.
    """
    sans_chiffres = re.sub(r"[\d\W_]+", " ", ligne.lower())
    return " ".join(sans_chiffres.split())


def extract_text(pdf_path):
    """Extrait le texte page par page, puis concatene.

    On decoupe ensuite sur le texte ENTIER et non page par page : sinon
    chaque fin de page forcerait une coupure artificielle et produirait un
    dernier chunk minuscule. Contrepartie assumee : on perd le numero de
    page (le modele n'a de toute facon pas de champ pour le stocker).
    """
    reader = PdfReader(pdf_path)
    pages = []
    for page in reader.pages:
        # extract_text() peut renvoyer None sur une page sans couche texte
        # (page scannee, page purement graphique).
        pages.append(page.extract_text() or "")
    return len(reader.pages), "\n".join(pages)


def nettoyer(texte, nb_pages=1):
    """Retire le bruit d'impression. Generique : rien n'est code en dur par fichier.

    Renvoie (texte_nettoye, rapport) ou rapport decrit ce qui a ete retire,
    pour que la suppression reste verifiable et non silencieuse.
    """
    lignes = texte.split("\n")
    rapport = {"production": 0, "entetes": Counter(), "seuil": 0, "usage_prive": 0}

    # 1. Lignes de production graphique, et caracteres de la zone a usage
    #    prive, dans la MEME passe : les deux sont du bruit d'impression, et
    #    parcourir les lignes une seconde fois ne servirait a rien.
    gardees = []
    for ligne in lignes:
        if RE_LIGNE_PRODUCTION.search(ligne):
            rapport["production"] += 1
            continue
        # Le remplacement doit avoir lieu AVANT la detection des titres
        # courants ci-dessous : _normaliser_ligne ne retire pas ces
        # caracteres, donc deux titres identiques a la puce pres ne seraient
        # pas reconnus comme le meme titre.
        propre = RE_USAGE_PRIVE.sub(REMPLACEMENT_USAGE_PRIVE, ligne)
        rapport["usage_prive"] += len(ligne) - len(
            RE_USAGE_PRIVE.sub("", ligne)
        )
        gardees.append(propre)

    # 2. Titres courants, detectes par repetition et non par leur contenu.
    compteur = Counter()
    for ligne in gardees:
        cle = _normaliser_ligne(ligne)
        if cle and len(cle.split()) <= ENTETE_MAX_MOTS:
            compteur[cle] += 1
    seuil = max(ENTETE_MIN_REPETITIONS_PLANCHER, nb_pages // 2)
    rapport["seuil"] = seuil
    repetes = {cle for cle, n in compteur.items() if n >= seuil}

    finales = []
    for ligne in gardees:
        cle = _normaliser_ligne(ligne)
        if cle in repetes:
            rapport["entetes"][cle] += 1
        else:
            finales.append(ligne)

    return "\n".join(finales), rapport


def _unites(texte):
    """Decoupe en [(mot, est_fin_de_ligne)], pour conserver la structure en lignes.

    text.split() ecraserait les retours a la ligne, or ce sont eux qui
    permettent de reconnaitre un sommaire (lignes courtes finissant par un
    numero de page). On les preserve donc jusque dans le chunk.
    """
    unites = []
    for ligne in texte.split("\n"):
        mots = ligne.split()
        for i, mot in enumerate(mots):
            unites.append((mot, i == len(mots) - 1))
    return unites


def _recomposer(fenetre):
    """Reconstruit le texte d'un chunk en restituant les retours a la ligne."""
    morceaux = []
    for mot, fin_de_ligne in fenetre:
        morceaux.append(mot)
        morceaux.append("\n" if fin_de_ligne else " ")
    return "".join(morceaux).strip()


def chunk_text(texte, size=CHUNK_SIZE, overlap=CHUNK_OVERLAP):
    """Decoupe en fenetres glissantes de `size` mots, avec `overlap` de recouvrement."""
    unites = _unites(texte)
    if not unites:
        return []

    step = size - overlap
    chunks = []
    for start in range(0, len(unites), step):
        fenetre = unites[start:start + size]
        if not fenetre:
            break
        chunks.append(_recomposer(fenetre))
        # La fenetre a atteint la fin du texte : inutile d'en ouvrir une
        # autre, elle ne contiendrait que du deja-vu.
        if start + size >= len(unites):
            break
    return chunks


def _est_titre_entree(ligne):
    """Cette ligne est-elle le TERME d'une entree de lexique ?

    Trois criteres, tous calibres sur des mesures reelles de
    guide_credit_consommation_socalfi.pdf (681 lignes) et non a vue :

    1. Au plus MAX_MOTS_TITRE_ENTREE mots. Le plus long terme reel du fichier
       fait exactement 4 mots ("Coût total du crédit"). La distribution des
       longueurs de ligne est nettement bimodale : les lignes sans ponctuation
       finale se groupent a 1-7 mots (des titres) ou a 14-21 mots (du corps de
       texte), avec ZERO ligne a 8 mots. La frontiere est donc mesuree, pas
       choisie.
    2. Ne finit pas par une ponctuation. Une definition finit par un point,
       meme quand elle est courte ("crédits affectés."). C'est ce critere, et
       non la longueur, qui separe un terme d'une fin de definition.
    3. Commence par une majuscule. Ajoute apres mesure : sans lui, 65 lignes
       etaient candidates au lieu de 49. Les 16 lignes en trop etaient un
       fragment de mot coupe en fin de page ("payés"), deux URL, et 13 titres
       de sections longues introduits par une puce ou un "o". Ce seul critere
       les elimine toutes, sans faire perdre une seule vraie entree.

    Limite connue et assumee : le dernier terme du lexique absorbe le debut
    des sections longues qui le suivent, faute de terme suivant pour le
    delimiter. Le garde-fou de taille dans chunk_par_entree le rattrape en
    sous-decoupant ce bloc a la fenetre glissante.
    """
    s = ligne.strip()
    if not s:
        return False
    if len(s.split()) > MAX_MOTS_TITRE_ENTREE:
        return False
    if s[-1] in PONCT_FINALE:
        return False
    return s[0].isupper()


def chunk_par_entree(texte, size=CHUNK_SIZE, overlap=CHUNK_OVERLAP):
    """Decoupe un lexique en blocs "un terme + sa definition".

    Pourquoi ce mode existe : sur un lexique, la fenetre glissante de
    chunk_text() coupe au mot 400 sans regarder le texte, et melange donc
    plusieurs termes sans rapport dans un meme chunk. Mesure avant correction :
    la question "Qu'est-ce que le taux d'usure ?" renvoyait un chunk qui
    commencait sur TAEG et Taux debiteur. Un chunk qui traite d'un seul terme
    est a la fois mieux retrouve et plus propre a coller dans un prompt.

    Retombe sur chunk_text() si aucun titre n'est detecte : un fichier qui
    n'est pas un lexique ne doit pas etre decoupe n'importe comment.
    """
    lignes = texte.split("\n")
    debuts = [i for i, ligne in enumerate(lignes) if _est_titre_entree(ligne)]
    if not debuts:
        return chunk_text(texte, size, overlap)

    blocs = []
    # Ce qui precede le premier terme (page de titre, "Lexique :") forme son
    # propre bloc : sans ca, ce texte serait purement perdu.
    if debuts[0] > 0:
        blocs.append(lignes[: debuts[0]])
    for rang, debut in enumerate(debuts):
        fin = debuts[rang + 1] if rang + 1 < len(debuts) else len(lignes)
        blocs.append(lignes[debut:fin])

    # Un titre suivi immediatement d'un autre titre ne donne pas un chunk
    # utilisable : on le rattache au bloc suivant plutot que de creer une
    # ligne en base qui ne contient qu'un mot.
    fusionnes = []
    attente = []
    for bloc in blocs:
        courant = attente + bloc
        if sum(len(ligne.split()) for ligne in courant) <= MIN_MOTS_BLOC:
            attente = courant
            continue
        fusionnes.append(courant)
        attente = []
    if attente:
        if fusionnes:
            fusionnes[-1].extend(attente)
        else:
            fusionnes.append(attente)

    chunks = []
    for bloc in fusionnes:
        contenu = "\n".join(ligne for ligne in bloc if ligne.strip()).strip()
        if not contenu:
            continue
        # Garde-fou : une "entree" plus longue qu'un chunk entier n'est pas une
        # entree de lexique mais une section. On la sous-decoupe a la fenetre
        # glissante, ce qui la ramene au comportement generique.
        if len(contenu.split()) > size:
            chunks.extend(chunk_text(contenu, size, overlap))
        else:
            chunks.append(contenu)
    return chunks


def mesurer(contenu):
    """Mesure la 'valeur informative' d'un chunk d'apres sa structure en lignes.

    Un sommaire ne se reconnait pas a ses mots mais a sa FORME : beaucoup de
    lignes courtes, dont une grande part se termine par un numero de page.

    Cette fonction ne decide rien : elle mesure et renvoie (mesures, suspect).
    C'est l'appelant qui agit. Depuis l'etape 5, _traiter() n'ecrit PAS en base
    un chunk pour lequel suspect vaut True (avant, il se contentait de le
    signaler, et les sommaires finissaient dans le corpus).
    """
    lignes = [ligne for ligne in contenu.split("\n") if ligne.strip()]
    if len(lignes) < MIN_LIGNES_POUR_JUGER:
        return {"lignes": len(lignes), "courtes": 0.0, "numerotees": 0.0}, False

    courtes = sum(1 for ligne in lignes if len(ligne.split()) <= LIGNE_COURTE_MAX_MOTS)
    numerotees = sum(1 for ligne in lignes if RE_LIGNE_NUMEROTEE.search(ligne))

    mesures = {
        "lignes": len(lignes),
        "courtes": courtes / len(lignes),
        "numerotees": numerotees / len(lignes),
    }
    return mesures, mesures["numerotees"] >= SEUIL_LIGNES_NUMEROTEES


class Command(BaseCommand):
    help = "Ingere les PDF du corpus en Document + DocumentChunk (sans embeddings)."

    def add_arguments(self, parser):
        parser.add_argument("fichiers", nargs="*", help="Par defaut : tout le corpus.")
        parser.add_argument("--dry-run", action="store_true",
                            help="Extrait, nettoie, decoupe, affiche : n'ecrit RIEN.")
        parser.add_argument("--replace", action="store_true",
                            help="Supprime le Document de meme titre avant de reingerer.")
        parser.add_argument("--apercu-chunks", type=int, default=0,
                            help="Nombre de chunks a afficher en entier.")
        parser.add_argument("--depuis-chunk", type=int, default=0,
                            help="Index du premier chunk affiche par --apercu-chunks.")

    def handle(self, *args, **options):
        noms = options["fichiers"] or CORPUS
        for nom in noms:
            if nom not in CORPUS:
                raise CommandError(f"{nom} hors corpus. Corpus retenu : {CORPUS}")
            chemin = DOCS_DIR / nom
            if not chemin.exists():
                raise CommandError(f"Fichier introuvable : {chemin}")
            self._traiter(chemin, options)

    def _traiter(self, chemin, options):
        self.stdout.write("")
        self.stdout.write(self.style.MIGRATE_HEADING(f"=== {chemin.name} ==="))

        nb_pages, brut = extract_text(chemin)
        propre, rapport = nettoyer(brut, nb_pages)

        par_entree = chemin.name in DECOUPAGE_PAR_ENTREE
        if par_entree:
            chunks = chunk_par_entree(propre)
        else:
            chunks = chunk_text(propre)

        self.stdout.write(f"pages                  : {nb_pages}")
        self.stdout.write(
            f"caracteres             : {len(brut)} bruts -> {len(propre)} nettoyes "
            f"(-{len(brut) - len(propre)})"
        )
        self.stdout.write(f"lignes de production retirees : {rapport['production']}")
        self.stdout.write(
            f"caracteres usage prive remplaces par '{REMPLACEMENT_USAGE_PRIVE}' : "
            f"{rapport['usage_prive']}"
        )
        self.stdout.write(
            f"seuil titre courant    : {rapport['seuil']} occurrences "
            f"(moitie des {nb_pages} pages, plancher {ENTETE_MIN_REPETITIONS_PLANCHER})"
        )
        if rapport["entetes"]:
            for cle, n in rapport["entetes"].most_common():
                self.stdout.write(f"  titre courant retire ({n}x) : '{cle}'")
        else:
            self.stdout.write("  aucun titre courant repete detecte")
        mode = (
            f"par entree de lexique, <= {MAX_MOTS_TITRE_ENTREE} mots par titre"
            if par_entree
            else f"fenetre glissante, {CHUNK_SIZE} mots, {CHUNK_OVERLAP} de chevauchement"
        )
        self.stdout.write(f"decoupage              : {mode}")
        self.stdout.write(f"chunks decoupes        : {len(chunks)}")

        # Filtrage A LA SOURCE des sommaires : un chunk detecte ici ne donnera
        # jamais de ligne DocumentChunk. Avant, mesurer() ne faisait que
        # signaler, et les deux sommaires du corpus se retrouvaient en base ;
        # celui du guide surendettement remontait en 2e position sur une vraie
        # question ("comment deposer un dossier"), volant une place a du
        # contenu utile. Filtrer ici plutot qu'a la main rend l'exclusion
        # reproductible si l'ingestion est relancee.
        gardes = []
        for i, contenu in enumerate(chunks):
            mesures, suspect = mesurer(contenu)
            if suspect:
                self.stdout.write(self.style.WARNING(
                    f"  IGNORE (sommaire) chunk decoupe n°{i} : "
                    f"{mesures['lignes']} lignes, "
                    f"{mesures['numerotees']:.0%} finissent par un nombre "
                    f"(seuil {SEUIL_LIGNES_NUMEROTEES:.0%}) -> aucune ligne en base"
                ))
            else:
                gardes.append(contenu)

        nb_ignores = len(chunks) - len(gardes)
        self.stdout.write(
            f"chunks conserves       : {len(gardes)} ({nb_ignores} sommaire(s) ignore(s))"
        )
        # Les chunks conserves sont renumerotes de 0 a n-1 : chunk_index est un
        # ordre de lecture, pas une reference vers une position dans le PDF.
        chunks = gardes

        debut = options["depuis_chunk"]
        for i, contenu in enumerate(chunks[debut:debut + options["apercu_chunks"]], start=debut):
            self.stdout.write("")
            self.stdout.write(f"--- CHUNK {i} ({len(contenu.split())} mots) ---")
            self.stdout.write(contenu)

        if options["dry_run"]:
            self.stdout.write("")
            self.stdout.write(self.style.WARNING("DRY-RUN : rien n'a ete ecrit en base."))
            return

        titre = chemin.stem
        if options["replace"]:
            anciens = Document.objects.filter(title=titre)
            # Django ne supprime PAS le fichier associe quand on supprime la
            # ligne : sans ca, chaque --replace laisserait une copie orpheline
            # dans MEDIA_ROOT et la suivante serait renommee en _xxxx.pdf.
            for ancien in anciens:
                if ancien.file:
                    ancien.file.delete(save=False)
            supprimes, _ = anciens.delete()
            if supprimes:
                self.stdout.write(
                    f"--replace : {supprimes} ligne(s) et le(s) fichier(s) supprime(s)"
                )
        elif Document.objects.filter(title=titre).exists():
            self.stdout.write(self.style.WARNING(
                f"'{titre}' deja en base : ignore. Utilise --replace pour reingerer."
            ))
            return

        # Le FileField COPIE le PDF sous MEDIA_ROOT/documents/.
        # Le fichier source dans ai/Docs/ n'est pas touche.
        document = Document(title=titre)
        with chemin.open("rb") as fh:
            document.file.save(chemin.name, File(fh), save=True)

        DocumentChunk.objects.bulk_create([
            DocumentChunk(
                document=document,
                chunk_index=i,
                content=contenu,
                embedding=None,  # etape 4
            )
            for i, contenu in enumerate(chunks)
        ])

        self.stdout.write(self.style.SUCCESS(
            f"OK : Document #{document.id} + {len(chunks)} chunks (embedding NULL) "
            f"| fichier -> {document.file.name}"
        ))
