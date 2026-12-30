# Fiche Play Store — Yawoto (textes à copier dans Play Console)

## Titre (30 caractères max)

```
Yawoto — Assistant juridique
```

## Description courte (80 caractères max)

```
Le droit du Burkina Faso et de l'OHADA, cité à la source.
```

## Description complète (4000 caractères max)

```
AVERTISSEMENT — APPLICATION NON GOUVERNEMENTALE
Yawoto est une application privée et indépendante. Elle ne représente aucune entité gouvernementale et n'est ni affiliée ni approuvée par le Gouvernement du Burkina Faso, l'OHADA ou toute autre institution publique.

Yawoto est un assistant juridique en français qui répond à vos questions à partir des textes officiels du Burkina Faso et de l'OHADA, avec des citations vérifiables à la source.

POSEZ VOS QUESTIONS, EN TEXTE OU À LA VOIX
• Droits du salarié, licenciement, contrats de travail
• Code des personnes et de la famille (mariage, divorce, héritage)
• Droit des affaires OHADA (SARL, sociétés, procédures)
• Dictée vocale : parlez, Yawoto transcrit votre question

DES RÉPONSES TRAÇABLES
• Chaque réponse cite ses sources (lois, articles, décrets) avec les extraits exacts
• Vérification des citations et signalement des contradictions entre textes
• Niveau de confiance affiché pour chaque réponse
• Date de scénario : « loi en vigueur au… » pour raisonner à une date donnée

EXPLORER LES TEXTES OFFICIELS
• Parcourez le corpus officiel : codes, lois, décrets, arrêtés
• Recherchez un texte ou un article directement

RÉDIGER VOS DOCUMENTS
• Modèles de documents juridiques guidés (contrats, actes, courriers)
• Export PDF, Word, Markdown et CSV de vos réponses et documents

HISTORIQUE ET PARTAGE
• Retrouvez vos conversations et vos réponses enregistrées
• Partagez une réponse par lien public

SOURCES OFFICIELLES DES INFORMATIONS
Les informations juridiques fournies par Yawoto proviennent exclusivement des sources officielles suivantes :
• OHADA — Organisation pour l'Harmonisation en Afrique du Droit des Affaires : https://www.ohada.org
• Assemblée nationale du Burkina Faso : https://www.assembleenationale.bf
• Ministère de la Justice du Burkina Faso : https://www.justice.gov.bf
• Ministère de la Sécurité du Burkina Faso — Textes officiels : https://www.securite.gov.bf/ressources/textes-officiels

Yawoto est une aide à la recherche juridique : elle ne remplace pas le conseil d'un professionnel du droit.

Offres : Gratuit (quotas journaliers), Pro, Cabinet.
```

## Catégorie

- **Catégorie** : Livres et références (Books & Reference)
- **Tags** : droit, loi, Burkina Faso, OHADA, juridique

## Coordonnées

- **E-mail** : elsanal1995@gmail.com ← à confirmer par vos soins
- **Site web** : https://yawoto.neobytech.net
- **Politique de confidentialité** : https://yawoto.neobytech.net/confidentialite

## Classification du contenu (questionnaire)

- Public cible : 13 ans et plus (contenu juridique)
- Pas de violence, contenu sexuel, langage grossier, drogues, jeux de hasard
- Contenu généré par les utilisateurs : non (les utilisateurs ne publient pas de contenu visible par d'autres utilisateurs ; le partage par lien est initié par l'utilisateur, lien non listé)
- Résultat attendu : **Tout public / Everyone**

## Fiche « Sécurité des données » (Data safety) — brouillon

| Donnée | Collectée | Partagée | Finalité |
|---|---|---|---|
| Nom, adresse e-mail ou téléphone | Oui | Non | Gestion du compte |
| Identifiant d'appareil | Oui | Non | Sécurité des sessions |
| Messages/questions des utilisateurs | Oui | Non | Fournir le service |
| Enregistrements vocaux | Oui (transcription, non conservés) | Non | Dictée vocale |
| Journaux d'usage (quotas) | Oui | Non | Fonctionnement |

- Données chiffrées en transit : **oui** (TLS)
- Suppression du compte possible : **oui** (dans l'app : Compte → Supprimer le compte)

## Déclarations diverses

- **Microphone (RECORD_AUDIO)** : dictée vocale des questions — transcription uniquement.
- **Services de premier plan (FOREGROUND_SERVICE*)** : lecture/enregistrement audio — justifier « audio playback/recording visible à l'utilisateur ».
- **Publicité** : aucune.
- **Achats intégrés** : aucun dans l'app mobile (les abonnements se gèrent sur le site web — déclarer « contenu payant externe » si demandé).


## Notes de version 1.4.0 (Play Console → Notes de version)

```
Nouvelle identité (logo balance de la justice, couleurs saphir et or). Raisonnement juridique structuré dans les réponses. Nouvel espace « Mémoire & défense » : faits cités mot à mot, calculatrice de délais et alertes, chronologie, kit d'audience en langage simple (partageable), analyse d'un acte reçu et vérification de citations (Cite Check).
```
