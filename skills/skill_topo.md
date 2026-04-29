# skill_topo.md — Topology Reconstruction

## Objectif
Reconstruire les liens physiques d'un nœud réseau depuis ses voisins LLDP.
Répondre au format : `LocalNode(port)->RemoteNode(port)` (une ligne par lien, trié).

## Données à collecter
1. `display lldp neighbor brief` sur le nœud cible → voisins directs + ports
2. `display interface brief` sur le nœud cible → état UP/DOWN de chaque port
3. `display lldp neighbor brief` sur chaque voisin → validation croisée du lien

## Raisonnement attendu

```
STEP 1 — Identifier le nœud cible depuis la question
  La question mentionne explicitement le device à reconstruire.
  Ex: "restore the links of Beta-Node-01"

STEP 2 — Collecter les voisins LLDP du nœud cible
  Pour chaque ligne du résultat LLDP :
    local_port = colonne 1 (ex: GE1/0/1)
    remote_device = colonne avant-dernière
    remote_port = dernière colonne
  → Construire : local_port → (remote_device, remote_port)

STEP 3 — Filtrer sur les interfaces UP
  Croiser avec `display interface brief` :
    si local_port est DOWN ou admin-down → exclure ce lien
    si local_port est UP → inclure

STEP 4 — Validation croisée (optionnel)
  Interroger remote_device avec LLDP :
    Si remote_device voit local_device sur remote_port → lien confirmé
    Si non → lien douteux mais garder (LLDP peut être asymétrique)

STEP 5 — Formatter
  Pour chaque lien confirmé :
    "LocalNode(local_port)->RemoteNode(remote_port)"
  Trier lexicographiquement.
  Ne PAS inclure de lien si le port local est admin-down.
```

## Format de réponse exact
```
Beta-Node-01(GE1/0/1)->Beta-Axis-01(GE0/0/2)
Beta-Node-01(GE1/0/2)->Alpha-Center-02(GE2/0/0)
Beta-Node-01(GE1/0/3)->Beta-Portal-01(GE1/0/4)
```

## Erreurs fréquentes à éviter
- Inverser src et dst : toujours `LocalNode(local_port)->RemoteNode(remote_port)`
- Inclure les ports DOWN : vérifier `interface brief` avant d'inclure
- Oublier le format parenthèses : `Node(port)` pas `Node:port` ni `Node/port`
- Ne PAS inclure des liens vers des devices non confirmés par LLDP
