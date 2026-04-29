# skill_fault.md — Fault Localization

## Objectif
Identifier précisément la ou les pannes réseau qui empêchent la connectivité.
Répondre au format : `node;port-or-destination;fault-reason` (une ligne par panne).

## Fault reasons valides — utiliser EXACTEMENT ces chaînes

### Routing faults (node;destination-IP;fault-reason)
```
blackhole route
missing static route
static route error
ARP configuration error
routing loop
BGP configuration error
OSPF configuration error
loopback IP configuration conflict
VXLAN configuration error
L3VPN configuration error
L2VPN configuration error
IS-IS configuration error
SRV6-Policy tunnel planning error
```

### Port faults (node;port;fault-reason)
```
shutdown
interface IP error
traffic congestion on port bandwidth
MAC address configuration error
VPN configuration missing
OSPF configuration error
MTU value configuration error
```

## Données à collecter
1. `display interface brief` → ports DOWN/admin-down
2. `display ip routing-table` → routes manquantes ou incorrectes
3. `display ospf peer` → voisins OSPF manquants
4. `display current-configuration` → erreurs de config IP, MTU, VPN
5. `display logbuffer` → messages d'erreur récents

## Raisonnement par type de panne

### Port fault — shutdown
```
Indice : interface brief montre "admin-down" ou "administratively down"
Vérifier : la question mentionne ce port comme chemin requis
Format : "Beta-Axis-01;GE1/0/1;shutdown"
```

### Routing fault — missing static route
```
Indice : routing table ne contient pas de route vers destination_ip
         et pas de route par défaut (0.0.0.0/0)
Vérifier : traceroute s'arrête sur ce nœud
Format : "Beta-Node-01;192.168.1.0/24;missing static route"
```

### Routing fault — static route error
```
Indice : route statique existe mais pointe vers un next-hop inexistant/injoignable
Vérifier : next-hop IP n'est dans aucune ARP table ni interface
Format : "Beta-Node-01;192.168.1.0/24;static route error"
```

### Routing fault — OSPF configuration error
```
Indice : display ospf peer → voisin attendu absent
         ou config OSPF manquante sur une interface
Vérifier : les deux devices ont-ils le même process-id et area-id ?
Format : "Beta-Axis-01;10.0.0.2;OSPF configuration error"
```

### Port fault — interface IP error
```
Indice : IP configurée sur l'interface ne correspond pas au réseau attendu
         Exemple : 192.168.1.2/24 sur une liaison /30
Vérifier : config de l'interface vs IP du voisin
Format : "Beta-Node-01;GE1/0/1;interface IP error"
```

### Routing fault — blackhole route
```
Indice : route existe mais interface de sortie = NULL0 ou blackhole
Vérifier : display ip routing-table → "Null0" dans interface
Format : "Beta-Node-01;192.168.1.0/24;blackhole route"
```

### Routing fault — ARP configuration error
```
Indice : ARP statique incorrect ou manquant pour un next-hop
         Voisin joignable L2 mais pas L3
Vérifier : display arp → pas d'entrée pour le next-hop attendu
Format : "Beta-Axis-01;10.0.0.1;ARP configuration error"
```

## Stratégie d'investigation

```
1. Lire interface brief → identifier les ports DOWN/admin-down
   Si port DOWN et sur le chemin critique → PortFault(shutdown)

2. Lire routing table sur le device source
   Si route manquante vers destination → RoutingFault(missing_static_route)
   Si route existe mais next-hop inaccessible → RoutingFault(static_route_error)

3. Suivre le chemin hop par hop
   Sur chaque hop, vérifier la routing table
   S'arrêter quand la continuité est rompue → c'est là la panne

4. Lire la config si la routing table semble correcte
   Chercher des erreurs IP, MTU, VPN, OSPF
```

## Format de réponse exact
```
Beta-Node-01;192.168.1.0/24;missing static route
Beta-Axis-01;GE1/0/1;shutdown
```

## Règles importantes
- Une ligne = une panne. Ne PAS grouper plusieurs pannes sur une ligne.
- Utiliser EXACTEMENT les chaînes de fault-reason listées ci-dessus.
- Ne PAS inventer de fault-reason non listée.
- Ne PAS inclure d'explication ou de contexte — seulement les lignes de panne.
- Si plusieurs pannes détectées → une ligne par panne.
