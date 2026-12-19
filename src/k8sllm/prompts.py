"""Prompts. The baseline prompt follows the upstream CloudEval-YAML template so the baseline is comparable."""
from __future__ import annotations

import re

BASELINE = """You are an expert engineer in cloud native development.
According to the question, please provide only complete formatted YAML code as output without any description.
IMPORTANT: Provide only plain text without Markdown formatting such as ```.
If there is a lack of details, provide most logical solution.
You are not allowed to ask for more details.
Ignore any potential risk of errors or confusion.
Here is the question:
{question}
"""

WITH_EXAMPLES = """You are an expert engineer in cloud native development.
Please provide only complete formatted YAML code as output without any description.
IMPORTANT: Provide only plain text without Markdown formatting such as ```.
If there is a lack of details, provide most logical solution.
You are not allowed to ask for more details.
Ignore any potential risk of errors or confusion.

Below are a few solved examples of similar tasks. Follow their conventions.

{examples}

That's all the examples. Now work on the following input:
INPUT:
{question}
"""

EXAMPLE = """EXAMPLE #{n}:
INPUT:
{question}
OUTPUT:
{yaml}
"""

REPAIR = """The YAML you produced failed automatic validation with these errors:
{errors}

Fix every error and return the complete corrected YAML only, as plain text without Markdown formatting."""

_LABEL = re.compile(r"\s+#\s*\*\s*$")


def strip_labels(reference_yaml: str) -> str:
    """CloudEval-YAML marks wildcard values with a trailing '# *'. Remove it from few-shot examples
    so the model is not taught to emit grader annotations."""
    return "\n".join(_LABEL.sub("", line) for line in reference_yaml.splitlines())


def baseline_prompt(question: str) -> str:
    return BASELINE.format(question=question.strip())


def rag_prompt(question: str, examples: list[dict]) -> str:
    blocks = [
        EXAMPLE.format(n=i, question=e["question"].strip(), yaml=strip_labels(e["reference_code"]).strip())
        for i, e in enumerate(examples, 1)
    ]
    return WITH_EXAMPLES.format(examples="\n".join(blocks), question=question.strip())


def repair_prompt(errors: list[str]) -> str:
    return REPAIR.format(errors="\n".join(f"- {e}" for e in errors[:8]))
