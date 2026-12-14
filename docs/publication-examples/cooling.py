"""Synthetic cooling curve with a known half-time."""
import csv
import json

import numpy as np
from more_itertools import pairwise

with open("inputs.json", encoding="utf-8") as params:
    half_time = json.load(params)["half_time"]
with open("times.csv", encoding="utf-8") as data:
    minutes = np.array([int(row["minute"]) for row in csv.DictReader(data)])
if any(a >= b for a, b in pairwise(minutes)):
    raise ValueError("Expected increasing sampling times")
temperatures = 20 + 64 * np.exp2(-minutes / half_time)
with open("result.csv", "w", encoding="utf-8", newline="") as result:
    result.write("minute,temperature\n")
    for minute, value in zip(minutes, temperatures):
        result.write(f"{minute},{value:.8f}\n")
