#!/usr/bin/env python3
"""Export Codabench competitions and active DB taxonomy to JSON for auto-tagging.

Usage:
    docker compose exec django python export.py -o output/competitions_to_tag.json
"""

import argparse
import json
import os
import sys

# Bootstrap Django
for p in ["/app/src", "src", "codabench/src"]:
    if os.path.exists(p) and p not in sys.path:
        sys.path.insert(0, p)

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "settings.base")

import django
django.setup()

from rest_framework import serializers
from competitions.models import Competition, Page, TagCategory


class PageSerializer(serializers.ModelSerializer):
    class Meta:
        model = Page
        fields = ("title", "content")


class CompetitionExportSerializer(serializers.ModelSerializer):
    pages = PageSerializer(many=True, read_only=True)
    current_tags = serializers.SerializerMethodField()

    class Meta:
        model = Competition
        fields = ("id", "title", "description", "published", "pages", "current_tags")

    def get_current_tags(self, obj):
        return [t.name for t in obj.tags.all()]


def parse_args():
    parser = argparse.ArgumentParser(description="Export Codabench competitions and taxonomy for tagging.")
    parser.add_argument("-a", "--all", action="store_true", help="Export all competitions (default: untagged only).")
    parser.add_argument(
        "--visibility",
        choices=("all", "public", "private"),
        default="all",
        help="Filter competitions by visibility: all (default), public, or private.",
    )
    parser.add_argument("-l", "--limit", type=int, default=None, help="Max competitions to export.")
    parser.add_argument("-o", "--output", default="output/competitions_to_tag.json", help="Output JSON path.")
    return parser.parse_args()


def main():
    args = parse_args()
    print("=" * 60)
    print("   CODABENCH COMPETITION EXPORTER (DRF -> JSON)")
    print("=" * 60)

    qs = Competition.objects.all().prefetch_related("tags", "pages").order_by("-created_when")
    if args.visibility == "public":
        qs = qs.filter(published=True)
    elif args.visibility == "private":
        qs = qs.filter(published=False)
    if not args.all:
        qs = qs.filter(tags__isnull=True).distinct()
    if args.limit:
        qs = qs[:args.limit]

    comps = list(qs)
    print(f"[*] Found {len(comps)} competitions to export.")
    if not comps:
        return

    db_taxonomy = {
        cat.name: [t.name for t in cat.tags.all()]
        for cat in TagCategory.objects.prefetch_related("tags").all()
        if cat.tags.exists()
    }

    payload = {
        "taxonomy": db_taxonomy,
        "competitions": CompetitionExportSerializer(comps, many=True).data,
    }

    out_dir = os.path.dirname(os.path.abspath(args.output))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
        try:
            os.chmod(out_dir, 0o777)
        except Exception:
            pass

    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)

    try:
        os.chmod(args.output, 0o666)
    except Exception:
        pass

    print(f"[✓] Exported {len(comps)} competitions (and {len(db_taxonomy)} taxonomy categories) to {args.output}")


if __name__ == "__main__":
    main()
