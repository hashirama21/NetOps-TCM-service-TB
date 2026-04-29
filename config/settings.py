"""
config/settings.py
------------------
Configuration centrale du projet.

Pattern : Pydantic BaseSettings
- Lecture depuis variables d'environnement (.env)
- Valeurs par défaut cohérentes avec server.py fourni
- Un seul objet `settings` importé partout (singleton)
"""

from pathlib import Path
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


ROOT_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """
    Toutes les valeurs configurables du projet.
    Priorité : variables d'env > .env > valeurs par défaut.
    """

    model_config = SettingsConfigDict(
        env_file=ROOT_DIR / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── Server télécom (server.py) ──
    server_url: str = Field(
        default="http://localhost:7860",
        description="URL du Agent Tool Server (server.py)",
    )
    server_timeout: float = Field(
        default=15.0,
        description="Timeout HTTP par appel outil (secondes)",
    )
    server_max_retries: int = Field(
        default=1,
        description="Nombre de retries sur erreur réseau (1 = 2 tentatives total)",
    )
    api_key: str = Field(
        default="dummy",
        description="Clé d'auth pour le Tool Server (header Authorization)",
    )

    llm_base_url: str = Field(
        default="http://localhost:8000/v1",
        description="URL de l'API LLM compatible OpenAI (vLLM local)",
    )
    llm_model: str = Field(
        default="qwen/qwen3.5-35b-a3b",
        description="Nom du modèle — doit rester Qwen3.5-35B-A3B",
    )
    llm_max_tokens: int = Field(
        default=2048,
        description="Tokens max pour la réponse LLM",
    )
    llm_temperature: float = Field(
        default=0.1,
        description="Température LLM — faible pour réponses déterministes",
    )
    llm_timeout: float = Field(
        default=120.0,
        description="Timeout LLM en secondes",
    )

    #  Pipeline — budget temps (Phase 3)
    question_budget_seconds: float = Field(
        default=240.0,
        description="Budget temps max par question (objectif < 5 min = 300s)",
    )
    tool_burst_timeout: float = Field(
        default=45.0,
        description="Timeout global pour le burst async d'outils",
    )
    max_tool_calls: int = Field(
        default=8,
        description="Nombre max d'appels outils par question",
    )

    #  Gate de confiance
    confidence_threshold: float = Field(
        default=0.75,
        description="Seuil : confiance >= seuil → mode LLM GUIDED, sinon mode FULL",
    )

    #  Données 
    data_dir: Path = Field(
        default=ROOT_DIR / "data" / "Phase_1",
        description="Répertoire des données de la phase courante",
    )
    data_split: str = Field(
        default="test",
        description="Fichier à utiliser : 'test' ou 'train'",
    )
    results_dir: Path = Field(
        default=ROOT_DIR / "results",
        description="Répertoire de sortie pour result.csv et traces",
    )
    fault_rules_path: Path = Field(
        default=ROOT_DIR / "config" / "fault_rules.yaml",
        description="Chemin vers le fichier de règles KPI YAML",
    )

    #  Logging 
    log_level: str = Field(
        default="INFO",
        description="Niveau de log : DEBUG | INFO | WARNING | ERROR",
    )
    log_json: bool = Field(
        default=True,
        description="True = logs JSON structurés, False = texte lisible",
    )

    #  Reproductibilité
    seed: int = Field(
        default=42,
        description="Seed globale pour la reproductibilité",
    )

    #  Helpers 

    @property
    def test_json_path(self) -> Path:
        return self.data_dir / f"{self.data_split}.json"

    @property
    def train_json_path(self) -> Path:
        return self.data_dir / "train.json"

    @property
    def result_csv_path(self) -> Path:
        return self.results_dir / "result.csv"

    @property
    def traces_dir(self) -> Path:
        return self.results_dir / "traces"

settings = Settings()
