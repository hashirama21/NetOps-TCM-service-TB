"""
trackb/tools/cli_client.py
---------------------------
Client HTTP pour le server.py Track B.

Endpoint unique : POST /api/agent/execute
Body : { device_name, command, question_number }
Réponse : { status, vendor, command_executed, result }

Points clés :
- Le vendor est retourné dans chaque réponse → découverte automatique
- HTTP 422 = erreur syntaxe commande (loggé, pas une exception)
- HTTP 404 = device inconnu (le device n'existe pas dans ce réseau)
- Retry sur timeout réseau uniquement (pas sur 422/404)
- Séquentiel par question (règle du challenge : pas de concurrence intra-question)
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import httpx

from knowledge.ip_commands import Vendor
from utils.logger import get_logger

log = get_logger(__name__)


#  Types 

@dataclass
class CLIResponse:
    """Réponse normalisée d'un appel CLI."""
    device_name:      str
    command:          str
    status:           str           # "success" | "execution_failed" | "error"
    vendor:           str           # "huawei" | "cisco" | "h3c"
    result:           str           # Sortie brute de la commande
    question_number:  int
    elapsed_ms:       int = 0

    @property
    def ok(self) -> bool:
        return self.status == "success"

    @property
    def is_syntax_error(self) -> bool:
        return self.status == "execution_failed"

    @property
    def is_device_not_found(self) -> bool:
        return self.status == "error" and "not found" in self.result.lower()

    @property
    def is_permission_error(self) -> bool:
        return "no permission" in self.result.lower() or "permission denied" in self.result.lower()

    def get_vendor(self) -> Vendor | None:
        try:
            return Vendor.from_str(self.vendor)
        except ValueError:
            return None

    @classmethod
    def error(cls, device: str, command: str, q_num: int, msg: str) -> "CLIResponse":
        return cls(
            device_name=device, command=command,
            status="error", vendor="unknown",
            result=msg, question_number=q_num,
        )


class CLIClient:
    """
    Client CLI séquentiel pour le server.py Track B.

    Usage :
        client = CLIClient(base_url="http://localhost:7860", token="Bearer xxx")
        resp = client.execute("Beta-Node-01", "display lldp neighbor brief", q_num=1)
        vendor = resp.get_vendor()   # Vendor.HUAWEI
        output = resp.result         # Sortie CLI brute
    """

    def __init__(
        self,
        base_url:        str = "http://localhost:7860",
        token:           str = "",
        timeout:         float = 30.0,
        max_retries:     int   = 2,
        retry_delay:     float = 2.0,
    ):
        self._url         = base_url.rstrip("/") + "/api/agent/execute"
        self._token       = token
        self._timeout     = timeout
        self._max_retries = max_retries
        self._retry_delay = retry_delay

        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = token if token.startswith("Bearer") else f"Bearer {token}"

        self._http = httpx.Client(
            headers=headers,
            timeout=timeout,
            trust_env=False,    # Désactiver les proxies (règle OpenClaw)
        )

    def execute(
        self,
        device_name:     str,
        command:         str,
        question_number: int,
    ) -> CLIResponse:
        """
        Exécute une commande CLI sur un device.

        Retourne toujours un CLIResponse — jamais d'exception propagée.
        Les erreurs (404, 422, timeout) sont encodées dans le status.
        """
        payload = {
            "device_name":     device_name,
            "command":         command.strip(),
            "question_number": question_number,
        }

        t0 = time.time()

        for attempt in range(1, self._max_retries + 1):
            try:
                resp = self._http.post(self._url, json=payload)
                elapsed = int((time.time() - t0) * 1000)

                # 404 : device inconnu
                if resp.status_code == 404:
                    data = resp.json()
                    return CLIResponse(
                        device_name=device_name, command=command,
                        status="error", vendor="unknown",
                        result=data.get("error", "Device not found"),
                        question_number=question_number,
                        elapsed_ms=elapsed,
                    )

                data = resp.json()

                # 422 : erreur syntaxe commande — pas un retry
                if resp.status_code == 422:
                    return CLIResponse(
                        device_name=device_name, command=command,
                        status="execution_failed",
                        vendor=data.get("vendor", "unknown"),
                        result=data.get("result", "Syntax error"),
                        question_number=question_number,
                        elapsed_ms=elapsed,
                    )

                # 200 : succès
                if resp.status_code == 200:
                    return CLIResponse(
                        device_name=device_name, command=command,
                        status=data.get("status", "success"),
                        vendor=data.get("vendor", "unknown"),
                        result=data.get("result", ""),
                        question_number=question_number,
                        elapsed_ms=elapsed,
                    )

                # Autre code HTTP
                return CLIResponse.error(
                    device_name, command, question_number,
                    f"HTTP {resp.status_code}: {resp.text[:200]}",
                )

            except httpx.TimeoutException:
                log.warning(
                    "CLI timeout on %s (attempt %d/%d)",
                    device_name, attempt, self._max_retries,
                )
                if attempt < self._max_retries:
                    time.sleep(self._retry_delay)
                    continue
                return CLIResponse.error(
                    device_name, command, question_number,
                    f"Timeout after {self._timeout}s (attempt {attempt})",
                )
            except httpx.RequestError as e:
                log.warning(
                    "CLI request error on %s: %s (attempt %d/%d)",
                    device_name, e, attempt, self._max_retries,
                )
                if attempt < self._max_retries:
                    time.sleep(self._retry_delay)
                    continue
                return CLIResponse.error(
                    device_name, command, question_number, str(e),
                )
            except Exception as e:
                log.error(
                    "CLI unexpected error on %s: %s",
                    device_name, e,
                )
                return CLIResponse.error(
                    device_name, command, question_number,
                    f"Unexpected error: {e}",
                )

        return CLIResponse.error(
            device_name, command, question_number, "Max retries exceeded",
        )

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "CLIClient":
        return self

    def __exit__(self, *_) -> None:
        self.close()
