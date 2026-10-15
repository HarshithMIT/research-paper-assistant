"""Portable Markdown answer export with server-validated provenance fields."""

import re

from .models import AnswerRecord, Paper


def markdown_text(value: str) -> str:
    single_line = " ".join(value.split())
    return re.sub(r"([\\`*_\[\]<>])", r"\\\1", single_line)


def answer_markdown(record: AnswerRecord, paper: Paper) -> str:
    lines = ["# Research answer", "", f"Question: {markdown_text(record.question)}", "",
        f"Source: {markdown_text(paper.title)}", f"Original PDF: {markdown_text(paper.filename)}"]
    if paper.authors:
        lines.append(f"Authors: {markdown_text(', '.join(paper.authors))}")
    if paper.year:
        lines.append(f"Year: {paper.year}")
    if paper.doi:
        lines.append(f"DOI: {markdown_text(paper.doi)}")
    lines.extend([f"Paper ID: `{paper.id}`", f"Generation ID: `{record.generation_id}`",
                  f"Model: `{record.model_id}`", ""])
    for number, claim in enumerate(record.result["claims"], 1):
        citation = claim["citation"]
        lines.append(f"{number}. {markdown_text(claim['text'])} [^{number}]")
        lines.append("")
        label = citation.get("printed_page_label")
        page = f"physical PDF page {citation['physical_page']}"
        if label:
            page += f" (printed label {markdown_text(label)})"
        lines.append(f"[^{number}]: {page}; character offsets "
                     f"{citation['start_offset']}–{citation['end_offset']}; "
                     f"excerpt SHA-256 `{citation['source_hash']}`.")
        lines.extend(f"> {line}" for line in citation["excerpt"].splitlines())
        lines.append("")
    lines.append("Verify each claim against the original PDF. A matching quote and page location do not prove that the claim is scientifically supported.")
    return "\n".join(lines) + "\n"
