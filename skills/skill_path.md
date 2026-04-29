# skill_path.md — Path Query

## Objectif
Trouver le chemin de forwarding IP entre un device source et une adresse destination.
Répondre au format : `Node1->Node2->Node3` (une seule ligne, sans espaces).

## Données à collecter
1. `display ip routing-table` sur le source → next-hop vers la destination
2. `display arp` sur le source → résolution next-hop IP → device name
3. `display lldp neighbor brief` sur chaque nœud intermédiaire → confirmer les liens
4. Répéter jusqu'à atteindre le device qui possède l'IP destination

## Raisonnement attendu

```
STEP 1 — Extraire source et destination de la question
  source_device = device nommé dans la question
  destination_ip = adresse IP ou préfixe cible

STEP 2 — Lire la routing table du source
  Appliquer longest prefix match sur destination_ip :
    Trouver la route qui couvre destination_ip
    Extraire next_hop_ip (champ "via" ou dernière colonne IP)
  Si route directe (Direct/Connected) → destination est sur ce device → STOP

STEP 3 — Résoudre next_hop_ip → device_name
  Méthode 1 : ARP table → next_hop_ip → interface → LLDP → device
  Méthode 2 : Chercher dans les interfaces connues quel device a cette IP

STEP 4 — Répéter depuis le next device
  current = next_device
  Lire routing table de current → nouveau next_hop
  Répéter jusqu'à max 15 hops ou destination atteinte

STEP 5 — Vérifier les contraintes "passes through"
  Si la question impose "via NodeX" :
    Le chemin doit contenir NodeX
    Sinon chercher un chemin alternatif qui passe par NodeX

STEP 6 — Formatter
  path = [source, hop1, hop2, ..., destination]
  Retourner : "source->hop1->hop2->destination"
```

## Résoudre une routing table Huawei
```
Destination/Mask  Proto  Pre  Cost  Flags  NextHop    Interface
192.168.1.0/24    OSPF   10   2     D      10.0.0.2   GE1/0/1
0.0.0.0/0         Static 60   0     RD     172.16.0.1 GE1/0/2
```
→ Pour destination 192.168.1.5 : next_hop = 10.0.0.2 (route OSPF /24)

## Résoudre une routing table Cisco
```
O    192.168.1.0/24 [110/2] via 10.0.0.2, GigabitEthernet0/1
S*   0.0.0.0/0 [1/0] via 172.16.0.1
```
→ Même logique : "via X" = next_hop

## Format de réponse exact
```
Alpha-Center-01->Beta-Axis-01->Beta-Node-01
```

## Erreurs fréquentes à éviter
- Confondre next_hop IP et interface name
- Oublier la route par défaut (0.0.0.0/0) si pas de route spécifique
- Inclure des espaces autour de -> : jamais `A -> B`, toujours `A->B`
- Boucle de routage : si on revoit un device déjà visité → STOP et signaler
