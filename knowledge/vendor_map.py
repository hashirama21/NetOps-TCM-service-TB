"""
knowledge/vendor_map.py
------------------------
Source unique de mapping device → vendor pour l'agent.

Note : server.py maintient sa propre copie (DEVICE_VENDOR_MAP) car le
serveur ne peut pas importer de modules Python externes. Toute mise a
jour de la topologie doit etre repliquee dans les deux fichiers.
"""

from __future__ import annotations

DEVICE_VENDOR_MAP: dict[str, str] = {

    "Janus-Prime-01": "huawei",
    "Janus-Prime-02": "huawei",
    "Aegis-Prime-01": "huawei",
    "Aegis-Prime-02": "huawei",
    "Demeter-Prime-01": "huawei",
    "Demeter-Prime-02": "huawei",
    "Atlas-Prime-01": "huawei",
    "Atlas-Prime-02": "huawei",
    "Hermes-Prime-01": "huawei",
    "Hermes-Prime-02": "huawei",
    "Eon-Node-01": "huawei",
    "Gaia-Node-01": "huawei",
    "Aegis-Node-01": "huawei",
    "Janus-Node-01": "huawei",
    "Janus-Node-02": "huawei",
    "Atlas-Node-01": "huawei",
    "Atlas-Node-02": "huawei",
    "Demeter-Node-01": "huawei",
    "Demeter-Node-02": "huawei",
    "Hermes-Node-02": "huawei",
    "Hermes-Node-01": "huawei",
    "PX1": "huawei",

    "Alpha-Center-01": "huawei",
    "Alpha-Center-02": "huawei",
    "Beta-Portal-01": "huawei",
    "Beta-Portal-02": "huawei",
    "Beta-Aegis-01": "huawei",
    "Beta-Aegis-02": "huawei",
    "Beta-Axis-01": "huawei",
    "Beta-Axis-02": "huawei",
    "Beta-Node-01": "huawei",
    "Beta-Node-02": "huawei",
    "Beta-Node-03": "huawei",
    "Beta-Node-04": "huawei",
    "Gamma-Portal-01": "huawei",
    "Gamma-Portal-02": "huawei",
    "Gamma-Aegis-01": "huawei",
    "Gamma-Aegis-02": "huawei",
    "Gamma-Axis-01": "huawei",
    "Gamma-Axis-02": "huawei",
    "Gamma-Node-01": "huawei",
    "Gamma-Node-02": "huawei",
    "Gamma-Node-03": "huawei",
    "Gamma-Node-04": "huawei",
    "Delta-Portal-01": "huawei",
    "Delta-Portal-02": "huawei",
    "Delta-Aegis-01": "huawei",
    "Delta-Aegis-02": "huawei",
    "Delta-Axis-01": "huawei",
    "Delta-Axis-02": "huawei",
    "Delta-Node-01": "huawei",
    "Delta-Node-02": "huawei",
    "Delta-Node-03": "huawei",
    "Delta-Node-04": "huawei",

    "PSS": "cisco",
}
