#!/usr/bin/env python3
"""Predict Codabench competition tags with Ollama and Regex.

Features:
- Connects to Ollama (auto-starts local server if not running).
- Dynamic taxonomy & custom tag definitions via taxonomy.json (or DB export).
- Structured JSON Schema with reasoning step for high precision.
- Progressively writes to output JSON (resumes automatically if interrupted).
"""

import argparse
import csv
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, List, Tuple
from urllib.parse import urlparse
from ollama import Client

from taxonomy import build_prompt_and_schema, extract_regex_tags, load_taxonomy


def parse_args():
    parser = argparse.ArgumentParser(
        description="Predict Codabench competition tags with Ollama and Regex.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("-i", "--input", default="output/competitions_to_tag.json", help="Input JSON file of competitions.")
    parser.add_argument("-o", "--output", default="output/predicted_tags.json", help="Output JSON file path.")
    parser.add_argument("--taxonomy", default=None, help="Optional path to a custom taxonomy.json file.")
    parser.add_argument("--output-csv", default=None, help="Optional CSV output file path.")
    parser.add_argument("--ollama-url", default=os.environ.get("OLLAMA_URL", "http://localhost:11434"), help="Ollama server URL.")
    parser.add_argument("-m", "--model", default=os.environ.get("QWEN_MODEL", "qwen2.5:14b"), help="Installed Ollama model name.")
    parser.add_argument("-w", "--workers", type=int, default=2, help="Concurrent worker threads.")
    parser.add_argument("-l", "--limit", type=int, default=None, help="Limit total competitions to process.")
    parser.add_argument("--think", action="store_true", help="Enable native thinking mode for reasoning models (e.g. qwen3, deepseek-r1).")
    parser.add_argument("--num-predict", type=int, default=512, help="Maximum tokens to generate per competition (e.g. raise to 2048 when using --think).")
    return parser.parse_args()


def start_ollama_if_needed(host: str) -> Client:
    """Connect to Ollama, or automatically launch 'ollama serve' locally if unreachable."""
    if "://" not in host:
        host = f"http://{host}"
    host = host.rstrip("/")
    client = Client(host=host, timeout=30.0)

    try:
        client.list()
        print(f"[✓] Ollama is available at {host}")
        return client
    except Exception:
        pass

    parsed = urlparse(host)
    hostname = parsed.hostname or "127.0.0.1"
    port = parsed.port or 11434

    if hostname not in {"localhost", "127.0.0.1", "::1"}:
        sys.exit(f"[ERROR] Cannot connect to remote Ollama server at {host}.")

    executable = shutil.which("ollama") or "ollama"
    env = os.environ.copy()
    env["OLLAMA_HOST"] = f"{hostname}:{port}"

    print(f"[*] Starting local Ollama server on {hostname}:{port}...")
    subprocess.Popen([executable, "serve"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    for _ in range(15):
        time.sleep(1)
        try:
            client.list()
            print(f"[✓] Ollama is ready at {host}")
            return client
        except Exception:
            pass

    sys.exit(f"[ERROR] Ollama server failed to start at {host}. Please run 'ollama serve' manually.")


def load_input_file(path: str) -> Tuple[List[Dict], Dict[str, List[str]]]:
    if not os.path.exists(path):
        sys.exit(f"[ERROR] Input file not found: {path}")

    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)

    if isinstance(data, dict):
        records = data.get("competitions", [])
        db_taxonomy = data.get("taxonomy", {})
    else:
        records = data
        db_taxonomy = {}

    if not isinstance(records, list):
        sys.exit("[ERROR] Input file must contain a JSON list of competition objects.")
    return records, db_taxonomy


def build_competition_text(record: Dict, max_chars: int = 2500) -> str:
    title = str(record.get("title") or "").strip()
    desc = str(record.get("description") or "").strip()

    body = [desc] if desc else []
    pages = record.get("pages", record.get("pages_text", []))
    if isinstance(pages, list):
        for p in pages:
            if isinstance(p, dict):
                p_title = str(p.get("title") or "").lower()
                p_content = str(p.get("content") or "").strip()
                if p_content and any(k in p_title for k in ["overview", "desc", "task", "data", "eval", "rule"]):
                    body.append(f"[{p.get('title', 'Page')}]: {p_content[:600]}")
    elif isinstance(pages, str) and pages.strip():
        body.append(pages.strip()[:1000])

    text = f"Competition Title: {title}\n\nDescription:\n" + "\n\n".join(body)
    return text[:max_chars]


_thread_clients = threading.local()


def get_client(host: str) -> Client:
    if not getattr(_thread_clients, "client", None):
        _thread_clients.client = Client(host=host, timeout=120.0)
    return _thread_clients.client


def query_llm(
    host: str,
    model: str,
    text: str,
    system_prompt: str,
    output_schema: Dict,
    llm_categories: List[str],
    taxonomy: Dict,
    think: bool = False,
    num_predict: int = 512,
) -> Dict[str, List[str]]:
    use_think_param = True

    for attempt in range(3):
        try:
            client = get_client(host)
            chat_kwargs = {"think": think} if use_think_param else {}
            resp = client.chat(
                model=model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": f"Classify this competition:\n\n{text}"},
                ],
                format=output_schema,
                options={"temperature": 0.0, "num_predict": num_predict},
                **chat_kwargs,
            )
            data = json.loads(resp.message.content)
            result = {}
            for cat in llm_categories:
                allowed = set(taxonomy[cat]["tags"].keys())
                predicted = [t for t in data.get(cat, []) if t in allowed]
                if len(predicted) > 1 and "Other" in predicted:
                    predicted.remove("Other")
                fallback = ["Other"] if "Other" in allowed else [next(iter(allowed))]
                result[cat] = predicted or fallback
            return result
        except Exception as exc:
            if use_think_param and "think" in str(exc).lower():
                use_think_param = False
                continue
            print(f"[!] LLM attempt {attempt + 1}/3 failed: {exc}", flush=True)
            _thread_clients.client = None
            time.sleep(1 + attempt)

    print("[!] All 3 LLM attempts failed — falling back to ['Other'].", flush=True)
    result = {}
    for cat in llm_categories:
        allowed = set(taxonomy[cat]["tags"].keys())
        result[cat] = ["Other"] if "Other" in allowed else []
    return result


def save_progress(results: List[Dict], categories: List[str], output_json: str, output_csv: str = None):
    """Write results to output file atomically."""
    out_dir = os.path.dirname(os.path.abspath(output_json))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)

    tmp_json = f"{output_json}.tmp"
    with open(tmp_json, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)
    os.replace(tmp_json, output_json)

    if output_csv:
        csv_dir = os.path.dirname(os.path.abspath(output_csv))
        if csv_dir:
            os.makedirs(csv_dir, exist_ok=True)
        tmp_csv = f"{output_csv}.tmp"
        with open(tmp_csv, "w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f, delimiter=";")
            writer.writerow(["id", "title", "published"] + categories)
            for r in results:
                tags_map = r.get("tags", {})
                row = [r["id"], r["title"], r["published"]] + [" | ".join(tags_map.get(c, [])) for c in categories]
                writer.writerow(row)
        os.replace(tmp_csv, output_csv)


def main():
    args = parse_args()

    print("=" * 70)
    print("      CODABENCH COMPETITION AUTO-TAGGER")
    print("=" * 70)
    print(f"[*] Input File   : {args.input}")
    print(f"[*] Output JSON  : {args.output}")
    print(f"[*] Ollama Host  : {args.ollama_url}")
    print(f"[*] Model        : {args.model}")
    print(f"[*] Workers      : {args.workers}")
    print("=" * 70)

    # 1. Connect or start Ollama
    client = start_ollama_if_needed(args.ollama_url)

    # 2. Check model availability
    installed = [m.get("model", m.get("name", "")) for m in client.list().get("models", [])]
    if not any(args.model.lower() in m.lower() for m in installed):
        sys.exit(f"\n[ERROR] Model '{args.model}' not found in Ollama at {args.ollama_url}.\nInstalled models: {installed}\nRun: ollama pull {args.model}\n")
    print(f"[✓] Model '{args.model}' is ready.")

    # 3. Load input competitions and build dynamic taxonomy
    all_records, db_taxonomy = load_input_file(args.input)
    taxonomy = load_taxonomy(args.taxonomy, db_taxonomy)
    system_prompt, output_schema, llm_categories = build_prompt_and_schema(taxonomy)
    all_categories = list(taxonomy.keys())
    print(f"[*] Active taxonomy categories: {all_categories}")

    if args.limit:
        all_records = all_records[:args.limit]
    total_comps = len(all_records)
    print(f"[*] Loaded {total_comps} competitions.")

    # 4. Resume progress if output exists
    results: List[Dict] = []
    done_ids = set()
    if os.path.exists(args.output):
        try:
            with open(args.output, "r", encoding="utf-8") as f:
                existing = json.load(f)
                if isinstance(existing, list):
                    results = existing
                    done_ids = {str(r.get("id")) for r in results}
                    print(f"[*] Resuming: found {len(done_ids)} already processed competitions.")
        except Exception:
            pass

    to_process = [r for r in all_records if str(r.get("id")) not in done_ids]
    print(f"[*] Remaining to process: {len(to_process)} / {total_comps}\n")

    if not to_process:
        print("[✓] All competitions already processed!")
        return

    # 5. Process concurrently
    lock = threading.Lock()
    done_count = len(results)
    t0 = time.time()

    def _worker(rec: Dict):
        cid = rec.get("id", "")
        title = str(rec.get("title") or "")
        published = rec.get("published", True)

        llm_tags = query_llm(
            args.ollama_url,
            args.model,
            build_competition_text(rec),
            system_prompt,
            output_schema,
            llm_categories,
            taxonomy,
            think=args.think,
            num_predict=args.num_predict,
        )
        regex_tags = extract_regex_tags(title, taxonomy)

        combined_tags = {**llm_tags, **regex_tags}
        return {
            "id": cid,
            "title": title,
            "published": published,
            "tags": combined_tags,
        }

    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = {executor.submit(_worker, r): r for r in to_process}
        for fut in as_completed(futures):
            res = fut.result()
            with lock:
                results.append(res)
                done_count += 1
                save_progress(results, all_categories, args.output, args.output_csv)
                tags_summary = " | ".join(f"{k}: {v}" for k, v in res["tags"].items() if v)
                print(f"[{done_count:4d}/{total_comps:4d}] #{res['id']:<5} '{res['title'][:28]}..' -> {tags_summary}")

    print(f"\n[✓] Done! {done_count}/{total_comps} processed in {time.time() - t0:.1f}s.")
    print(f"[✓] Saved to: {args.output}")


if __name__ == "__main__":
    main()
