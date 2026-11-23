# Codabench Competition Auto-Tagger

A lightweight 3-step pipeline to automatically classify and tag Codabench competitions (*Machine Learning Domain*, *Fields of Application*, *Conferences*, or any custom taxonomy).

```text
[Codabench DB] ──▶ 1. export.py ──▶ competitions_to_tag.json
                                            │
                                            ▼
    [Ollama] ◀────────────────────▶ 2. predict.py
                                            │
                                            ▼
[Codabench DB] ◀── 3. import_tags.py ◀── predicted_tags.json
```

---

## 📦 Requirements

- **Inference Server (`predict.py`)**:
  - Python 3.8+
  - [Ollama](https://ollama.com) installed (*a GPU is recommended for faster inference*)
  - Python dependencies:
    ```bash
    pip install -r requirements.txt
    # or simply:
    pip install ollama
    ```
- **Codabench Server (`export.py`, `import_tags.py`)**:
  - Runs directly inside the Codabench Docker container (`docker compose exec django ...`), all dependencies are already pre-installed.

---

## ⚡ Quickstart

### 1. Export competitions (Codabench Server)
```bash
docker compose exec django python export.py -o output/competitions_to_tag.json
```
*(Exports untagged competitions along with your database's active taxonomy. Add `--limit 10` to test on a small sample).*

---

### 2. Predict tags (Inference Server)

> **Tip**: You can adapt the model to any Ollama model depending on your hardware specs (e.g., `qwen2.5:14b` is recommended for good accuracy with ~9 GB VRAM, or `qwen2.5:7b` for lighter setups with < 8 GB VRAM).

```bash
# 1. Pull model (e.g. 14b)
ollama pull qwen2.5:14b

# 2. Run prediction
python3 predict.py \
    -i output/competitions_to_tag.json \
    -o output/predicted_tags.json \
    -m qwen2.5:14b \
    --workers 1
```

> **Progressive saving & resuming**: `predict.py` saves results atomically as each competition is processed. If interrupted, simply re-run the same command—it will resume automatically without re-processing completed competitions.

---

### 3. Import tags (Codabench Server)

```bash
# 1. Preview changes (Dry-run, does not modify database):
docker compose exec django python import_tags.py -i output/predicted_tags.json --dry-run

# 2. Apply to database:
docker compose exec django python import_tags.py -i output/predicted_tags.json
```

> **Database safety**: `import_tags.py` pre-validates all tags in memory before executing a single atomic transaction. It never creates arbitrary tags: if an unknown or missing tag is encountered, it fails immediately and aborts before any database modification.

---

## 🧩 Custom Taxonomy & Tag Definitions

By default, `export.py` exports the active `TagCategory` and `Tag` objects from your Codabench database, and `predict.py` matches them with the definitions in [`taxonomy.json`](taxonomy.json).

To customize tag definitions or add custom categories/regex rules, edit [`taxonomy.json`](taxonomy.json) (or pass `--taxonomy my_taxonomy.json` to `predict.py`):

```json
{
  "Machine Learning Domain": {
    "mode": "llm",
    "tags": {
      "Computer Vision": "Image classification, object detection, segmentation, OCR.",
      "My Custom Tag": "Explain here what this custom tag corresponds to so the LLM selects it accurately."
    }
  },
  "Conference": {
    "mode": "regex",
    "tags": {
      "NeurIPS": ["neurips", "\\bnips\\b"]
    }
  }
}
```

---

## 🛠️ CLI Reference

### 1. `export.py`
Exports competitions and active database taxonomy (`TagCategory` & `Tag`) to JSON.

| Flag | Description | Default |
|---|---|---|
| `-o, --output` | Output JSON path | `output/competitions_to_tag.json` |
| `-a, --all` | Export all competitions (instead of untagged only) | `Disabled` |
| `-l, --limit` | Maximum number of competitions to export | `All` |

### 2. `predict.py`
Runs LLM classification via Ollama and title-based regex matching for conferences.

| Flag | Description | Default |
|---|---|---|
| `-i, --input` | Input competitions JSON | `output/competitions_to_tag.json` |
| `-o, --output` | Output predicted tags JSON | `output/predicted_tags.json` |
| `--taxonomy` | Custom taxonomy definitions JSON | `taxonomy.json` |
| `-m, --model` | Ollama model name | `qwen2.5:14b` |
| `-w, --workers` | Parallel worker threads (`1` recommended for 14B) | `2` |
| `--ollama-url` | Ollama server URL | `http://localhost:11434` |
| `--output-csv` | Optional CSV export path | `None` |
| `-l, --limit` | Limit number of competitions to process | `All` |

### 3. `import_tags.py`
Validates predicted tags against the database and applies them if the tags exist in the database.

| Flag | Description | Default |
|---|---|---|
| `-i, --input` | Input predicted tags JSON | `output/predicted_tags.json` |
| `--dry-run` | Preview tag assignments without modifying the database | `Disabled` |
| `--clear-existing` | Clear existing tags on competitions before adding new ones | `Disabled` |
