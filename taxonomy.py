"""Taxonomy loader, dynamic JSON Schema generator, prompt builder, and title regex matcher.


Note: PROMPT_FOOTER below contains negative rules and few-shot examples tailored to the default
Codabench taxonomy. Edit it if you replace the default categories with a custom taxonomy.
"""

import json
import os
import re
from typing import Dict, List, Tuple

DEFAULT_TAXONOMY_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "taxonomy.json")

PROMPT_FOOTER = """### CRITICAL NEGATIVE RULES (AVOID COMMON ERRORS):
1. 'Tabular' vs Submission CSV: The mention of 'CSV file', 'submission.csv', or tabular predictions does NOT make the domain 'Tabular'. Check the ACTUAL raw data! If the input is images, it is ONLY 'Computer Vision'. If it is raw text, it is 'NLP'. Tag 'Tabular' ONLY if the inputs are tabular features (columns of numbers/categories, relational records).
2. 'Time Series' vs Deadlines/Years: Competition deadlines, timeline dates, or year numbers (e.g. 2024) do NOT make a competition 'Time Series'. Tag 'Time Series' ONLY if the dataset consists of sequential time-ordered measurements (sensor readings, temporal prices, timestamps).
3. 'Education' (STRICT CRITERIA - DO NOT OVER-PREDICT):
   - NEVER tag 'Education' simply because the organizers belong to a university/laboratory (e.g., Stanford, Paris-Saclay, MIT, INRIA) or because an academic paper/conference is cited!
   - NEVER tag 'Education' simply because students are invited to participate or a student award is offered!
   - Tag 'Education' ONLY if you have CERTAINTY that:
     a) It is a classroom/coursework assignment created by a teacher for their course students (e.g., "Homework 3 for CS101", "INF554 Course Project", "Projet de cours M2", "Student assignment"), OR
     b) The task itself directly impacts education or educational technology (EdTech, grading student essays, predicting school dropouts, educational quizzes).
4. 'LLM' & 'Generative AI': Do NOT tag 'LLM' or 'Generative AI' for standard text classification or standard machine learning. Tag them ONLY when large language models, prompting, or generative diffusion/GAN synthesis are the actual core subject.
5. 'Other': Never combine 'Other' with any specific tag in the same category.

### FEW-SHOT EXAMPLES:
Example 1:
Input: "Global Wheat Head Detection - Detect wheat heads in outdoor field images to assist agricultural crop yield estimation. Predictions must be submitted as a CSV file of bounding boxes."
Output:
{
  "reasoning": "The core data consists of outdoor field photographs and the task is object detection for crop monitoring; the CSV file is solely the submission format.",
  "Machine Learning Domain": ["Computer Vision"],
  "Fields of Application": ["Agriculture"]
}

Example 2:
Input: "Brain Tumor Segmentation Challenge (BraTS) - Organized by researchers at Harvard Medical School and UPenn. Segment gliomas in multi-parametric MRI scans to aid clinical treatment planning."
Output:
{
  "reasoning": "This is an academic medical imaging challenge organized by university researchers for oncology; it is NOT a classroom assignment and does not solve an educational problem.",
  "Machine Learning Domain": ["Computer Vision"],
  "Fields of Application": ["Healthcare"]
}

Example 3:
Input: "INF554 Machine Learning Course Project 2024 - Kaggle-style competition for Ecole Polytechnique INF554 students. Predict customer churn on telecom accounts as part of Course Assignment 2."
Output:
{
  "reasoning": "This competition is explicitly a classroom course assignment created by an instructor for enrolled university students.",
  "Machine Learning Domain": ["Tabular"],
  "Fields of Application": ["Education", "E-commerce"]
}"""


def load_taxonomy(custom_path: str = None, db_taxonomy: Dict[str, List[str]] = None) -> Dict:
    """Load taxonomy definitions from JSON and optionally sync with database-exported tags."""
    path = custom_path or DEFAULT_TAXONOMY_PATH
    with open(path, "r", encoding="utf-8") as f:
        taxonomy = json.load(f)

    # If the user did not supply an explicit custom file, sync with DB-exported categories/tags if present
    if not custom_path and db_taxonomy:
        synced = {}
        for cat_name, tag_list in db_taxonomy.items():
            base_cat = taxonomy.get(cat_name, {"mode": "llm", "tags": {}})
            mode = base_cat.get("mode", "llm")
            base_tags = base_cat.get("tags", {})
            synced_tags = {}
            for t_name in tag_list:
                if t_name in base_tags:
                    synced_tags[t_name] = base_tags[t_name]
                else:
                    synced_tags[t_name] = [rf"\b{re.escape(t_name)}\b"] if mode == "regex" else f"Competitions related to {t_name}."
            if synced_tags:
                synced[cat_name] = {"mode": mode, "tags": synced_tags}
        return synced

    return taxonomy


def build_prompt_and_schema(taxonomy: Dict) -> Tuple[str, Dict, List[str]]:
    """Dynamically construct SYSTEM_PROMPT and OUTPUT_SCHEMA for all LLM-based categories."""
    llm_categories = [cat for cat, cfg in taxonomy.items() if cfg.get("mode", "llm") == "llm" and cfg.get("tags")]

    # 1. Build JSON Schema
    properties = {
        "reasoning": {
            "type": "string",
            "description": "1 concise sentence stating the raw data modality, core task, and field.",
        }
    }
    for cat in llm_categories:
        tag_names = list(taxonomy[cat]["tags"].keys())
        properties[cat] = {
            "type": "array",
            "items": {"type": "string", "enum": tag_names},
            "uniqueItems": True,
            "minItems": 1,
        }

    schema = {
        "type": "object",
        "properties": properties,
        "required": ["reasoning"] + llm_categories,
        "additionalProperties": False,
    }

    # 2. Build System Prompt
    sections = [
        "You are an expert taxonomist for competitive data science and machine learning competitions.",
        f"Classify the given competition into multi-label tags for: {', '.join(llm_categories)}.",
    ]
    for cat in llm_categories:
        lines = [f"### {cat.upper()} (Select 1 or more that clearly apply):"]
        for tag_name, desc in taxonomy[cat]["tags"].items():
            desc_str = f": {desc}" if desc else ""
            lines.append(f"- '{tag_name}'{desc_str}")
        sections.append("\n".join(lines))

    sections.append(PROMPT_FOOTER)
    return "\n\n".join(sections), schema, llm_categories


def extract_regex_tags(title: str, taxonomy: Dict) -> Dict[str, List[str]]:
    """Extract tags for all regex-based categories strictly from the competition title."""
    results = {}
    for cat, cfg in taxonomy.items():
        if cfg.get("mode") != "regex":
            continue
        if not title:
            results[cat] = []
            continue
        matched = []
        for tag_name, patterns in cfg.get("tags", {}).items():
            if isinstance(patterns, str):
                patterns = [patterns]
            if any(re.search(p, title, re.IGNORECASE) for p in patterns):
                matched.append(tag_name)
        results[cat] = matched
    return results
