
import json
import re
from collections import defaultdict

with open("data/maps.json", "r", encoding="utf-8") as file:
    database = json.load(file)

maps = database["maps"]

ids = defaultdict(list)
aliases = defaultdict(list)

for item in maps:
    ids[item["id"]].append(item["name"])

    for name in [item["name"], *item.get("aliases", [])]:
        normalized = re.sub(r"\s+", " ", name.upper()).strip()
        aliases[normalized].append(item["id"])

print("Всего карт:", len(maps))

print("\nДубликаты ID:")
for key, values in ids.items():
    if len(values) > 1:
        print(key, values)

print("\nКонфликтующие названия:")
for key, values in aliases.items():
    if len(set(values)) > 1:
        print(key, "->", values)

print("\nID с невидимыми символами:")
for item in maps:
    if any(ord(c) < 32 or ord(c) in (0x200B, 0x200C, 0x200D, 0xFEFF)
           for c in item["id"]):
        print(repr(item["id"]))

print("\nПроверка завершена.")
