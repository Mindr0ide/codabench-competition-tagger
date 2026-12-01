#!/usr/bin/env python3
"""Import predicted tags JSON into Codabench database.

Features:
- Strictly validates against existing tags in the database (never creates arbitrary tags).
- Pre-validates 100% of records in memory before modifying the database (All-or-Nothing safety).
- Executes updates inside a single atomic transaction using bulk competition lookup.

Usage:
    docker compose exec django python import_tags.py -i output/predicted_tags.json
"""

import argparse
import json
import os
import sys
import time

# Bootstrap Django
for p in ["/app/src", "src", "codabench/src"]:
    if os.path.exists(p) and p not in sys.path:
        sys.path.insert(0, p)

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "settings.base")

import django
django.setup()

from django.db import transaction
from competitions.models import Competition, Tag


def parse_args():
    parser = argparse.ArgumentParser(description="Import predicted tags into Codabench database.")
    parser.add_argument("-i", "--input", default="output/predicted_tags.json", help="Input predicted tags JSON.")
    parser.add_argument("--dry-run", action="store_true", help="Preview tags without writing to database.")
    parser.add_argument("--clear-existing", action="store_true", help="Clear existing tags on competitions before adding.")
    return parser.parse_args()


def extract_record_tags(rec: dict) -> list:
    """Extract list of (category_or_none, tag_name) pairs from a record's 'tags' dict (or legacy keys)."""
    tags_field = rec.get("tags")
    if isinstance(tags_field, dict):
        pairs = []
        for cat_name, val in tags_field.items():
            if isinstance(val, list):
                pairs.extend((cat_name, t) for t in val)
            elif isinstance(val, str):
                pairs.append((cat_name, val))
        return pairs
    pairs = []
    for key, cat in (("domains", "Machine Learning Domain"), ("fields", "Fields of Application"), ("conferences", "Conference")):
        for t in (rec.get(key) or []):
            pairs.append((cat, t))
    return pairs


def main():
    args = parse_args()

    print("=" * 60)
    print("      CODABENCH DB TAG IMPORTER (JSON -> POSTGRESQL)")
    print("=" * 60)
    print(f"[*] Input File : {args.input}")
    print(f"[*] Mode       : {'DRY-RUN (No DB write)' if args.dry_run else 'LIVE DATABASE WRITE'}")
    print(f"[*] Clear Old  : {'YES' if args.clear_existing else 'NO'}")
    print("=" * 60)

    if not os.path.exists(args.input):
        sys.exit(f"[ERROR] Input file not found: '{args.input}'")

    # 1. Load existing tags from database (strictly read-only, NO creation)
    all_db_tags = list(Tag.objects.select_related("category").all())
    if not all_db_tags:
        sys.exit("\n[ERROR] No tags found in database! Please initialize your database tags first.\n")
    tag_lookup_by_cat = {(t.category.name.strip().lower(), t.name.strip().lower()): t for t in all_db_tags}
    tag_lookup_by_name = {t.name.strip().lower(): t for t in all_db_tags}
    print(f"[✓] Database verified: {len(all_db_tags)} existing tags loaded from DB.")

    # 2. Load input JSON
    with open(args.input, "r", encoding="utf-8") as f:
        data = json.load(f)
    records = data.get("competitions", data) if isinstance(data, dict) else data

    if not isinstance(records, list):
        sys.exit("[ERROR] Input file must contain a JSON list of competition objects.")
    if not records:
        print("[*] No records to import.")
        return

    # 3. Pre-validate ALL tags across ALL records before touching the database
    validated_plan = []
    for rec in records:
        cid = rec.get("id")
        if not cid:
            continue
        raw_pairs = extract_record_tags(rec)
        comp_tags = []
        for cat_name, t in raw_pairs:
            cleaned = t.strip() if isinstance(t, str) else ""
            if not cleaned:
                continue
            cat_key = cat_name.strip().lower() if isinstance(cat_name, str) else ""
            tag_obj = tag_lookup_by_cat.get((cat_key, cleaned.lower())) or tag_lookup_by_name.get(cleaned.lower())
            if not tag_obj:
                sys.exit(
                    f"\n[ERROR] Tag '{cleaned}' (category '{cat_name}', comp #{cid} '{rec.get('title', '')}') does NOT exist in database!\n"
                    "Aborting import before any database modification.\n"
                )
            if tag_obj not in comp_tags:
                comp_tags.append(tag_obj)
        validated_plan.append((int(cid), comp_tags))

    print(f"[✓] Pre-flight check passed: all tags across {len(validated_plan)} records exist in DB.\n")

    # 4. Bulk fetch competitions and apply in a single atomic transaction
    t0 = time.time()
    comp_map = Competition.objects.in_bulk([cid for cid, _ in validated_plan])
    updated = 0
    tag_stats = {}

    with transaction.atomic():
        for i, (cid, comp_tags) in enumerate(validated_plan, 1):
            comp = comp_map.get(cid)
            if not comp:
                print(f"[{i:4d}/{len(validated_plan):4d}] Comp #{cid}: NOT FOUND in DB. Skipping.")
                continue

            if not args.dry_run:
                if args.clear_existing:
                    comp.tags.clear()
                if comp_tags:
                    comp.tags.add(*comp_tags)

            updated += 1
            for t in comp_tags:
                cat_stats = tag_stats.setdefault(t.category.name, {})
                cat_stats[t.name] = cat_stats.get(t.name, 0) + 1

            print(f"[{i:4d}/{len(validated_plan):4d}] Comp #{cid:<5} '{comp.title[:28]}..' -> {[t.name for t in comp_tags]}")

    elapsed = time.time() - t0
    print("\n" + "=" * 60)
    print(f"[✓] Finished importing tags for {updated}/{len(validated_plan)} competitions in {elapsed:.1f}s.")
    print("    " + ("(DRY-RUN mode active: database was NOT modified)" if args.dry_run else "(Database successfully updated)"))

    print("\n[*] Tags Populated by Category:")
    for cat_name, counts in tag_stats.items():
        print(f"\n  [{cat_name}]")
        for tag_name, count in sorted(counts.items(), key=lambda x: x[1], reverse=True):
            print(f"    - {tag_name:<25}: {count:4d} competitions")
    print("=" * 60)


if __name__ == "__main__":
    main()
