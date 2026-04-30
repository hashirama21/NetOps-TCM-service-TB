#!/usr/bin/env python
# -*-coding:utf-8 -*-


from typing import Optional, Dict, Any, List
import json
import re
from datetime import datetime, timezone


def normalize_time(ts: str) -> datetime:
    from dateutil import parser as dateutil_parser
    dt = dateutil_parser.parse(ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt


def extract_answer(response: str) -> str:
    try:
        matches = re.findall(r'\\boxed\{((?:[^{}]|\{[^{}]*\})*)\}', response)
        if matches:
            pred = matches[-1].strip()
            pred = re.sub(r"\n\s*", "", pred).lstrip(":").rstrip("./")
            pred = re.sub(r"[{}]", "", pred)
            return pred
        return ""
    except Exception:
        return ""


def extract_answer_all(response: str) -> str:
    try:
        matches = re.findall(r'\\boxed\{((?:[^{}]|\{[^{}]*\})*)\}', response)
        if matches:
            pred = matches[-1].strip()
            pred = re.sub(r"[{}]", "", pred)
            return pred
        return ""
    except Exception:
        return ""


def compute_score(gt: str, answer: str, decision: str = "hard") -> bool:
    if '|' in gt:
        gts = gt.split("|")
        return any(compute_score(g, answer, decision) for g in gts)
    try:
        if decision == "soft":
            match = re.search(r'\d+', gt)
            gt_int = int(match.group()) if match else None
            match = re.search(r'\d+', answer)
            answer_int = int(match.group()) if match else None
            return gt_int == answer_int
        else:
            return gt.lower() == answer.lower()
    except Exception:
        return False
