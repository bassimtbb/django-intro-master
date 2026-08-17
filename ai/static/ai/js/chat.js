(function () {
  "use strict";

  const formulaire = document.querySelector("[data-formulaire-question]");
  const fil = document.querySelector("[data-fil]");
  if (!formulaire || !fil) return;

  const champ = formulaire.querySelector("textarea");
  const bouton = formulaire.querySelector("button[type=submit]");
  const jeton = formulaire.querySelector("[name=csrfmiddlewaretoken]");
  const vide = document.querySelector("[data-fil-vide]");

  function bloc(role, auteur, texte) {
    const article = document.createElement("article");
    article.className = "message message--" + role;

    const titre = document.createElement("p");
    titre.className = "message__auteur";
    titre.textContent = auteur;

    const contenu = document.createElement("div");
    contenu.className = "message__contenu";
    contenu.textContent = texte;

    article.append(titre, contenu);
    return article;
  }

  function ajouter(element) {
    if (vide) vide.hidden = true;
    fil.append(element);
    element.scrollIntoView({ block: "nearest" });
    return element;
  }

  function blocChargement() {
    const article = document.createElement("article");
    article.className = "message message--assistant";
    article.setAttribute("aria-busy", "true");

    const titre = document.createElement("p");
    titre.className = "message__auteur";
    titre.textContent = "Assistant";

    const barres = document.createElement("div");
    barres.className = "chargement__barres";
    for (let i = 0; i < 3; i += 1) {
      const barre = document.createElement("div");
      barre.className = "chargement__barre";
      barres.append(barre);
    }

    const annonce = document.createElement("p");
    annonce.className = "sr-uniquement";
    annonce.setAttribute("role", "status");
    annonce.textContent = "Recherche dans les documents puis redaction de la reponse...";

    article.append(titre, annonce, barres);
    return article;
  }

  function blocErreur(texte) {
    const p = document.createElement("p");
    p.className = "erreur";
    p.setAttribute("role", "alert");
    p.textContent = texte;
    return p;
  }

  formulaire.addEventListener("submit", async function (evenement) {
    const question = champ.value.trim();
    if (!question) return;

    evenement.preventDefault();

    bouton.disabled = true;
    ajouter(bloc("user", "Vous", question));
    champ.value = "";

    const attente = ajouter(blocChargement());

    try {
      const reponse = await fetch(formulaire.action || window.location.pathname, {
        method: "POST",
        headers: {
          Accept: "application/json",
          "X-CSRFToken": jeton ? jeton.value : "",
          "Content-Type": "application/x-www-form-urlencoded",
        },
        body: new URLSearchParams({ question: question }),
      });

      const donnees = await reponse.json().catch(function () {
        return {};
      });

      if (!reponse.ok) {
        throw new Error(
          donnees.erreur || "Le serveur a repondu une erreur " + reponse.status + "."
        );
      }

      attente.replaceWith(bloc("assistant", "Assistant", donnees.reponse));
    } catch (erreur) {
      attente.replaceWith(
        blocErreur(
          erreur.message ||
            "Impossible de joindre le serveur. Verifie ta connexion et reessaie."
        )
      );
      champ.value = question;
    } finally {
      bouton.disabled = false;
      champ.focus();
    }
  });
})();
