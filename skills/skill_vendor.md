# skill_vendor.md — Vendor Command Reference

## Principe
Le vendor est retourné automatiquement dans chaque réponse API (`"vendor": "huawei"`).
Adapter les commandes en conséquence — ne jamais hardcoder une commande sans vérifier le vendor.

## Équivalences de commandes par fonction

| Fonction              | Huawei                                    | Cisco                          | H3C                                    |
|-----------------------|-------------------------------------------|--------------------------------|----------------------------------------|
| LLDP voisins          | display lldp neighbor brief               | show lldp neighbors            | display lldp neighbor-information      |
| Interface brief       | display interface brief                   | show interface brief           | display interface brief                |
| IP interface brief    | display ip interface brief                | show ip interface brief        | display ip interface brief             |
| Routing table         | display ip routing-table                  | show ip route                  | display ip routing-table               |
| Routing VRF           | display ip routing-table vpn-instance X   | show ip route vrf X            | display ip routing-table vpn-instance X|
| ARP table             | display arp all                           | show ip arp                    | display arp all                        |
| OSPF voisins          | display ospf peer                         | show ip ospf neighbor          | display ospf peer                      |
| OSPF routes           | display ospf routing                      | show ip route ospf             | display ospf routing                   |
| BGP EVPN              | display bgp evpn all routing-table        | show bgp l2vpn evpn            | display bgp l2vpn evpn                 |
| Config courante       | display current-configuration             | show running-config            | display current-configuration          |
| Logs                  | display logbuffer                         | show logging                   | display logbuffer                      |
| VXLAN tunnel          | display vxlan tunnel                      | show nve peers                 | display vxlan tunnel                   |
| VRRP                  | display vrrp verbose                      | show vrrp detail               | display vrrp verbose                   |
| BFD sessions          | display bfd session all                   | show bfd neighbors             | display bfd session                    |
| SRv6 policy           | display srv6-te policy status             | show segment-routing srv6 policy | display segment-routing ipv6 te policy |
| IPv6 routing          | display ipv6 routing-table                | show ipv6 route                | display ipv6 routing-table             |
| IPv6 voisins          | display ipv6 neighbors                    | show ipv6 neighbors            | display ipv6 neighbors                 |

## Interprétation des états d'interface

| État                         | Huawei                      | Cisco                          | Signification            |
|------------------------------|-----------------------------|--------------------------------|--------------------------|
| Port UP opérationnel         | UP / UP                     | up / up                        | Lien actif               |
| Port physiquement down       | DOWN / DOWN                 | down / down                    | Câble débranché           |
| Port désactivé admin         | *down / *down               | administratively down / down   | Shutdown configuré        |
| Loopback UP                  | UP / UP(s)                  | up / up (loopback)             | Interface logique active  |

## Parsing d'une sortie LLDP Huawei
```
LocalPort   Exp(s)  Age(s)  Neighbor-name        NeighborPort
GE1/0/1     120     100     Beta-Axis-01         GE0/0/1
GE1/0/2     120     100     Alpha-Center-02      GE2/0/0
```
→ Lien : GE1/0/1 ↔ Beta-Axis-01(GE0/0/1)
→ Lien : GE1/0/2 ↔ Alpha-Center-02(GE2/0/0)

## Parsing d'une routing table Huawei
```
Routing Table: Public
Destination/Mask  Proto  Pre Cost  NextHop       Interface
192.168.1.0/24    OSPF   10  2     10.0.12.2     GE1/0/1
10.0.0.0/8        Direct 0   0     10.0.0.1      GE1/0/0
0.0.0.0/0         Static 60  0     172.16.0.1    GE2/0/0
```
→ Pour 192.168.1.5 : next_hop = 10.0.12.2 (via OSPF, interface GE1/0/1)

## Parsing d'une routing table Cisco
```
Codes: C - connected, S - static, O - OSPF, B - BGP
O    192.168.1.0/24 [110/2] via 10.0.12.2, 00:01:23, GigabitEthernet0/1
C    10.0.0.0/24 is directly connected, GigabitEthernet0/0
S*   0.0.0.0/0 [1/0] via 172.16.0.1
```
→ Pour 192.168.1.5 : next_hop = 10.0.12.2 (OSPF, interface Gi0/1)

## Notes spécifiques

**Huawei** : les interfaces s'appellent GE (GigabitEthernet), XGE (10GE), 100GE.
Le signe `*` devant un état d'interface = administratively down.

**Cisco** : les interfaces s'appellent Gi (GigabitEthernet), Te (TenGigE), Fa (FastEthernet).
`administratively down` = interface shutdown.

**H3C** : nomenclature similaire à Huawei, output format très proche.
Quelques commandes ont des noms légèrement différents (ex: `display lldp neighbor-information`).
