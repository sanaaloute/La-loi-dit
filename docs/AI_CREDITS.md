# Crédits IA — calcul et mesure

Ce document décrit le système de crédits IA de Yawoto de bout en bout :
comment un crédit est défini, comment la consommation est mesurée par requête,
comment le solde est débité et renouvelé, et comment les forfaits sont
dimensionnés pour garantir la marge. La dernière section est une checklist de
portage vers un autre projet.

Fichiers concernés :

| Fichier | Rôle |
|---|---|
| `backend/core/pricing.py` | Conversion tokens → crédits, mesure par requête |
| `backend/core/catalog.py` | Allotments mensuels par offre (`monthly_credits`) |
| `backend/core/plans.py` | Prix commerciaux (XOF) servis par `GET /payments/plans` |
| `backend/core/llm.py` | Comptage des tokens par appel LLM (`usage_totals`, `usage_by_model`) |
| `backend/core/model_router.py` | Barrière pré-requête (`check_budget`) |
| `backend/users/service.py` | Cycle de vie du solde (`get_credit_state`, `set_tier`, `record_usage`) |
| `backend/users/models.py` | Colonnes `credits_balance`, `credits_reset_at`, `usage.credits` |
| `backend/api/routers/usage.py` | Exposition au client (`GET /usage/me`) |
| `backend/api/routers/chat.py`, `dossiers.py`, `draft.py` | Points de mesure par endpoint |

## 1. Définition du crédit

**1 crédit IA = 0,01 USD de coût modèle au prix catalogue** (`CREDIT_VALUE_USD`
dans `pricing.py`). Le crédit est une unité de compte interne : l'utilisateur
ne voit que des crédits, jamais des dollars ni des tokens.

Les prix par modèle sont les prix catalogue OpenRouter par million de tokens,
majorés des ~5 % de frais de rechargement de crédits OpenRouter, de sorte
qu'un crédit brûlé couvre toujours la dépense réelle chez le fournisseur :

```python
MODEL_PRICES_PER_MTOK = {
    "anthropic/claude-sonnet-4.5": (3.15, 15.75),   # (entrée, sortie) USD / 1M tokens
    "deepseek/deepseek-v4-flash": (0.0945, 0.189),
}
DEFAULT_PRICE_PER_MTOK = (3.15, 15.75)  # modèle inconnu -> prix frontier
```

Le lineup actuel est **DeepSeek v4 Flash pour tous les rôles sur toutes les
offres** : les modèles OpenAI/Google/Anthropic sont restreints sur notre
compte OpenRouter (Claude redeviendra la synthèse Cabinet dès la levée de la
restriction ; il reste le prix de repli par défaut). L'audio est transcrit par
`mistralai/voxtral-small-24b-2507` (remplaçant de gemini-2.5-flash, restreint).

Deux règles de robustesse :

- **Préfixe de routage ignoré** : `bare_model()` enlève `openrouter/`, `openai/`
  avant la recherche de prix (LiteLLM préfixe les ids de modèles).
- **Modèle inconnu = prix frontier** : si un nouveau modèle arrive avant la
  mise à jour de la table, il est facturé au tarif le plus cher. On ne
  sous-facture jamais par accident.

## 2. Conversion tokens → crédits

Pour un appel donné :

```
coût_usd  = (tokens_entrée × prix_entrée + tokens_sortie × prix_sortie) / 1_000_000
crédits   = coût_usd / 0.01
```

Exemples (22 000 tokens en entrée, 4 900 en sortie — une requête RAG typique) :

- Claude Sonnet 4.5 : (22 000 × 3,15 + 4 900 × 15,75) / 1M = 0,1464 USD
  → **≈ 14,6 crédits** (prix de repli par défaut)
- DeepSeek v4 Flash : (22 000 × 0,0945 + 4 900 × 0,189) / 1M = 0,0030 USD
  → **≈ 0,30 crédit** (lineup actuel, toutes offres)

Le coût est donc **proportionnel au prix réel du modèle utilisé** : un forfait
donné offre beaucoup plus d'usage sur DeepSeek que sur un modèle frontier.

## 3. Mesure : le snapshot avant/après

Le client LLM (`backend/core/llm.py`) cumule les tokens de chaque appel dans
deux compteurs partagés :

- `usage_totals` : `{tokens_in, tokens_out}` globaux ;
- `usage_by_model` : mêmes compteurs **par modèle routé** (les rôles du graphe
  — routeur, planificateur, analyse, synthèse — partagent ces dicts, donc une
  requête qui touche 3 modèles est mesurée modèle par modèle).

Le pattern est identique sur tous les endpoints metered (chat REST, SSE,
dossiers, rédaction) :

```python
# Avant de lancer le travail :
usage_before = dict(llm.usage_totals)
by_model_before = pricing.snapshot_usage_by_model(llm)

# ... requête (graphe LangGraph, appels multiples, streaming...) ...

# Après : delta par modèle -> crédits, puis enregistrement
await pricing.meter_request(
    user_store, user, llm, usage_before, by_model_before,
    settings=settings, query=payload.query, answer=answer_text,
)
```

`meter_request` (`pricing.py`) :

1. calcule le delta de tokens depuis les snapshots ;
2. **fallback hors-ligne** : si le delta est nul (mock, pas de `usage` renvoyé
   par le provider), les tokens sont estimés à ~4 caractères/token à partir de
   la question et de la réponse — la mesure reste réaliste en dev ;
3. convertit le delta par modèle en crédits (`metered_credits`, arrondi à
   4 décimales, jamais négatif) ;
4. appelle `user_store.record_usage(...)` et **ne lève jamais d'exception** :
   la mesure ne doit jamais casser la réponse à l'utilisateur.

## 4. Enregistrement : usage quotidien + débit atomique

`record_usage` (`backend/users/service.py`) fait deux choses dans **la même
transaction** :

1. upsert de la ligne `usage` du jour (clé `user_id + date`) : somme des
   tokens entrée/sortie, `requests + 1`, somme des crédits. Même un appel à
   0 token (ex. transcription audio) compte une requête dans l'historique ;
2. débit du solde : `credits_balance = max(0, balance - crédits)`. Si le solde
   était NULL (cycle jamais ouvert), il est d'abord initialisé à l'allotment
   de l'offre.

Schéma (migrations dans `backend/users/models.py`) :

```sql
ALTER TABLE users ADD COLUMN credits_balance REAL;          -- NULL = cycle pas ouvert
ALTER TABLE users ADD COLUMN credits_reset_at VARCHAR(64) DEFAULT '';
ALTER TABLE usage ADD COLUMN credits REAL DEFAULT 0;
```

## 5. Cycle de vie du solde (30 jours)

`get_credit_state(user_id)` est appelé paresseusement — au premier contrôle —
et gère tout le cycle sans tâche planifiée :

- **Ouverture** : solde NULL → on crédite l'allotment de l'offre et on fixe
  `credits_reset_at = maintenant + 30 jours`.
- **Renouvellement** : `credits_reset_at` dépassé → remise à l'allotment
  complet, nouveau `reset_at` à +30 jours. **Les crédits ne se reportent pas**
  d'une période à l'autre.
- **Expiration d'offre payante** : `tier_expires_at` dépassé → rétrogradation
  en `gratuit` et réouverture immédiate du cycle à l'allotment gratuit (on ne
  garde pas un solde payant jusqu'à l'ancienne date de reset).
- **Paiement / octroi admin** : `set_tier(user_id, tier, days=30)` (appelé par
  le webhook YengaPay et par l'admin) applique l'offre, ouvre un cycle frais à
  l'allotment plein et fixe l'expiration.
- **Panne de base de données** : `get_credit_state` renvoie `None` → tous les
  appelants traitent `None` comme « ne pas bloquer ». Une panne de mesure ne
  met jamais le service en panne.

## 6. Application (enforcement)

La barrière est `check_budget` (`backend/core/model_router.py`), appelée au
début de chaque endpoint metered **avant** tout travail LLM :

1. Utilisateurs anonymes, sans `user_id` DB ou **admins** : non mesurés, on
   passe.
2. Plafond anti-abus : somme des tokens du jour ≥ `daily_token_budget`
   (5 M tokens, même valeur sur toutes les offres) → `QuotaExceededError`.
   C'est un garde-fou, pas une limite commerciale.
3. Si les crédits sont activés : `get_credit_state` (ce qui ouvre/renouvelle
   le cycle au passage) et **solde ≤ 0 → refus** avec un message invitant à
   passer au forfait supérieur ou à attendre le renouvellement.

Il n'y a **volontairement pas de limite de nombre de requêtes par jour** :
l'utilisateur consomme ses crédits à son rythme jusqu'à épuisement.

Activation (`credits_enabled`) :

- automatique **ON** quand `llm_provider == "openrouter"` (facturation réelle
  par token) ;
- automatique OFF en dev (provider Afrikia/mock, coût infra forfaitaire) ;
- forçable dans les deux sens par la variable d'environnement
  `LEGAL_AI_CREDITS_ENABLED=true|false`.

Côté client, `GET /usage/me` renvoie `{tier, today, history(30j), credits:
{enabled, balance, monthly_credits, reset_at}}` — c'est ce qui alimente
l'affichage du solde et les jauges.

## 7. Dimensionnement des offres et marge

| Offre | Prix / 30 j | Crédits / 30 j | Coût si brûlés à 100 % |
|---|---|---|---|
| Gratuit | 0 XOF | 60 | 0,60 USD (coût d'acquisition) |
| Pro | 5 000 XOF | 500 | 5,00 USD |
| Cabinet | 15 000 XOF | 1 500 | 15,00 USD |

Vérification de la marge (Pro) : 5 000 XOF ≈ 8,30 USD ; après ~3 % de frais
d'agrégateur mobile money, net ≈ 8,05 USD ; brûlage complet = 5,00 USD de
coût modèle, soit ~62 % du net → **marge ≥ 30 % même dans le pire cas**
(utilisateur qui consomme 100 % de ses crédits sur les modèles les plus
chers). La plupart des usages réels brûlent une fraction des crédits, la marge
réelle est donc plus élevée.

Règle de dimensionnement à réutiliser :

```
crédits_mensuels ≤ (prix_net_après_frais_USD × (1 − marge_cible)) / 0.01
```

## 8. Checklist de portage vers un autre projet

1. **Comptage par modèle dans le client LLM** : cumuler `usage_totals` et
   `usage_by_model` à chaque appel (utiliser le champ `usage` du provider ;
   fallback estimation ~4 caractères/token). Si plusieurs clients/rôles
   existent, leur faire **partager** les mêmes dicts.
2. **Table de prix** : `(prix_entrée, prix_sortie)` USD/1M tokens par modèle,
   prix catalogue + frais du provider ; **défaut = modèle le plus cher** ;
   strip des préfixes de routage.
3. **Fonction de conversion** : `crédits = (t_in×p_in + t_out×p_out)/1e6/0.01`.
4. **Schéma** : colonnes `users.credits_balance` (NULL = pas ouvert),
   `users.credits_reset_at`, `usage.credits`.
5. **Cycle paresseux** : une fonction `get_credit_state` qui ouvre, renouvelle
   à +30 j, rétrograde les offres expirées, et **renvoie None en cas de panne
   (= ne pas bloquer)**.
6. **Débit atomique** : dans la même transaction que la ligne d'usage du jour,
   plancher à 0, `record_usage` ne lève jamais.
7. **Barrière pré-requête** : vérifier le solde avant le travail coûteux ;
   exempter admins et anonymes ; aucun quota de nombre de requêtes.
8. **Pattern endpoint** : snapshot avant → travail → `meter_request` après ;
   appliquer sur chaque endpoint metered (REST, streaming, endpoints métier).
9. **Offres** : allotments dans un catalogue central surchargeable par env
   (`LEGAL_AI_TIER_CATALOG_JSON` chez nous) ; prix dimensionnés avec la formule
   de marge ci-dessus ; webhook de paiement → `set_tier` ouvre le cycle.
10. **Exposition client** : un endpoint type `/usage/me` (solde, allotment,
    date de reset, historique) ; l'UI n'embarque aucune logique de calcul.
