"""
utils/__init__.py
-----------------
Exporte les fonctions utilitaires requises par server.py (hackathon, non modifiable).
server.py fait : from utils import get_fields_at_time, df_first_or_none, ...
"""
from utils.utils import (
    extract_answer,
    extract_answer_all,
    compute_score,
    normalize_time,
)


def get_fields_at_time(df, user_input_time, fields):
    """Track A utility — requires pandas. Raises ImportError if pandas not installed."""
    import pandas as pd
    from dateutil import parser as dateutil_parser
    from datetime import timezone
    target_time = normalize_time(user_input_time)
    tmp = df.copy()
    tmp["NormalizedTime"] = tmp["Timestamp"].apply(
        lambda ts: normalize_time(ts)
    )
    return tmp.loc[tmp["NormalizedTime"] == target_time, fields]


def get_fields_before_time(df, user_input_time, fields):
    """Track A utility — requires pandas."""
    import pandas as pd
    target_time = normalize_time(user_input_time)
    tmp = df.copy()
    tmp["NormalizedTime"] = tmp["Timestamp"].apply(
        lambda ts: normalize_time(ts)
    )
    return tmp.loc[tmp["NormalizedTime"] <= target_time, fields]


def df_first_or_none(df):
    """Track A utility — returns first row of DataFrame as dict."""
    if df is None or (hasattr(df, 'empty') and df.empty):
        return None
    return df.iloc[0].to_dict()


def df_all_or_none(df):
    """Track A utility — returns DataFrame as CSV string."""
    if df is None or (hasattr(df, 'empty') and df.empty):
        return None
    return df.to_csv(index=False, sep='|')


def _env_bool(name, default=False):
    """Read boolean from environment variable."""
    import os
    v = os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() in {"1", "true", "yes", "y", "on"}


def load_scenarios(config, default_scenario="random", split="test"):
    """Track A scenario loader — requires pandas and datasets."""
    import json
    with open(f"./{config}/{split}.json", "r", encoding="utf-8") as f:
        raw_scenarios = json.load(f)
    if not raw_scenarios:
        raise RuntimeError(f"No scenarios loaded. Check ./{config}/{split}.json")
    if default_scenario == "random":
        import random
        return raw_scenarios, random.choice(raw_scenarios).get("scenario_id", "")
    return raw_scenarios, raw_scenarios[0].get("scenario_id", "")


__all__ = [
    "get_fields_at_time",
    "get_fields_before_time",
    "df_all_or_none",
    "df_first_or_none",
    "_env_bool",
    "load_scenarios",
    "extract_answer",
    "extract_answer_all",
    "compute_score",
    "normalize_time",
]
