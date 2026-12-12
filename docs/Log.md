# Journal PDFClean-Pro-corrige

## 12/12/2026 — Interface graphique

Demande :
> fait la même chose mais ici G:\xampp8.5.1\htdocs\siteperso\DEV\\\_\_\_PDFClean-Pro\PDFClean-Pro-corrige

Interface de sélection et traitement du PDF, avec sortie par défaut
`nom_spaceless.pdf` dans le même dossier. Chemin de sortie modifiable.
Lanceur `Lancer-PDFClean.bat`, utilisant les sources de cette version corrigée.
Si pypdf manque dans l'environnement virtuel, le lanceur utilise son Python
principal, où cette dépendance est déjà installée.

Vérifications : interface Tk, sélection et sortie par défaut, source intacte,
refus d'écrasement, traitement en arrière-plan et PDF résultant lisible.
Sept tests existants CLI/document réussis.

Réponse : Interface ajoutée dans PDFClean-Pro-corrige. Double-cliquer sur
Lancer-PDFClean.bat, sélectionner le PDF et cliquer sur Traiter le PDF.
Par défaut, cours.pdf produit cours_spaceless.pdf dans le même dossier.
Interface et traitement vérifiés. En attente de validation utilisateur.

## 12/12/2026 — Correction du lanceur Windows

Demande : erreur de commande Windows lors du changement de Python, puis
`ModuleNotFoundError: No module named 'pypdf'`.

Correction : suppression de la commande FOR /F mal échappée. Le choix du Python
et le lancement passent par subprocess, sans commande shell imbriquée.

Vérification : exécution du vrai Lancer-PDFClean.bat sous cmd.exe ; nouvelle
fenêtre détectée puis fermée normalement, code de retour 0, aucune erreur.
Les fenêtres déjà ouvertes ont été conservées.

Réponse : Lanceur corrigé et testé directement. Relancer Lancer-PDFClean.bat
dans PDFClean-Pro-corrige ; l'interface s'ouvre sans l'erreur pypdf.

## 12/12/2026 — Suivi de page et fermeture pendant le traitement

Demande :
> rajoute la page qu'il est en train de traiter et arrete l'animation de progression , permet que le programme s'arrete quand on cli sur la croix en haut droite et arrete le prograramme car il tourne et je n'arrive pas a le stopper

Réalisation : affichage Page source X/Y via les informations du moteur,
suppression de l'animation et traitement dans un processus enfant. La croix
termine le groupe de processus Windows, y compris le processus de sauvegarde.
Moteur de compactage conservé.

Vérifications : traitement réel, progression des trois pages, état
d'enregistrement, absence de barre animée, fermeture pendant le traitement,
arrêt d'un sous-processus dans le groupe Windows et vrai lanceur .bat.

Arrêt de l'ancienne instance : refusé par Windows (accès au processus refusé).
Utilisateur informé de la nécessité de terminer PDFClean dans le Gestionnaire
des tâches pour cette ancienne instance. Aucun autre programme arrêté.

Réponse : Page traitée affichée, animation supprimée et croix fonctionnelle
pour arrêter le traitement. Relancer Lancer-PDFClean.bat après fermeture de
l'ancienne instance dans le Gestionnaire des tâches, l'accès à celle-ci étant
refusé à cette session.
